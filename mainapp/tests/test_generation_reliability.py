"""Reliability tests for typed streams, completion policy, and PDF gating."""

import asyncio
import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from django.test import AsyncRequestFactory, SimpleTestCase, override_settings

from mainapp.checks import generation_budget_check
from mainapp.views import generator_pdf as generator_pdf_view
from utility_scripts.events import event_to_payload
from utility_scripts.generation_store import stash_generation
from utility_scripts.generator import GeneratorRequest, generate_events
from utility_scripts.llm.control import RunController
from utility_scripts.llm.generation import GenerationRun, _retry_options
from utility_scripts.llm.roles import role_config
from utility_scripts.llm.providers.base import ChatRequest
from utility_scripts.llm.providers.ollama import OllamaProvider, _normalize_stream
from utility_scripts.llm.types import (
    Completed,
    Failed,
    GenerationError,
    ReasoningDelta,
    TextDelta,
    Usage,
)


def chunk(content="", thinking="", done=None, reason=None, eval_count=0):
    payload = SimpleNamespace(
        message=SimpleNamespace(content=content, thinking=thinking),
        eval_count=eval_count,
    )
    if done is not None:
        payload.done = done
    if reason is not None:
        payload.done_reason = reason
    return payload


class StreamNormalizationTests(SimpleTestCase):
    def test_thinking_only_stream_hits_length(self):
        events = list(
            _normalize_stream(
                iter(
                    [
                        chunk(thinking="reasoning", done=False),
                        chunk(thinking="more", done=True, reason="length", eval_count=8),
                    ]
                )
            )
        )

        self.assertEqual(events[0], ReasoningDelta("reasoning"))
        self.assertEqual(events[-1].reason, "length")
        self.assertEqual(events[-1].usage.eval_count, 8)
        self.assertFalse(any(isinstance(event, TextDelta) for event in events))

    def test_stream_without_final_done_is_incomplete(self):
        events = list(
            _normalize_stream(iter([chunk(content="partial", done=False)]))
        )

        self.assertEqual(events[-1].reason, "incomplete")
        self.assertTrue(events[-1].signalled)

    def test_mock_stream_without_metadata_ends_normally(self):
        events = list(_normalize_stream(iter([chunk(content="answer")])))

        self.assertEqual(events[-1].reason, "stop")
        self.assertFalse(events[-1].signalled)


class ScriptedProvider:
    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.requests = []

    def stream(self, request):
        self.requests.append(request)
        yield from self.scripts.pop(0)


class OllamaProviderTests(SimpleTestCase):
    def test_idle_timeout_becomes_a_non_retryable_failure(self):
        class TimeoutClient:
            def chat(self, **kwargs):
                raise httpx.ReadTimeout("read timed out")

        with patch(
            "utility_scripts.ollama.get_client",
            return_value=TimeoutClient(),
        ):
            events = list(
                OllamaProvider().stream(
                    ChatRequest(
                        model="test-model",
                        messages=[{"role": "user", "content": "hello"}],
                    )
                )
            )

        self.assertEqual(len(events), 1)
        self.assertIsInstance(events[0], Failed)
        self.assertEqual(events[0].code, "stream_timeout")
        self.assertFalse(events[0].retryable)

    @override_settings(OLLAMA_STREAM_IDLE_TIMEOUT_SECONDS=120)
    def test_first_response_timeout_names_the_configured_timeout(self):
        class TimeoutClient:
            def chat(self, **kwargs):
                raise httpx.ReadTimeout("read timed out")

        with patch(
            "utility_scripts.ollama.get_client",
            return_value=TimeoutClient(),
        ):
            events = list(
                OllamaProvider().stream(
                    ChatRequest(
                        model="test-model",
                        messages=[{"role": "user", "content": "hello"}],
                    )
                )
            )

        self.assertEqual(events[0].code, "stream_timeout")
        self.assertIn("120 seconds", events[0].message)
        self.assertIn("OLLAMA_STREAM_IDLE_TIMEOUT_SECONDS", events[0].message)
        self.assertIn("start responding", events[0].message)

    @override_settings(OLLAMA_STREAM_IDLE_TIMEOUT_SECONDS=90)
    def test_mid_stream_timeout_reports_stopped_data(self):
        class TimeoutClient:
            def chat(self, **kwargs):
                def stream():
                    yield chunk(content="partial", done=False)
                    raise httpx.ReadTimeout("read timed out")

                return stream()

        with patch(
            "utility_scripts.ollama.get_client",
            return_value=TimeoutClient(),
        ):
            events = list(
                OllamaProvider().stream(
                    ChatRequest(
                        model="test-model",
                        messages=[{"role": "user", "content": "hello"}],
                    )
                )
            )

        self.assertEqual(len(events), 2)
        self.assertIsInstance(events[0], TextDelta)
        self.assertEqual(events[1].code, "stream_timeout")
        self.assertIn("90 seconds", events[1].message)
        self.assertIn("stopped sending data", events[1].message)

    def test_stream_timeout_does_not_consume_a_retry(self):
        provider = ScriptedProvider(
            [[Failed("stream_timeout", "stalled", retryable=False)]]
        )
        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            run = GenerationRun(
                "solver",
                [{"role": "user", "content": "problem"}],
                store_result=False,
                max_attempts=2,
            )
            with self.assertRaises(GenerationError) as raised:
                list(run.events())

        self.assertEqual(raised.exception.code, "stream_timeout")
        self.assertEqual(provider.scripts, [])


