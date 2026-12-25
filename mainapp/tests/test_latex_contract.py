from django.test import SimpleTestCase

from utility_scripts.latex_contract import (
    LatexIssue,
    LatexValidationError,
    escape_latex_text_segments,
    normalize_latex,
    normalize_unicode,
    prepare_latex,
    validate_latex,
)


class LatexNormalizationTests(SimpleTestCase):
    def test_strips_code_fences_and_document_wrappers(self):
        source = (
            "```latex\n"
            r"\documentclass{article}\usepackage{amsmath}"
            r"\begin{document}Body text.\end{document}"
            "\n```"
        )

        self.assertEqual(normalize_latex(source), "Body text.")

    def test_removes_preamble_only_commands_and_their_arguments(self):
        source = (
            r"\title{My Title}\author{Me}\date{\today}\maketitle "
            r"\pagestyle{plain}Visible body."
        )

        self.assertEqual(normalize_latex(source), "Visible body.")

    def test_maps_common_unicode_symbols(self):
        self.assertEqual(
            normalize_unicode("x \u2264 5 \u00d7 \u03c0 \u2212 1"),
            r"x \ensuremath{\le} 5 \ensuremath{\times} \ensuremath{\pi} - 1",
        )

    def test_converts_display_dollar_delimiters(self):
        self.assertEqual(normalize_latex("$$x = 1$$"), r"\[x = 1\]")

    def test_converts_leaked_markdown_emphasis_and_headings(self):
        source = "**Problem 1:**\n\n## Concepts used\n\nSolve $x$."

        self.assertEqual(
            normalize_latex(source),
            "\\subsection*{Problem 1}\n\n\\subsection*{Concepts used}\n\nSolve $x$.",
        )

    def test_wraps_bare_math_inside_answer_markers(self):
        source = (
            "\\begin{mathllmanswer}\n"
            "\\lim_{x \\to 3} (x^2 - 2x + 1) = 4\n"
            "\\end{mathllmanswer}"
        )

        self.assertEqual(
            normalize_latex(source),
            "\\begin{mathllmanswer}\n"
            "\\[\n"
            "\\lim_{x \\to 3} (x^2 - 2x + 1) = 4\n"
            "\\]\n"
            "\\end{mathllmanswer}",
        )

    def test_wraps_bare_math_line_in_solver_body(self):
        source = "Before.\n\\lim_{x \\to 0} \\frac{\\sin x}{x} = 1\nAfter."

        self.assertEqual(
            normalize_latex(source),
            "Before.\n\\[\n\\lim_{x \\to 0} \\frac{\\sin x}{x} = 1\n\\]\nAfter.",
        )

    def test_leaves_prose_and_existing_math_untouched(self):
        source = (
            r"The value is \(x^2 = 4\)."
            "\n\n"
            r"Plain answer: c = 4"
            "\n\n"
            r"\[ y = 3 \]"
        )

        self.assertEqual(normalize_latex(source), source)


class LatexEscapingTests(SimpleTestCase):
    def test_escapes_text_specials_but_not_math(self):
        source = r"Variable_name is 40% of A&B; \(x_1\) and $y_2$ stay math."

        self.assertEqual(
            escape_latex_text_segments(source),
            r"Variable\_name is 40\% of A\&B; \(x_1\) and $y_2$ stay math.",
        )

    def test_escapes_specials_inside_text_and_heading_arguments(self):
        source = (
            r"\section*{Solving 50% of A&B}"
            r"\text{50% of A&B and x_1}"
        )

        self.assertEqual(
            escape_latex_text_segments(source),
            r"\section*{Solving 50\% of A\&B}"
            r"\text{50\% of A\&B and x\_1}",
        )

    def test_preserves_alignment_ampersands_inside_math(self):
        source = r"\begin{align*} x &= 1 \\ y &= 2 \end{align*}"

        self.assertEqual(escape_latex_text_segments(source), source)


class LatexValidationTests(SimpleTestCase):
    def codes(self, source):
        return [issue.code for issue in validate_latex(source)]

    def test_detects_unbalanced_braces(self):
        self.assertIn("unbalanced_brace", self.codes(r"Body {unclosed"))
        self.assertIn("unbalanced_brace", self.codes(r"Body closed}"))

    def test_detects_unbalanced_math_delimiters(self):
        self.assertIn("unbalanced_math", self.codes(r"Body $x = 1"))
        self.assertIn("unbalanced_math", self.codes(r"Body \(x = 1"))

    def test_detects_mismatched_and_unsupported_environments(self):
        self.assertIn(
            "unsupported_environment",
            self.codes(r"\begin{verbatim}text\end{verbatim}"),
        )
        self.assertIn(
            "mismatched_environment",
            self.codes(r"\begin{align*}x\end{equation*}"),
        )

    def test_detects_forbidden_commands(self):
        for source in (
            r"\includegraphics{x.png}",
            r"\href{https://example.com}{link}",
            r"\input{other.tex}",
            r"\label{eq:one}",
        ):
            with self.subTest(source=source):
                self.assertIn("unsupported_command", self.codes(source))

    def test_detects_unmatched_left_right(self):
        self.assertIn("unmatched_left_right", self.codes(r"\[ \left( x \]"))
        self.assertIn("unmatched_left_right", self.codes(r"\[ x \right) \]"))

    def test_detects_unsupported_unicode(self):
        self.assertIn("unsupported_unicode", self.codes("Body \u2603 snowman"))

    def test_detects_math_commands_outside_math_mode(self):
        self.assertIn(
            "bare_math",
            self.codes(r"The answer is \lim_{x \to 3} 4."),
        )

    def test_accepts_math_commands_inside_delimiters(self):
        self.assertEqual(
            self.codes(r"The answer is \(\lim_{x \to 3} x^2 = 9\)."),
            [],
        )

    def test_accepts_a_well_formed_body(self):
        source = (
            r"\section*{Solution}"
            "\n\n"
            r"\begin{align*} x &= 1 \\ y &= 2 \end{align*}"
        )

        self.assertEqual(validate_latex(source), [])


class LatexPrepareTests(SimpleTestCase):
    def test_prepare_returns_escaped_valid_latex(self):
        prepared = prepare_latex(r"The answer is 50% of A&B.")

        self.assertEqual(prepared, r"The answer is 50\% of A\&B.")

    def test_prepare_raises_a_user_facing_validation_error(self):
        with self.assertRaises(LatexValidationError) as raised:
            prepare_latex(r"\includegraphics{x.png}")

        self.assertIn("unsupported command", str(raised.exception))
        self.assertIsInstance(raised.exception.issues[0], LatexIssue)
