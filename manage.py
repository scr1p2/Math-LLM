#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import logging
import os
import sys
import time

logger = logging.getLogger("manage")

SKIP_OLLAMA_FLAG = "--skip-ollama-check"


def _wait_for_ollama() -> None:
    """Check connectivity, installed models, and vision capability at startup.

    The wait is bounded so a missing or stopped Ollama service cannot block
    ``runserver`` forever. Missing models are logged as actionable warnings
    rather than treated as fatal errors.
    """
    from django.conf import settings

    from utility_scripts.ollama import (
        audit_models,
        create_client,
        explain_ollama_error,
    )

    attempts = max(1, settings.OLLAMA_STARTUP_ATTEMPTS)
    retry_interval = max(0, settings.OLLAMA_RETRY_INTERVAL_SECONDS)
    request_timeout = max(1, settings.OLLAMA_REQUEST_TIMEOUT_SECONDS)
    started_at = time.monotonic()

    logger.info(
        "startup.ollama.wait.begin attempts=%s request_timeout_seconds=%s "
        "retry_interval_seconds=%s",
        attempts,
        request_timeout,
        retry_interval,
    )

    with create_client(timeout=request_timeout) as client:
        for attempt in range(1, attempts + 1):
            try:
                logger.debug("startup.ollama.check.begin attempt=%s", attempt)
                problems = audit_models(client)
            except Exception as exc:
                logger.warning(
                    "startup.ollama.check.failed attempt=%s retry_in_seconds=%s error=%s",
                    attempt,
                    retry_interval,
                    explain_ollama_error(exc, settings.OLLAMA_TEXT_MODEL),
                )
                if attempt < attempts:
                    time.sleep(retry_interval)
                continue

            for problem in problems:
                logger.warning("startup.ollama.model.problem %s", problem)

            logger.info(
                "startup.ollama.wait.complete attempts=%s elapsed_seconds=%.2f "
                "model_problems=%s",
                attempt,
                time.monotonic() - started_at,
                len(problems),
            )
            return

    logger.warning(
        "startup.ollama.wait.exhausted attempts=%s elapsed_seconds=%.2f; "
        "starting Django without a reachable Ollama service",
        attempts,
        time.monotonic() - started_at,
    )


def main():
    """Run administrative tasks."""
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mathllm.settings')
    try:
        import django
        from django.conf import settings
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc

    django.setup()

    skip_requested = SKIP_OLLAMA_FLAG in sys.argv or settings.SKIP_OLLAMA_CHECK
    is_runserver = len(sys.argv) > 1 and sys.argv[1] in {"runserver", "runserver_plus"}
    if is_runserver and settings.DEBUG and not skip_requested:
        _wait_for_ollama()
    elif skip_requested:
        logger.info("startup.ollama.skipped reason=explicit")

    # The preflight flag belongs to this wrapper, not to Django.
    sys.argv[:] = [argument for argument in sys.argv if argument != SKIP_OLLAMA_FLAG]
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
