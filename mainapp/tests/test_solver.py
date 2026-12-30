import asyncio
import io
import json
import time
import warnings
from datetime import datetime, timedelta
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from PIL import Image

from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import QueryDict
from django.test import (
    AsyncRequestFactory,
    Client,
    RequestFactory,
    SimpleTestCase,
    override_settings,
)
from django.utils import timezone

from mainapp.forms import SolverRequestForm
from mainapp.tests.helpers import collect_streaming_response
from mainapp.views import _workflow_elapsed_seconds
from mainapp.views import solver as solver_view
from mainapp.views import solver_guidance as solver_guidance_view
from utility_scripts.curriculum import (
    ALL_TECHNIQUES,
    MATH_BRANCHES,
    TECHNIQUE_ORDER,
)
from utility_scripts.events import FeatureEvent, event_to_payload
from utility_scripts.llm.control import (
    RunController,
    clear_runs,
    get_run,
    register_run,
)
from utility_scripts.ollama import chat_once
from utility_scripts.solver import (
    MAX_IMAGE_BYTES,
    TEXT_MODEL,
    VISION_MODEL,
    ValidationTimeoutError,
    _resize_image_bytes,
    build_solver_prompt,
    parse_validation_verdict,
    process_image,
    process_image_events,
    solve,
    solve_events,
    solve_problem_to_pdf,
    stream_ollama_text,
    validate_math_problem,
)


VALID_PROBLEM = "Solve for x: 2x + 5 = 17"
VALID_BRANCH = "Algebra"
VALID_TECHNIQUES = ("Factoring",)


def make_post(**values):
    """Build a QueryDict so repeated technique fields survive encoding."""
    post = QueryDict(mutable=True)
    for key, value in values.items():
        if isinstance(value, (list, tuple)):
            post.setlist(key, list(value))
        else:
            post[key] = value
    return post