class GenerationRunTests(SimpleTestCase):
    def run_with(self, scripts, **kwargs):
        provider = ScriptedProvider(scripts)
        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            run = GenerationRun(
                "solver",
                [{"role": "user", "content": "problem"}],
                store_result=False,
                **kwargs,
            )
            events = list(run.events())
        return run, events

    def run_with_provider(self, scripts, **kwargs):
        provider = ScriptedProvider(scripts)
        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            run = GenerationRun(
                "solver",
                [{"role": "user", "content": "problem"}],
                store_result=False,
                **kwargs,
            )
            events = list(run.events())
        return run, events, provider

    def progress_events(self, options):
        with patch(
            "utility_scripts.llm.generation.PROGRESS_INTERVAL_SECONDS",
            0,
        ):
            _, events = self.run_with(
                [[TextDelta("answer\n\n%% MATHLLM-END"), Completed("stop")]],
                options=options,
            )
        return [event.payload for event in events if event.type == "progress"]

    def test_progress_omits_budget_when_generation_is_unlimited(self):
        for limit in (0, -1, None):
            with self.subTest(limit=limit):
                progress = self.progress_events(
                    {"num_predict": limit, "num_ctx": 4096}
                )
                self.assertTrue(progress)
                for event in progress:
                    self.assertNotIn("limit", event)
                    self.assertNotIn("tokens", event)

    def test_progress_includes_budget_when_generation_is_capped(self):
        progress = self.progress_events(
            {"num_predict": 128, "num_ctx": 4096}
        )
        self.assertTrue(progress)
        self.assertEqual(progress[0]["limit"], 128)
        self.assertIn("tokens", progress[0])

    @override_settings(OLLAMA_GENERATION_DEADLINE_SECONDS=1)
    def test_generation_deadline_aborts_when_configured(self):
        ticks = iter(float(value) for value in range(0, 1000, 10))

        with patch(
            "utility_scripts.llm.generation.time.monotonic",
            side_effect=lambda: next(ticks),
        ):
            with self.assertRaises(GenerationError) as raised:
                self.run_with(
                    [
                        [
                            TextDelta("partial"),
                            Completed("stop", Usage(eval_count=1)),
                        ]
                    ],
                    max_attempts=1,
                )

        self.assertEqual(raised.exception.code, "generation_timeout")

    @override_settings(OLLAMA_GENERATION_DEADLINE_SECONDS=0)
    def test_generation_deadline_zero_disables_the_check(self):
        ticks = iter(float(value) for value in range(0, 100000, 100))

        with patch(
            "utility_scripts.llm.generation.time.monotonic",
            side_effect=lambda: next(ticks),
        ):
            run, events = self.run_with(
                [
                    [
                        TextDelta("Complete answer\n\n%% MATHLLM-END"),
                        Completed("stop", Usage(eval_count=10)),
                    ]
                ],
                max_attempts=1,
            )

        self.assertEqual(run.result.finish_reason, "stop")
        self.assertTrue(run.result.complete)
        self.assertEqual(events[-1].type, "done")

    def test_length_continues_from_prior_reasoning_and_draft(self):
        run, events, provider = self.run_with_provider(
            [
                [
                    ReasoningDelta("try factoring"),
                    TextDelta("Draft step. "),
                    Completed("length", Usage(eval_count=10)),
                ],
                [
                    TextDelta("Complete answer\n\n%% MATHLLM-END"),
                    Completed("stop", Usage(eval_count=40)),
                ],
            ]
        )

        self.assertTrue(any(event.type == "warning" for event in events))
        self.assertTrue(any(event.type == "continuation" for event in events))
        self.assertFalse(any(event.type == "reset" for event in events))
        done = events[-1]
        self.assertEqual(done.type, "done")
        self.assertTrue(done.payload["complete"])
        self.assertEqual(run.result.content, "Draft step. Complete answer")
        self.assertEqual(run.result.reasoning, "try factoring")
        self.assertEqual(run.result.attempts, 2)
        self.assertEqual(run.result.continuations, 1)
        continuation_text = "\n".join(
            str(message.get("content", ""))
            for request in provider.requests[1:]
            for message in request.messages
        )
        self.assertIn("try factoring", continuation_text)
        self.assertIn("Draft step.", continuation_text)

    def test_reasoning_only_length_continues_instead_of_failing(self):
        run, events, provider = self.run_with_provider(
            [
                [
                    ReasoningDelta("thinking only"),
                    Completed("length", Usage(eval_count=8)),
                ],
                [
                    ReasoningDelta("continued thought"),
                    TextDelta("Final answer\n\n%% MATHLLM-END"),
                    Completed("stop", Usage(eval_count=16)),
                ],
            ]
        )

        self.assertTrue(run.result.complete)
        self.assertEqual(run.result.content, "Final answer")
        self.assertIn("thinking only", run.result.reasoning)
        self.assertIn("continued thought", run.result.reasoning)
        self.assertEqual(events[-1].type, "done")
        second_messages = "\n".join(
            str(message.get("content", ""))
            for message in provider.requests[1].messages
        )
        self.assertIn("thinking only", second_messages)
        self.assertNotIn("NUM_PREDICT", second_messages)

    def test_reasoning_deltas_stream_separately_from_content(self):
        run, events = self.run_with(
            [
                [
                    ReasoningDelta("private thought"),
                    TextDelta("Answer\n\n%% MATHLLM-END"),
                    Completed("stop"),
                ]
            ]
        )

        reasoning = [event for event in events if event.type == "reasoning"]
        content = [event for event in events if event.type == "content"]
        self.assertEqual([event.text for event in reasoning], ["private thought"])
        self.assertEqual([event.text for event in content], ["Answer\n\n%% MATHLLM-END"])
        self.assertEqual(run.result.reasoning, "private thought")

    def test_guidance_mid_stream_restarts_with_prior_context_and_replaces_draft(self):
        controller = RunController()

        class GuidedProvider:
            def __init__(self):
                self.requests = []
                self.calls = 0

            def stream(self, request):
                self.requests.append(request)
                self.calls += 1
                if self.calls == 1:
                    yield ReasoningDelta("try factoring")
                    yield TextDelta("Wrong draft")
                    controller.submit("Try substitution instead.")
                    yield TextDelta("ignored after steering")
                    yield Completed("stop")
                else:
                    yield ReasoningDelta("using substitution")
                    yield TextDelta("Corrected answer\n\n%% MATHLLM-END")
                    yield Completed("stop")

        provider = GuidedProvider()
        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            run = GenerationRun(
                "solver",
                [{"role": "user", "content": "problem"}],
                controller=controller,
                store_result=False,
            )
            events = list(run.events())

        self.assertTrue(run.result.complete)
        self.assertEqual(run.result.content, "Corrected answer")
        self.assertEqual(run.result.guidance_applied, 1)
        self.assertEqual(run.result.attempts, 2)
        self.assertNotIn("Wrong draft", run.result.content)
        self.assertNotIn("ignored after steering", run.result.content)
        self.assertTrue(any(event.type == "guidance" for event in events))
        replace_payloads = [
            event.payload
            for event in events
            if event.type == "replace" and event.payload.get("channel") == "content"
        ]
        self.assertTrue(
            any(payload.get("text") == "" for payload in replace_payloads),
            replace_payloads,
        )
        continuation_text = "\n".join(
            str(message.get("content", ""))
            for message in provider.requests[1].messages
        )
        self.assertIn("Try substitution instead.", continuation_text)
        self.assertIn("Wrong draft", continuation_text)
        self.assertIn("try factoring", continuation_text)
        self.assertIn("complete corrected", continuation_text)

    def test_guidance_queued_at_completion_is_not_dropped(self):
        controller = RunController()

        class RacingProvider:
            def __init__(self):
                self.requests = []

            def stream(self, request):
                self.requests.append(request)
                if len(self.requests) == 1:
                    try:
                        yield ReasoningDelta("first thought")
                        yield TextDelta("Old answer")
                        yield Completed("stop")
                    finally:
                        # Simulate another thread queueing guidance while the
                        # completed stream is being closed.
                        controller.submit("Actually use another method.")
                else:
                    yield ReasoningDelta("second thought")
                    yield TextDelta("Final answer\n\n%% MATHLLM-END")
                    yield Completed("stop")

        provider = RacingProvider()
        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            run = GenerationRun(
                "solver",
                [{"role": "user", "content": "problem"}],
                controller=controller,
                store_result=False,
            )
            events = list(run.events())

        self.assertTrue(run.result.complete)
        self.assertEqual(run.result.guidance_applied, 1)
        self.assertEqual(run.result.attempts, 2)
        self.assertEqual(run.result.content, "Final answer")
        self.assertTrue(any(event.type == "guidance" for event in events))

    def test_guidance_survives_a_later_length_continuation(self):
        controller = RunController()

        class Provider:
            def __init__(self):
                self.requests = []

            def stream(self, request):
                self.requests.append(request)
                call = len(self.requests)
                if call == 1:
                    yield ReasoningDelta("try factoring")
                    yield TextDelta("Wrong draft")
                    controller.submit("Use substitution instead.")
                    yield TextDelta("ignored")
                    yield Completed("stop")
                elif call == 2:
                    yield ReasoningDelta("using substitution")
                    yield TextDelta("Corrected draft ")
                    yield Completed("length")
                else:
                    yield TextDelta("Final answer\n\n%% MATHLLM-END")
                    yield Completed("stop")

        provider = Provider()
        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            run = GenerationRun(
                "solver",
                [{"role": "user", "content": "problem"}],
                controller=controller,
                store_result=False,
            )
            events = list(run.events())

        self.assertTrue(run.result.complete)
        self.assertEqual(run.result.content, "Corrected draft Final answer")
        self.assertEqual(run.result.guidance_applied, 1)
        self.assertEqual(run.result.continuations, 1)
        self.assertEqual(run.result.attempts, 3)
        self.assertTrue(any(event.type == "continuation" for event in events))
        third_text = "\n".join(
            str(message.get("content", ""))
            for message in provider.requests[2].messages
        )
        self.assertIn("Use substitution instead.", third_text)
        self.assertIn("Corrected draft", third_text)

    def test_missing_sentinel_blocks_a_signalled_completion(self):
        with self.assertRaises(GenerationError) as raised:
            self.run_with(
                [
                    [
                        TextDelta("Looks complete but unconfirmed"),
                        Completed("stop", Usage(eval_count=20)),
                    ]
                ],
                max_attempts=1,
            )

        self.assertEqual(raised.exception.code, "completion_marker_missing")

    def test_generator_marker_environments_pass_validation(self):
        provider = ScriptedProvider(
            [
                [
                    TextDelta(
                        "\\subsection*{Problem 1}\n\nSolve $x=1$.\n\n"
                        "\\begin{mathllmanswer}\n\\[ 1 \\]\n"
                        "\\end{mathllmanswer}\n\n"
                        "\\begin{mathllmsolution}\nBecause it is given.\n"
                        "\\end{mathllmsolution}\n\n%% MATHLLM-END"
                    ),
                    Completed("stop"),
                ]
            ]
        )
        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            run = GenerationRun(
                "generator",
                [{"role": "user", "content": "generate"}],
                store_result=False,
            )
            events = list(run.events())

        self.assertEqual(events[-1].type, "done")
        self.assertTrue(events[-1].payload["complete"])

    def test_internal_markers_are_removed_from_generator_output(self):
        provider = ScriptedProvider(
            [
                [
                    TextDelta(
                        "%% MATHLLM-BEGIN\n\n"
                        "\\subsection*{Problem 1}\n\nSolve $x=1$.\n\n"
                        "%% MATHLLM-END"
                    ),
                    Completed("stop"),
                ]
            ]
        )
        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            run = GenerationRun(
                "generator",
                [{"role": "user", "content": "generate"}],
                store_result=False,
            )
            events = list(run.events())

        self.assertEqual(events[-1].type, "done")
        self.assertNotIn("MATHLLM", run.result.content)
        self.assertEqual(
            run.result.content,
            "\\subsection*{Problem 1}\n\nSolve $x=1$.",
        )
        replaces = [event for event in events if event.type == "replace"]
        self.assertEqual(replaces[-1].payload["text"], run.result.content)

    def test_solver_output_removes_markers_and_self_correction_commentary(self):
        provider = ScriptedProvider(
            [
                [
                    TextDelta(
                        "%% MATHLLM-BEGIN\n\n"
                        "The final answer is \\(x = 2\\).\n\n"
                        "I think \\(x = 1\\) was wrong. Let me re-check.\n\n"
                        "%% MATHLLM-END"
                    ),
                    Completed("stop"),
                ]
            ]
        )
        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            run = GenerationRun(
                "solver",
                [{"role": "user", "content": "solve"}],
                store_result=False,
            )
            events = list(run.events())

        self.assertEqual(events[-1].type, "done")
        self.assertEqual(run.result.content, "The final answer is \\(x = 2\\).")
        replaces = [event for event in events if event.type == "replace"]
        self.assertEqual(replaces[-1].payload["text"], run.result.content)

    def test_incomplete_stream_is_not_treated_as_success(self):
        with self.assertRaises(GenerationError) as raised:
            self.run_with(
                [
                    [
                        TextDelta("part"),
                        Completed("incomplete", signalled=True),
                    ]
                ],
                max_attempts=1,
            )

        self.assertEqual(raised.exception.code, "incomplete_stream")

    def test_both_attempts_truncated_fail_without_budget_advice(self):
        with self.assertRaises(GenerationError) as raised:
            self.run_with(
                [
                    [TextDelta("partial"), Completed("length")],
                    [TextDelta("more partial"), Completed("length")],
                ]
            )

        self.assertEqual(raised.exception.code, "incomplete_stream")
        self.assertNotIn("NUM_PREDICT", str(raised.exception))
        self.assertNotIn("Increase", str(raised.exception))

    def test_empty_output_is_actionable(self):
        with self.assertRaises(GenerationError) as raised:
            self.run_with([[Completed("stop")]], max_attempts=1)

        self.assertEqual(raised.exception.code, "empty_output")

    def test_cancellation_stops_without_a_done_event(self):
        cancellation = Event()

        class CancellingProvider:
            def stream(self, request):
                yield TextDelta("partial")
                cancellation.set()
                yield TextDelta("ignored")

        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=CancellingProvider(),
        ):
            run = GenerationRun(
                "solver",
                [{"role": "user", "content": "problem"}],
                cancellation_event=cancellation,
                store_result=False,
            )
            events = list(run.events())

        self.assertEqual(run.result.finish_reason, "cancelled")
        self.assertFalse(run.result.complete)
        self.assertFalse(any(event.type == "done" for event in events))


