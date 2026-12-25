"""Verify the configured Ollama service and models."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from utility_scripts.llm.providers.base import ChatRequest
from utility_scripts.llm.roles import get_provider, role_model
from utility_scripts.llm.types import (
    Completed,
    ReasoningDelta,
    TextDelta,
)
from utility_scripts.ollama import (
    audit_models,
    create_client,
    explain_ollama_error,
)


class Command(BaseCommand):
    help = "Check Ollama connectivity, installed models, and vision capability."

    def add_arguments(self, parser):
        parser.add_argument(
            "--probe",
            action="store_true",
            help=(
                "Stream a tiny prompt and report whether the solver model emits "
                "reasoning separately from final-answer content."
            ),
        )

    def handle(self, *args, **options):
        timeout = max(1, settings.OLLAMA_REQUEST_TIMEOUT_SECONDS)
        with create_client(timeout=timeout) as client:
            try:
                problems = audit_models(client)
            except Exception as exc:
                message = explain_ollama_error(exc, settings.OLLAMA_TEXT_MODEL)
                raise CommandError(message) from exc

        if problems:
            for problem in problems:
                self.stderr.write(self.style.ERROR(f"- {problem}"))
            raise CommandError("Ollama model check failed.")

        self.stdout.write(
            self.style.SUCCESS(
                "Ollama is reachable and the configured models are installed."
            )
        )

        if options["probe"]:
            for role_name in ("solver", "generator"):
                self._probe(role_name)

    def _probe(self, role_name: str) -> None:
        """Stream a tiny request to show whether thinking is emitted."""
        model = role_model(role_name)
        request = ChatRequest(
            model=model,
            messages=[
                {
                    "role": "user",
                    "content": "Reply with exactly: READY",
                }
            ],
            options={"num_predict": 64, "num_ctx": 4096},
            think=True,
        )
        reasoning_chars = 0
        content_chars = 0
        finish_reason = "unknown"
        try:
            for event in get_provider("ollama").stream(request):
                if isinstance(event, ReasoningDelta):
                    reasoning_chars += len(event.text)
                elif isinstance(event, TextDelta):
                    content_chars += len(event.text)
                elif isinstance(event, Completed):
                    finish_reason = event.reason
        except Exception as exc:
            raise CommandError(explain_ollama_error(exc, model)) from exc

        self.stdout.write(
            f"Probe role={role_name} model={model} "
            f"finish_reason={finish_reason} "
            f"reasoning_chars={reasoning_chars} content_chars={content_chars}"
        )
        if reasoning_chars and not content_chars:
            self.stderr.write(
                self.style.WARNING(
                    f"{role_name} emitted reasoning but no final answer. Increase "
                    "its output budget or use a non-reasoning model for this role."
                )
            )
