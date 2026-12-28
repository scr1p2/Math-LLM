"""Tests for live solver controls and technique-marker parsing."""

from django.test import SimpleTestCase
from django.urls import reverse

from utility_scripts.llm.control import (
    MAX_FEEDBACK_LENGTH,
    RunController,
    clear_runs,
    get_run,
    register_run,
    unregister_run,
)
from utility_scripts.llm.technique_trace import (
    TechniqueMarkerParser,
    derive_techniques_used,
    strip_technique_markers,
)


class RunControllerTests(SimpleTestCase):
    def tearDown(self):
        clear_runs()

    def test_submit_normalizes_guidance_and_drains_the_queue(self):
        controller = RunController()

        self.assertTrue(controller.submit("  use   substitution \n first "))
        self.assertTrue(controller.has_guidance())
        self.assertEqual(controller.pending_count(), 1)
        self.assertEqual(
            controller.take_guidance(),
            ["use substitution first"],
        )
        self.assertFalse(controller.has_guidance())
        self.assertEqual(controller.take_guidance(), [])

    def test_submit_rejects_empty_long_and_full_queues(self):
        controller = RunController(max_feedback=1)

        self.assertFalse(controller.submit("   "))
        self.assertFalse(controller.submit("x" * (MAX_FEEDBACK_LENGTH + 1)))
        self.assertTrue(controller.submit("first"))
        self.assertFalse(controller.submit("second"))

    def test_close_rejects_further_guidance_and_cancel_sets_events(self):
        controller = RunController()

        controller.cancel()
        self.assertTrue(controller.cancellation_event.is_set())
        self.assertTrue(controller.steer_event.is_set())

        controller.close()
        self.assertTrue(controller.is_closed())
        self.assertFalse(controller.submit("late guidance"))

    def test_registry_tracks_and_releases_live_runs(self):
        controller = RunController()
        register_run(controller)

        self.assertIs(get_run(controller.run_id), controller)
        self.assertIsNone(get_run(""))
        self.assertIsNone(get_run("missing-run-id"))

        unregister_run(controller.run_id)
        self.assertIsNone(get_run(controller.run_id))

    def test_cancel_run_endpoint_cancels_registered_run(self):
        controller = RunController()
        register_run(controller)
        try:
            response = self.client.post(
                reverse("cancel_run"),
                {"run_id": controller.run_id},
            )
        finally:
            unregister_run(controller.run_id)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertTrue(controller.cancellation_event.is_set())

    def test_registry_caps_active_runs(self):
        controllers = [RunController() for _ in range(51)]
        for controller in controllers:
            register_run(controller)

        self.assertIsNone(get_run(controllers[0].run_id))
        self.assertIs(get_run(controllers[-1].run_id), controllers[-1])


class TechniqueMarkerParserTests(SimpleTestCase):
    def test_split_marker_becomes_canonical_technique_update(self):
        parser = TechniqueMarkerParser(("Factoring", "Substitution"))

        first = parser.feed("I will try [[MATHLLM-TECH")
        second = parser.feed("NIQUE:factor")
        third = parser.feed("ing|WORKED|roots found]] and check.")
        final = parser.flush()

        text = "".join(
            value
            for pieces in (first, second, third, final)
            for kind, value in pieces
            if kind == "text"
        )
        techniques = [
            value
            for pieces in (first, second, third, final)
            for kind, value in pieces
            if kind == "technique"
        ]
        self.assertEqual(text, "I will try  and check.")
        self.assertEqual(len(techniques), 1)
        update = techniques[0]
        self.assertEqual(update.name, "Factoring")
        self.assertEqual(update.state, "worked")
        self.assertEqual(update.note, "roots found")
        self.assertTrue(update.known)
        self.assertEqual(
            update.as_payload(),
            {
                "name": "Factoring",
                "state": "worked",
                "note": "roots found",
                "source": "model",
            },
        )

    def test_state_aliases_and_unknown_techniques_are_supported(self):
        parser = TechniqueMarkerParser(("Factoring",))

        pieces = parser.feed(
            "[[MATHLLM-TECHNIQUE:Factoring|failed|messy]]"
            "[[MATHLLM-TECHNIQUE:Secret Trick|success]]"
        )

        updates = [value for kind, value in pieces if kind == "technique"]
        self.assertEqual(
            [(update.name, update.state, update.known) for update in updates],
            [
                ("Factoring", "abandoned", True),
                ("Secret Trick", "worked", False),
            ],
        )
        self.assertFalse(updates[1].as_payload().get("known", True))

    def test_malformed_marker_is_removed_without_hiding_following_text(self):
        parser = TechniqueMarkerParser(("Factoring",))

        pieces = parser.feed(
            "before [[MATHLLM-TECHNIQUE:Factoring|maybe|bad]] after"
        )

        self.assertEqual(
            [value for kind, value in pieces if kind == "text"],
            ["before ", " after"],
        )
        self.assertEqual(
            [value for kind, value in pieces if kind == "technique"],
            [],
        )

    def test_flush_drops_a_dangling_partial_marker_prefix(self):
        parser = TechniqueMarkerParser()

        self.assertEqual(parser.feed("text [[MATHLLM-TECH"), [("text", "text ")])
        self.assertEqual(parser.flush(), [])

    def test_flush_drops_an_unterminated_full_marker(self):
        parser = TechniqueMarkerParser()

        pieces = parser.feed(
            "before [[MATHLLM-TECHNIQUE:Factoring|trying|never closed"
        )

        self.assertEqual(pieces, [("text", "before ")])
        self.assertEqual(parser.flush(), [])

    def test_strip_technique_markers_keeps_surrounding_text(self):
        raw = (
            "Step one [[MATHLLM-TECHNIQUE:Factoring|trying|x]] then "
            "[[MATHLLM-TECHNIQUE:Factoring|worked|y]] step two"
        )

        self.assertEqual(strip_technique_markers(raw), "Step one  then  step two")
        self.assertEqual(strip_technique_markers("plain text"), "plain text")

    def test_derive_techniques_used_matches_taxonomy_case_insensitively(self):
        found = derive_techniques_used(
            "Then use factoring and the quadratic formula to finish.",
            ("Factoring", "Substitution", "Quadratic formula"),
        )

        self.assertEqual(found, ["Factoring", "Quadratic formula"])
        self.assertEqual(derive_techniques_used("", ("Factoring",)), [])
