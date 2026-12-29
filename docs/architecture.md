# Architecture

MathLLM is a Django 6.1 application with a server-rendered page shell,
server-sent event streams for model work, and a separate set of Python modules
for prompt building, Ollama calls, LaTeX validation, and PDF compilation. The
graphing calculator is an exception: it is client-side JavaScript and does not
call the model backend.

This page describes the current structure. For setup and configuration, see
[Getting started](getting-started.md) and [configuration](configuration.md);
for behavior, see [features](features.md).

## System overview

```text
Browser
  |  pages/forms (Django templates + static JS)
  v
Django views and forms
  |  validated requests
  +--> utility_scripts.solver / utility_scripts.generator
  |        |  prompts, LLM roles, streaming, retries/continuations
  |        v
  |     Ollama (vision/solver/validator/generator)
  |
  +--> utility_scripts.documents / pdf
  |        |  LaTeX validation/normalization
  |        v
  |     pdflatex -> PDF bytes
  |
  +--> HistoryEntry (SQLite/PostgreSQL) and media PDFs
```

The Django app owns HTTP routing, form validation, authentication, history,
and the response stream. `utility_scripts` owns model-facing logic and document
construction. Keeping that boundary allows the views to stay focused on HTTP
and the utility modules to be tested and reused.

## Repository layout

- `mathllm/` - Django project configuration, URL root, WSGI/ASGI entry points.
- `mainapp/` - application views, forms, models, templates, static assets,
  management commands, and tests.
  - `views.py`, `auth_views.py`, `resume_views.py`, `history_views.py` - HTTP
    handlers and streaming/save/resume endpoints.
  - `forms.py` - server-side validation and allowlists for solver/generator
    input.
  - `models.py` / `history_service.py` - the `HistoryEntry` model and
    persistence operations.
  - `templates/`, `static/` - page templates, CSS, and JavaScript.
  - `management/commands/` - `check_ollama` and `purge_old_history`.
- `utility_scripts/` - solver/generator orchestration, LLM roles/providers,
  prompt loading, LaTeX/PDF document logic, curriculum metadata, filename
  builders, and short-lived result/previews stores.
- `prompts/` - editable solver, validator, and generator prompt files.
- `docs/` - this documentation and screenshots.

## Request and streaming flow

1. A page GET renders a Django template with the options needed by the form
   (branches, techniques, concepts, styles, difficulties, limits).
2. A POST is validated by a Django form. The form is the source of truth for
   allowed choices, ranges, and required fields. Views additionally sanitize
   branch/technique/source values and clamp counts to configured limits.
3. Solver:
   - image input is validated, prepared, and sent to the vision role for
     transcription;
   - the transcribed or typed problem is sent to the validator;
   - a valid problem is sent to the solver role.
4. Generator builds a prompt for the selected batch of concepts/style/difficulty
   and count, sends it to the generator role, and repeats for each batch.
5. The backend yields typed events (status, content, reasoning, technique,
   progress, continuation, warning, done/error) through a streaming response.
   The browser renders them incrementally and sends a terminal `done` or `error`.
6. A stream that ends without a complete validated result is reported
   incomplete. PDF export refuses partial mathematics.
7. Save/resume endpoints persist checkpoints or completed content. History
   endpoints serve, restore, delete, or export entries owned by the current user.

Streaming is transport-agnostic enough to work with the development server and
ASGI/WSGI deployments: the producer runs in a worker/thread while the HTTP
response yields server-sent events. Heartbeats keep idle streams alive, and a
client disconnect triggers cancellation.

### Run control

`utility_scripts.llm.control.RunController` owns per-run cancellation and
guidance:

- a cancellation event stops the model loop and closes the upstream stream;
- guidance is queued (500 characters per message, up to four messages) and
  applied to the next continuation prompt;
- active runs are held in a process-local registry with a cap of 50; when the
  cap is reached, the oldest run is evicted.

Save progress cancels the active run before persisting the latest checkpoint.
A resumed run uses a continuation prompt built from the saved content/reasoning
or completed parts/batch position.

## LLM pipeline

Model roles are defined in `utility_scripts/llm/roles.py`:

| Role | Default model | Output handling |
| --- | --- | --- |
| Solver | `OLLAMA_TEXT_MODEL` | Streams reasoning and content; validates LaTeX; stores a result token. |
| Generator | `OLLAMA_GENERATOR_MODEL` (falls back to text) | Streams batched content; validates/normalizes the combined set; stores a result token. |
| Validator | `OLLAMA_VALIDATOR_MODEL` (falls back to text) | Non-streaming JSON verdict; no LaTeX/storage. |
| Vision | `OLLAMA_VISION_MODEL` | Image transcription; no LaTeX/storage. |

