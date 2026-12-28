# MathLLM

### An AI-powered mathematics assistant built with Django to help users generate, solve, and explore math problems with the support of AI agents.

## Screenshots

| Homepage | Graphing Calculator |
| --- | --- |
| ![Homepage with quick links to the Solver, Generator, and Graphing Calculator](docs/images/homepage.png) | ![Graphing Calculator plotting saved trigonometric and linear equations](docs/images/graphing-calculator.png) |
| **Homepage** — Quick access to every workspace. | **Graphing Calculator** — Live plotting with adjustable parameters, legend, and value table. |

| Solver | Problem Generator |
| --- | --- |
| ![Solver workspace with typed and image input modes](docs/images/solver.png) | ![Problem Generator with style, difficulty, and concept controls](docs/images/generator.png) |
| **Solver** — Typed or image-based problem input with guided solving options. | **Problem Generator** — Choose style, difficulty, and concepts for a practice set. |

| History | Saved Graph |
| --- | --- |
| ![History page listing saved solver, generator, and graph sessions](docs/images/history.png) | ![Saved graph detail page with rendered preview and graph settings](docs/images/history-graph.png) |
| **History** — Saved sessions with filters, resume, and delete actions. | **Saved Graph** — Stored equations, parameters, and view settings with an inline preview. |

## Overview

MathLLM is a web application designed to assist students and math enthusiasts with AI-driven problem generation and solving. The app combines a Django backend with an interactive frontend to provide an easy-to-use experience for generating practice questions, solving math problems, and exploring AI-assisted learning tools.

This project is ideal for:

- Generating custom math exercises
- Solving mathematical problems with AI assistance
- Building educational tools powered by LLMs
- Learning how to combine Django, AI APIs, and web interfaces

## Features

- AI-assisted math problem generation
- Solver with typed-problem and image modes, model-verified math input,
  branch/technique selection, and PDF export
- Problem solving support with LLM integration
- Generator workspace with concept search, selection limits, live streaming,
  in-page cancellation, and copy/download actions
- Branded PDF documents that record the app name, model, and elapsed time
- Shared LaTeX output contract with pre-compilation validation and deterministic
  escaping of titles, text, and `\text{...}` arguments
- Metadata-driven PDF and `.tex` filenames that identify the feature, selected
  branch/techniques or concepts/style/difficulty, and creation time
- Multiple app pages for different learning workflows
- Clean, responsive web design with shared dark and light themes
- Django-based backend architecture
- Configurable database backend (SQLite or PostgreSQL) for app, account, and session data
- Custom prompts for math-related tasks

## Local development

