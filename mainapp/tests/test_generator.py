import asyncio
import json
from datetime import datetime, timedelta
from threading import Event
from unittest.mock import patch

import ollama
from django.conf import settings
from django.http import Http404, QueryDict
from django.test import AsyncRequestFactory, RequestFactory, SimpleTestCase, override_settings
from django.utils import timezone

from mainapp.forms import GeneratorForm, first_form_error
from mainapp.tests.helpers import collect_streaming_response
from mainapp.views import generator_generate as generator_generate_view
from mainapp.views import generator_pdf as generator_pdf_view
from mainapp.views import pdf_preview
from utility_scripts.curriculum import (
    ALL_CONCEPTS,
    CONCEPT_ORDER,
    DIFFICULTIES,
    MATH_CONCEPT_GROUPS,
    PROBLEM_STYLES,
)
from utility_scripts.generator import (
    GeneratorRequest,
    build_generator_prompt,
    generate_events,
    parse_generator_request,
)
from utility_scripts.pdf_store import stash_pdf


class CurriculumTests(SimpleTestCase):
    def test_every_concept_group_is_non_empty_and_unique(self):
        for domain, concepts in MATH_CONCEPT_GROUPS.items():
            with self.subTest(domain=domain):
                self.assertTrue(concepts)
                self.assertEqual(len(concepts), len(set(concepts)))

    def test_all_concepts_matches_the_union_of_groups(self):
        expected = {
            concept
            for concepts in MATH_CONCEPT_GROUPS.values()
            for concept in concepts
        }

        self.assertEqual(ALL_CONCEPTS, expected)
        self.assertEqual(set(CONCEPT_ORDER), expected)

    def test_styles_and_difficulties_are_available(self):
        self.assertEqual(set(PROBLEM_STYLES), {"textbook", "competition", "mixed"})
        self.assertEqual(set(DIFFICULTIES), {"easy", "medium", "hard"})

class GeneratorRequestTests(SimpleTestCase):
    def make_post(self, **values):
        post = QueryDict(mutable=True)
        concepts = values.pop("concepts", ("Linear equations",))
        post.setlist("concepts", list(concepts))
        for key, value in values.items():
            post[key] = value
        return post

    def test_parse_returns_normalized_request(self):
        post = self.make_post(
            concepts=("Infinite series", "Linear equations", "Linear equations"),
            style="competition",
            difficulty="hard",
            count="4",
            include_solutions="on",
        )

        request = parse_generator_request(post)

        self.assertEqual(request.concepts, ("Linear equations", "Infinite series"))
        self.assertEqual(request.style, "competition")
        self.assertEqual(request.difficulty, "hard")
        self.assertEqual(request.count, 4)
        self.assertTrue(request.include_solutions)

    def test_parse_defaults_to_mixed_style_and_medium_difficulty(self):
        request = parse_generator_request(self.make_post(count="2"))

        self.assertEqual(request.style, "mixed")
        self.assertEqual(request.difficulty, "medium")
        self.assertFalse(request.include_solutions)

    def test_parse_reads_deep_reasoning(self):
        request = parse_generator_request(self.make_post(count="2", deep_reasoning="on"))

        self.assertTrue(request.deep_reasoning)

    def test_parse_defaults_deep_reasoning_off(self):
        request = parse_generator_request(self.make_post(count="2"))

        self.assertFalse(request.deep_reasoning)

    def test_parse_rejects_missing_concepts(self):
        with self.assertRaisesRegex(ValueError, "at least one"):
            parse_generator_request(self.make_post(concepts=()))

    def test_parse_rejects_unknown_concept(self):
        with self.assertRaisesRegex(ValueError, "Unknown mathematics concept"):
            parse_generator_request(self.make_post(concepts=("Astrology",)))

    def test_parse_rejects_invalid_style(self):
        with self.assertRaisesRegex(ValueError, "valid problem style"):
            parse_generator_request(self.make_post(style="olympiad"))

    def test_parse_rejects_invalid_difficulty(self):
        with self.assertRaisesRegex(ValueError, "valid difficulty"):
            parse_generator_request(self.make_post(difficulty="extreme"))

    def test_parse_rejects_non_numeric_count(self):
        with self.assertRaisesRegex(ValueError, "whole number"):
            parse_generator_request(self.make_post(count="many"))

    def test_parse_rejects_out_of_range_count(self):
        with self.assertRaisesRegex(ValueError, "between 1 and"):
            parse_generator_request(self.make_post(count="0"))
        with self.assertRaisesRegex(ValueError, "between 1 and"):
            parse_generator_request(self.make_post(count="999"))

    def test_parse_rejects_too_many_concepts(self):
        concepts = tuple(sorted(ALL_CONCEPTS))[:3]
        with override_settings(GENERATOR_MAX_CONCEPTS=2):
            with self.assertRaisesRegex(ValueError, "at most 2"):
                parse_generator_request(self.make_post(concepts=concepts))

