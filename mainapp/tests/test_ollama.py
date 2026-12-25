from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
import ollama
from django.test import SimpleTestCase, override_settings

from utility_scripts.ollama import audit_models, chat_once, create_client, explain_ollama_error


class OllamaServiceTests(SimpleTestCase):
    def test_missing_model_error_suggests_pull(self):
        error = ollama.ResponseError("model 'deepseek-r1:8b' not found", 404)

        message = explain_ollama_error(error, "deepseek-r1:8b")

        self.assertIn("ollama pull deepseek-r1:8b", message)

    def test_connection_error_is_actionable(self):
        message = explain_ollama_error(httpx.ConnectError("refused"), "deepseek-r1:8b")

        self.assertIn("Ollama", message)
        self.assertIn("OLLAMA_HOST", message)

    def test_timeout_error_mentions_model_loading(self):
        message = explain_ollama_error(httpx.ReadTimeout("slow"), "deepseek-r1:8b")

        self.assertIn("loading the model", message)
        self.assertIn("timeout", message)

    @override_settings(OLLAMA_STREAM_IDLE_TIMEOUT_SECONDS=0)
    def test_default_stream_read_timeout_is_unlimited(self):
        client = create_client()

        self.assertIsNone(client._client.timeout.read)
        self.assertEqual(client._client.timeout.connect, 10)
        client.close()

    @override_settings(OLLAMA_STREAM_IDLE_TIMEOUT_SECONDS=240)
    def test_positive_stream_read_timeout_is_applied(self):
        client = create_client()

        self.assertEqual(client._client.timeout.read, 240)
        client.close()

    @override_settings(OLLAMA_CONNECT_TIMEOUT_SECONDS=10)
    def test_create_client_accepts_a_dedicated_read_timeout(self):
        client = create_client(read_timeout=300)

        self.assertEqual(client._client.timeout.read, 300)
        client.close()

    def test_chat_once_uses_a_caller_supplied_client(self):
        chat = Mock(
            return_value=SimpleNamespace(
                message=SimpleNamespace(content='{"is_math_problem": true}')
            )
        )
        client = SimpleNamespace(chat=chat)

        with patch("utility_scripts.ollama.get_client") as shared_client:
            content = chat_once(
                model="validator-model",
                messages=[{"role": "user", "content": "classify"}],
                client=client,
            )

        self.assertEqual(content, '{"is_math_problem": true}')
        shared_client.assert_not_called()
        chat.assert_called_once()

    def test_out_of_memory_error_is_actionable(self):
        error = ollama.ResponseError("model requires more system memory", 500)

        message = explain_ollama_error(error, "deepseek-r1:8b")

        self.assertIn("out of memory", message)

    def test_image_capability_error_points_at_vision_model(self):
        error = ollama.ResponseError("image input is not supported", 400)

        message = explain_ollama_error(error, "qwen:latest")

        self.assertIn("OLLAMA_VISION_MODEL", message)

    def test_audit_models_reports_missing_models(self):
        client = Mock()
        client.list.return_value = SimpleNamespace(
            models=[SimpleNamespace(model="other-model:latest")]
        )

        with override_settings(
            OLLAMA_VISION_MODEL="qwen2.5vl:7b",
            OLLAMA_TEXT_MODEL="deepseek-r1:8b",
        ):
            problems = audit_models(client)

        self.assertEqual(len(problems), 2)
        self.assertTrue(all("ollama pull" in problem for problem in problems))

    def test_audit_models_reports_missing_vision_capability(self):
        client = Mock()
        client.list.return_value = SimpleNamespace(
            models=[
                SimpleNamespace(model="qwen:latest"),
                SimpleNamespace(model="text-model:latest"),
            ]
        )
        client.show.return_value = SimpleNamespace(capabilities=["completion"])

        with override_settings(
            OLLAMA_VISION_MODEL="qwen:latest",
            OLLAMA_TEXT_MODEL="text-model:latest",
        ):
            problems = audit_models(client)

        self.assertEqual(len(problems), 1)
        self.assertIn("vision", problems[0])

    def test_audit_models_accepts_configured_models(self):
        client = Mock()
        client.list.return_value = SimpleNamespace(
            models=[
                SimpleNamespace(model="qwen2.5vl:7b"),
                SimpleNamespace(model="deepseek-r1:8b"),
            ]
        )
        client.show.return_value = SimpleNamespace(
            capabilities=["completion", "vision"]
        )

        with override_settings(
            OLLAMA_VISION_MODEL="qwen2.5vl:7b",
            OLLAMA_TEXT_MODEL="deepseek-r1:8b",
        ):
            self.assertEqual(audit_models(client), [])
