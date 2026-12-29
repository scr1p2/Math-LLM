# Getting started

MathLLM is a Django web app for solving math problems, generating practice
sets, and graphing functions. This page gets a local instance running and
checks the model and PDF dependencies.

For configuration options, see [configuration](configuration.md). For model and
Ollama behavior, see [Ollama](ollama.md). For day-to-day usage, see
[features](features.md).

## Prerequisites

- Python 3.14 or newer (the project requires it in `pyproject.toml`).
- [uv](https://docs.astral.sh/uv/) for dependency management.
- Ollama running with the models you want to use, for the Solver and
  Generator. The Graphing Calculator does not call Ollama.
- A working `pdflatex` executable on `PATH` when you need PDF export. A TeX
  distribution such as TeX Live or MiKTeX provides it.
- PostgreSQL only if you choose that database instead of SQLite.
- A modern browser.

Check the tools you need:

```powershell
uv --version
python --version
ollama --version
pdflatex --version
```

On POSIX systems, use `python3` if that is how your Python is installed.

## Install and run

1. Clone the repository and change into the project directory.

2. Create the virtual environment and install dependencies:

   ```powershell
   uv sync
   ```

   On POSIX systems or Git Bash:

   ```bash
   uv sync
   ```

   `uv sync` creates `.venv` and installs the project dependencies from
   `uv.lock`.

3. Create the local environment file from the tracked template:

   ```powershell
   Copy-Item .env.example .env
   ```

   ```bash
   cp .env.example .env
   ```

4. Edit `.env` and set at least:

   - `DJANGO_SECRET_KEY` to a long random value. The example value is not safe
     for real use.
   - `DJANGO_ALLOWED_HOSTS` if you will open the site through a hostname or IP
     other than `localhost`/`127.0.0.1`.
   - Any model variables you want to change from the defaults.

   `.env` is local configuration. Never commit it; only `.env.example` is
   tracked. Restart the server after changing environment values.

5. Apply migrations:

   ```powershell
   .\dev.ps1 migrate
   ```

   ```bash
   ./dev.sh migrate
   ```

6. Start the development server:

   ```powershell
   .\dev.ps1
   ```

   ```bash
   ./dev.sh
   ```

   Both scripts load `.env`, use the project `.venv`, and default to
   `runserver`. Open <http://127.0.0.1:8000>.

The scripts accept any `manage.py` argument. For example:

```powershell
.\dev.ps1 check
.\dev.ps1 test mainapp
.\dev.ps1 check_ollama
```

If PowerShell blocks the script, run it with a process-scoped bypass:

```powershell
powershell -ExecutionPolicy Bypass -File .\dev.ps1
```

You can point the scripts at a different environment directory with
`VENV_PATH`:

```powershell
$env:VENV_PATH = "C:\path\to\venv"
.\dev.ps1
```

The scripts resolve the project root from their own location, so they can be
run from another working directory.

## Pull models and verify Ollama

The defaults are a vision model and a reasoning text model:

```powershell
ollama pull qwen2.5vl:7b
ollama pull deepseek-r1:8b
```

If you set different models in `.env`, pull those instead. Pin explicit tags
rather than using `:latest` so an upstream update cannot silently change
behavior.

Check connectivity, installed models, and vision support:

```powershell
.\dev.ps1 check_ollama
```

The check verifies that Ollama is reachable, the text and vision models are
installed, and the vision model reports the `vision` capability. If you set a
separate `OLLAMA_GENERATOR_MODEL`, pull that model too; the startup check
focuses on the text and vision models.

Use the probe when you want to see whether a model emits reasoning separately
from its final answer, and whether its output budget is large enough:

```powershell
.\dev.ps1 check_ollama --probe
```

You can also list installed models with `ollama list`.

## First use

1. Create an account or sign in. Saving history, resuming saved work, and
   opening History require an account; the Solver, Generator, and Graphing
   Calculator can be used without one.
2. Open the [Solver](/solver/) and type or upload a problem, choose a branch,
   optionally select techniques, and solve it. Export PDF or LaTeX from the
   result panel.
3. Open the [Problem Generator](/generator/), choose concepts, style,
   difficulty, and count, and generate a set. Export PDF or LaTeX when it is
   ready.
4. Open the [Graphing Calculator](/graph/) to plot expressions, animate a
   parameter, and inspect the table. Save a graph only when signed in.
5. Review saved work on [History](/history/).

## Next steps

- [Configuration](configuration.md): database, limits, logging, and environment
  variables.
- [Ollama and models](ollama.md): model roles, context/output limits, timeouts,
  cancellation, and troubleshooting.
- [Features](features.md): a workflow guide for every page and export path.
- [Architecture](architecture.md): how the Django, LLM, streaming, and PDF
  layers fit together.
- [Development](development.md): commands, project layout, tests, and prompts.
- [Troubleshooting](troubleshooting.md): common failures and fixes.
