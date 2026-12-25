# MathLLM

### An AI-powered mathematics assistant built with Django to help users generate, solve, and explore math problems with the support of AI agents.

![Homepage screenshot](docs/images/homepage.png)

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