# Split MathLLM docs: short README overview plus `docs/` Markdown pages

## Goal

Keep `README.md` as a concise project overview and landing page, and move the
long-form setup, configuration, feature, architecture, development, and
troubleshooting material into focused Markdown pages under `docs/`. The README
should answer "what is this and how do I start?"; the docs should answer
"how exactly does this work?"

This is a documentation-only change. It does not change application behavior,
dependencies, models, routes, or tests.

## Confirmed decisions

1. Plain Markdown under `docs/`; no docs site, build step, or search dependency.
2. Multiple focused pages rather than one long file.
3. The README keeps the existing screenshot gallery plus a short overview,
   a small set of feature highlights, a quick start, and links to the docs.
4. Documentation serves both end users and developers.
5. `docs/configuration.md` is the canonical configuration reference. The
   `.env.example` file remains the key-level source; the README must not carry
   duplicate configuration tables.
6. Documentation covers local development and use. Production deployment and
   operations are explicitly out of scope for this pass.
7. This pass changes only `README.md`, new `docs/*.md` files, and stale
   `.env.example` comments that point at README sections. It does not add a
   `CONTRIBUTING.md` or `LICENSE`.

## Current state (verified)

- Repository: `scr1p2/Math-LLM` on GitHub; clean working tree.
- Django 6.1 project using `uv`; `pyproject.toml` requires Python 3.14+ and
  includes Django, httpx, ollama, pdflatex, Pillow, and psycopg.
- App code: `mainapp/` (views, forms, models, templates, static, management
  commands) and `utility_scripts/` (solver, generator, LLM roles, LaTeX/PDF,
  prompts, curriculum).
- `docs/images/` already contains the six screenshots used by the README.
- No `LICENSE` or `CONTRIBUTING.md` exists. Do not add a license or choose one
  as part of this documentation pass.
- Current README sections: screenshots, overview, features, local development,
  database, local Ollama setup, and development logging.
- `.env.example` comments point readers to the README "Database" section; those
  pointers must be updated to the new docs pages.
- Verified behavior to document: `dev.ps1`/`dev.sh` load `.env` and resolve the
  project `.venv`; SQLite is the default database; PostgreSQL is selected with
  `DB_ENGINE=postgresql`; model roles are solver/text, generator, validator,
  and vision; PDF export requires `pdflatex` on `PATH`; history requires login
  for saving/resuming; the graphing calculator is client-side and does not call
  Ollama.

## Target documentation set

### `docs/getting-started.md`

- What MathLLM is and what a first run looks like.
- Prerequisites: Python 3.14+, `uv`, Ollama, and `pdflatex` when PDF export is
  needed; PostgreSQL only when choosing that database.
- Install with `uv sync`, create `.env` from `.env.example`, and set at least
  `DJANGO_SECRET_KEY` and allowed hosts.
- Start with `.\dev.ps1` or `./dev.sh`; explain `VENV_PATH`, argument passing,
  and the PowerShell execution-policy workaround.
- Run `migrate`, `check_ollama`, and `check_ollama --probe`; include the model
  pull commands and the requirement that the vision model reports the `vision`
  capability.
- Point to `docs/configuration.md` and `docs/ollama.md` instead of repeating
  their details.
- State that `.env` is local and must not be committed.

### `docs/configuration.md`

- Configuration principles: environment variables are the source of truth;
  `dev.ps1`/`dev.sh` load `.env`, while direct `manage.py` runs do not. Production
  must provide variables through the runtime environment.
- Database: SQLite default (`db.sqlite3`), PostgreSQL settings, migrations,
  why changing `DB_ENGINE` does not copy data, and the `dumpdata`/`loaddata`
  caveat with a recommendation to verify logins and history.
- Application limits and retention: generator problem/concept limits, solver
  problem/technique limits, history retention/page size, and history payload
  limits, with defaults and user-visible effects.
- Debug/logging: `DJANGO_DEBUG`, `DJANGO_LOG_LEVEL`, console logging while debug
  is enabled, `SECRET_KEY`, `ALLOWED_HOSTS`, language/timezone, and the warning
  against debug mode in production.
- Keep any variable table here; do not duplicate it in the README.