Dependencies are managed with [uv](https://docs.astral.sh/uv/). Install them
and create the project virtual environment with:

```powershell
uv sync
```

Copy the environment template once, then edit the values you need:

```powershell
Copy-Item .env.example .env
```

Run Django through the dev runner so `.env` is loaded and the project `.venv`
is used automatically:

```powershell
.\dev.ps1                 # python manage.py runserver
.\dev.ps1 migrate
.\dev.ps1 test mainapp
.\dev.ps1 check_ollama
```

On POSIX systems or Git Bash, use the equivalent script:

```bash
./dev.sh
./dev.sh migrate
```

Both scripts resolve the project root from their own location, accept
`VENV_PATH` as an override for the environment directory, and pass all
arguments through to `manage.py`. If the PowerShell execution policy blocks
the script, run it with a process-scoped bypass:

```powershell
powershell -ExecutionPolicy Bypass -File .\dev.ps1
```

Never commit `.env`; only `.env.example` is tracked.

## Database

By default MathLLM stores everything — solver/generator/history data and
account/login data — in a single SQLite database at `db.sqlite3`. To use
PostgreSQL instead, set `DB_ENGINE=postgresql` in `.env`. The selected database
holds accounts, sessions, and all app data. This is a deployment-level setting;
individual users do not choose the database.

| Variable | Default | Purpose |
| --- | --- | --- |
| `DB_ENGINE` | `sqlite3` | Backend to use: `sqlite3` or `postgresql`. |
| `DB_NAME` | `db.sqlite3` (SQLite); required for PostgreSQL | SQLite file path (relative to the project root or absolute) or PostgreSQL database name. |
| `DB_USER` | empty | PostgreSQL user. |
| `DB_PASSWORD` | empty | PostgreSQL password. |
| `DB_HOST` | `localhost` | PostgreSQL host. |
| `DB_PORT` | `5432` | PostgreSQL port. |
| `DB_CONN_MAX_AGE` | `0` | Persistent connection age in seconds (PostgreSQL). |

For a custom SQLite file, set `DB_NAME` to a path relative to the project root
or an absolute path; leave it unset for the default `db.sqlite3`.

### PostgreSQL

1. Create a database and role, for example with `psql`:

   ```sql
   CREATE ROLE mathllm LOGIN PASSWORD 'choose-a-strong-password';
   CREATE DATABASE mathllm OWNER mathllm;
   ```

2. Add the connection settings to `.env`:

   ```dotenv
   DB_ENGINE=postgresql
   DB_NAME=mathllm
   DB_USER=mathllm
   DB_PASSWORD=choose-a-strong-password
   DB_HOST=localhost
   DB_PORT=5432
   ```

3. Apply migrations. Django creates the auth, session, admin, and app tables in
   the selected database:

   ```powershell
   .\dev.ps1 migrate
   ```

4. Restart the server. SQLite needs no additional setup; PostgreSQL also gets
   the `psycopg` driver automatically from the project dependencies.

### Moving existing data

Changing `DB_ENGINE` does not copy the existing SQLite database. Accounts and
history are not migrated automatically. For a small deployment, back up
`db.sqlite3`, start with PostgreSQL, run migrations, then recreate accounts and
re-save history. To transfer existing records, use Django's
`dumpdata`/`loaddata` as a starting point, making sure content types and
permissions are present on both sides, then verify logins and history. Test the
transfer before relying on it. SQLite is fine for local development and
low-traffic use; PostgreSQL is a better fit for concurrent production use.

## Local Ollama setup

The solver and generator use a local Ollama service. Start the Ollama app (or
run `ollama serve`) before submitting a request; the default API address is
`http://localhost:11434`. If Ollama is running elsewhere, set `OLLAMA_HOST` to
its API address.

Model selection is configured through `.env`. The defaults are:

| Variable | Default | Purpose |
| --- | --- | --- |
| `OLLAMA_VISION_MODEL` | `qwen2.5vl:7b` | Reads uploaded problem images. Must report the `vision` capability. |
| `OLLAMA_TEXT_MODEL` | `deepseek-r1:8b` | Solves transcribed problems. |
| `OLLAMA_VALIDATOR_MODEL` | value of `OLLAMA_TEXT_MODEL` | Verifies that input is a math problem before solving. Point it at a small non-reasoning instruct model for much faster validation. |
| `OLLAMA_GENERATOR_MODEL` | value of `OLLAMA_TEXT_MODEL` | Writes practice problem sets. |
| `OLLAMA_KEEP_ALIVE` | `10m` | How long Ollama keeps a model loaded between requests. |

Install the default models once with:

```powershell
ollama pull qwen2.5vl:7b
ollama pull deepseek-r1:8b
```

Pin explicit tags (as above) rather than `:latest` so an upstream model update
cannot silently change behavior. Adjust the model variables in `.env` if you
prefer a different installed model.

Verify connectivity, installed models, and vision support at any time:

```powershell
.\dev.ps1 check_ollama
```

Reasoning models can spend their whole output budget thinking before writing an
answer. Use the probe to see whether a role emits reasoning separately from
final-answer text, and to confirm its budget is large enough:

```powershell
.\dev.ps1 check_ollama --probe
```

The solver streams the model's private reasoning separately from the final
LaTeX solution and tracks the techniques it reports trying. Reaching
`done_reason="length"` is a continuation checkpoint: the next segment resumes
from the prior reasoning, draft, and any live user guidance instead of
starting over. Missing final `done` events and missing prompt sentinels are
still detected, and the UI refuses to render a PDF from partial mathematics.
Set a role's `OLLAMA_*_NUM_PREDICT` to `-1` (or `0`) for unlimited output;
unlimited runs omit token budget/usage metrics from the live status log.

### Unlimited output and context limits

The solver and generator default to literal unlimited output
(`OLLAMA_TEXT_NUM_PREDICT=-1`, `OLLAMA_GENERATOR_NUM_PREDICT=-1`) with a
32768-token context (`OLLAMA_TEXT_NUM_CTX`, `OLLAMA_GENERATOR_NUM_CTX`).
Ollama still treats `num_ctx` as the hard ceiling for prompt + reasoning +
answer. For deeper reasoning, raise both contexts to 65536 when VRAM allows:

```dotenv
OLLAMA_TEXT_NUM_CTX=65536
OLLAMA_GENERATOR_NUM_CTX=65536
```

The validator and vision roles keep their existing caps; do not set them to
`-1`. Unlimited generation has no total wall-clock cap, so use the cancel
control and optionally set `OLLAMA_GENERATION_DEADLINE_SECONDS` for shared or
CI use. If a response reaches the context limit, the app resumes from the prior
reasoning and draft; repeated continuations are fragile, so size the context
for the full answer when possible. To revert, set the prediction values back to
8192 (or 16384) and restart.

A lightweight `GET` or `HEAD` request to `/health` returns
`{"status": "ok"}` without touching the database or Ollama.

PDF compilation and overall model generation have no default time limit.
`PDFLATEX_TIMEOUT_SECONDS=0` lets `pdflatex` run until it finishes, and
`OLLAMA_GENERATION_DEADLINE_SECONDS=0` removes the overall model-call deadline.
Model response timeouts are also unlimited by default:

- `OLLAMA_STREAM_IDLE_TIMEOUT_SECONDS=0` applies to solver, generator, and
  vision streams. A positive value caps how long a call may wait for its first
  chunk (model loading or prompt processing) and between streamed chunks.
- `OLLAMA_VALIDATOR_TIMEOUT_SECONDS=0` applies to the non-streaming problem
  validation call. A positive value caps the entire validation request.

Set either timeout to a positive number if you want to stop stalled model calls
automatically. When deploying behind a WSGI or ASGI server, raise or disable
that server's request timeout as well; for example, gunicorn's default
30-second timeout still applies unless you pass `--timeout 0` or a larger value.

The validator defaults to `OLLAMA_TEXT_MODEL`. If that is a reasoning model
such as `deepseek-r1:8b`, validation can take much longer because hidden
reasoning may consume its token budget. Setting `OLLAMA_VALIDATOR_MODEL` to a
small non-reasoning model (for example `llama3.2:3b` or `qwen2.5:3b`) makes
validation faster and keeps its output budget small.

Startup performs the same check for `runserver` in debug mode. It is bounded by
`OLLAMA_STARTUP_ATTEMPTS` and `OLLAMA_RETRY_INTERVAL_SECONDS`, so a stopped
Ollama service no longer blocks the server forever. Set `SKIP_OLLAMA_CHECK=True`
or pass `--skip-ollama-check` to skip the preflight.

## Development logging

The Django, solver, and generator logs are formatted with timestamps, severity,
and logger names. Severity-based colors make page handling, solver requests, Ollama model
work, PDF compilation, and server startup easier to follow. Logs are sent to
the console only while Django `DEBUG` is enabled. `DJANGO_DEBUG` controls that
setting and defaults to `True` for local development; set `DJANGO_DEBUG=False`
in production to disable debug mode and these development logs.

When a user leaves the page while a solver or generator stream is active, the
browser aborts the pending request before navigating. The generator also offers
an in-page **Cancel generation** control. The server logs the stream disconnect,
requests cancellation of the model event stream, and logs the Ollama
response-stream close when the worker processes that cancellation. The
homepage request is then logged as a separate page render. Logs record
workflow stages and sizes/counts, not uploaded image contents or problem text.