import json
import os
import shutil
import tempfile
from datetime import timedelta
from unittest.mock import patch

import django

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from mainapp.history_service import purge_expired_history
from mainapp.models import HistoryEntry


class HistoryFeatureTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.media_root = tempfile.mkdtemp(prefix="mathllm-history-test-")
        cls.override = override_settings(MEDIA_ROOT=cls.media_root)
        cls.override.enable()

    @classmethod
    def tearDownClass(cls):
        cls.override.disable()
        shutil.rmtree(cls.media_root, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.user = User.objects.create_user("history-user", password="test-password")
        self.client = Client()
        self.client.force_login(self.user)

    def test_anonymous_cannot_save_graph_or_view_history(self):
        anonymous = Client()
        self.assertEqual(anonymous.get(reverse("history")).status_code, 302)
        response = anonymous.post(
            reverse("graph_save"),
            json.dumps(
                {
                    "spec": {
                        "expressions": [{"latex": "y = x", "expression": "x"}],
                        "xMin": -10,
                        "xMax": 10,
                        "yMin": -10,
                        "yMax": 10,
                        "parameter": {"name": "a", "min": -5, "max": 5, "value": 0},
                    }
                }
            ),
            content_type="application/json",
        )
        self.assertIn(response.status_code, (302, 403))

    def test_solver_save_resume_data_and_pdf(self):
        payload = {
            "entry_id": "",
            "run_id": "",
            "content": "x = 1",
            "reasoning": "reason",
            "inputs": {
                "problem": "Solve x=1",
                "branch": "Algebra",
                "techniques": [],
                "additional_technique": "",
                "source": "text",
            },
            "metadata": {"started_at": "2026-12-27T00:00:00Z", "deep_reasoning": True},
            "complete": False,
        }
        response = self.client.post(reverse("solver_save"), json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        entry_id = response.json()["entry_id"]
        entry = HistoryEntry.objects.get(pk=entry_id)
        self.assertEqual(entry.status, HistoryEntry.Status.IN_PROGRESS)
        self.assertEqual(self.client.get(reverse("history_pdf", args=[entry_id])).status_code, 409)

        resume = self.client.get(reverse("history_resume_data", args=[entry_id]))
        self.assertEqual(resume.status_code, 200)
        self.assertEqual(resume.json()["content"], "x = 1")
        self.assertEqual(resume.json()["reasoning"], "reason")
        self.assertTrue(resume.json()["metadata"]["deep_reasoning"])

        final = dict(payload)
        final["entry_id"] = entry_id
        final["content"] = "x = 1\ncomplete"
        final["reasoning"] = ""
        final["complete"] = True
        finalize = self.client.post(reverse("solver_save"), json.dumps(final), content_type="application/json")
        self.assertEqual(finalize.status_code, 200)
        entry.refresh_from_db()
        self.assertEqual(entry.status, HistoryEntry.Status.COMPLETE)
        self.assertIsNone(entry.checkpoint)
        self.assertEqual(self.client.get(reverse("history")).status_code, 200)
        self.assertEqual(self.client.get(reverse("history_detail", args=[entry_id])).status_code, 200)

        pdf = self.client.get(reverse("history_pdf", args=[entry_id]))
        self.assertEqual(pdf.status_code, 200)
        self.assertIn("attachment", pdf.headers.get("Content-Disposition", ""))

    def test_generator_save_and_resume_data(self):
        payload = {
            "entry_id": "",
            "run_id": "",
            "completed_parts": ["Problem 1\nSolve x = 1", "Problem 2\nSolve y = 2"],
            "next_batch": 2,
            "batch_size": 2,
            "inputs": {
                "concepts": ["Algebra"],
                "style": "exam",
                "difficulty": "medium",
                "count": 4,
                "include_solutions": True,
            },
            "metadata": {"deep_reasoning": True},
            "complete": False,
        }
        response = self.client.post(reverse("generator_save"), json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 200)
        entry_id = response.json()["entry_id"]
        resume = self.client.get(reverse("history_resume_data", args=[entry_id]))
        self.assertEqual(resume.status_code, 200)
        data = resume.json()
        self.assertEqual(data["completed_parts"], payload["completed_parts"])
        self.assertEqual(data["next_batch"], 2)
        self.assertTrue(data["metadata"]["deep_reasoning"])

        final = dict(payload)
        final["entry_id"] = entry_id
        final["metadata"] = {"started_at": "2026-12-27T00:00:00Z"}
        final["complete"] = True
        final["next_batch"] = 4
        finalize = self.client.post(reverse("generator_save"), json.dumps(final), content_type="application/json")
        self.assertEqual(finalize.status_code, 200)
        entry = HistoryEntry.objects.get(pk=entry_id)
        self.assertEqual(entry.status, HistoryEntry.Status.COMPLETE)
        pdf = self.client.get(reverse("history_pdf", args=[entry_id]))
        self.assertEqual(pdf.status_code, 200)
        self.assertIn("attachment", pdf.headers.get("Content-Disposition", ""))

    def test_graph_rejects_unknown_parameter(self):
        spec = {
            "expressions": [{"latex": "y = b*x", "expression": "b*x"}],
            "xMin": -10,
            "xMax": 10,
            "yMin": -5,
            "yMax": 5,
            "parameter": {"name": "a", "min": -5, "max": 5, "value": 0},
        }
        response = self.client.post(reverse("graph_save"), json.dumps({"spec": spec}), content_type="application/json")
        self.assertEqual(response.status_code, 400)

    def test_resume_endpoints_start(self):
        solver = self.client.post(
            reverse("solver_save"),
            json.dumps(
                {
                    "entry_id": "",
                    "run_id": "",
                    "content": "partial",
                    "reasoning": "reason",
                    "inputs": {"problem": "Solve x=1", "branch": "Algebra", "techniques": [], "additional_technique": "", "source": "text"},
                    "metadata": {},
                    "complete": False,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(solver.status_code, 200)
        solver_response = self.client.post(reverse("solver_resume"), {"entry_id": solver.json()["entry_id"]})
        self.assertEqual(solver_response.status_code, 200)
        self.assertTrue(solver_response["Content-Type"].startswith("text/event-stream"))

        generator = self.client.post(
            reverse("generator_save"),
            json.dumps(
                {
                    "entry_id": "",
                    "run_id": "",
                    "completed_parts": ["Problem 1"],
                    "next_batch": 1,
                    "batch_size": 2,
                    "inputs": {
                        "concepts": ["Linear equations"],
                        "style": "mixed",
                        "difficulty": "medium",
                        "count": 2,
                        "include_solutions": True,
                    },
                    "metadata": {},
                    "complete": False,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(generator.status_code, 200)
        generator_response = self.client.post(
            reverse("generator_resume"), {"entry_id": generator.json()["entry_id"]}
        )
        self.assertEqual(generator_response.status_code, 200)
        self.assertTrue(generator_response["Content-Type"].startswith("text/event-stream"))

    def test_resume_solver_uses_stored_deep_reasoning(self):
        save = self.client.post(
            reverse("solver_save"),
            json.dumps(
                {
                    "entry_id": "",
                    "run_id": "",
                    "content": "partial",
                    "reasoning": "reason",
                    "inputs": {
                        "problem": "Solve x=1",
                        "branch": "Algebra",
                        "techniques": [],
                        "additional_technique": "",
                        "source": "text",
                    },
                    "metadata": {"deep_reasoning": True},
                    "complete": False,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(save.status_code, 200)
        entry_id = save.json()["entry_id"]

        with patch(
            "mainapp.resume_views.solve_events",
            return_value=iter([]),
        ) as solve_mock:
            response = self.client.post(
                reverse("solver_resume"),
                {"entry_id": entry_id},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(solve_mock.call_args.kwargs["deep_reasoning"])

    def test_resume_generator_uses_stored_deep_reasoning(self):
        save = self.client.post(
            reverse("generator_save"),
            json.dumps(
                {
                    "entry_id": "",
                    "run_id": "",
                    "completed_parts": ["Problem 1"],
                    "next_batch": 1,
                    "batch_size": 2,
                    "inputs": {
                        "concepts": ["Linear equations"],
                        "style": "mixed",
                        "difficulty": "medium",
                        "count": 2,
                        "include_solutions": True,
                    },
                    "metadata": {"deep_reasoning": True},
                    "complete": False,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(save.status_code, 200)
        entry_id = save.json()["entry_id"]

        with patch(
            "mainapp.resume_views.generate_events",
            return_value=iter([]),
        ) as generate_mock:
            response = self.client.post(
                reverse("generator_resume"),
                {"entry_id": entry_id},
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(generate_mock.call_args.args[0].deep_reasoning)

    def test_delete_history_entry(self):
        entry = HistoryEntry.objects.create(
            user=self.user,
            kind=HistoryEntry.Kind.SOLVER,
            status=HistoryEntry.Status.COMPLETE,
            title="Delete me",
            payload={"inputs": {}, "content": "x", "metadata": {}},
        )
        response = self.client.post(reverse("history_delete", args=[entry.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(HistoryEntry.objects.filter(pk=entry.pk).exists())

    def test_clear_history_requires_post_and_keeps_other_users(self):
        other = User.objects.create_user("other-user", password="test-password")
        HistoryEntry.objects.create(
            user=self.user,
            kind=HistoryEntry.Kind.SOLVER,
            status=HistoryEntry.Status.COMPLETE,
            title="Mine",
            payload={"inputs": {}, "content": "x", "metadata": {}},
        )
        other_entry = HistoryEntry.objects.create(
            user=other,
            kind=HistoryEntry.Kind.SOLVER,
            status=HistoryEntry.Status.COMPLETE,
            title="Theirs",
            payload={"inputs": {}, "content": "y", "metadata": {}},
        )
        self.assertEqual(self.client.get(reverse("history_clear")).status_code, 405)
        self.assertEqual(Client().post(reverse("history_clear")).status_code, 302)
        self.assertTrue(HistoryEntry.objects.filter(user=self.user).exists())

        response = self.client.post(reverse("history_clear"))
        self.assertRedirects(response, reverse("history"))
        self.assertFalse(HistoryEntry.objects.filter(user=self.user).exists())
        self.assertTrue(HistoryEntry.objects.filter(pk=other_entry.pk).exists())

    def test_graph_detail_shows_preview_and_saved_timestamps(self):
        spec = {
            "expressions": [{"latex": "y = x^2 - 4", "expression": "x^2 - 4"}],
            "xMin": -10,
            "xMax": 10,
            "yMin": -5,
            "yMax": 5,
            "parameter": {"name": "a", "min": -5, "max": 5, "value": 0},
        }
        save = self.client.post(reverse("graph_save"), json.dumps({"spec": spec}), content_type="application/json")
        self.assertEqual(save.status_code, 200)
        entry = HistoryEntry.objects.get(pk=save.json()["entry_id"])
        self.assertIsNotNone(entry.last_saved_at)
        self.assertIsNotNone(entry.completed_at)
        detail = self.client.get(reverse("history_detail", args=[entry.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "graph-preview-path")
        self.assertContains(detail, "Open in calculator")
        self.assertNotContains(detail, "Download PDF")
        self.assertContains(detail, "Last saved")

    def test_graph_save_and_load(self):
        spec = {
            "expressions": [{"latex": "y = x^2 - 4", "expression": "x^2 - 4"}],
            "xMin": -10,
            "xMax": 10,
            "yMin": -5,
            "yMax": 5,
            "parameter": {"name": "a", "min": -5, "max": 5, "value": 0},
        }
        save = self.client.post(reverse("graph_save"), json.dumps({"spec": spec}), content_type="application/json")
        self.assertEqual(save.status_code, 200)
        graph_page = self.client.get(reverse("graph"))
        self.assertEqual(graph_page.status_code, 200)
        self.assertContains(graph_page, "How animation works")
        self.assertContains(graph_page, "Animate sweeps the parameter")
        entry_id = save.json()["entry_id"]
        loaded = self.client.get(reverse("graph_load", args=[entry_id]))
        self.assertEqual(loaded.status_code, 200)
        self.assertEqual(loaded.json()["spec"]["expressions"][0]["expression"], "x^2 - 4")
        self.assertEqual(self.client.get(reverse("history_detail", args=[entry_id])).status_code, 200)
        self.assertEqual(self.client.get(reverse("history_pdf", args=[entry_id])).status_code, 400)

    def test_purge_expired_history(self):
        entry = HistoryEntry.objects.create(
            user=self.user,
            kind=HistoryEntry.Kind.SOLVER,
            status=HistoryEntry.Status.COMPLETE,
            title="Old",
            payload={"inputs": {}, "content": "x", "metadata": {}},
        )
        HistoryEntry.objects.filter(pk=entry.pk).update(
            created_at=timezone.now() - timedelta(days=31)
        )
        self.assertEqual(purge_expired_history(30), 1)
        self.assertFalse(HistoryEntry.objects.filter(pk=entry.pk).exists())