class SolverPipelineTests(SimpleTestCase):
    def test_options_with_deep_reasoning_merges_generator_options(self):
        from utility_scripts.llm.roles import (
            DEEP_REASONING_NUM_CTX,
            options_with_deep_reasoning,
            role_config,
        )

        role = role_config("generator")
        options = options_with_deep_reasoning(role, True)

        self.assertEqual(options["num_ctx"], DEEP_REASONING_NUM_CTX)
        self.assertEqual(options.get("temperature"), role.options.get("temperature"))
        self.assertEqual(
            options["num_predict"],
            role.options["num_predict"] * 4,
        )
        self.assertEqual(options_with_deep_reasoning(role, False), role.options)

    def test_deep_reasoning_quadruples_a_finite_output_budget(self):
        from utility_scripts.llm.roles import (
            DEEP_REASONING_NUM_CTX,
            RoleConfig,
            options_with_deep_reasoning,
        )

        role = RoleConfig(
            name="solver",
            model="test-model",
            options={"num_ctx": 32768, "num_predict": 1000},
        )

        options = options_with_deep_reasoning(role, True)

        self.assertEqual(options["num_ctx"], DEEP_REASONING_NUM_CTX)
        self.assertEqual(options["num_predict"], 4000)

    def test_deep_reasoning_keeps_unlimited_output_unlimited(self):
        from utility_scripts.llm.roles import (
            RoleConfig,
            options_with_deep_reasoning,
        )

        role = RoleConfig(
            name="solver",
            model="test-model",
            options={"num_ctx": 32768, "num_predict": -1},
        )

        options = options_with_deep_reasoning(role, True)

        self.assertEqual(options["num_predict"], -4)

    def test_solve_problem_to_pdf_runs_stages_in_order(self):
        with (
            patch(
                "utility_scripts.solver.solve_complete",
                return_value="solution",
            ) as solve_mock,
            patch(
                "utility_scripts.solver.generate_pdf_bytes",
                return_value=b"%PDF",
            ) as generate_pdf,
        ):
            result = asyncio.run(
                solve_problem_to_pdf(
                    "problem",
                    branch="Algebra",
                    techniques=("Factoring",),
                )
            )

        self.assertEqual(result, b"%PDF")
        solve_mock.assert_called_once_with(
            "problem",
            branch="Algebra",
            techniques=("Factoring",),
            additional_technique="",
        )
        generate_pdf.assert_called_once_with(
            "solution",
            model=TEXT_MODEL,
            branch="Algebra",
            techniques=("Factoring",),
            extract_answers=False,
        )

    def test_solve_streams_the_solution_from_one_ollama_request(self):
        chat = Mock(return_value=iter([
            SimpleNamespace(message=SimpleNamespace(content="Step 1")),
            SimpleNamespace(message=SimpleNamespace(content=": result")),
        ]))
        client = SimpleNamespace(
            chat=chat,
        )

        with patch("utility_scripts.ollama.get_client", return_value=client):
            chunks = list(solve("problem"))

        self.assertEqual(chunks, ["Step 1", ": result"])
        chat.assert_called_once()
        self.assertTrue(chat.call_args.kwargs["stream"])

    def test_solve_includes_branch_and_techniques_in_the_prompt(self):
        chat = Mock(
            return_value=iter([
                SimpleNamespace(message=SimpleNamespace(content="Answer")),
            ])
        )
        client = SimpleNamespace(chat=chat)

        with patch("utility_scripts.ollama.get_client", return_value=client):
            list(
                solve(
                    "problem",
                    branch="Geometry",
                    techniques=("Angle chasing",),
                    additional_technique="Use an auxiliary line.",
                )
            )

        prompt = chat.call_args.kwargs["messages"][0]["content"]
        self.assertIn("branch of mathematics: Geometry", prompt)
        self.assertIn(
            "suggests these solving techniques as guidance: Angle chasing",
            prompt,
        )
        self.assertIn("Additional guidance from the student: Use an auxiliary line.", prompt)
        self.assertIn("These suggestions are optional", prompt)

    def test_solve_reports_when_ollama_cannot_be_reached(self):
        with (
            patch(
                "utility_scripts.ollama.get_client",
                return_value=SimpleNamespace(
                    chat=Mock(side_effect=httpx.ConnectError("connection refused"))
                ),
            ),
            self.assertRaisesRegex(RuntimeError, "Could not connect to Ollama"),
        ):
            list(solve("problem"))

    def test_process_image_streams_transcription_from_one_ollama_request(self):
        chat = Mock(return_value=iter([
            SimpleNamespace(message=SimpleNamespace(content="Problem ")),
            SimpleNamespace(message=SimpleNamespace(content="text")),
        ]))
        client = SimpleNamespace(chat=chat)

        with (
            patch("utility_scripts.solver._image_to_ollama_payload", return_value="image"),
            patch("utility_scripts.ollama.get_client", return_value=client),
        ):
            chunks = list(process_image(b"image bytes"))

        self.assertEqual(chunks, ["Problem ", "text"])
        chat.assert_called_once()
        self.assertTrue(chat.call_args.kwargs["stream"])

    def test_process_image_reports_when_ollama_cannot_be_reached(self):
        client = SimpleNamespace(
            chat=Mock(side_effect=httpx.ConnectError("connection refused"))
        )
        with (
            patch("utility_scripts.solver._image_to_ollama_payload", return_value="image"),
            patch("utility_scripts.ollama.get_client", return_value=client),
            self.assertRaisesRegex(RuntimeError, "Could not connect to Ollama"),
        ):
            list(process_image_events(b"image bytes"))

    def test_process_image_events_report_model_progress_and_transcription(self):
        chat = Mock(
            return_value=iter([
                SimpleNamespace(message=SimpleNamespace(content="Problem")),
            ])
        )
        client = SimpleNamespace(chat=chat)

        with (
            patch("utility_scripts.solver._image_to_ollama_payload", return_value="image"),
            patch("utility_scripts.ollama.get_client", return_value=client),
        ):
            events = list(process_image_events(b"image bytes"))

        self.assertEqual(
            events[:3],
            [
                ("status", "Preparing the uploaded image for the vision model..."),
                ("status", f"Transcribing with {VISION_MODEL}..."),
                ("content", "Problem"),
            ],
        )
        self.assertEqual(events[-1].type, "done")
        chat.assert_called_once()
        self.assertEqual(chat.call_args.kwargs["model"], VISION_MODEL)

    def test_process_image_events_replaces_fenced_transcription_before_done(self):
        chat = Mock(
            return_value=iter([
                SimpleNamespace(message=SimpleNamespace(content="```latex\n")),
                SimpleNamespace(
                    message=SimpleNamespace(
                        content="Solve for x: 2x + 5 = 17\n```",
                    )
                ),
            ])
        )
        client = SimpleNamespace(chat=chat)

        with (
            patch("utility_scripts.solver._image_to_ollama_payload", return_value="image"),
            patch("utility_scripts.ollama.get_client", return_value=client),
        ):
            events = list(process_image_events(b"image bytes"))

        replace_events = [
            event
            for event in events
            if isinstance(event, tuple) and event[0] == "replace"
        ]
        self.assertEqual(
            replace_events,
            [("replace", "Solve for x: 2x + 5 = 17")],
        )
        replace_index = next(
            index
            for index, event in enumerate(events)
            if isinstance(event, tuple) and event[0] == "replace"
        )
        done_index = next(
            index
            for index, event in enumerate(events)
            if getattr(event, "type", None) == "done"
        )
        self.assertLess(replace_index, done_index)

    def test_process_image_events_reports_unsupported_vision_model(self):
        client = SimpleNamespace(
            chat=Mock(side_effect=RuntimeError("image input is not supported"))
        )

        with (
            patch("utility_scripts.solver._image_to_ollama_payload", return_value="image"),
            patch("utility_scripts.ollama.get_client", return_value=client),
            self.assertRaisesRegex(RuntimeError, "does not support image input"),
        ):
            list(process_image_events(b"image bytes"))

        client.chat.assert_called_once()

    def test_chat_once_returns_non_streaming_message_content(self):
        chat = Mock(
            return_value=SimpleNamespace(
                message=SimpleNamespace(content='{"is_math_problem": true}')
            )
        )
        client = SimpleNamespace(chat=chat)

        with patch("utility_scripts.ollama.get_client", return_value=client):
            content = chat_once(
                model=TEXT_MODEL,
                messages=[{"role": "user", "content": "classify"}],
                think=False,
                format="json",
            )

        self.assertEqual(content, '{"is_math_problem": true}')
        self.assertFalse(chat.call_args.kwargs["stream"])
        self.assertIs(chat.call_args.kwargs["think"], False)
        self.assertEqual(chat.call_args.kwargs["format"], "json")

    def test_solve_events_deep_reasoning_uses_larger_context(self):
        from utility_scripts.llm.types import Completed, TextDelta
        from utility_scripts.llm.roles import DEEP_REASONING_NUM_CTX

        class RecordingProvider:
            def __init__(self):
                self.requests = []

            def stream(self, request):
                self.requests.append(request)
                yield TextDelta("Step 1\n\n%% MATHLLM-END")
                yield Completed("stop")

        provider = RecordingProvider()
        with (
            patch(
                "utility_scripts.solver.validate_math_problem",
                return_value=(True, ""),
            ),
            patch(
                "utility_scripts.llm.generation.get_provider",
                return_value=provider,
            ),
        ):
            list(solve_events("problem", deep_reasoning=True))

        self.assertEqual(provider.requests[-1].options["num_ctx"], DEEP_REASONING_NUM_CTX)

    def test_solve_events_default_uses_default_context(self):
        from utility_scripts.llm.types import Completed, TextDelta
        from utility_scripts.llm.roles import role_config

        class RecordingProvider:
            def __init__(self):
                self.requests = []

            def stream(self, request):
                self.requests.append(request)
                yield TextDelta("Step 1\n\n%% MATHLLM-END")
                yield Completed("stop")

        provider = RecordingProvider()
        with (
            patch(
                "utility_scripts.solver.validate_math_problem",
                return_value=(True, ""),
            ),
            patch(
                "utility_scripts.llm.generation.get_provider",
                return_value=provider,
            ),
        ):
            list(solve_events("problem"))

        self.assertEqual(
            provider.requests[-1].options["num_ctx"],
            role_config("solver").options["num_ctx"],
        )

    def test_solve_events_validates_then_streams_the_solution(self):
        from utility_scripts.llm.types import Completed, TextDelta

        class FakeProvider:
            def stream(self, request):
                yield TextDelta("Step 1\n\n%% MATHLLM-END")
                yield Completed("stop")

        with (
            patch(
                "utility_scripts.solver.validate_math_problem",
                return_value=(True, ""),
            ) as validate_mock,
            patch(
                "utility_scripts.llm.generation.get_provider",
                return_value=FakeProvider(),
            ),
        ):
            events = list(
                solve_events(
                    "problem",
                    branch="Algebra",
                    techniques=("Factoring",),
                    source="text",
                )
            )

        validate_mock.assert_called_once_with("problem")
        self.assertEqual(events[0], ("status", "Checking that this is a math problem..."))
        self.assertEqual(events[1], ("status", "Math problem verified."))
        self.assertEqual(events[2], ("status", f"Starting {TEXT_MODEL}..."))
        self.assertTrue(any(event.type == "content" for event in events[3:]))
        self.assertTrue(any(event.type == "done" for event in events[3:]))

    def test_solve_events_streams_reasoning_separately_from_tracked_techniques(self):
        from utility_scripts.llm.types import Completed, ReasoningDelta, TextDelta

        class ReasoningProvider:
            def stream(self, request):
                yield ReasoningDelta(
                    "Start [[MATHLLM-TECHNIQUE:Factoring|trying|check roots"
                )
                yield ReasoningDelta(
                    "]] then "
                    "[[MATHLLM-TECHNIQUE:Factoring|abandoned|too messy]]"
                )
                yield ReasoningDelta(
                    " and [[MATHLLM-TECHNIQUE:Substitution|worked|clean]]."
                )
                yield TextDelta("Step 1\n\n%% MATHLLM-END")
                yield Completed("stop")

        with (
            patch(
                "utility_scripts.solver.validate_math_problem",
                return_value=(True, ""),
            ),
            patch(
                "utility_scripts.llm.generation.get_provider",
                return_value=ReasoningProvider(),
            ),
        ):
            events = list(
                solve_events(
                    "problem",
                    branch="Algebra",
                    techniques=("Factoring",),
                    source="text",
                )
            )

        reasoning_text = "".join(
            event["text"]
            for event in (event_to_payload(item) for item in events)
            if event["type"] == "reasoning"
        )
        self.assertIn("Start", reasoning_text)
        self.assertIn("then", reasoning_text)
        self.assertNotIn("MATHLLM-TECHNIQUE", reasoning_text)

        techniques = [
            event
            for event in (event_to_payload(item) for item in events)
            if event["type"] == "technique"
        ]
        self.assertEqual(
            [{key: value for key, value in event.items() if key != "type"} for event in techniques],
            [
                {
                    "name": "Factoring",
                    "state": "trying",
                    "note": "check roots",
                    "source": "model",
                },
                {
                    "name": "Factoring",
                    "state": "abandoned",
                    "note": "too messy",
                    "source": "model",
                },
                {
                    "name": "Substitution",
                    "state": "worked",
                    "note": "clean",
                    "source": "model",
                },
            ],
        )
        payloads = [event_to_payload(item) for item in events]
        streamed_content = "".join(
            event["text"]
            for event in payloads
            if event["type"] == "content"
        )
        self.assertIn("Step 1", streamed_content)
        replacements = [
            event["text"]
            for event in payloads
            if event["type"] == "replace"
            and event.get("channel") == "content"
        ]
        self.assertEqual(replacements[-1], "Step 1")
        self.assertEqual(events[-1].type, "done")
        self.assertTrue(events[-1].payload["complete"])

    def test_solve_events_derives_techniques_for_models_without_reasoning(self):
        from utility_scripts.llm.types import Completed, TextDelta

        class PlainProvider:
            def stream(self, request):
                yield TextDelta("Step 1 using factoring.\n\n%% MATHLLM-END")
                yield Completed("stop")

        with (
            patch(
                "utility_scripts.solver.validate_math_problem",
                return_value=(True, ""),
            ),
            patch(
                "utility_scripts.llm.generation.get_provider",
                return_value=PlainProvider(),
            ),
        ):
            events = list(
                solve_events("problem", branch="Algebra", source="text")
            )

        payloads = [event_to_payload(event) for event in events]
        self.assertFalse(any(event["type"] == "reasoning" for event in payloads))
        techniques = [
            {
                key: value
                for key, value in event.items()
                if key != "type"
            }
            for event in payloads
            if event["type"] == "technique"
        ]
        self.assertEqual(
            techniques,
            [
                {
                    "name": "Factoring",
                    "state": "worked",
                    "source": "derived",
                }
            ],
        )

    def test_solve_events_does_not_fabricate_techniques_when_reasoning_is_present(self):
        from utility_scripts.llm.types import Completed, ReasoningDelta, TextDelta

        class SilentReasoningProvider:
            def stream(self, request):
                yield ReasoningDelta("I am checking the algebra.")
                yield TextDelta("Step 1 using factoring.\n\n%% MATHLLM-END")
                yield Completed("stop")

        with (
            patch(
                "utility_scripts.solver.validate_math_problem",
                return_value=(True, ""),
            ),
            patch(
                "utility_scripts.llm.generation.get_provider",
                return_value=SilentReasoningProvider(),
            ),
        ):
            events = list(
                solve_events("problem", branch="Algebra", source="text")
            )

        payloads = [event_to_payload(event) for event in events]
        self.assertTrue(any(event["type"] == "reasoning" for event in payloads))
        self.assertFalse(any(event["type"] == "technique" for event in payloads))

    def test_solve_events_applies_live_guidance_and_keeps_reasoning(self):
        from utility_scripts.llm.types import Completed, ReasoningDelta, TextDelta

        controller = RunController()

        class GuidedProvider:
            def __init__(self):
                self.requests = []
                self.calls = 0

            def stream(self, request):
                self.requests.append(request)
                self.calls += 1
                if self.calls == 1:
                    yield ReasoningDelta(
                        "Try[[MATHLLM-TECHNIQUE:Factoring|trying|check roots"
                    )
                    yield ReasoningDelta("]] first. ")
                    yield TextDelta("Wrong draft")
                    controller.submit("Use substitution instead.")
                    yield TextDelta("ignored")
                    yield Completed("stop")
                else:
                    yield ReasoningDelta(
                        "Substitution[[MATHLLM-TECHNIQUE:Substitution|worked|clean]] works."
                    )
                    yield TextDelta("Corrected solution\n\n%% MATHLLM-END")
                    yield Completed("stop")

        provider = GuidedProvider()
        with (
            patch(
                "utility_scripts.solver.validate_math_problem",
                return_value=(True, ""),
            ),
            patch(
                "utility_scripts.llm.generation.get_provider",
                return_value=provider,
            ),
        ):
            events = list(
                solve_events(
                    "problem",
                    branch="Algebra",
                    source="text",
                    run_controller=controller,
                )
            )

        payloads = [event_to_payload(item) for item in events]
        guidance = [event for event in payloads if event["type"] == "guidance"]
        self.assertEqual(len(guidance), 1)
        self.assertEqual(guidance[0]["guidance"], ["Use substitution instead."])
        cleared = [
            event
            for event in payloads
            if event["type"] == "replace"
            and event.get("channel") == "content"
            and event.get("text") == ""
        ]
        self.assertTrue(cleared)
        reasoning = "".join(
            event.get("text", "")
            for event in payloads
            if event["type"] == "reasoning"
        )
        self.assertIn("Try first.", reasoning)
        self.assertIn("Substitution works.", reasoning)
        self.assertNotIn("MATHLLM-TECHNIQUE", reasoning)
        techniques = [
            {
                key: value
                for key, value in event.items()
                if key != "type"
            }
            for event in payloads
            if event["type"] == "technique"
        ]
        self.assertEqual(
            techniques,
            [
                {
                    "name": "Factoring",
                    "state": "trying",
                    "note": "check roots",
                    "source": "model",
                },
                {
                    "name": "Substitution",
                    "state": "worked",
                    "note": "clean",
                    "source": "model",
                },
            ],
        )
        replacements = [
            event.get("text")
            for event in payloads
            if event["type"] == "replace"
            and event.get("channel") == "content"
        ]
        self.assertEqual(replacements[-1], "Corrected solution")
        self.assertEqual(payloads[-1]["type"], "done")
        self.assertTrue(payloads[-1]["complete"])
        continuation_text = "\n".join(
            str(message.get("content", ""))
            for message in provider.requests[1].messages
        )
        self.assertIn("Use substitution instead.", continuation_text)
        self.assertIn("Wrong draft", continuation_text)
        self.assertIn("Try first.", continuation_text)

    def test_solve_events_rejects_non_math_text_without_solving(self):
        with (
            patch(
                "utility_scripts.solver.validate_math_problem",
                return_value=(False, "That is not a math problem."),
            ),
            patch("utility_scripts.solver.solve") as solve_mock,
        ):
            events = list(solve_events("hello there", source="text"))

        solve_mock.assert_not_called()
        self.assertEqual(events[0], ("status", "Checking that this is a math problem..."))
        self.assertEqual(events[-1], ("invalid", "That is not a math problem."))

    def test_solve_events_surfaces_validation_failures_as_errors(self):
        with patch(
            "utility_scripts.solver.validate_math_problem",
            side_effect=RuntimeError("Could not connect to Ollama."),
        ):
            events = list(solve_events("problem"))

        self.assertEqual(events[-1], ("error", "Could not connect to Ollama."))

    def test_validation_verdict_parses_plain_and_fenced_json(self):
        self.assertEqual(
            parse_validation_verdict('{"is_math_problem": true, "reason": "ok"}'),
            (True, "ok"),
        )
        self.assertEqual(
            parse_validation_verdict(
                '```json\n{"is_math_problem": false, "reason": "Not math."}\n```'
            ),
            (False, "Not math."),
        )

    def test_validation_verdict_rejects_malformed_output(self):
        self.assertIsNone(parse_validation_verdict(""))
        self.assertIsNone(parse_validation_verdict("not json"))
        self.assertIsNone(parse_validation_verdict('{"is_math_problem": "yes"}'))
        self.assertIsNone(parse_validation_verdict('{"reason": "missing verdict"}'))

    def test_validation_verdict_supplies_a_reason_when_rejected_silently(self):
        self.assertEqual(
            parse_validation_verdict('{"is_math_problem": false}'),
            (
                False,
                "This does not appear to be a math problem. "
                "Please enter a math problem and try again.",
            ),
        )

    def test_validation_verdict_replaces_placeholder_rejection_reasons(self):
        expected = (
            False,
            "This does not appear to be a math problem. "
            "Please enter a math problem and try again.",
        )

        self.assertEqual(
            parse_validation_verdict(
                '{"is_math_problem": false, "reason": "<one short sentence>"}'
            ),
            expected,
        )
        self.assertEqual(
            parse_validation_verdict(
                '{"is_math_problem": false, "reason": "The text asks to solve an equation."}'
            ),
            expected,
        )

    def test_validation_verdict_keeps_a_real_rejection_reason(self):
        self.assertEqual(
            parse_validation_verdict(
                '{"is_math_problem": false, "reason": "  This asks for an essay.  "}'
            ),
            (False, "This asks for an essay."),
        )

    def test_validate_math_problem_uses_a_non_thinking_json_request(self):
        with patch(
            "utility_scripts.solver.chat_once",
            return_value='{"is_math_problem": true, "reason": "ok"}',
        ) as chat_mock:
            self.assertEqual(validate_math_problem("Solve for x: x + 1 = 2"), (True, "ok"))

        kwargs = chat_mock.call_args.kwargs
        self.assertIs(kwargs["think"], False)
        self.assertEqual(kwargs["format"], "json")
        self.assertIn("<<<PROBLEM", kwargs["messages"][0]["content"])
        self.assertIn("client", kwargs)

    @override_settings(OLLAMA_VALIDATOR_TIMEOUT_SECONDS=300)
    def test_validate_math_problem_uses_a_dedicated_validator_timeout(self):
        validator_client = Mock()
        validator_client.__enter__ = Mock(return_value=validator_client)
        validator_client.__exit__ = Mock(return_value=False)
        with (
            patch(
                "utility_scripts.solver.create_client",
                return_value=validator_client,
            ) as create_mock,
            patch(
                "utility_scripts.solver.chat_once",
                return_value='{"is_math_problem": true, "reason": "ok"}',
            ) as chat_mock,
        ):
            self.assertEqual(validate_math_problem("Solve for x: x + 1 = 2"), (True, "ok"))

        create_mock.assert_called_once_with(read_timeout=300)
        self.assertIs(chat_mock.call_args.kwargs["client"], validator_client)

    @override_settings(OLLAMA_VALIDATOR_TIMEOUT_SECONDS=300)
    def test_validate_math_problem_reports_an_actionable_timeout(self):
        with patch(
            "utility_scripts.solver.chat_once",
            side_effect=httpx.ReadTimeout("slow validator"),
        ):
            with self.assertRaises(ValidationTimeoutError) as raised:
                validate_math_problem("Solve for x: x + 1 = 2")

        message = str(raised.exception)
        self.assertIn("300 seconds", message)
        self.assertIn("OLLAMA_VALIDATOR_MODEL", message)
        self.assertIn("OLLAMA_VALIDATOR_TIMEOUT_SECONDS", message)

    def test_solve_events_emits_structured_validation_timeout_error(self):
        with patch(
            "utility_scripts.solver.validate_math_problem",
            side_effect=ValidationTimeoutError("validator timed out"),
        ):
            events = list(solve_events("Solve for x: x + 1 = 2"))

        self.assertEqual(events[-1].type, "error")
        self.assertEqual(events[-1].text, "validator timed out")
        self.assertEqual(events[-1].payload["code"], "validation_timeout")
        self.assertTrue(events[-1].payload["retryable"])

    def test_validate_math_problem_raises_when_the_model_returns_nothing(self):
        with patch("utility_scripts.solver.chat_once", return_value=""):
            with self.assertRaisesRegex(RuntimeError, "could not verify"):
                validate_math_problem("Solve for x: x + 1 = 2")

    def test_build_solver_prompt_adds_student_context(self):
        prompt = build_solver_prompt(
            "Prove the sum of two even numbers is even.",
            branch="Proof & Logic",
            techniques=("Direct proof",),
        )

        self.assertIn("Prove the sum of two even numbers is even.", prompt)
        self.assertIn("branch of mathematics: Proof & Logic", prompt)
        self.assertIn(
            "suggests these solving techniques as guidance: Direct proof",
            prompt,
        )
        self.assertIn("These suggestions are optional", prompt)

    def test_build_solver_prompt_without_techniques_lets_model_choose(self):
        prompt = build_solver_prompt(
            "Prove the sum of two even numbers is even.",
            branch="Proof & Logic",
        )

        self.assertIn(
            "No techniques were preselected; choose the most appropriate method(s).",
            prompt,
        )

    def test_build_solver_prompt_lists_canonical_techniques_and_tracking_markers(self):
        prompt = build_solver_prompt(
            "Solve for x: 2x + 5 = 17",
            branch="Algebra",
            techniques=("Factoring",),
        )

        self.assertIn("Canonical technique names for this branch:", prompt)
        self.assertIn("Factoring", prompt)
        self.assertIn("MATHLLM-TECHNIQUE", prompt)
        self.assertIn("private reasoning", prompt)

    def test_stream_ollama_text_closes_response_after_cancellation(self):
        cancellation_event = Event()
        response_closed = []

        def response_chunks():
            try:
                yield SimpleNamespace(message=SimpleNamespace(content="first"))
                yield SimpleNamespace(message=SimpleNamespace(content="discarded"))
            finally:
                response_closed.append(True)

        text_stream = stream_ollama_text(
            response_chunks(),
            cancellation_event=cancellation_event,
        )

        self.assertEqual(next(text_stream), "first")
        cancellation_event.set()
        with self.assertRaises(StopIteration):
            next(text_stream)
        self.assertEqual(response_closed, [True])

    def test_resize_image_bytes_compresses_large_uploads(self):
        image = Image.effect_noise((5000, 5000), 256)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")

        resized = _resize_image_bytes(buffer.getvalue())

        self.assertLess(len(resized), len(buffer.getvalue()))
        self.assertLess(len(resized), MAX_IMAGE_BYTES)


