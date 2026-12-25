from datetime import datetime

from django.test import SimpleTestCase
from django.utils import timezone

from utility_scripts.filenames import (
    DocumentMetadata,
    build_document_filename,
    content_disposition,
    sanitize_download_filename,
    slugify,
    with_extension,
)


class FilenameSlugTests(SimpleTestCase):
    def test_slugify_produces_lowercase_ascii_hyphens(self):
        self.assertEqual(slugify("Linear Equations & Inequalities!"), "linear-equations-and-inequalities")
        self.assertEqual(slugify("  --Ratio & Proportion--  "), "ratio-and-proportion")
        self.assertEqual(slugify("Caf\u00e9 r\u00e9sum\u00e9"), "cafe-resume")

    def test_sanitize_removes_path_and_header_injection(self):
        self.assertEqual(
            sanitize_download_filename('..\\evil"\r\nName.pdf'),
            "evilName.pdf",
        )


class DocumentFilenameTests(SimpleTestCase):
    def fixed_time(self):
        return timezone.make_aware(datetime(2026, 12, 11, 11, 30, 45))

    def test_solver_name_includes_branch_techniques_and_source(self):
        filename = build_document_filename(
            DocumentMetadata(
                kind="solver",
                source="text",
                branch="Algebra",
                techniques=("Factoring", "Substitution", "Completing the Square"),
                created_at=self.fixed_time(),
            )
        )

        self.assertEqual(
            filename,
            "mathllm-solver-algebra-factoring-substitution-1-more-typed-20261211-113045.pdf",
        )

    def test_generator_name_includes_concepts_style_difficulty_and_count(self):
        filename = build_document_filename(
            DocumentMetadata(
                kind="generator",
                concepts=("Linear Equations", "Inequalities"),
                style="mixed",
                difficulty="hard",
                count=5,
                include_solutions=True,
                created_at=self.fixed_time(),
            )
        )

        self.assertEqual(
            filename,
            "mathllm-generator-linear-equations-2-concepts-mixed-hard-5-problems-solutions-20261211-113045.pdf",
        )

    def test_custom_label_replaces_automatic_description(self):
        filename = build_document_filename(
            DocumentMetadata(
                kind="solver",
                branch="Algebra",
                custom_name="My  Final / Answer",
                created_at=self.fixed_time(),
            )
        )

        self.assertEqual(
            filename,
            "mathllm-solver-my-final-answer-20261211-113045.pdf",
        )

    def test_long_names_are_truncated_with_a_hash(self):
        filename = build_document_filename(
            DocumentMetadata(
                kind="generator",
                concepts=("A" * 200 + "Concept",),
                style="competition",
                difficulty="hard",
                count=10,
                created_at=self.fixed_time(),
            )
        )

        self.assertLessEqual(len(filename), 120)
        self.assertRegex(filename, r"-[0-9a-f]{8}.*-\d{8}-\d{6}\.pdf$")

    def test_extension_can_be_switched_for_the_latex_fallback(self):
        filename = "mathllm-generator-algebra-20261211-113045.pdf"

        self.assertEqual(
            with_extension(filename, "tex"),
            "mathllm-generator-algebra-20261211-113045.tex",
        )


class ContentDispositionTests(SimpleTestCase):
    def test_header_contains_both_filename_forms(self):
        header = content_disposition(
            'mathllm-solver-algebra-20261211-113045.pdf',
            disposition="inline",
        )

        self.assertTrue(header.startswith('inline; filename="mathllm-solver-algebra'))
        self.assertIn("filename*=UTF-8''mathllm-solver-algebra", header)
        self.assertNotIn("\r", header)
        self.assertNotIn("\n", header)

    def test_header_cannot_be_injected_with_quotes_or_newlines(self):
        header = content_disposition('evil"\r\nContent-Type: text/html')

        self.assertEqual(header.count('"'), 2)
        self.assertNotIn("\r", header)
        self.assertNotIn("\n", header)
