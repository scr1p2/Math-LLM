import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from utility_scripts.solver import (
    _compile_pdf,
    _escape_latex_text_specials,
    generate_pdf_bytes,
)
from utility_scripts.latex_contract import LatexValidationError
from utility_scripts.pdf import (
    _format_elapsed,
    _normalize_elapsed,
    _resolve_display_timezone,
)


class PdfGenerationTests(SimpleTestCase):
    @skipUnless(shutil.which("pdflatex"), "pdflatex is not installed")
    def test_generate_pdf_bytes_returns_valid_pdf_payload(self):
        pdf_bytes = generate_pdf_bytes("\\textbf{Test}")

        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        self.assertGreater(len(pdf_bytes), 100)

    @skipUnless(shutil.which("pdflatex"), "pdflatex is not installed")
    def test_generate_pdf_bytes_removes_generated_document_wrappers(self):
        solution = (
            r"\title{Proof of \(\sqrt{2}\) Irrationality}"
            r"\usepackage{amsmath,amssymb}\begin{document}"
            r"\documentclass{article}We will prove the result step by step."
            r"\end{document}"
        )
        pdf_bytes = generate_pdf_bytes(solution)

        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

    @skipUnless(shutil.which("pdflatex"), "pdflatex is not installed")
    def test_generate_pdf_bytes_includes_a_fallback_title(self):
        pdf_bytes = generate_pdf_bytes(r"\textbf{Test}")

        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        self.assertGreater(len(pdf_bytes), 100)

    def test_generate_pdf_bytes_supports_solutions_without_an_author(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(r"\textbf{Test}")

        self.assertIn(r"{\large\scshape MathLLM}", generated_tex[0])
        self.assertIn(r"\setlength{\parindent}{0pt}", generated_tex[0])
        self.assertIn(r"\setlength{\parskip}", generated_tex[0])
        self.assertIn(r"\linespread{1.08}", generated_tex[0])
        self.assertNotIn(r"\author{}", generated_tex[0])
        self.assertNotIn(r"\maketitle", generated_tex[0])
        self.assertIn(r"\pdfcompresslevel=9", generated_tex[0])
        self.assertIn(r"\pdfobjcompresslevel=3", generated_tex[0])

    def test_generate_pdf_bytes_rejects_empty_normalized_body(self):
        with self.assertRaisesRegex(
            ValueError,
            "no LaTeX document body",
        ):
            generate_pdf_bytes(
                r"\title{Empty}\begin{document}\end{document}"
            )

    def test_generate_pdf_bytes_problem_section_alone_is_accepted(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(
                r"\title{Empty}\begin{document}\end{document}",
                problem="What is 2 + 2?",
            )

        self.assertIn(r"\section*{Problem}", generated_tex[0])
        self.assertIn("What is 2 + 2?", generated_tex[0])

    def test_generate_pdf_bytes_includes_problem_before_solution(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(
                r"\textbf{Step 1: solve the equation.}",
                problem=r"Solve \(x + 1 = 2\) for x.",
            )

        tex = generated_tex[0]
        problem_index = tex.index(r"\section*{Problem}")
        solution_index = tex.index(r"\textbf{Step 1: solve the equation.}")
        self.assertLess(problem_index, solution_index)
        self.assertIn(r"Solve \(x + 1 = 2\) for x.", tex)

    def test_compile_pdf_uses_filename_from_temporary_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            tex_dir = Path(temp_dir) / "directory with spaces"
            tex_dir.mkdir()
            tex_path = tex_dir / "solution.tex"
            tex_path.write_text("\\documentclass{article}", encoding="utf-8")
            pdf_bytes = b"%PDF-1.4 test"

            def create_pdf(*args, **kwargs):
                (Path(kwargs["cwd"]) / "solution.pdf").write_bytes(pdf_bytes)
                return SimpleNamespace(returncode=0, stderr="", stdout="")

            with patch(
                "utility_scripts.pdf.subprocess.run",
                side_effect=create_pdf,
            ) as run:
                self.assertEqual(_compile_pdf(tex_path), pdf_bytes)

        command = run.call_args.args[0]
        self.assertEqual(command[-1], "solution.tex")
        self.assertEqual(run.call_args.kwargs["cwd"], tex_dir)
        self.assertIsNone(run.call_args.kwargs["timeout"])

    @override_settings(PDFLATEX_TIMEOUT_SECONDS=120)
    def test_compile_pdf_honors_a_configured_timeout(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            tex_path = Path(temp_dir) / "solution.tex"
            tex_path.write_text("\\documentclass{article}", encoding="utf-8")

            def create_pdf(*args, **kwargs):
                (Path(kwargs["cwd"]) / "solution.pdf").write_bytes(b"%PDF")
                return SimpleNamespace(returncode=0, stderr="", stdout="")

            with patch(
                "utility_scripts.pdf.subprocess.run",
                side_effect=create_pdf,
            ) as run:
                self.assertEqual(_compile_pdf(tex_path), b"%PDF")

        self.assertEqual(run.call_args.kwargs["timeout"], 120)

    @override_settings(PDFLATEX_TIMEOUT_SECONDS=120)
    def test_compile_pdf_reports_timeout_when_configured(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            tex_path = Path(temp_dir) / "solution.tex"
            tex_path.write_text("\\documentclass{article}", encoding="utf-8")

            with patch(
                "utility_scripts.pdf.subprocess.run",
                side_effect=subprocess.TimeoutExpired("pdflatex", 120),
            ):
                with self.assertRaisesRegex(
                    RuntimeError,
                    "timed out after 120 seconds",
                ):
                    _compile_pdf(tex_path)

    def test_compile_pdf_reports_compact_latex_diagnostic_and_line(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            tex_path = Path(temp_dir) / "solution.tex"
            tex_path.write_text("\\documentclass{article}", encoding="utf-8")

            with (
                patch(
                    "utility_scripts.pdf.subprocess.run",
                    return_value=SimpleNamespace(
                        returncode=1,
                        stdout="! Missing $ inserted.\n<inserted text>\nl.17",
                        stderr="Transcript written on solution.log.",
                    ),
                ),
                self.assertRaisesRegex(
                    RuntimeError,
                    r"line 17: ! Missing \$ inserted",
                ),
            ):
                _compile_pdf(tex_path)

    def test_escape_latex_text_specials_preserves_math_and_escapes_prose(self):
        source = r"Variable_name is 40% of A&B; \(x_1\) and $y_2$ stay math."

        self.assertEqual(
            _escape_latex_text_specials(source),
            r"Variable\_name is 40\% of A\&B; \(x_1\) and $y_2$ stay math.",
        )

    def test_generate_pdf_bytes_records_branded_header_metadata(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(
                r"\textbf{Test}",
                model="test-model",
                elapsed_seconds=750,
                branch="Algebra",
                techniques=("Factoring", "Substitution"),
            )

        generated_document = generated_tex[0]
        self.assertIn(r"{\large\scshape MathLLM}", generated_document)
        self.assertIn(r"\texttt{test-model}", generated_document)
        self.assertIn("Elapsed: 12 min 30 s", generated_document)
        self.assertIn("Branch: Algebra", generated_document)
        self.assertIn(
            "Techniques: Factoring, Substitution",
            generated_document,
        )
        self.assertIn("Start:", generated_document)
        self.assertIn("End:", generated_document)

    def test_generate_pdf_bytes_uses_fallback_title_and_elapsed(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(
                r"\textbf{Test}",
                fallback_title="Custom Fallback",
            )

        generated_document = generated_tex[0]
        self.assertIn(r"{\Large\bfseries Custom Fallback}", generated_document)
        self.assertIn("Elapsed:", generated_document)

    def test_generate_pdf_bytes_escapes_title_and_text_argument_specials(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(
                r"\title{50% of A&B_1}\text{Keep 10% of C&D}",
            )

        self.assertIn(r"{\Large\bfseries 50\% of A\&B\_1}", generated_tex[0])
        self.assertIn(r"\text{Keep 10\% of C\&D}", generated_tex[0])

    def test_generate_pdf_bytes_rejects_unsupported_commands(self):
        with self.assertRaises(LatexValidationError) as raised:
            generate_pdf_bytes(r"\includegraphics{mystery.png}")

        self.assertIn("unsupported command", str(raised.exception))

    def test_normalize_elapsed_clamps_and_rejects_invalid_values(self):
        self.assertEqual(_normalize_elapsed(12.3), 12.3)
        self.assertEqual(_normalize_elapsed(12.346), 12.35)
        self.assertEqual(_normalize_elapsed(-5), 0.0)
        self.assertEqual(_normalize_elapsed(99_999), 6 * 3600.0)
        self.assertIsNone(_normalize_elapsed(None))
        self.assertIsNone(_normalize_elapsed("not a number"))
        self.assertIsNone(_normalize_elapsed(float("nan")))

    def test_format_elapsed_uses_minutes_and_hours(self):
        self.assertEqual(_format_elapsed(None), "")
        self.assertEqual(_format_elapsed(0), "less than a minute")
        self.assertEqual(_format_elapsed(59.4), "less than a minute")
        self.assertEqual(_format_elapsed(60), "1 min")
        self.assertEqual(_format_elapsed(750), "12 min 30 s")
        self.assertEqual(_format_elapsed(3600), "1 h")
        self.assertEqual(_format_elapsed(3900), "1 h 5 min")

    def test_generate_pdf_bytes_places_answers_and_solutions_on_separate_pages(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        source = "\n\n".join(
            (
                r"\subsection*{Problem 1}",
                r"Find \(x\).",
                r"\textbf{Concepts used:} Algebra",
                "\n".join(
                    (
                        r"\begin{mathllmanswer}",
                        r"\[ x = 2 \]",
                        r"\end{mathllmanswer}",
                    )
                ),
                "\n".join(
                    (
                        r"\begin{mathllmsolution}",
                        r"Subtract 1 from both sides.",
                        r"\end{mathllmsolution}",
                    )
                ),
                r"\subsection*{Problem 2}",
                r"Find \(y\).",
                "\n".join(
                    (
                        r"\begin{mathllmanswer}",
                        r"\[ y = 3 \]",
                        r"\end{mathllmanswer}",
                    )
                ),
            )
        )

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(source)

        document = generated_tex[0]
        problem_part, answer_part = document.split(r"\section*{Answer Key}", 1)
        answer_part, solution_part = answer_part.split(
            r"\section*{Worked Solutions}",
            1,
        )

        self.assertIn(r"\subsection*{Problem 1}", problem_part)
        self.assertIn(r"\subsection*{Problem 2}", problem_part)
        self.assertNotIn(r"x = 2", problem_part)
        self.assertNotIn(r"y = 3", problem_part)
        self.assertIn(r"\begin{description}", answer_part)
        self.assertIn(r"\item[Problem 1] \(\displaystyle x = 2\)", answer_part)
        self.assertIn(r"\item[Problem 2] \(\displaystyle y = 3\)", answer_part)
        self.assertIn(r"\subsection*{Problem 1}", solution_part)
        self.assertIn("Subtract 1 from both sides.", solution_part)
        self.assertNotIn(r"\subsection*{Problem 2}", solution_part)

    def test_generate_pdf_bytes_extracts_labelled_answer_fallback(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        source = "\n\n".join(
            (
                r"\subsection*{Problem 1}",
                r"Find \(x\).",
                r"\textbf{Answer:} 42",
            )
        )

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(source)

        document = generated_tex[0]
        problem_part, answer_part = document.split(r"\section*{Answer Key}", 1)
        self.assertNotIn("42", problem_part)
        self.assertIn(r"\item[Problem 1] 42", answer_part)

    def test_solver_documents_keep_labelled_solutions_inline(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        source = "\n\n".join(
            (
                r"\section*{Solution}",
                r"\textbf{Solution:} Subtract 1 from both sides.",
                r"So \(x = 2\).",
            )
        )

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(source, extract_answers=False)

        document = generated_tex[0]
        self.assertNotIn(r"\section*{Answer Key}", document)
        self.assertNotIn(r"\section*{Worked Solutions}", document)
        self.assertIn(r"\textbf{Solution:} Subtract 1 from both sides.", document)

    def test_long_answers_remain_display_math_in_the_key(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        long_answer = (
            r"\[ x = \frac{-b + \sqrt{b^2 - 4ac}}{2a} "
            r"\text{ provided that } a \ne 0 \]"
        )
        source = "\n\n".join(
            (
                r"\subsection*{Problem 1}",
                r"Solve the quadratic.",
                "\n".join(
                    (
                        r"\begin{mathllmanswer}",
                        long_answer,
                        r"\end{mathllmanswer}",
                    )
                ),
            )
        )

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(source)

        answer_part = generated_tex[0].split(r"\section*{Answer Key}", 1)[1]
        self.assertIn(r"\item[Problem 1] \[", answer_part)
        self.assertNotIn(r"\(\displaystyle", answer_part)

    def test_hint_only_problem_sets_have_no_answer_pages(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        source = "\n\n".join(
            (
                r"\subsection*{Problem 1}",
                r"Find \(x\).",
                r"\textbf{Hint:} Isolate \(x\).",
            )
        )

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(source)

        document = generated_tex[0]
        self.assertNotIn(r"\section*{Answer Key}", document)
        self.assertNotIn(r"\section*{Worked Solutions}", document)
        self.assertNotIn(r"\textbf{Hint:}", document)
        self.assertIn(r"\section*{Hints}", document)
        hints_part = document.split(r"\section*{Hints}", 1)[1]
        self.assertIn(r"\subsection*{Problem 1}", hints_part)
        self.assertIn(r"Isolate \(x\).", hints_part)
        self.assertLess(
            document.index(r"\subsection*{Problem 1}"),
            document.index(r"\section*{Hints}"),
        )

    def test_internal_markers_are_removed_from_rendered_documents(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        source = "\n\n".join(
            (
                "%% MATHLLM-BEGIN",
                r"\subsection*{Problem 1}",
                r"Find \(x\).",
                "%% MATHLLM-END",
            )
        )

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(source, extract_answers=False)

        document = generated_tex[0]
        self.assertNotIn("MATHLLM-BEGIN", document)
        self.assertNotIn("MATHLLM-END", document)
        self.assertNotIn(r"\%", document)
        self.assertIn(r"Find \(x\).", document)

    def test_hint_only_generator_discards_answers_and_isolates_hints(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        source = "\n\n".join(
            (
                r"\subsection*{Problem 1}",
                r"Find \(x\).",
                r"\begin{mathllmanswer}",
                r"\(x=1\)",
                r"\end{mathllmanswer}",
                r"\begin{mathllmsolution}",
                r"Leaked solution.",
                r"\end{mathllmsolution}",
                r"\textbf{Hint:} Isolate \(x\).",
                r"\subsection*{Problem 2}",
                r"Find \(y\).",
                r"\textbf{Hint:} Substitute.",
            )
        )

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(source, include_solutions=False)

        document = generated_tex[0]
        self.assertNotIn("mathllmanswer", document)
        self.assertNotIn("mathllmsolution", document)
        self.assertNotIn("Leaked solution", document)
        self.assertNotIn(r"\textbf{Hint:}", document)
        self.assertEqual(document.count(r"\section*{Hints}"), 1)
        hints_part = document.split(r"\section*{Hints}", 1)[1]
        self.assertIn(r"\subsection*{Problem 1}", hints_part)
        self.assertIn(r"Isolate \(x\).", hints_part)
        self.assertIn(r"\subsection*{Problem 2}", hints_part)
        self.assertIn(r"Substitute.", hints_part)
        self.assertLess(
            document.index(r"\subsection*{Problem 2}"),
            document.index(r"\section*{Hints}"),
        )

    def test_solution_mode_keeps_final_answer_and_removes_self_corrections(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        source = "\n\n".join(
            (
                r"\subsection*{Problem 1}",
                r"Solve \(x + 1 = 2\).",
                r"\begin{mathllmanswer}",
                r"\(x = 0\)",
                r"\end{mathllmanswer}",
                r"But wait! Let me re-check the problem. "
                r"The boxed answer above was wrong.",
                r"\begin{mathllmanswer}",
                r"\(x = 1\)",
                r"\end{mathllmanswer}",
                r"\begin{mathllmsolution}",
                r"Let me re-examine. Subtract 1 from both sides to get \(x = 1\).",
                r"\end{mathllmsolution}",
            )
        )

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(source, include_solutions=True)

        document = generated_tex[0]
        answer_part = document.split(r"\section*{Answer Key}", 1)[1]
        answer_part = answer_part.split(r"\section*{Worked Solutions}", 1)[0]
        self.assertEqual(answer_part.count("Problem 1"), 1)
        self.assertIn(r"\(x = 1\)", answer_part)
        self.assertNotIn(r"\(x = 0\)", answer_part)
        self.assertNotIn("But wait", document)
        self.assertNotIn("Let me", document)
        self.assertNotIn("boxed answer", document)
        solution_part = document.split(r"\section*{Worked Solutions}", 1)[1]
        self.assertIn("Subtract 1 from both sides", solution_part)

    def test_invalid_display_timezone_falls_back_to_settings(self):
        resolved = _resolve_display_timezone("Not/ARealZone")
        self.assertIsNotNone(resolved.key)

    def test_generate_pdf_bytes_formats_timestamps_in_the_client_timezone(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        started_at = timezone.make_aware(datetime(2026, 12, 11, 12, 20, 49))
        finished_at = started_at + timedelta(minutes=12, seconds=30)

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(
                r"\textbf{Test}",
                started_at=started_at,
                finished_at=finished_at,
                display_timezone="Asia/Manila",
            )

        document = generated_tex[0]
        self.assertIn(
            "Start: 2026-12-11 20:20 (Asia/Manila)",
            document,
        )
        self.assertIn(
            "End: 2026-12-11 20:33 (Asia/Manila)",
            document,
        )
        self.assertIn("Elapsed: 12 min 30 s", document)

    def test_bare_math_answer_is_wrapped_before_escaping(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        source = "\n\n".join(
            (
                r"\subsection*{Problem 1}",
                r"Evaluate the limit.",
                "\n".join(
                    (
                        r"\begin{mathllmanswer}",
                        r"\lim_{x \to 3} (x^2 - 2x + 1) = 4",
                        r"\end{mathllmanswer}",
                    )
                ),
            )
        )

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(source)

        document = generated_tex[0]
        answer_part = document.split(r"\section*{Answer Key}", 1)[1]
        self.assertIn(
            r"\item[Problem 1] \(\displaystyle \lim_{x \to 3} "
            r"(x^2 - 2x + 1) = 4\)",
            answer_part,
        )
        self.assertNotIn(r"\lim\_", document)
        self.assertNotIn(r"\textasciicircum", document)

    def test_solver_body_wraps_bare_math(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        source = (
            r"\section*{Solution}"
            "\n\n"
            r"\lim_{x \to 3} (x^2 - 2x + 1)"
            "\n\n"
            r"Therefore \(x = 3\)."
        )

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(source, extract_answers=False)

        document = generated_tex[0]
        self.assertIn(
            "\\[\n\\lim_{x \\to 3} (x^2 - 2x + 1)\n\\]",
            document,
        )
        self.assertNotIn(r"\lim\_", document)

    def test_generate_pdf_bytes_escapes_specials_in_text_but_not_math(self):
        generated_tex = []

        def capture_generated_tex(tex_path):
            generated_tex.append(tex_path.read_text(encoding="utf-8"))
            return b"%PDF"

        with patch(
            "utility_scripts.pdf._compile_pdf",
            side_effect=capture_generated_tex,
        ):
            generate_pdf_bytes(r"The value is 50% and file_name; \(x_1\).")

        self.assertIn(r"The value is 50\% and file\_name; \(x_1\).", generated_tex[0])

