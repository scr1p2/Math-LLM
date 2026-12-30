"""Model-role profiles.

A role describes *what* a model is used for, not how a specific provider works.
Views and pipelines ask for a role instead of importing model constants directly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.conf import settings

from utility_scripts.llm.providers.base import ChatProvider
from utility_scripts.llm.providers.ollama import OllamaProvider


@dataclass(frozen=True)
class RoleConfig:
    """Configuration for one model-backed workflow role."""

    name: str
    model: str
    options: dict[str, Any] = field(default_factory=dict)
    think: bool | None = None
    prompt_name: str = ""
    require_sentinel: bool = True
    validate_latex: bool = True
    store_result: bool = True
    batch_size: int = 1
    max_attempts: int = 2
    retry_multiplier: int = 2
    provider_name: str = "ollama"
    announce_writing: bool = True

    @property
    def num_predict(self) -> int | None:
        value = self.options.get("num_predict")
        return int(value) if isinstance(value, (int, float)) else None

    @property
    def num_ctx(self) -> int | None:
        value = self.options.get("num_ctx")
        return int(value) if isinstance(value, (int, float)) else None


DEEP_REASONING_NUM_CTX = 65536
DEEP_REASONING_OUTPUT_MULTIPLIER = 4


def options_with_deep_reasoning(
    role: RoleConfig,
    deep_reasoning: bool,
) -> dict[str, Any]:
    options = dict(role.options)
    if deep_reasoning:
        options["num_ctx"] = DEEP_REASONING_NUM_CTX
        current_predict = options.get("num_predict")
        if isinstance(current_predict, (int, float)) and not isinstance(
            current_predict, bool
        ):
            options["num_predict"] = (
                int(current_predict) * DEEP_REASONING_OUTPUT_MULTIPLIER
            )
    return options


def _max_attempts() -> int:
    return max(1, int(getattr(settings, "OLLAMA_GENERATION_MAX_ATTEMPTS", 2)))


def role_config(role_name: str) -> RoleConfig:
    """Return a fresh role profile so settings overrides apply immediately."""
    if role_name == "solver":
        return RoleConfig(
            name="solver",
            model=settings.OLLAMA_TEXT_MODEL,
            options=dict(settings.OLLAMA_TEXT_OPTIONS),
            think=getattr(settings, "OLLAMA_TEXT_THINK", False),
            prompt_name="solver",
            require_sentinel=True,
            validate_latex=True,
            store_result=True,
            max_attempts=_max_attempts(),
        )
    if role_name == "generator":
        return RoleConfig(
            name="generator",
            model=settings.OLLAMA_GENERATOR_MODEL,
            options=dict(settings.OLLAMA_GENERATOR_OPTIONS),
            think=settings.OLLAMA_GENERATOR_THINK,
            prompt_name="generator",
            require_sentinel=True,
            validate_latex=True,
            store_result=True,
            batch_size=max(1, int(getattr(settings, "OLLAMA_GENERATOR_BATCH_SIZE", 2))),
            max_attempts=_max_attempts(),
        )
    if role_name == "validator":
        return RoleConfig(
            name="validator",
            model=getattr(settings, "OLLAMA_VALIDATOR_MODEL", settings.OLLAMA_TEXT_MODEL),
            options=dict(getattr(settings, "OLLAMA_VALIDATOR_OPTIONS", {}) or {}),
            think=False,
            require_sentinel=False,
            validate_latex=False,
            store_result=False,
            max_attempts=1,
        )
    if role_name == "vision":
        return RoleConfig(
            name="vision",
            model=settings.OLLAMA_VISION_MODEL,
            options=dict(settings.OLLAMA_VISION_OPTIONS),
            think=None,
            require_sentinel=False,
            validate_latex=False,
            store_result=False,
            max_attempts=1,
            announce_writing=False,
        )
    raise KeyError(f"Unknown model role: {role_name}")


def get_provider(name: str = "ollama") -> ChatProvider:
    """Resolve a provider name to an adapter instance."""
    if name == "ollama":
        return OllamaProvider()
    raise KeyError(f"Unknown chat provider: {name}")


def role_model(role_name: str) -> str:
    """Convenience helper for views that only need the configured model name."""
    return role_config(role_name).model