class SolverViewTests(SimpleTestCase):
    def setUp(self):
        self.request_factory = AsyncRequestFactory()
        clear_runs()

    def tearDown(self):
        clear_runs()

    def make_solve_request(self, **overrides):
        values = {
            "action": "solve",
            "problem": VALID_PROBLEM,
            "branch": VALID_BRANCH,
            "techniques": VALID_TECHNIQUES,
            "source": "text",
        }
        values.update(overrides)
        return self.request_factory.post("/solver/", make_post(**values))

    def test_solver_page_renders_both_modes_and_selection_fields(self):
        response = self.client.get("/solver/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="solver-mode-text"')
        self.assertContains(response, 'id="solver-mode-image"')
        self.assertContains(response, 'id="solver-problem"')
        self.assertContains(response, 'name="branch"')
        self.assertContains(response, 'id="solver-techniques"')
        self.assertContains(response, 'id="solver-branches"')
        self.assertContains(response, "Solving techniques (optional)")
        self.assertContains(response, 'id="solver-deep-reasoning"')
        self.assertContains(response, "Deeper reasoning for harder problems")
        self.assertContains(response, "more thorough solution")
        self.assertContains(response, 'id="output-section"')
        self.assertContains(response, 'class="output-section hidden"')
        self.assertContains(response, 'id="output-view-latex"')
        self.assertContains(response, 'id="output-download-latex"')
        self.assertContains(response, 'id="output-view-pdf"')
        self.assertContains(response, 'id="output-download-pdf"')
        self.assertContains(response, 'id="latex-viewer-dialog"')
        self.assertContains(response, "mainapp/outputs.css")
        self.assertContains(response, "mainapp/options.css")
        self.assertContains(response, "mainapp/run-notice.css")
        self.assertContains(response, "mainapp/js/run-notice.js")
        self.assertContains(response, "mainapp/solver.css")
        self.assertContains(response, "mainapp/js/solver.js")
        self.assertContains(response, "data-solver-step=\"validate\"")

    def test_solver_form_accepts_deep_reasoning(self):
        form = SolverRequestForm(
            make_post(
                problem=VALID_PROBLEM,
                branch=VALID_BRANCH,
                deep_reasoning="on",
            )
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertTrue(form.cleaned_data["deep_reasoning"])

    def test_solver_form_allows_no_techniques(self):
        form = SolverRequestForm(
            make_post(
                problem=VALID_PROBLEM,
                branch=VALID_BRANCH,
                source="image",
            )
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["techniques"], [])

    def test_solver_form_strips_code_fences_from_problem(self):
        form = SolverRequestForm(
            make_post(
                problem="```latex\nSolve for x: 2x + 5 = 17\n```",
                branch=VALID_BRANCH,
                source="image",
            )
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.cleaned_data["problem"],
            "Solve for x: 2x + 5 = 17",
        )

    def test_solve_action_allows_no_techniques(self):
        request = self.make_solve_request(techniques=())

        with patch(
            "mainapp.views.solve_events",
            return_value=iter([("status", "Starting model")]),
        ) as solve_mock:
            response = asyncio.run(solver_view(request))
        self.assertEqual(response.status_code, 200)
        asyncio.run(collect_streaming_response(response))

        self.assertEqual(solve_mock.call_args.kwargs["techniques"], ())

    def test_solve_action_strips_code_fences_from_problem(self):
        request = self.make_solve_request(
            problem="```latex\nSolve for x: 2x + 5 = 17\n```",
            source="image",
        )

        with patch(
            "mainapp.views.solve_events",
            return_value=iter([("status", "Starting model")]),
        ) as solve_mock:
            response = asyncio.run(solver_view(request))
        self.assertEqual(response.status_code, 200)
        asyncio.run(collect_streaming_response(response))

        self.assertEqual(solve_mock.call_args.args, ("Solve for x: 2x + 5 = 17",))

    def test_solve_action_streams_the_generated_solution(self):
        request = self.make_solve_request(problem=VALID_PROBLEM)

        consumed_events = []

        def stream_events():
            consumed_events.append("status")
            yield ("status", "Starting DeepSeek")
            consumed_events.append("content")
            yield ("content", "Step 1")

        with patch(
            "mainapp.views.solve_events",
            return_value=stream_events(),
        ) as solve_mock:
            response = asyncio.run(solver_view(request))
            self.assertTrue(response.is_async)

            async def consume_incrementally():
                stream = response.streaming_content.__aiter__()
                first_chunk = await anext(stream)
                state_after_first_chunk = list(consumed_events)
                remainder = b"".join([chunk async for chunk in stream])
                return first_chunk + remainder, state_after_first_chunk

            response_bytes, consumed_after_first_chunk = asyncio.run(consume_incrementally())
            response_text = response_bytes.decode()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/event-stream")
        self.assertEqual(response["Cache-Control"], "no-cache")
        self.assertEqual(response["X-Accel-Buffering"], "no")
        self.assertEqual(consumed_after_first_chunk, ["status"])
        self.assertIn('"type": "status", "text": "Starting DeepSeek"', response_text)
        self.assertIn('"text": "Step 1"', response_text)
        self.assertIn('"type": "done"', response_text)
        solve_mock.assert_called_once()
        self.assertEqual(solve_mock.call_args.args, (VALID_PROBLEM,))
        self.assertEqual(solve_mock.call_args.kwargs["branch"], VALID_BRANCH)
        self.assertEqual(solve_mock.call_args.kwargs["techniques"], VALID_TECHNIQUES)
        self.assertEqual(solve_mock.call_args.kwargs["source"], "text")
        self.assertIsInstance(solve_mock.call_args.kwargs["cancellation_event"], Event)
        self.assertIsInstance(solve_mock.call_args.kwargs["run_controller"], RunController)

    def test_solve_action_streams_run_id_and_releases_the_run_on_completion(self):
        request = self.make_solve_request(problem=VALID_PROBLEM)

        with patch(
            "mainapp.views.solve_events",
            return_value=iter(
                [
                    ("status", "Starting model"),
                    FeatureEvent("done", payload={"complete": True}),
                ]
            ),
        ) as solve_mock:
            response = asyncio.run(solver_view(request))
            response_text = asyncio.run(collect_streaming_response(response))

        controller = solve_mock.call_args.kwargs["run_controller"]
        deadline = time.monotonic() + 1
        while (
            (not controller.is_closed() or get_run(controller.run_id) is not None)
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        self.assertTrue(controller.is_closed())
        self.assertIsNone(get_run(controller.run_id))
        events = [
            json.loads(line[len("data: "):])
            for line in response_text.splitlines()
            if line.startswith("data: ")
        ]
        self.assertEqual(events[0]["run_id"], controller.run_id)
        self.assertEqual(events[-1]["type"], "done")

    def test_solve_action_rejects_missing_branch(self):
        request = self.make_solve_request(branch="")

        response = asyncio.run(solver_view(request))

        self.assertEqual(response.status_code, 400)
        self.assertIn("branch of mathematics", json.loads(response.content)["error"])

    def test_solve_action_rejects_techniques_outside_the_branch(self):
        request = self.make_solve_request(techniques=("Induction",))

        response = asyncio.run(solver_view(request))

        self.assertEqual(response.status_code, 400)
        error = json.loads(response.content)["error"]
        self.assertIn("do not belong", error)

    def test_solve_action_rejects_short_problem_text(self):
        request = self.make_solve_request(problem="2+2")

        response = asyncio.run(solver_view(request))

        self.assertEqual(response.status_code, 400)
        self.assertIn("complete math problem", json.loads(response.content)["error"])

    def test_solve_action_rejects_links_in_problem_text(self):
        request = self.make_solve_request(
            problem="Solve the problem at https://example.com please"
        )

        response = asyncio.run(solver_view(request))

        self.assertEqual(response.status_code, 400)
        self.assertIn("Remove links", json.loads(response.content)["error"])

    def test_closing_async_solver_stream_signals_model_cancellation(self):
        request = self.make_solve_request(problem=VALID_PROBLEM)
        cancellation_events = []

        def cancellable_events(problem, **kwargs):
            cancellation_events.append(kwargs["cancellation_event"])
            yield ("status", "Starting DeepSeek")
            while not kwargs["cancellation_event"].wait(0.01):
                pass

        with (
            patch(
                "mainapp.views.solve_events",
                side_effect=cancellable_events,
            ),
            self.assertLogs("mainapp.views", level="INFO") as captured,
        ):
            response = asyncio.run(solver_view(request))

            async def consume_one_then_disconnect():
                stream = response.streaming_content.__aiter__()
                first_chunk = await anext(stream)
                await stream.aclose()
                return first_chunk

            first_chunk = asyncio.run(consume_one_then_disconnect())

        self.assertIn('"Starting DeepSeek"', first_chunk.decode())
        self.assertEqual(len(cancellation_events), 1)
        self.assertTrue(cancellation_events[0].is_set())
        self.assertTrue(
            any("feature.stream.client_disconnected" in line for line in captured.output)
        )

    def test_closing_wsgi_solver_stream_signals_model_cancellation(self):
        request = RequestFactory().post(
            "/solver/",
            make_post(
                action="solve",
                problem=VALID_PROBLEM,
                branch=VALID_BRANCH,
                techniques=VALID_TECHNIQUES,
            ),
        )
        cancellation_events = []

        def cancellable_events(problem, **kwargs):
            cancellation_events.append(kwargs["cancellation_event"])
            yield ("status", "Starting DeepSeek")
            while not kwargs["cancellation_event"].wait(0.01):
                pass

        with patch(
            "mainapp.views.solve_events",
            side_effect=cancellable_events,
        ):
            response = asyncio.run(solver_view(request))
            stream = iter(response.streaming_content)
            first_chunk = next(stream)
            response.close()

        self.assertIn(b'"Starting DeepSeek"', first_chunk)
        self.assertEqual(len(cancellation_events), 1)
        self.assertTrue(cancellation_events[0].is_set())

    def test_read_action_streams_image_transcription(self):
        uploaded_file = SimpleUploadedFile(
            "problem.png",
            b"image bytes",
            content_type="image/png",
        )
        request = self.request_factory.post(
            "/solver/",
            {"action": "read", "fileInput": uploaded_file},
        )

        with patch(
            "mainapp.views.process_image_events",
            return_value=iter([
                ("status", "Preparing image"),
                ("content", "Problem "),
                ("content", "text"),
            ]),
        ) as process_image_mock:
            response = asyncio.run(solver_view(request))
            response_text = asyncio.run(collect_streaming_response(response))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/event-stream")
        self.assertEqual(response["Cache-Control"], "no-cache")
        self.assertEqual(response["X-Accel-Buffering"], "no")
        self.assertIn('"type": "status", "text": "Preparing image"', response_text)
        self.assertIn('"text": "Problem "', response_text)
        self.assertIn('"text": "text"', response_text)
        self.assertIn('"type": "done"', response_text)
        process_image_mock.assert_called_once()
        self.assertEqual(process_image_mock.call_args.args[0].name, "problem.png")

    def test_read_action_rejects_non_image_uploads(self):
        request = self.request_factory.post(
            "/solver/",
            {
                "action": "read",
                "fileInput": SimpleUploadedFile(
                    "problem.txt",
                    b"not an image",
                    content_type="text/plain",
                ),
            },
        )

        response = asyncio.run(solver_view(request))

        self.assertEqual(response.status_code, 400)
        self.assertIn("image file", json.loads(response.content)["error"])

    def test_read_action_stream_surfaces_ollama_connection_error(self):
        request = self.request_factory.post(
            "/solver/",
            {
                "action": "read",
                "fileInput": SimpleUploadedFile(
                    "problem.png",
                    b"image bytes",
                    content_type="image/png",
                ),
            },
        )

        def failing_events():
            yield ("status", "Transcribing...")
            raise RuntimeError("Could not connect to Ollama. Start the Ollama app.")

        with patch(
            "mainapp.views.process_image_events",
            return_value=failing_events(),
        ):
            response = asyncio.run(solver_view(request))
            response_text = asyncio.run(collect_streaming_response(response))

        self.assertIn('"type": "error"', response_text)
        self.assertIn("Could not connect to Ollama", response_text)

    def test_solver_stream_reports_progress_while_model_is_waiting(self):
        request = self.make_solve_request(problem=VALID_PROBLEM)

        def delayed_events():
            yield ("status", "Starting DeepSeek")
            time.sleep(0.04)
            yield ("content", "Answer")

        with (
            patch("mainapp.views.solve_events", return_value=delayed_events()),
            patch("mainapp.views.STREAM_PROGRESS_INTERVAL_SECONDS", 0.01),
        ):
            response = asyncio.run(solver_view(request))
            response_text = asyncio.run(collect_streaming_response(response))

        self.assertIn('"type": "progress"', response_text)
        self.assertIn(f"{TEXT_MODEL} is reasoning", response_text)
        self.assertIn('"stage": "waiting"', response_text)
        self.assertIn('"elapsed_seconds"', response_text)
        self.assertIn('"text": "Answer"', response_text)

    def test_wsgi_solver_stream_uses_sync_iterator_without_adaptation_warning(self):
        request = RequestFactory().post(
            "/solver/",
            make_post(
                action="solve",
                problem=VALID_PROBLEM,
                branch=VALID_BRANCH,
                techniques=VALID_TECHNIQUES,
            ),
        )

        with patch(
            "mainapp.views.solve_events",
            return_value=iter([("content", "Answer")]),
        ):
            response = asyncio.run(solver_view(request))
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                response_text = b"".join(response.streaming_content).decode()

        self.assertFalse(response.is_async)
        self.assertFalse(any("StreamingHttpResponse must consume asynchronous iterators" in str(item.message) for item in caught))
        self.assertIn('"text": "Answer"', response_text)
        self.assertIn('"type": "done"', response_text)

    def test_pdf_action_returns_generated_pdf_with_header_metadata(self):
        request = self.request_factory.post(
            "/solver/",
            make_post(
                action="pdf",
                solution="solution",
                branch=VALID_BRANCH,
                techniques=VALID_TECHNIQUES,
            ),
        )

        with patch(
            "mainapp.views._render_document",
            return_value=b"%PDF",
        ) as render_document:
            response = asyncio.run(solver_view(request))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response.content, b"%PDF")
        source = render_document.call_args.args[0]
        self.assertEqual(source.content, "solution")
        self.assertEqual(source.kind, "solver")
        self.assertEqual(source.model, TEXT_MODEL)
        self.assertEqual(source.branch, VALID_BRANCH)
        self.assertEqual(source.techniques, VALID_TECHNIQUES)
        self.assertIsNone(source.elapsed_seconds)
        self.assertIsNone(source.started_at)
        self.assertIsNotNone(source.finished_at)
        self.assertIsNone(source.display_timezone)
        self.assertFalse(source.extract_answers)
        self.assertIn("/pdf/preview/", response["X-MathLLM-View-URL"])
        self.assertTrue(
            response["X-MathLLM-View-URL"].endswith(
                f"/{response['X-MathLLM-Filename']}"
            )
        )

    def test_pdf_action_includes_problem_text(self):
        request = self.request_factory.post(
            "/solver/",
            make_post(
                action="pdf",
                solution="solution",
                problem=r"Solve \(x + 1 = 2\) for x.",
                branch=VALID_BRANCH,
                techniques=VALID_TECHNIQUES,
            ),
        )

        with patch(
            "mainapp.views._render_document",
            return_value=b"%PDF",
        ) as render_document:
            response = asyncio.run(solver_view(request))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            render_document.call_args.args[0].problem,
            r"Solve \(x + 1 = 2\) for x.",
        )

    def test_pdf_action_computes_workflow_elapsed_time(self):
        started_at = (timezone.now() - timedelta(seconds=10)).isoformat()
        request = self.request_factory.post(
            "/solver/",
            make_post(
                action="pdf",
                solution="solution",
                branch=VALID_BRANCH,
                techniques=VALID_TECHNIQUES,
                started_at=started_at,
                client_timezone="Asia/Manila",
            ),
        )

        with patch(
            "mainapp.views._render_document",
            return_value=b"%PDF",
        ) as render_document:
            response = asyncio.run(solver_view(request))

        self.assertEqual(response.status_code, 200)
        source = render_document.call_args.args[0]
        self.assertIsNotNone(source.elapsed_seconds)
        self.assertGreaterEqual(source.elapsed_seconds, 9)
        self.assertLessEqual(source.elapsed_seconds, 12)
        self.assertEqual(source.display_timezone, "Asia/Manila")

    def test_pdf_action_returns_a_metadata_driven_filename(self):
        started_at = timezone.make_aware(datetime(2026, 12, 11, 11, 30, 45))
        request = self.request_factory.post(
            "/solver/",
            make_post(
                action="pdf",
                solution="solution",
                branch=VALID_BRANCH,
                techniques=VALID_TECHNIQUES,
                source="image",
                started_at=started_at.isoformat(),
            ),
        )

        with patch(
            "mainapp.views._render_document",
            return_value=b"%PDF",
        ):
            response = asyncio.run(solver_view(request))

        filename = response["X-MathLLM-Filename"]
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            filename,
            "mathllm-solver-algebra-factoring-image-20261211-113045.pdf",
        )
        self.assertIn(f'filename="{filename}"', response["Content-Disposition"])

    def test_pdf_action_returns_actionable_latex_error(self):
        request = self.request_factory.post(
            "/solver/",
            make_post(
                action="pdf",
                solution="malformed solution",
                branch=VALID_BRANCH,
                techniques=VALID_TECHNIQUES,
            ),
        )

        with patch(
            "mainapp.views._render_document",
            side_effect=RuntimeError(
                "PDF generation failed at generated LaTeX line 17: ! Missing $ inserted."
            ),
        ):
            response = asyncio.run(solver_view(request))

        error = json.loads(response.content)["error"]
        self.assertEqual(response.status_code, 422)
        self.assertIn("line 17", error)
        self.assertIn("Missing $ inserted", error)

    def test_workflow_elapsed_time_is_clamped_and_optional(self):
        future = (timezone.now() + timedelta(minutes=5)).isoformat()
        recent = (timezone.now() - timedelta(hours=4)).isoformat()
        stale = (timezone.now() - timedelta(hours=7)).isoformat()

        self.assertIsNone(_workflow_elapsed_seconds(None))
        self.assertEqual(_workflow_elapsed_seconds(future), 0.0)
        self.assertGreaterEqual(_workflow_elapsed_seconds(recent), 14399)
        self.assertLessEqual(_workflow_elapsed_seconds(recent), 14401)
        self.assertIsNone(_workflow_elapsed_seconds(stale))


