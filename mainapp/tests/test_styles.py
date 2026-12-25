import logging
from pathlib import Path

from django.test import SimpleTestCase, override_settings


class BelowButtonsStyleSyncTests(SimpleTestCase):
    def test_belowbuttons_is_defined_in_shared_stylesheet_only(self):
        project_root = Path(__file__).resolve().parent.parent.parent
        homepage_css = (
            project_root / "mainapp" / "static" / "mainapp" / "homepage.css"
        ).read_text(encoding="utf-8")
        features_css = (
            project_root / "mainapp" / "static" / "mainapp" / "features.css"
        ).read_text(encoding="utf-8")

        self.assertNotIn(".belowbuttons {", homepage_css)
        self.assertIn(".belowbuttons {", features_css)

    def test_global_scrollbar_styles_are_defined_in_shared_stylesheet(self):
        project_root = Path(__file__).resolve().parent.parent.parent
        features_css = (
            project_root / "mainapp" / "static" / "mainapp" / "features.css"
        ).read_text(encoding="utf-8")

        self.assertIn("scrollbar-color: #8ec7c0 #252d38;", features_css)
        self.assertIn("scrollbar-width: auto;", features_css)
        self.assertIn("*::-webkit-scrollbar-thumb", features_css)

    def test_theme_control_styles_are_defined_in_shared_stylesheet(self):
        project_root = Path(__file__).resolve().parent.parent.parent
        features_css = (
            project_root / "mainapp" / "static" / "mainapp" / "features.css"
        ).read_text(encoding="utf-8")
        pages_css = (
            project_root / "mainapp" / "static" / "mainapp" / "pages.css"
        ).read_text(encoding="utf-8")

        self.assertIn(".theme-toggle {", features_css)
        self.assertNotIn(".theme-toggle {", pages_css)
        self.assertIn(".theme-option.is-selected::after", features_css)
        self.assertIn("@keyframes theme-menu-in", features_css)

    def test_themed_select_styles_are_defined_in_shared_stylesheet(self):
        project_root = Path(__file__).resolve().parent.parent.parent
        features_css = (
            project_root / "mainapp" / "static" / "mainapp" / "features.css"
        ).read_text(encoding="utf-8")
        pages_css = (
            project_root / "mainapp" / "static" / "mainapp" / "pages.css"
        ).read_text(encoding="utf-8")

        self.assertIn(".select-control {", features_css)
        self.assertIn(".select-control select {", features_css)
        self.assertIn("appearance: none;", features_css)
        self.assertNotIn(".select-control {", pages_css)