class BudgetCheckTests(SimpleTestCase):
    def test_small_reasoning_budget_is_not_flagged(self):
        with override_settings(
            OLLAMA_TEXT_MODEL="deepseek-r1:8b",
            OLLAMA_TEXT_OPTIONS={"num_predict": 1024, "num_ctx": 32768},
        ):
            messages = generation_budget_check(None)

        self.assertFalse(
            [message for message in messages if message.id == "mainapp.W001"]
        )

    def test_unlimited_budget_is_not_flagged(self):
        with override_settings(
            OLLAMA_TEXT_MODEL="deepseek-r1:8b",
            OLLAMA_TEXT_OPTIONS={"num_predict": -1, "num_ctx": 32768},
            OLLAMA_GENERATOR_MODEL="deepseek-r1:8b",
            OLLAMA_GENERATOR_OPTIONS={"num_predict": -1, "num_ctx": 32768},
            OLLAMA_VALIDATOR_OPTIONS={"num_predict": 512, "num_ctx": 8192},
        ):
            messages = generation_budget_check(None)

        self.assertEqual(messages, [])

    def test_retry_options_keeps_unlimited_cap(self):
        updated = _retry_options(
            {"num_predict": -1, "num_ctx": 32768},
            2,
        )

        self.assertEqual(updated["num_predict"], -1)
        self.assertEqual(updated["num_ctx"], 32768)

    def test_unlimited_role_config_is_passed_through(self):
        with override_settings(
            OLLAMA_TEXT_MODEL="deepseek-r1:8b",
            OLLAMA_TEXT_OPTIONS={"num_predict": -1, "num_ctx": 32768},
        ):
            role = role_config("solver")

        self.assertEqual(role.num_predict, -1)
        self.assertEqual(role.options["num_ctx"], 32768)

    def test_output_budget_larger_than_context_still_warns(self):
        with override_settings(
            OLLAMA_TEXT_OPTIONS={"num_predict": 40000, "num_ctx": 32768},
        ):
            messages = generation_budget_check(None)

        self.assertTrue(
            [message for message in messages if message.id == "mainapp.W002"]
        )

    def test_non_reasoning_model_with_small_budget_is_accepted(self):
        with override_settings(
            OLLAMA_TEXT_MODEL="llama3.2:3b",
            OLLAMA_GENERATOR_MODEL="llama3.2:3b",
            OLLAMA_VALIDATOR_MODEL="llama3.2:3b",
            OLLAMA_TEXT_OPTIONS={"num_predict": 1024, "num_ctx": 32768},
            OLLAMA_GENERATOR_OPTIONS={"num_predict": 1024, "num_ctx": 32768},
            OLLAMA_VALIDATOR_OPTIONS={"num_predict": 512, "num_ctx": 8192},
        ):
            messages = generation_budget_check(None)

        self.assertEqual(messages, [])