### `docs/ollama.md`

- Model roles: vision, solver/text, validator, and generator; which settings
  fall back to which model; why the validator/vision roles keep smaller caps.
- Starting and connecting to Ollama (`OLLAMA_HOST`, optional `OLLAMA_API_KEY`),
  pulling pinned model tags, and verifying connectivity/vision support.
- Streaming and reasoning: solver private reasoning vs final LaTeX, technique
  tracking, generator reasoning setting, and the in-app LLM page being
  informational only (models are configured by environment, not selected in UI).
- Output/context controls: `num_ctx`/`num_predict`, `-1`/`0` meaning unlimited,
  default 32768 text/generator context, optional 65536 deep-reasoning context,
  validator/vision caps, continuation after `done_reason="length"`, and why
  repeated continuations are fragile.
- Timeouts: connect/write/pool, stream idle, validator, generation deadline, and
  `PDFLATEX_TIMEOUT_SECONDS`; explain `0` means unlimited and mention raising
  the WSGI/ASGI server timeout when deploying.
- Cancellation/steering: page-hide abort, in-page cancel, live guidance limits,
  active-run cap, and how resumes reconstruct saved work.
- Link to `docs/troubleshooting.md` for model/vision/timeout failures.

### `docs/features.md`

- End-user guide to each workflow:
  - Solver: typed/image input, image size handling, math validation, branch and
    technique selection, additional technique, deep reasoning, live guidance,
    streaming reasoning vs answer, cancellation, resume, and PDF export.
  - Generator: concepts/style/difficulty/count, solutions on/off, batching,
    continuation, cancellation, copy/download, resume, and PDF export.
  - Graphing calculator: expressions, parameter animation, view ranges, table,
    legend, reset, and saving graphs (login required).
  - History: saved solver/generator/graph entries, filters/pagination,
    resume/restore/delete/clear, PDF export, and retention.
  - Accounts: signup/login/logout and what login unlocks.
  - Shared PDF/LaTeX behavior: branded header with app/model/time, deterministic
    escaping, validation before export, metadata-based filenames, and preview
    expiry.
- Keep behavior descriptions concrete and tied to the current UI; do not describe
  planned in-app model selection as available.
- This page is the destination for the README's feature highlights.

### `docs/architecture.md`

- Repository layout and the boundary between `mainapp` (HTTP/UI/history) and
  `utility_scripts` (prompts, LLM calls, streaming, LaTeX/PDF).
- Request/event flow: page views, form validation, SSE/stream responses,
  `RunController` cancellation/guidance, and completion/error handling.
- LLM pipeline: roles, prompts, sentinel/completion markers, LaTeX validation,
  retries/continuations, result storage/tokens, and generator batching.
- Data model: `HistoryEntry` kinds/status, payload/checkpoint/pdf fields,
  per-user ownership, and retention.
- PDF pipeline: validated content, shared document assembly, `pdflatex`
  invocation, metadata/filename rules, and short-lived preview storage.
- Configuration entry points and where settings are read; mention the startup
  budget check.
- Include a small mermaid or text diagram only if it clarifies the flow; otherwise
  use ordered lists.

### `docs/development.md`

- Development commands: `uv sync`, `dev.ps1`/`dev.sh`, `migrate`, `check`,
  `test` (app and full suite), `check_ollama`, and `purge_old_history` if
  documented by the command.
- Project layout: apps, management commands, templates/static, prompts, scripts,
  migrations, and tests.
- Testing: how to run focused/full tests, what they cover, and any test helper
  conventions; note that tests are the source of truth for behavior.
- Prompt files and placeholders; how prompt changes are loaded/invalidated.
- Static/template conventions and theme switching.
- Logging/cancellation behavior for contributors.
- Local-only scope: no production deployment runbook.

### `docs/troubleshooting.md`

- Ollama unreachable/not running; wrong host; missing model; vision capability
  missing; validator too slow/reasoning model misuse.
- Timeouts, context limits, repeated continuations, empty output, malformed
  LaTeX/PDF, missing `pdflatex`, and PDF preview expiry.
- Database errors, missing migrations, PostgreSQL connection issues, and data
  not being present after switching engines.