The pipeline in `utility_scripts/llm/generation.py` provides shared behavior:

- loads the role prompt and appends the mandatory completion marker;
- streams reasoning/text deltas and technique markers;
- validates the final LaTeX contract and required sentinel;
- retries retryable errors and resumes after length/context limits from the
  prior reasoning and draft, up to the configured attempt/continuation limit;
- accumulates usage, warnings, attempts, and continuations;
- stashes a complete result under a random token for PDF export.

Prompt files live in `prompts/` and are loaded by
`utility_scripts/prompts/repository.py`. The loader caches by path, mtime, and
size, so prompt edits take effect without a process restart when the file
changes. Placeholder checks fail fast if a prompt loses a required token.
Export and PDF assembly strip completion and internal markers before a later
export is compiled or a PDF is produced.

The validator parses a JSON `is_math_problem` verdict. A missing/malformed
verdict is a failure, not an implicit accept; a negative verdict includes a
user-facing reason. Image inputs are normalized and resized/compressed before
being sent to the vision role; the transcribed text is what later stages use.

Generator batching is handled by `utility_scripts/generator.py`: each batch is
requested separately, completed batches are accumulated, the combined set is
normalized, and a single result token is produced for export. A pending batch
is part of the saved checkpoint so resume can regenerate it.

## Data and persistence

`mainapp/models.py` defines one `HistoryEntry` per saved workflow:

- `user` - owner; history is scoped to the authenticated user.
- `kind` - `solver`, `generator`, or `graph`.
- `status` - `in_progress`, `complete`, or `failed`.
- `title` - short server-generated label (problem/concepts/expression).
- `payload` - JSON snapshot of inputs and output/content.
- `checkpoint` - JSON resume state (partial content/reasoning or completed
  parts/batch position); cleared when complete.
- `pdf` - optional uploaded PDF under `media/history/%Y/%m/`, plus filename,
  content type, and size metadata.
- timestamps for creation, last save, and completion.

Indexes support listing by user, recency, status, and kind. The service layer
validates payload/checkpoint size, scopes every read/write to the current user,
and deletes attached PDF files when an entry is deleted. Retention is applied
only by the `purge_old_history` management command, not by a background task.

Image uploads are not stored as part of history; the transcribed problem text is
stored instead. Generator saves store completed batch text and the next batch
position. Graph saves store the mathematical spec (expressions, parameter,
ranges) rather than canvas pixels or transient pan/zoom state.

SQLite and PostgreSQL both run the same migrations. PDF binaries are media
files, not database rows; back up `media/` alongside the database when
preserving generated documents.

## PDF and LaTeX pipeline

`utility_scripts/pdf.py` and `utility_scripts/documents/` implement a shared
pipeline:

1. Validate that the content is complete and non-empty, and enforce the PDF
   content-size limit.
2. Strip internal markers, extract the model's `\title`, and normalize the body.
3. For generator documents, extract `mathllmanswer` and `mathllmsolution`
   blocks (and the hints/answers structure) so the answer key and worked
   solutions can be placed on separate pages. Solver documents keep answer and
   solution prose inline.
4. Build a controlled header with the title, MathLLM name, model, elapsed time,
   branch/techniques when applicable, and start/end times.
5. Compile with `pdflatex` using non-interactive, halt-on-error,
   file-line-error, and no-shell-escape settings in a temporary directory.
6. Return the PDF bytes, store them for the current export/preview, and expose a
   token that maps to the named file.

LaTeX validation/normalization lives in `utility_scripts/latex_contract.py`.
It allows a controlled set of environments and commands, escapes text
specials, and rejects unsupported or unbalanced structures before compilation.
The builder also sanitizes download filenames and uses metadata-driven names
such as `mathllm-solver-...` / `mathllm-generator-...` with a timestamp. History
exports use `mathllm-history-<pk>.pdf`.

Generated results and PDF previews are kept in the system temporary directory
with one-hour expiry. If a token or preview expires, the export must be retried
or the result regenerated.

## Configuration and startup

`mathllm/settings.py` reads environment variables and builds the database and
Ollama settings. `dev.ps1`/`dev.sh` load `.env`; direct `manage.py` runs do not.
`manage.py` performs a bounded Ollama preflight for `runserver` in debug mode
and logs model problems without blocking startup indefinitely. A Django system
check warns when a role requests more output tokens than its context window.

The app uses Django's staticfiles machinery for CSS/JS in development. There is
no production collectstatic/deployment runbook in this documentation pass.

## Tests

The test suite covers solver/generator orchestration, validation, streaming and
resume behavior, history ownership/purging, LaTeX/PDF generation and filenames,
LLM control, Ollama errors, and UI/style contracts. Tests are the source of truth
for behavior; see [development](development.md) for how to run them.