class GeneratorBatchTests(SimpleTestCase):
    BATCH_ONE = "\\subsection*{Problem 1}\n\nSolve $x = 1$.\n\n%% MATHLLM-END"
    BATCH_TWO = "\\subsection*{Problem 2}\n\nSolve $x = 2$.\n\n%% MATHLLM-END"

    @override_settings(OLLAMA_GENERATOR_BATCH_SIZE=2)
    def test_truncated_batch_continues_without_losing_earlier_batches(self):
        provider = ScriptedProvider(
            [
                [TextDelta(self.BATCH_ONE), Completed("stop")],
                [TextDelta("\\subsection*{Problem 2}\n\nSolve"), Completed("length")],
                [TextDelta(" $x = 2$.\n\n%% MATHLLM-END"), Completed("stop")],
            ]
        )
        request = GeneratorRequest(
            concepts=("Linear equations",),
            style="textbook",
            difficulty="easy",
            count=4,
            include_solutions=False,
        )
        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            events = [
                event_to_payload(event) for event in generate_events(request)
            ]

        statuses = [event.get("text") for event in events if event["type"] == "status"]
        self.assertIn(
            "Generating problems 1-2 of 4...",
            statuses,
        )
        self.assertIn(
            "Generating problems 3-4 of 4...",
            statuses,
        )
        self.assertTrue(
            any(event["type"] == "warning" for event in events),
            "The retried batch should report a warning.",
        )

        progress = [
            (event["completed"], event["total"])
            for event in events
            if event["type"] == "progress" and event.get("stage") == "generate"
        ]
        self.assertEqual(progress, [(0, 4), (2, 4), (4, 4)])
        assemble = [
            event
            for event in events
            if event["type"] == "progress" and event.get("stage") == "assemble"
        ]
        self.assertEqual(assemble[-1]["completed"], 4)

        # GenerationRun strips the per-batch sentinel before combining.
        combined = (
            "\\subsection*{Problem 1}\n\nSolve $x = 1$.\n\n"
            "\\subsection*{Problem 2}\n\nSolve $x = 2$."
        )
        replaces = [event for event in events if event["type"] == "replace"]
        self.assertEqual(replaces[-1]["text"], combined)

        done = events[-1]
        self.assertEqual(done["type"], "done")
        self.assertTrue(done["complete"])
        self.assertEqual(done["chars"], len(combined))
        self.assertEqual(done["attempts"], 3)

    @override_settings(OLLAMA_GENERATOR_BATCH_SIZE=2)
    def test_exhausted_batch_reports_an_incomplete_code(self):
        provider = ScriptedProvider(
            [
                [TextDelta(self.BATCH_ONE), Completed("stop")],
                [TextDelta("\\subsection*{Problem 2}\n\nSolve"), Completed("length")],
                [TextDelta("still truncated"), Completed("length")],
            ]
        )
        request = GeneratorRequest(
            concepts=("Linear equations",),
            style="textbook",
            difficulty="easy",
            count=4,
            include_solutions=False,
        )
        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            events = [
                event_to_payload(event) for event in generate_events(request)
            ]

        error = events[-1]
        self.assertEqual(error["type"], "error")
        self.assertEqual(error["code"], "incomplete_stream")
        self.assertFalse(any(event["type"] == "done" for event in events))

    def test_hints_only_output_isolates_hints_and_discards_leaked_answers(self):
        output = "\n\n".join(
            (
                r"\subsection*{Problem 1}",
                r"Solve $x + 1 = 2$.",
                r"\begin{mathllmanswer}",
                r"$x = 1$",
                r"\end{mathllmanswer}",
                r"\begin{mathllmsolution}",
                r"Subtract 1 from both sides.",
                r"\end{mathllmsolution}",
                r"\textbf{Hint:} Isolate $x$.",
                "%% MATHLLM-END",
            )
        )
        provider = ScriptedProvider(
            [[TextDelta(output), Completed("stop")]]
        )
        request = GeneratorRequest(
            concepts=("Linear equations",),
            style="textbook",
            difficulty="easy",
            count=1,
            include_solutions=False,
        )
        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            events = [
                event_to_payload(event) for event in generate_events(request)
            ]

        replaces = [event for event in events if event["type"] == "replace"]
        final_text = replaces[-1]["text"]
        self.assertNotIn("mathllmanswer", final_text)
        self.assertNotIn("mathllmsolution", final_text)
        self.assertNotIn("Subtract 1 from both sides.", final_text)
        self.assertNotIn(r"\textbf{Hint:}", final_text)
        self.assertNotIn("MATHLLM", final_text)
        self.assertEqual(final_text.count(r"\section*{Hints}"), 1)
        hints_part = final_text.split(r"\section*{Hints}", 1)[1]
        self.assertIn(r"\subsection*{Problem 1}", hints_part)
        self.assertIn(r"Isolate $x$.", hints_part)
        self.assertEqual(events[-1]["chars"], len(final_text))

    def test_solution_output_keeps_final_duplicate_and_removes_commentary(self):
        output = "\n\n".join(
            (
                r"\subsection*{Problem 1}",
                r"Solve $x + 1 = 2$.",
                r"\begin{mathllmanswer}",
                r"$x = 0$",
                r"\end{mathllmanswer}",
                r"But wait! Let me re-check the problem. "
                r"The boxed answer above was wrong.",
                r"\begin{mathllmanswer}",
                r"$x = 1$",
                r"\end{mathllmanswer}",
                r"\begin{mathllmsolution}",
                r"Let me re-examine. Subtract 1 from both sides to get $x = 1$.",
                r"\end{mathllmsolution}",
                "%% MATHLLM-END",
            )
        )
        provider = ScriptedProvider(
            [[TextDelta(output), Completed("stop")]]
        )
        request = GeneratorRequest(
            concepts=("Linear equations",),
            style="textbook",
            difficulty="easy",
            count=1,
            include_solutions=True,
        )
        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            events = [
                event_to_payload(event) for event in generate_events(request)
            ]

        replaces = [event for event in events if event["type"] == "replace"]
        final_text = replaces[-1]["text"]
        self.assertEqual(final_text.count(r"\begin{mathllmanswer}"), 1)
        self.assertIn(r"$x = 1$", final_text)
        self.assertNotIn(r"$x = 0$", final_text)
        self.assertNotIn("But wait", final_text)
        self.assertNotIn("Let me", final_text)
        self.assertNotIn("boxed answer", final_text)
        self.assertNotIn("MATHLLM", final_text)
        self.assertIn("Subtract 1 from both sides", final_text)
        self.assertEqual(events[-1]["chars"], len(final_text))