- Image upload rejection/too-large files; history retention/pagination;
  static/theme issues; and how logs help diagnose each case.
- Each entry: symptom, likely cause, concrete fix, and when to regenerate/retry.

## README target outline

1. Title and one-line description.
2. Existing screenshot gallery, unchanged paths and alt text.
3. Short overview: what the app does, who it is for, and the local/LLM nature
   of the project.
4. Feature highlights: 5-6 one-line bullets linking to `docs/features.md`.
5. Quick start: `uv sync`, copy `.env.example` to `.env`, run the dev script,
   and check Ollama; link to `docs/getting-started.md` for full steps.
6. Documentation index: links to all seven pages.
7. A short scope note: local development setup; production deployment is not
   documented in this pass. Keep the warning that `.env` must not be committed.

Do not keep the current full feature list, database walkthrough, Ollama model
matrix, timeout guidance, logging detail, or data-migration steps in the README.

## Content mapping from the current README

| Current README section | Destination |
| --- | --- |
| Screenshots | Keep in README |
| Overview | Short paragraph in README; expand in `docs/features.md` |
| Features | `docs/features.md`; README keeps short highlights |
| Local development | `docs/getting-started.md` plus `docs/development.md` |
| Database | `docs/configuration.md` |
| Local Ollama setup | `docs/ollama.md` |
| Unlimited output/context/timeouts | `docs/ollama.md` |
| Development logging | `docs/configuration.md` for logging/debug; `docs/features.md` for cancellation/UX |
| Data migration | `docs/configuration.md` |

## Implementation order

1. Create the seven `docs/*.md` pages with content verified against the code,
   templates, `.env.example`, and the current README. Do not edit `README.md`
   yet.
2. Rewrite `README.md` to the target outline, keeping the gallery and adding
   relative links to every docs page.
3. Update `.env.example` comments that reference README sections to point to the
   correct docs pages.
4. Cross-check every factual claim and command against the implementation; remove
   or correct anything stale.
5. Review the diff as a whole for duplication, broken links, and tone.

## Acceptance criteria

- The README reads as a short overview: no full setup, database, Ollama,
  architecture, development, or troubleshooting walkthroughs.
- Every documentation page is reachable from the README by a relative link.
- `docs/configuration.md` is the only place with authoritative variable tables;
  the README contains no duplicate tables.
- All documented commands match `dev.ps1`/`dev.sh`, `.env.example`, and the
  project's Python/Django setup.
- All relative links and image paths resolve; screenshot paths and alt text are
  intact.
- No source-code, dependency, route, model, or test changes are introduced.
- The docs do not claim production hardening, in-app model selection, or features
  that are not implemented.
- `.env.example` no longer points at removed README sections.

## Verification

- Read the final README and each docs page end to end; check for stale claims,
  duplicated guidance, and broken internal links.
- Run a read-only relative-link check over Markdown links and image paths (manual
  review is acceptable if no link checker is installed).
- Verify the quick-start commands and configuration examples against the actual
  scripts and `.env.example`; run the documented test command once to confirm it
  is correct, without changing code.
- Optionally run `uv run python manage.py check` to confirm the repository remains
  healthy; documentation changes alone should not require it.
- Confirm `git status` shows only the intended docs/README/.env.example changes.

## Risks and open items

- No `LICENSE` or `CONTRIBUTING.md` exists. This pass does not add either; if the
  project is published as open source, a license decision should be made
  separately before external distribution.
- Screenshots may become stale if the UI changes. Keep the existing images for
  this pass and note that screenshots need refreshing when the UI changes.
- Configuration drift is the main risk. Mitigate with the canonical
  `docs/configuration.md`, `.env.example` as the key-level source, and no README
  tables.
- The docs will describe local development only. Avoid implying production
  deployment, hardening, or backups are covered.
- Detailed docs can drift from code. Treat the test suite and code as the source
  of truth and correct any page that contradicts them.

## Out of scope

- Source-code or dependency changes.
- A docs site, search, i18n, or custom theme.
- Adding `CONTRIBUTING.md` or `LICENSE`.
- Production deployment/operations runbooks.
- Capturing or editing screenshots, unless a screenshot is known to be broken.
