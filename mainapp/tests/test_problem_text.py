from django.test import SimpleTestCase

from utility_scripts.problem_text import strip_code_fences


class StripCodeFencesTests(SimpleTestCase):
    def test_removes_backtick_fence_lines_and_language_tag(self):
        text = "```latex\nSolve for x: 2x + 5 = 17\n```"

        self.assertEqual(strip_code_fences(text), "Solve for x: 2x + 5 = 17")

    def test_removes_tilde_fences(self):
        text = "~~~tex\nSolve \\(x + 1 = 3\\).\n~~~"

        self.assertEqual(strip_code_fences(text), "Solve \\(x + 1 = 3\\).")

    def test_removes_inline_fence_tokens(self):
        text = "```latex Solve for x: x + 1 = 3 ```"

        self.assertEqual(strip_code_fences(text), "Solve for x: x + 1 = 3")

    def test_preserves_inline_single_backticks(self):
        text = "Solve for `x` when x + 1 = 3."

        self.assertEqual(strip_code_fences(text), text)

    def test_removes_fences_with_windows_line_endings(self):
        text = "```latex\r\nSolve for x: 2x + 5 = 17\r\n```\r\n"

        self.assertEqual(strip_code_fences(text), "Solve for x: 2x + 5 = 17")

    def test_plain_text_is_unchanged(self):
        text = "Solve for x:\n\n2x + 5 = 17"

        self.assertEqual(strip_code_fences(text), text)