class GeneratorFormTests(SimpleTestCase):
    def test_form_surfaces_the_first_user_facing_error(self):
        form = GeneratorForm({"concepts": [], "style": "textbook", "count": "2"})

        self.assertFalse(form.is_valid())
        self.assertIn("at least one", first_form_error(form))

    def test_form_accepts_deep_reasoning(self):
        form = GeneratorForm({
            "concepts": ["Linear equations"],
            "style": "textbook",
            "difficulty": "easy",
            "count": "2",
            "deep_reasoning": "on",
        })

        self.assertTrue(form.is_valid(), form.errors)
        self.assertTrue(form.cleaned_data["deep_reasoning"])

    def test_form_limits_concepts_using_the_configured_setting(self):
        concepts = sorted(ALL_CONCEPTS)[:3]
        with override_settings(GENERATOR_MAX_CONCEPTS=2):
            form = GeneratorForm({
                "concepts": concepts,
                "style": "mixed",
                "difficulty": "medium",
                "count": "2",
            })

            self.assertFalse(form.is_valid())
            self.assertIn("at most 2", first_form_error(form))


class DeepReasoningOptionsTests(SimpleTestCase):
    def test_deep_reasoning_merges_options_without_replacing_them(self):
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
            name="generator",
            model="test-model",
            options={"num_ctx": 32768, "num_predict": 2048},
        )

        options = options_with_deep_reasoning(role, True)

        self.assertEqual(options["num_ctx"], DEEP_REASONING_NUM_CTX)
        self.assertEqual(options["num_predict"], 8192)


class GeneratorPromptTests(SimpleTestCase):
    def test_prompt_contains_selections_and_latex_instructions(self):
        request = GeneratorRequest(
            concepts=("Linear equations", "Infinite series"),
            style="competition",
            difficulty="hard",
            count=4,
            include_solutions=True,
        )

        prompt = build_generator_prompt(request)

        self.assertIn("exactly 4", prompt)
        self.assertIn("Linear equations, Infinite series", prompt)
        self.assertIn(PROBLEM_STYLES["competition"], prompt)
        self.assertIn("hard", prompt)
        self.assertIn("Include full solutions: yes", prompt)
        self.assertIn("Return only the LaTeX content", prompt)
        self.assertNotIn("{{", prompt)

    def test_prompt_asks_for_hints_when_solutions_are_disabled(self):
        request = GeneratorRequest(
            concepts=("Linear equations",),
            style="mixed",
            difficulty="easy",
            count=1,
            include_solutions=False,
        )

        prompt = build_generator_prompt(request)

        self.assertIn("Include full solutions: no", prompt)
        self.assertIn("short hint", prompt)
        self.assertIn(r"\section*{Hints}", prompt)
        self.assertIn("Do not write inline", prompt)
        self.assertIn("label every problem as either textbook or competition", prompt)

