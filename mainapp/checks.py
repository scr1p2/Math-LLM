"""Django system checks for model configuration."""

from __future__ import annotations

from django.core.checks import Warning, register

from utility_scripts.llm.roles import role_config


@register()
def generation_budget_check(app_configs, **kwargs):
    """Warn when a role asks for more output tokens than its context window."""
    messages = []
    for role_name in ("solver", "generator", "validator"):
        try:
            role = role_config(role_name)
        except Exception:  # pragma: no cover - configuration import failure
            continue
        num_predict = role.num_predict
        num_ctx = role.num_ctx
        if num_predict is not None and num_ctx is not None and num_predict > num_ctx:
            messages.append(
                Warning(
                    f"{role_name} asks for more output tokens than its context window.",
                    hint=(
                        f"Set OLLAMA_{role_name.upper()}_NUM_CTX above "
                        f"OLLAMA_{role_name.upper()}_NUM_PREDICT."
                    ),
                    id="mainapp.W002",
                )
            )
    return messages