class PdfDocumentErrorTests(SimpleTestCase):
    def setUp(self):
        self.request_factory = AsyncRequestFactory()

    def _post(self):
        return self.request_factory.post(
            "/generator/pdf/",
            {"problems": "Problem 1", "generation_complete": "true"},
        )

    def test_validation_error_returns_a_stable_code(self):
        with patch(
            "mainapp.views._render_document",
            side_effect=ValueError("The generated LaTeX uses unbalanced braces."),
        ):
            response = asyncio.run(generator_pdf_view(self._post()))

        self.assertEqual(response.status_code, 422)
        self.assertEqual(json.loads(response.content)["code"], "LATEX_VALIDATION")

    def test_compiler_failure_returns_a_stable_code(self):
        with patch(
            "mainapp.views._render_document",
            side_effect=RuntimeError(
                "PDF generation failed at generated LaTeX line 4: "
                "! Undefined control sequence."
            ),
        ):
            response = asyncio.run(generator_pdf_view(self._post()))

        self.assertEqual(response.status_code, 422)
        self.assertEqual(json.loads(response.content)["code"], "COMPILER_ERROR")

    def test_timeout_returns_a_stable_code(self):
        with patch(
            "mainapp.views._render_document",
            side_effect=RuntimeError("PDF generation timed out after 30 seconds."),
        ):
            response = asyncio.run(generator_pdf_view(self._post()))

        self.assertEqual(response.status_code, 422)
        self.assertEqual(json.loads(response.content)["code"], "PDF_TIMEOUT")