class FakeProvider:
    def __init__(self, chunks=(), error=None):
        self.chunks = chunks
        self.error = error
        self.requests = []

    def stream(self, request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        for chunk in self.chunks:
            yield chunk


class GeneratorEventsTests(SimpleTestCase):
    def make_request(self, count=1, deep_reasoning=False):
        return GeneratorRequest(
            concepts=("Linear equations",),
            style="textbook",
            difficulty="easy",
            count=count,
            include_solutions=True,
            deep_reasoning=deep_reasoning,
        )

    def test_generate_events_streams_status_and_content(self):
        from utility_scripts.llm.types import Completed, TextDelta

        provider = FakeProvider(
            chunks=[
                TextDelta("Problem "),
                TextDelta("1\n\n%% MATHLLM-END"),
                Completed("stop"),
            ]
        )

        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            events = list(generate_events(self.make_request()))

        self.assertEqual(events[0][0], "status")
        content = "".join(
            event.text for event in events if getattr(event, "type", "") == "content"
        )
        self.assertEqual(content, "Problem 1\n\n%% MATHLLM-END")
        self.assertEqual(events[-1].type, "done")
        self.assertTrue(events[-1].payload["complete"])

    def test_generate_events_deep_reasoning_uses_larger_context(self):
        from utility_scripts.llm.types import Completed, TextDelta
        from utility_scripts.llm.roles import DEEP_REASONING_NUM_CTX

        provider = FakeProvider(
            chunks=[
                TextDelta("Problem 1\n\n%% MATHLLM-END"),
                Completed("stop"),
            ]
        )

        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            list(generate_events(self.make_request(deep_reasoning=True)))

        self.assertEqual(provider.requests[0].options["num_ctx"], DEEP_REASONING_NUM_CTX)

    def test_generate_events_translates_missing_model(self):
        provider = FakeProvider(error=ollama.ResponseError("model not found", 404))

        with patch(
            "utility_scripts.llm.generation.get_provider",
            return_value=provider,
        ):
            events = list(generate_events(self.make_request()))

        self.assertEqual(events[-1].type, "error")
        self.assertIn("ollama pull", events[-1].text)


class GeneratorViewTests(SimpleTestCase):
    def setUp(self):
        self.request_factory = AsyncRequestFactory()

    def make_request(self, concepts=("Linear equations",), **values):
        post = QueryDict(mutable=True)
        post.setlist("concepts", list(concepts))
        for key, value in values.items():
            post[key] = value
        return self.request_factory.post("/generator/generate/", post)

    def test_generator_page_lists_concepts_and_styles(self):
        response = self.client.get("/generator/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Linear equations")
        self.assertContains(response, "Infinite series")
        self.assertContains(response, 'name="style"')
        self.assertContains(response, "mainapp/generator.css")
        self.assertContains(response, "mainapp/js/generator.js")
        self.assertContains(response, 'id="concept-search"')
        self.assertContains(response, 'id="concept-clear"')
        self.assertContains(response, 'id="generator-deep-reasoning"')
        self.assertContains(response, "Deeper reasoning for harder problems")
        self.assertContains(response, "harder or more varied")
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
        self.assertContains(response, 'id="generator-cancel"')
        self.assertContains(response, 'id="result-actions"')
        self.assertContains(response, 'id="result-download-pdf"')
        self.assertContains(response, 'data-pdf-url="')
        self.assertContains(response, 'data-workflow-step="pdf"')
        self.assertContains(response, 'data-max-concepts="')

    def test_generate_action_streams_generated_problems(self):
        request = self.make_request(
            concepts=("Linear equations",),
            style="textbook",
            difficulty="easy",
            count="2",
        )

        with patch(
            "mainapp.views.generate_events",
            return_value=iter([
                ("status", "Starting model"),
                ("content", "Problem 1"),
            ]),
        ) as generate_mock:
            response = asyncio.run(generator_generate_view(request))
            response_text = asyncio.run(collect_streaming_response(response))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/event-stream")
        self.assertIn('"type": "status", "text": "Starting model"', response_text)
        self.assertIn('"text": "Problem 1"', response_text)
        self.assertIn('"type": "done"', response_text)
        generate_mock.assert_called_once()
        self.assertIsInstance(generate_mock.call_args.kwargs["cancellation_event"], Event)

    def test_generate_action_streams_actionable_model_errors(self):
        request = self.make_request(count="1")

        def failing_events(*args, **kwargs):
            raise RuntimeError(
                "Model 'deepseek-r1:8b' is not installed. "
                "Run `ollama pull deepseek-r1:8b` and try again."
            )
            yield  # pragma: no cover

        with patch("mainapp.views.generate_events", return_value=failing_events()):
            response = asyncio.run(generator_generate_view(request))
            response_text = asyncio.run(collect_streaming_response(response))

        self.assertEqual(response.status_code, 200)
        self.assertIn('"type": "error"', response_text)
        self.assertIn("ollama pull", response_text)

    def test_generate_action_rejects_invalid_selection(self):
        request = self.make_request(concepts=(), style="textbook", count="2")

        response = asyncio.run(generator_generate_view(request))

        self.assertEqual(response.status_code, 400)
        self.assertIn("at least one", json.loads(response.content)["error"])

    def test_generate_action_rejects_get(self):
        request = self.request_factory.get("/generator/generate/")

        response = asyncio.run(generator_generate_view(request))

        self.assertEqual(response.status_code, 405)


class GeneratorPdfViewTests(SimpleTestCase):
    def setUp(self):
        self.request_factory = AsyncRequestFactory()

    def make_request(self, problems="Problem 1", **values):
        data = {"problems": problems}
        for key, value in values.items():
            data[key] = list(value) if isinstance(value, (list, tuple)) else value
        return self.request_factory.post("/generator/pdf/", data)

    def test_pdf_action_returns_a_branded_pdf(self):
        started_at = (timezone.now() - timedelta(seconds=8)).isoformat()
        request = self.make_request(problems="Problem 1", started_at=started_at)

        with patch(
            "mainapp.views._render_document",
            return_value=b"%PDF",
        ) as render_document:
            response = asyncio.run(generator_pdf_view(request))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn('filename="mathllm-generator-', response["Content-Disposition"])
        self.assertEqual(
            response["X-MathLLM-Filename"],
            response["Content-Disposition"].split('filename="', 1)[1].split('"', 1)[0],
        )
        self.assertTrue(
            response["X-MathLLM-View-URL"].startswith("/pdf/preview/")
        )
        self.assertTrue(
            response["X-MathLLM-View-URL"].endswith(
                f"/{response['X-MathLLM-Filename']}"
            )
        )
        self.assertEqual(response.content, b"%PDF")
        source = render_document.call_args.args[0]
        self.assertEqual(source.content, "Problem 1")
        self.assertEqual(source.kind, "generator")
        self.assertEqual(source.model, settings.OLLAMA_GENERATOR_MODEL)
        self.assertEqual(
            source.fallback_title,
            "Generated Mathematics Problem Set",
        )
        self.assertGreaterEqual(source.elapsed_seconds, 7)
        self.assertLessEqual(source.elapsed_seconds, 10)
        self.assertIsNotNone(source.started_at)
        self.assertIsNotNone(source.finished_at)
        self.assertIsNone(source.display_timezone)
        self.assertTrue(source.extract_answers)
        self.assertIsNone(source.include_solutions)

    def test_pdf_action_uses_generator_selections_in_the_filename(self):
        started_at = timezone.make_aware(datetime(2026, 12, 11, 11, 40, 0))
        request = self.make_request(
            problems="Problem 1",
            concepts=["Linear equations", "Inequalities"],
            style="mixed",
            difficulty="hard",
            count="5",
            include_solutions="on",
            started_at=started_at.isoformat(),
        )

        with patch(
            "mainapp.views._render_document",
            return_value=b"%PDF",
        ) as render_document:
            response = asyncio.run(generator_pdf_view(request))

        source = render_document.call_args.args[0]
        self.assertTrue(source.include_solutions)
        self.assertEqual(
            response["X-MathLLM-Filename"],
            "mathllm-generator-linear-equations-2-concepts-mixed-hard-"
            "5-problems-solutions-20261211-114000.pdf",
        )

    def test_pdf_action_forwards_hints_only_mode(self):
        request = self.make_request(
            problems="Problem 1",
            include_solutions="",
        )

        with patch(
            "mainapp.views._render_document",
            return_value=b"%PDF",
        ) as render_document:
            response = asyncio.run(generator_pdf_view(request))

        self.assertEqual(response.status_code, 200)
        self.assertIs(render_document.call_args.args[0].include_solutions, False)

    def test_pdf_action_rejects_get(self):
        request = self.request_factory.get("/generator/pdf/")

        response = asyncio.run(generator_pdf_view(request))

        self.assertEqual(response.status_code, 405)

    def test_pdf_action_rejects_empty_problems(self):
        request = self.make_request(problems="   ")

        response = asyncio.run(generator_pdf_view(request))

        self.assertEqual(response.status_code, 400)
        self.assertIn("No generated problems", json.loads(response.content)["error"])

    def test_pdf_action_rejects_oversized_content(self):
        request = self.make_request(problems="x" * 200_001)

        response = asyncio.run(generator_pdf_view(request))

        self.assertEqual(response.status_code, 400)
        self.assertIn("too large", json.loads(response.content)["error"])

    def test_pdf_action_returns_actionable_latex_error(self):
        request = self.make_request()

        with patch(
            "mainapp.views._render_document",
            side_effect=RuntimeError(
                "PDF generation failed at generated LaTeX line 4: ! Missing $ inserted."
            ),
        ):
            response = asyncio.run(generator_pdf_view(request))

        self.assertEqual(response.status_code, 422)
        error = json.loads(response.content)["error"]
        self.assertIn("line 4", error)
        self.assertIn("Missing $ inserted", error)


class PdfPreviewViewTests(SimpleTestCase):
    def test_preview_serves_the_stashed_pdf_with_its_planned_name(self):
        token = stash_pdf(b"%PDF-1.4 preview", "mathllm-generator-test.pdf")
        request = RequestFactory().get(
            f"/pdf/preview/{token}/mathllm-generator-test.pdf"
        )

        response = pdf_preview(request, token, "mathllm-generator-test.pdf")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["X-Frame-Options"], "SAMEORIGIN")
        self.assertIn(
            'filename="mathllm-generator-test.pdf"',
            response["Content-Disposition"],
        )
        self.assertEqual(
            b"".join(response.streaming_content),
            b"%PDF-1.4 preview",
        )

    def test_preview_rejects_an_unknown_token(self):
        request = RequestFactory().get(
            "/pdf/preview/not-a-real-token/mathllm-generator-test.pdf"
        )

        with self.assertRaises(Http404):
            pdf_preview(request, "not-a-real-token", "mathllm-generator-test.pdf")

    def test_preview_rejects_a_non_pdf_filename(self):
        token = stash_pdf(b"%PDF-1.4 preview", "mathllm-generator-test.pdf")
        request = RequestFactory().get(f"/pdf/preview/{token}/notes.txt")

        with self.assertRaises(Http404):
            pdf_preview(request, token, "notes.txt")
