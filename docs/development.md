# Development

This page is for contributors working on the MathLLM codebase. It assumes a
local checkout, the Python/uv setup from [Getting started](getting-started.md),
and Ollama if you are running the full app. It covers commands, layout, tests,
prompts, assets, and logging.

This documentation covers local development only; there is no production
deployment runbook here.

## Commands

Use the development scripts so `.env` is loaded and the project virtual
environment is used. On Windows PowerShell:

```powershell
uv sync
.\dev.ps1 migrate
.\dev.ps1 check
.\dev.ps1 test mainapp
.\dev.ps1 test
.\dev.ps1 check_ollama
.\dev.ps1 check_ollama --probe
.\dev.ps1 purge_old_history
.\dev.ps1 purge_old_history --days 7
```

On POSIX systems or Git Bash, use `./dev.sh` in place of `.\dev.ps1`:

```bash
uv sync
./dev.sh migrate
./dev.sh check
./dev.sh test mainapp
./dev.sh test
./dev.sh check_ollama
./dev.sh purge_old_history
./dev.sh purge_old_history --days 7
```

Useful details:

- `.\dev.ps1` or `./dev.sh` with no arguments runs `runserver`.
- `test mainapp` runs the `mainapp` application tests; `test` runs the full
  Django test suite.
- `purge_old_history` deletes entries older than `HISTORY_RETENTION_DAYS`.
  `--days` overrides the retention for that run. It is not scheduled
  automatically.
- `VENV_PATH` can point the scripts at a different environment directory.
- `GET` or `HEAD` `/health` returns `{"status": "ok"}` without touching the
  database or Ollama. It is a lightweight liveness probe.
- If PowerShell blocks the script, use
  `powershell -ExecutionPolicy Bypass -File .\dev.ps1`.
- Direct `python manage.py ...` / `uv run python manage.py ...` commands do not
  load `.env`; export the variables or use the dev scripts.

## Project layout

- `mathllm/` - Django project settings, root URLs, WSGI/ASGI entry points, and
  logging setup.
- `mainapp/` - the Django app:
  - `views.py` - pages, streaming actions, PDF export, and health check.
  - `auth_views.py` - signup/login/logout.
  - `resume_views.py` - save/cancel/resume endpoints.
  - `history_views.py` - history list/detail/restore/delete/PDF actions.
  - `forms.py` - server-side form validation and allowlists.
  - `models.py` / `history_service.py` - `HistoryEntry` and persistence.
  - `checks.py` - configuration system checks.
  - `templates/` - page templates and partials.
  - `static/mainapp/` - CSS and JavaScript modules.
  - `management/commands/` - `check_ollama`, `purge_old_history`.
  - `tests/` - unit/integration tests with helpers.
- `utility_scripts/` - application logic outside Django's app boundary:
  - `solver.py`, `generator.py` - workflow orchestration and events.
  - `llm/` - roles, providers, generation/retry/continuation, control, and
    technique parsing.
  - `documents/` - renderer/compiler protocols and LaTeX assembly.
  - `pdf.py`, `latex_contract.py`, `filenames.py` - PDF compilation, validation,
    and filenames.
  - `prompts/` - prompt loading/repository and marker helpers.
  - `curriculum.py` - concepts, branches, styles, difficulties, and techniques.
  - `generation_store.py`, `pdf_store.py` - short-lived result/preview storage.
- `prompts/` - editable prompt text used by the LLM roles.
- `docs/` - documentation and `docs/images/`.

## Testing

Run the suite with the dev script:

```powershell
.\dev.ps1 test mainapp
.\dev.ps1 test
```

or on POSIX:

```bash
./dev.sh test mainapp
./dev.sh test
```

The suite uses Django's test runner and test helpers. Most model/LLM and PDF
tests use mocks or overrides; PDF tests that require the `pdflatex` binary skip
when it is not installed. Focused runs are useful while iterating; run the full
suite before submitting changes.

The tests cover solver/generator orchestration and validation, streaming and
resume behavior, history ownership/retention, LaTeX/PDF generation and filenames,
LLM control, Ollama errors, problem-text handling, and UI/style contracts. Treat
the tests as the source of truth for expected behavior; update them with
behavioral changes rather than only adjusting documentation.

## Prompts

Prompt files are plain text in `prompts/`:

- `solver.txt` - solving format, Polya-style workflow, LaTeX output contract,
  and private technique markers.
- `validate_problem.txt` - JSON math-problem classification.
- `generator.txt` - problem-set style/content rules, optional solutions/hints,
  and LaTeX output contract.

`utility_scripts/prompts/repository.py` resolves names to `prompts/<name>.txt`,
validates required placeholders, appends the completion marker, and caches by
path/mtime/size so edits are picked up without a process restart. Internal and
completion markers are stripped on the export/PDF path. Keep prompt changes
consistent with the tests and the LaTeX contract; a missing placeholder or a
weakened output rule can fail validation at runtime.

## Templates, static assets, and themes

- Templates live under `mainapp/templates/mainapp/` (plus auth partials under
  `registration/`). `base.html` provides the header, theme bootstrap, and shared
  scripts.
- CSS is colocated by page/area under `static/mainapp/`. There is no frontend
  build step; the development server serves static files through Django.
- JavaScript modules include `streaming.js`, `cancellable-requests.js`,
  `pdf-viewer.js`, `run-notice.js`, `solver.js`, `generator.js`, `graph.js`,
  `history.js`, and `theme-switcher.js`.
- Theme choice is stored in `sessionStorage` with a dark default; the theme
  switcher applies it before first paint where possible. Keep accessible
  labels/aria state when adding controls.

## Logging and cancellation

Django logs are configured with timestamps, severity, and logger names, with
severity-based colors in the console. The console handler is active only when
`DJANGO_DEBUG` is true. Relevant loggers include `django`, `django.server`,
`mainapp`, `utility_scripts`, and `manage`.

Logs record workflow stages and sizes/counts, not uploaded image contents or
problem text. Use them to trace request phases, model calls, continuations,
PDF compilation, and history saves. Avoid adding code that logs prompt or
solution text.

Client-side cancellation and server-side cancellation are paired: closing or
refreshing a tab aborts the request, the server cancels the model stream, and
the Ollama response stream is closed when processed. The in-app cancel control
and "Save progress" follow the same cancellation path before persisting a
checkpoint. Live guidance is queued separately and applied on the next
continuation. See [Ollama](ollama.md) for limits and [features](features.md) for
user behavior.
