# MathLLM

**An AI-powered mathematics assistant built with Django to help users generate,
solve, and explore math problems with AI support.**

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

MathLLM helps students and math enthusiasts generate practice problems, solve
them with AI, and explore mathematical graphs. It combines a Django backend with
an interactive frontend: the Solver and Generator use Ollama-hosted models, while
the Graphing Calculator is a client-side 2D tool. Anonymous users can use the
workspaces and download standalone PDFs; saving, resuming, and History require an
account.

The project is ideal for:

- generating custom math exercises;
- solving mathematical problems with AI assistance;
- building educational tools powered by LLMs;
- learning how to combine Django, local LLM models, and web interfaces.

## Features

- **Solver:** typed or image-based input, model-verified math input, branch and
  technique selection, live guidance, streaming, progress/resume, and PDF/LaTeX
  export.
- **Problem Generator:** concepts, style, difficulty, and count controls,
  solutions or hints, batched generation, cancellation, progress/resume, and
  PDF/LaTeX export.
- **Graphing Calculator:** explicit 2D expressions, animated parameters,
  trace/table/legend, and save/restore.
- **History:** user-scoped entries with filters, pagination, progress, resume,
  restore, delete/clear, and optional PDF export.
- **Application:** responsive dark/light UI, SQLite or PostgreSQL, local or
  remote Ollama, and shared LaTeX validation/PDF branding.

See [features](docs/features.md) for a full workflow guide.

## Quick start

Prerequisites: Python 3.14+, `uv`, Ollama (for Solver/Generator), and
`pdflatex` on `PATH` (for PDF export). PostgreSQL is optional.

```powershell
uv sync
Copy-Item .env.example .env
# Edit .env: set DJANGO_SECRET_KEY and any model/URL changes you need.
.\dev.ps1 migrate
.\dev.ps1
```

Open <http://127.0.0.1:8000>. Pull and verify the default models:

```powershell
ollama pull qwen2.5vl:7b
ollama pull deepseek-r1:8b
.\dev.ps1 check_ollama
```

On POSIX systems or Git Bash:

```bash
uv sync
cp .env.example .env
./dev.sh migrate
./dev.sh
```

`.env` is local and must not be committed; only `.env.example` is tracked.
Restart after changing environment values. See [getting started](docs/getting-started.md)
for the full first-run walkthrough.

## Documentation

- [Getting started](docs/getting-started.md)
- [Configuration](docs/configuration.md)
- [Ollama and models](docs/ollama.md)
- [Features](docs/features.md)
- [Architecture](docs/architecture.md)
- [Development](docs/development.md)
- [Troubleshooting](docs/troubleshooting.md)

## Scope

This project is intended for local/self-hosted development and use. Production
deployment and operations are not covered by the current documentation. Check
the server console for logs, and do not commit `.env`.