class HealthEndpointTests(SimpleTestCase):
    def test_health_returns_ok_json_for_get_on_both_routes(self):
        for path in ("/health", "/health/"):
            with self.subTest(path=path):
                response = self.client.get(path)

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], "application/json")
                self.assertEqual(json.loads(response.content), {"status": "ok"})

    def test_health_supports_head_without_a_body(self):
        for path in ("/health", "/health/"):
            with self.subTest(path=path):
                response = self.client.head(path)

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], "application/json")
                self.assertEqual(response.content, b"")

    def test_health_rejects_other_methods(self):
        response = self.client.post("/health/")

        self.assertEqual(response.status_code, 405)


class SolverGuidanceViewTests(SimpleTestCase):
    def setUp(self):
        self.request_factory = AsyncRequestFactory()
        clear_runs()

    def tearDown(self):
        clear_runs()

    def make_request(self, **values):
        return self.request_factory.post(
            "/solver/guidance/",
            make_post(**values),
        )

    def test_guidance_requires_post(self):
        request = self.request_factory.get("/solver/guidance/")

        response = asyncio.run(solver_guidance_view(request))

        self.assertEqual(response.status_code, 405)

    def test_guidance_validates_run_id_and_comment(self):
        cases = (
            ({"comment": "try another way"}, 400, "missing_run_id"),
            ({"run_id": "abc", "comment": "  "}, 400, "empty_guidance"),
            ({"run_id": "abc", "comment": "x" * 501}, 400, "guidance_too_long"),
            ({"run_id": "unknown", "comment": "try another way"}, 404, "run_not_found"),
        )
        for values, status, code in cases:
            with self.subTest(code=code):
                response = asyncio.run(
                    solver_guidance_view(self.make_request(**values))
                )

                self.assertEqual(response.status_code, status)
                self.assertEqual(json.loads(response.content)["code"], code)

    def test_guidance_queues_comment_for_active_run(self):
        controller = RunController()
        register_run(controller)

        response = asyncio.run(
            solver_guidance_view(
                self.make_request(
                    run_id=controller.run_id,
                    comment="  try   substitution ",
                )
            )
        )

        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["pending"], 1)
        self.assertEqual(controller.take_guidance(), ["try substitution"])

    def test_guidance_rejects_a_full_queue_and_closed_runs(self):
        controller = RunController(max_feedback=1)
        register_run(controller)
        self.assertTrue(controller.submit("first"))

        full = asyncio.run(
            solver_guidance_view(
                self.make_request(run_id=controller.run_id, comment="second")
            )
        )
        self.assertEqual(full.status_code, 429)
        self.assertEqual(json.loads(full.content)["code"], "guidance_queue_full")

        controller.close()
        closed = asyncio.run(
            solver_guidance_view(
                self.make_request(run_id=controller.run_id, comment="third")
            )
        )
        self.assertEqual(closed.status_code, 404)
        self.assertEqual(json.loads(closed.content)["code"], "run_not_found")

    def test_guidance_endpoint_is_csrf_protected(self):
        controller = RunController()
        register_run(controller)
        client = Client(enforce_csrf_checks=True)
        page = client.get("/solver/")
        token = page.cookies["csrftoken"].value

        rejected = client.post(
            "/solver/guidance/",
            {"run_id": controller.run_id, "comment": "try substitution"},
        )
        accepted = client.post(
            "/solver/guidance/",
            {"run_id": controller.run_id, "comment": "try substitution"},
            HTTP_X_CSRFTOKEN=token,
        )

        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(controller.pending_count(), 1)


class SolverTechniqueTaxonomyTests(SimpleTestCase):
    def test_each_branch_has_ten_unique_techniques(self):
        for branch, techniques in MATH_BRANCHES.items():
            with self.subTest(branch=branch):
                self.assertEqual(len(techniques), 10)
                self.assertEqual(len(techniques), len(set(techniques)))

    def test_technique_names_are_unique_across_branches(self):
        all_techniques = [
            technique
            for techniques in MATH_BRANCHES.values()
            for technique in techniques
        ]

        self.assertEqual(len(all_techniques), len(set(all_techniques)))

    def test_all_techniques_matches_the_union_of_branches(self):
        expected = {
            technique
            for techniques in MATH_BRANCHES.values()
            for technique in techniques
        }

        self.assertEqual(ALL_TECHNIQUES, expected)
        self.assertEqual(set(TECHNIQUE_ORDER), expected)