class PdfCompletionGateTests(SimpleTestCase):
    def setUp(self):
        self.request_factory = AsyncRequestFactory()

    def test_incomplete_result_token_is_rejected_before_rendering(self):
        token = stash_generation(
            "Problem 1",
            kind="generator",
            complete=False,
        )
        request = self.request_factory.post(
            "/generator/pdf/",
            {"result_token": token},
        )

        with patch("mainapp.views._render_document") as render_document:
            response = asyncio.run(generator_pdf_view(request))

        self.assertEqual(response.status_code, 409)
        self.assertEqual(json.loads(response.content)["code"], "INCOMPLETE_GENERATION")
        render_document.assert_not_called()

    def test_complete_result_token_renders_the_stored_content(self):
        token = stash_generation(
            "Problem 1\n\n%% MATHLLM-END",
            kind="generator",
            complete=True,
        )
        request = self.request_factory.post(
            "/generator/pdf/",
            {"result_token": token},
        )

        with patch(
            "mainapp.views._render_document",
            return_value=b"%PDF",
        ) as render_document:
            response = asyncio.run(generator_pdf_view(request))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(render_document.call_args.args[0].content, "Problem 1")

    def test_expired_token_falls_back_only_for_explicitly_complete_content(self):
        request = self.request_factory.post(
            "/generator/pdf/",
            {
                "result_token": "a" * 24,
                "problems": "Problem 1",
                "generation_complete": "true",
            },
        )

        with patch(
            "mainapp.views._render_document",
            return_value=b"%PDF",
        ) as render_document:
            response = asyncio.run(generator_pdf_view(request))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(render_document.call_args.args[0].content, "Problem 1")

    def test_expired_token_without_completion_marker_is_rejected(self):
        request = self.request_factory.post(
            "/generator/pdf/",
            {"result_token": "a" * 24, "problems": "Problem 1"},
        )

        with patch("mainapp.views._render_document") as render_document:
            response = asyncio.run(generator_pdf_view(request))

        self.assertEqual(response.status_code, 400)
        render_document.assert_not_called()

    def test_explicitly_incomplete_posted_content_is_rejected(self):
        request = self.request_factory.post(
            "/generator/pdf/",
            {"problems": "Problem 1", "generation_complete": "false"},
        )

        with patch("mainapp.views._render_document") as render_document:
            response = asyncio.run(generator_pdf_view(request))

        self.assertEqual(response.status_code, 409)
        render_document.assert_not_called()