class SharedTemplateTests(SimpleTestCase):
    def test_pages_render_shared_theme_control_and_page_assets(self):
        pages = (
            ("/", "MathLLM Homepage", "homepage.css", None),
            ("/about/", "About MathLLM", "about.css", None),
            ("/llms/", "LLMs to Use", "llms.css", None),
            ("/generator/", "Problem Generator", "pages.css", None),
            ("/solver/", "Solver", "pages.css", "js/solver.js"),
        )

        for path, title, stylesheet, script in pages:
            with self.subTest(path=path):
                response = self.client.get(path)

                self.assertEqual(response.status_code, 200)
                self.assertContains(response, f"<title>{title}</title>")
                self.assertContains(response, 'id="theme-toggle"')
                self.assertContains(response, f"mainapp/{stylesheet}")
                self.assertContains(response, "mainapp/js/cancellable-requests.js")
                if script:
                    self.assertContains(response, f"mainapp/{script}")

    def test_solver_and_generator_back_buttons_cancel_pending_requests(self):
        for path in ("/solver/", "/generator/"):
            with self.subTest(path=path):
                self.assertContains(
                    self.client.get(path),
                    "data-cancel-pending-requests",
                )

    def test_solver_and_generator_selects_use_themed_wrapper(self):
        solver_content = self.client.get("/solver/").content.decode()
        generator_content = self.client.get("/generator/").content.decode()

        self.assertIn('class="select-control solver-select"', solver_content)
        self.assertIn('class="select-control generator-select"', generator_content)

    def test_solver_page_shows_workflow_steps_and_image_input(self):
        response = self.client.get("/solver/")

        self.assertContains(response, 'accept="image/*"')
        self.assertContains(response, 'id="solver-cancel"')
        for step in ("reading", "solving", "pdf"):
            with self.subTest(step=step):
                self.assertContains(response, f'data-solver-step="{step}"')

    def test_solver_page_exposes_reasoning_technique_and_guidance_controls(self):
        project_root = Path(__file__).resolve().parent.parent.parent
        response = self.client.get("/solver/")
        solver_js = (
            project_root
            / "mainapp"
            / "static"
            / "mainapp"
            / "js"
            / "solver.js"
        ).read_text(encoding="utf-8")
        features_css = (
            project_root
            / "mainapp"
            / "static"
            / "mainapp"
            / "features.css"
        ).read_text(encoding="utf-8")

        for marker in (
            'id="reasoning-output-panel"',
            'id="reasoning-output"',
            'id="technique-tracker-panel"',
            'id="technique-list"',
            'id="solver-guidance-form"',
            'id="solver-guidance-input"',
            'id="solver-guidance-submit"',
            'id="solver-guidance-hint"',
            'id="solver-guidance-count"',
            'data-guidance-url="/solver/guidance/"',
        ):
            with self.subTest(marker=marker):
                self.assertContains(response, marker)

        for marker in (
            "Ctrl+Enter",
            "guidanceInFlight",
            "Sending...",
            "updateGuidanceCount",
            "refreshGuidanceSubmit",
        ):
            with self.subTest(script_marker=marker):
                self.assertIn(marker, solver_js)

        for marker in (
            ".guidance-footer",
            ".guidance-hint",
            ".guidance-count.is-near-limit",
        ):
            with self.subTest(css_marker=marker):
                self.assertIn(marker, features_css)

        for function_name in (
            "onReasoning",
            "onTechnique",
            "onGuidance",
            "onContinuation",
            "onReasoningReplace",
            "sendGuidance",
        ):
            with self.subTest(script_marker=function_name):
                self.assertIn(function_name, solver_js)

        for css_marker in (
            ".technique-item.is-trying",
            ".technique-item.is-worked",
            ".technique-item.is-abandoned",
            ".guidance-form",
            ".reasoning-panel .reasoning-output",
        ):
            with self.subTest(css_marker=css_marker):
                self.assertIn(css_marker, features_css)

    def test_obsolete_budget_error_paths_are_removed_from_ui_and_docs(self):
        project_root = Path(__file__).resolve().parent.parent.parent
        files = (
            project_root / "mainapp" / "static" / "mainapp" / "js" / "solver.js",
            project_root / "mainapp" / "static" / "mainapp" / "js" / "generator.js",
            project_root / "README.md",
            project_root / ".env.example",
        )
        for path in files:
            content = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertNotIn("output_truncated", content)
                self.assertNotIn("reasoning_budget_exhausted", content)

    def test_primary_buttons_have_accessible_tooltips(self):
        solver_content = self.client.get("/solver/").content.decode()
        generator_content = self.client.get("/generator/").content.decode()
        for content, button_id, tooltip_id in (
            (solver_content, "solver-submit", "solver-submit-tooltip"),
            (generator_content, "generator-submit", "generator-submit-tooltip"),
            (generator_content, "result-again", "result-again-tooltip"),
        ):
            with self.subTest(button=button_id):
                self.assertIn(f'id="{button_id}"', content)
                self.assertIn('data-tooltip="', content)
                self.assertIn(f'aria-describedby="{tooltip_id}"', content)
                self.assertIn(f'id="{tooltip_id}"', content)

        features_css = (
            Path(__file__).resolve().parent.parent
            / "static"
            / "mainapp"
            / "features.css"
        ).read_text(encoding="utf-8")
        pages_css = (
            Path(__file__).resolve().parent.parent
            / "static"
            / "mainapp"
            / "pages.css"
        ).read_text(encoding="utf-8")
        self.assertIn(".button-tooltip[data-tooltip]::after", features_css)
        self.assertIn(":focus-visible::after", features_css)
        self.assertNotIn(".button-tooltip[data-tooltip]::after", pages_css)

    def test_homepage_navigation_buttons_have_hover_descriptions(self):
        homepage_content = self.client.get("/").content.decode()

        for tooltip_id, label in (
            ("homepage-solver-tooltip", "Go to Solver"),
            ("homepage-generator-tooltip", "Go to Problem Generator"),
        ):
            with self.subTest(tooltip=tooltip_id):
                self.assertIn(f'id="{tooltip_id}"', homepage_content)
                self.assertIn(f'aria-describedby="{tooltip_id}"', homepage_content)
                self.assertIn(label, homepage_content)
        self.assertIn('data-tooltip="Opens the Solver', homepage_content)
        self.assertIn(
            'data-tooltip="Opens the Problem Generator',
            homepage_content,
        )

    def test_solver_and_generator_pdf_viewers_use_shared_floating_dialog(self):
        project_root = Path(__file__).resolve().parent.parent.parent
        pages = (
            ("/solver/", "solver-view-pdf", "feature-pdf-viewer", "solver.js", "Solution PDF"),
            (
                "/generator/",
                "generator-view-pdf",
                "generator-pdf-viewer",
                "generator.js",
                "Generated problem set PDF",
            ),
        )
        viewer_js = (
            project_root
            / "mainapp"
            / "static"
            / "mainapp"
            / "js"
            / "pdf-viewer.js"
        ).read_text(encoding="utf-8")
        pages_css = (
            project_root
            / "mainapp"
            / "static"
            / "mainapp"
            / "pages.css"
        ).read_text(encoding="utf-8")
        generator_css = (
            project_root
            / "mainapp"
            / "static"
            / "mainapp"
            / "generator.css"
        ).read_text(encoding="utf-8")

        for path, button_id, iframe_id, script_name, default_title in pages:
            with self.subTest(path=path):
                content = self.client.get(path).content.decode()
                self.assertIn(f'id="{button_id}"', content)
                self.assertIn('aria-controls="pdf-viewer-dialog"', content)
                self.assertIn('aria-haspopup="dialog"', content)
                self.assertIn('aria-expanded="false"', content)
                self.assertIn('id="pdf-viewer-dialog"', content)
                self.assertIn('class="pdf-modal"', content)
                self.assertIn(f'id="{iframe_id}"', content)
                self.assertIn('class="pdf-viewer"', content)
                self.assertNotIn(f'id="{iframe_id}" class="pdf-viewer hidden"', content)
                self.assertIn(f'data-default-title="{default_title}"', content)
                self.assertEqual(content.count('<iframe'), 1)
                self.assertIn(
                    'src="/static/mainapp/js/pdf-viewer.js"',
                    content,
                )
                self.assertIn(
                    f'src="/static/mainapp/js/{script_name}"',
                    content,
                )
                self.assertLess(
                    content.index('js/pdf-viewer.js'),
                    content.index(f'js/{script_name}'),
                )

                script = (
                    project_root
                    / "mainapp"
                    / "static"
                    / "mainapp"
                    / "js"
                    / script_name
                ).read_text(encoding="utf-8")
                self.assertIn(f"getElementById('{button_id}')", script)
                self.assertIn("window.mathLlmPdfViewer.create", script)
                self.assertIn("pdfViewerController.setPdf", script)
                self.assertNotIn("scrollIntoView", script)
                self.assertNotIn("toggleSolutionPdf", script)
                self.assertNotIn("toggleGeneratedPdf", script)

        for script_marker in (
            "window.mathLlmPdfViewer",
            "showModal",
            "addEventListener('close'",
            "addEventListener('cancel'",
            "aria-expanded",
            "URL.revokeObjectURL",
        ):
            with self.subTest(script_marker=script_marker):
                self.assertIn(script_marker, viewer_js)

        for css_marker in (
            ".pdf-modal {",
            ".pdf-modal::backdrop",
            ".pdf-modal-panel",
            ".pdf-modal-loading",
            "@media (max-width: 640px)",
            "html.pdf-viewer-open",
        ):
            with self.subTest(css_marker=css_marker):
                self.assertIn(css_marker, pages_css)

        self.assertNotIn("#generator-pdf-viewer", generator_css)

    def test_generator_page_has_filtering_selection_and_result_controls(self):
        response = self.client.get("/generator/")
        content = response.content.decode()

        for marker in (
            'id="concept-search"',
            'id="concept-count"',
            'id="concept-clear"',
            'id="concept-limit-message"',
            'id="generator-cancel"',
            'id="result-actions"',
            'id="result-copy"',
            'id="result-download"',
            'id="result-edit"',
            'id="result-again"',
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, content)

        # Generation streams into one result surface instead of a duplicate log.
        self.assertEqual(content.count('id="result-text"'), 1)
        self.assertNotIn('id="generator-output"', content)
        self.assertNotIn('id="feature-loading-screen"', content)

    @override_settings(
        OLLAMA_VISION_MODEL="vision-test:1b",
        OLLAMA_TEXT_MODEL="text-test:2b",
        OLLAMA_GENERATOR_MODEL="generator-test:3b",
    )
    def test_llms_page_lists_the_configured_models(self):
        response = self.client.get("/llms/")

        self.assertContains(response, "vision-test:1b")
        self.assertContains(response, "text-test:2b")
        self.assertContains(response, "generator-test:3b")
        self.assertContains(response, "OLLAMA_GENERATOR_MODEL")

class DevelopmentLoggingTests(SimpleTestCase):
    def test_development_formatter_colors_logs_by_severity(self):
        from mathllm.settings import ColoredFormatter

        formatter = ColoredFormatter("%(levelname)s %(message)s")
        record = logging.LogRecord("test", logging.ERROR, "", 0, "Failed", (), None)

        self.assertEqual(formatter.format(record), "\033[31mERROR Failed\033[0m")

    def test_homepage_view_logs_which_page_is_rendered(self):
        with self.assertLogs("mainapp.views", level="INFO") as captured:
            response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("page.homepage.render method=GET", captured.output[0])
