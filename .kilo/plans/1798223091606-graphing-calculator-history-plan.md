# Graphing Calculator and Account History Plan

## Goal

Add a standalone, interactive Graphing Calculator and a Django-owned history for past Solver, Generator, and Graphing Calculator work. Anonymous users can use the three features, but history is account-only: saving, viewing, restoring, and deleting history require a login. The save action is disabled for anonymous users with a tooltip explaining that an account is required.

## Resolved scope decisions

- **Graphing Calculator:** standalone `/graph/` page, interactive in the browser. No Manim and no server-rendered video.
- **Graph scope:** 2D explicit Cartesian functions (`y = f(x)`), multiple equations, zoom/pan, trace, table of values, and one animatable parameter. Parametric/polar/implicit/inequality/3D are out of scope for v1.
- **Animation:** live client-side parameter sweep (play/pause/reset/speed). No video, GIF, or Manim render.
- **AI:** the calculator is deterministic and user-driven. No AI-generated graph proposals in v1.
- **Accounts:** required for history/saving, not for using the three features. Anonymous users can use Solver, Generator, and the Graphing Calculator; their Save to history action is disabled and shows a hover tooltip that an account is required. Logged-in users can save, view, restore, and delete their own history. Homepage/About/LLMs remain public. Use Django's default `User`; signup collects username, optional email, and password. Signup can auto-login.
- **Auth scope:** no email verification, password reset, or account-deletion flow in v1. These are explicitly out of scope; retention handles cleanup. If added later, account deletion should cascade to history and files.
- **History:** one global `/history/` page, user-owned, reachable only after login. Entries are created by an explicit Save to history/Save graph action, not automatically on completion. Anonymous users have no entries and cannot save. One entry per saved workflow, not per stream chunk or pan/zoom.
- **History entry timing/save points:**
  - Solver/Generator: Save progress can be used while streaming; it cancels the active run and creates/updates an in-progress entry with the latest checkpoint. After completion, Save to history/finalizes the entry. Saving is explicit, not automatic, and anonymous users cannot create an entry. If the user saved progress and later resumes/completes, update the same entry rather than creating a duplicate.
  - Graphing Calculator: explicit Save graph creates the entry, not automatically on pan, zoom, or trace.
- Anonymous users can use the features and PDF downloads, but cannot save; the save control is disabled with a tooltip requiring an account. If they log in during an active run, reload the feature page so the save/resume controls become available; anonymous runs that are never saved leave no history row.
- **History actions:** open details, resume in-progress entries, restore saved inputs/output without re-running the model for completed entries, download a stored PDF where available, generate a PDF from stored content when missing, and delete one entry or all entries.
- **Retention:** default 30 days, configurable. A management command (`purge_old_history`) deletes expired rows and PDFs; run it from cron/systemd or a scheduled job. In-progress entries are subject to the same retention. Users can delete entries immediately.
- **PDF:** stored as a file with the history record; restored downloads are exact. If missing, generate from stored LaTeX/spec and attach it. PDF generation is not partially resumable.
- **Out of scope:** Manim/videos, sharing, cross-feature collaboration, graph export video, and the extra graph types listed above.

## Architecture

### Authentication

- Add Django auth URLs/templates for signup, login, and logout. Use `django.contrib.auth` defaults and password validators.
- Add `LOGIN_URL`, `LOGIN_REDIRECT_URL`, and `LOGOUT_REDIRECT_URL` settings.
- Do not require login for normal feature use: Solver page/generation/PDF, Generator page/generation/PDF, `/graph/`, and their existing download paths remain available anonymously.
- Require login for saving history, `/history/`, history detail/restore/delete, and PDF attachment to a saved history entry. The Save to history action is disabled for anonymous users with a tooltip explaining that an account is required; do not expose a save path that accepts anonymous writes.
- Homepage/About/LLMs remain public.
- Validate `next` redirects to internal URLs.
- Use POST for logout.
- Add a compact auth/history entry point to the page shell or homepage; do not redesign the existing theme.
- Production cookie settings should set `SESSION_COOKIE_SECURE`, `HTTPONLY`, and `SAMESITE` appropriately; CSRF remains enabled.

### History data model

Add models in `mainapp` (or a small dedicated app, but `mainapp` matches the current structure). A single `HistoryEntry` table is sufficient and keeps the history UI shared:

- `user`: FK to `settings.AUTH_USER_MODEL`, `on_delete=CASCADE`, indexed/related name.
- `kind`: choices `solver`, `generator`, `graph`.
- `status`: choices `in_progress`, `complete`, `failed`; saved progress starts `in_progress`, completed work becomes `complete`, terminal errors `failed`.
- `title`: server-generated short label (truncated problem/equation/options), max ~200 chars.
- `payload`: JSONField with the validated workflow snapshot and request inputs.
- `checkpoint`: nullable JSONField holding the exact resume state (partial final content/reasoning for Solver, completed parts/current batch for Generator). Null when complete or when no checkpoint is needed.
- `pdf`: FileField, nullable/blank, uploaded under a generated path such as `history/%Y/%m/`.
- `pdf_filename`, `pdf_content_type`, `pdf_size_bytes`: metadata for downloads.
- `created_at`, `last_saved_at`, `completed_at`: timestamps; `last_saved_at` updates on each save/resume progress.
- Indexes: `(user, -created_at)`, `(user, status, -created_at)`, and `(user, kind, -created_at)`.

Payload contracts:

- **Solver:** source (`text`/`image`), problem/transcribed problem, branch, techniques, additional guidance, final or partial solution, model name, and completion metadata. Store the transcription, not the uploaded image bytes, to limit storage/privacy exposure. A saved-progress entry stores partial content in `payload` and the exact resume state/reasoning in `checkpoint`.
- **Generator:** options (concepts, style, difficulty, count, include solutions), completed parts or partial current batch, model name, and completion/progress metadata. A saved-progress entry stores completed parts in `payload` and the current batch/resume state in `checkpoint`.
- **Graph:** schema version, expressions (safe expression/LaTeX pairs), colors/styles, axis ranges, parameter name/min/max/current value, and any saved view settings that affect the mathematical result. Do not store pixel-level pan/zoom state.

Validate each payload by kind in a service layer. Use a strict schema and reject unknown/oversized structures. Do not use `eval` or store executable JavaScript.

### History service and capture

Create a history service module with functions for create/read/update/delete/purge and per-kind payload validation. Every write requires an authenticated user; anonymous requests are rejected, and the UI disables the corresponding action.

- **Save checkpoints:** the client submits the latest in-flight content/reasoning (Solver) or completed parts/next batch (Generator) with the save request; the server cancels the run and persists that checkpoint. The UI is the source of the in-flight text, and the checkpoint may lag by one chunk/batch if the server were to use server-side state.
- **Save progress:** an authenticated endpoint takes `run_id`, cancels the run via the run controller, and creates or updates a history entry with status `in_progress`, `payload`, and `checkpoint`. It returns the entry ID and status. Anonymous users get a disabled control/tooltip, and the endpoint rejects anonymous writes. If saving fails, show an error; the run/cancel state should be handled consistently. There is no automatic entry on stream completion.
- **Finalize after completion:** if an entry exists from Save progress, update it with the final content/status `complete`; otherwise create it from the completed content/metadata. The entry has a nullable PDF. If the user saved progress and then resumed/completes, update the same entry rather than creating a duplicate.
- **Resume:** an `in_progress` entry has a Resume action that opens the feature with the checkpoint and a Continue button. The server starts a continuation run tied to the entry, using a `resume` continuation prompt built from the checkpoint content/reasoning and original request metadata (reuse the existing continuation-message logic with a new resume reason). Duplicate/active-run locking is not fully enforced in the first pass; the UI should guard re-entry where practical. The server updates the same entry on progress/save/completion. Solver resume continues from the saved content/reasoning checkpoint. Generator resume continues from stored completed parts/batch state; if the user saved mid-batch, the current batch is marked pending and regenerated on resume. If no batch completed, the entry is an incomplete draft and Resume restarts generation or prompts the user; the UI never presents a partial set as complete.
- **Restore completed entries:** server-side restore routes load the entry by ID, check ownership, prefill the form/result, and render the saved output without re-running the model. Do not trust a client-supplied payload as the source of truth.
- **Save/PDF order:** save/finalize the content first, then generate/download the PDF for that entry; the PDF view verifies ownership and attaches the file/metadata. PDF generation is not partially resumable. If a PDF was generated before saving, it remains a standalone export and is not attached; the user can regenerate it after saving. If PDF generation fails, the entry remains and can retry.
- **Graph save:** `POST /graph/save/` validates the graph spec and creates a Graph entry for the authenticated user; anonymous requests are rejected and the UI action is disabled with the account tooltip. Return the entry ID and a restore link.
- **Delete:** POST with CSRF; delete the file and row in one service operation, tolerating missing files. Support individual delete and clear-all.
- **PDF access:** serve stored PDFs through a login/ownership-checked view, not by exposing media URLs directly. Use `FileResponse` with appropriate content disposition and cache headers.

### Graphing Calculator

- New route/template/JS/CSS following existing page conventions.
- Vendor client libraries locally (for example Plotly for chart interaction and a math expression evaluator such as mathjs) rather than relying on a runtime CDN. Include license/attribution files if vendored.
- Input: one equation per row, supporting `y = ...`; parse the right-hand side with the client evaluator and validate server-side on save. Limit equation count, expression length, sample count, axis ranges, and parameter range.
- Render with zoom/pan, trace/hover, a table of values, and a parameter slider. “Animate” sweeps the parameter in the browser with play/pause/reset/speed. No server rendering or video.
- Save captures the mathematical state: expressions, styles, ranges, parameter name/range/current value. It does not capture transient pan/zoom/trace state.
- Restore reloads the saved graph and renders it from the validated payload.
- Server-side expression validation: use a safe parser/evaluator (for example SymPy or an equivalent restricted parser) and a strict JSON schema; never pass payload strings into `eval` or browser `eval`.

### History UI

- `/history/`: login-required list, paginated (start with 25 per page), filterable by kind, showing kind, title, status, progress (for example, batch/part count or completion state), timestamp, and available actions.
- During Solver/Generator streaming, show a Save progress control for logged-in users. Anonymous users see it disabled with a hover tooltip that an account is required, plus an accessible explanation for keyboard/screen-reader users. Saving cancels the run, creates/updates an `in_progress` entry, and shows a confirmation/link. After completion, show Save to history or an update/saved state; do not create a duplicate entry if one exists from progress.
- Resume/Paused entries show Resume in the list and detail. Resume opens the feature with the checkpoint and a Continue button; completed entries show Restore, which does not re-run the model.
- `/history/<id>/`: detail view for the owner. Show status, saved content/progress, checkpoint summary, metadata, PDF action, Resume (if applicable), Restore, and delete. Graph shows the restored graph, save-state summary, restore, and delete.
- Restore routes per feature prefill the corresponding form and display the saved output/PDF; no model re-run. Resume routes start a new continuation run only after the user clicks Continue.
- Empty state, pagination controls, filter state, status/progress labels, deletion confirmation, and error/empty-file states.
- Keep the existing visual language and accessibility patterns; use text alternatives for graph content and avoid autoplaying anything.

### Retention and cleanup

- `HISTORY_RETENTION_DAYS = 30` and `HISTORY_PAGE_SIZE = 25` settings, with `.env.example` entries.
- Add a management command (for example `purge_old_history`) that deletes expired entries and their files, logging counts but not content. Run it via cron/system timer or deployment schedule.
- On individual/all delete, remove files as well as rows. Handle missing files and orphaned files with logging/cleanup.
- Ensure media storage is persistent and backed up in deployments; SQLite is acceptable for low volume, but production should use a persistent database/media strategy.

## Migration and rollout

1. Add auth URLs/templates and login-required behavior only for history/save; verify Solver/Generator/Graph remain usable anonymously and History/save is blocked/redirected for anonymous users.
2. Add history models/migrations and the history service; implement explicit save/finalize actions and PDF attachment; build the global history list/detail/restore/delete.
3. Add server-side run checkpointing, Save progress (cancel and persist checkpoint), and Resume/continue flows for Solver and Generator, including continuation prompts and duplicate-run prevention. Add the generator batch/pending-batch behavior.
4. Add the standalone Graphing Calculator with save/restore and live parameter animation.
5. Add retention command/settings and run migrations; verify existing solver/generator behavior, PDFs, checkpoints, and resumes still work.
6. Add tests and a short manual pass through all three features, including mid-generation save and later resume.

## Validation

- Auth: signup/login/logout, unauthenticated redirects, safe `next`, ownership checks.
- History: explicit save by a logged-in user creates an entry; anonymous save is disabled/tooltip and creates no row; mid-stream Save progress cancels the run and persists the latest checkpoint; Resume continues and completes the same entry without creating a duplicate; no entry on cancellation/error unless the user saved progress; PDF attached/retried; restore of completed entries does not re-run the model; delete removes file and row; clear-all; pagination/filter; unauthorized access denied; retention purge removes row+file, including in-progress entries. Anonymous PDF export/use of features still works.
- Resume: verify continuation uses the saved checkpoint rather than restarting, final validation still runs, duplicate/active runs are blocked, generator mid-batch saves mark the pending batch and regenerate it on resume (or restart/prompt if no batch completed), and the UI accurately shows partial/remaining progress.
- Graph: schema/expression validation; save/restore; parameter animation; no arbitrary code execution; browser rendering/table/trace/zoom controls.
- Regression: existing Solver/Generator flows, PDF generation/downloads, template/theme behavior, and existing tests still pass.
- Manual check: log in as two users, create work in each feature, save mid-generation, resume later, confirm history isolation, restore, PDF download, deletion, and browser-refresh recovery.

## Risks/notes

- PDF attachment requires plumbing `history_id` from the save/finalize action into the PDF request; keep the old standalone PDF path working as a fallback.
- Save progress depends on the client submitting the latest in-flight content before the tab is closed; if the process crashes or the user closes the tab without saving, unsaved progress is lost. Explicit saving is required, and the UI should explain that the run is paused rather than silently discarded.
- Resume must use a continuation prompt built from the checkpoint, not a fresh request that restarts or repeats content. Final validation still applies. Generator pending batches may be regenerated, so the UI should describe the result as partial and let the user complete it.
- Checkpoints can include substantial reasoning/content; apply size limits and save at a safe checkpoint boundary if a limit is reached. The checkpoint should not contain executable code or untrusted HTML.
- The save endpoint must reject anonymous writes server-side, not only rely on the disabled UI. Active runs need a per-entry duplicate/lease guard so two tabs cannot resume or save the same entry concurrently.
- If a user logs in mid-run, the authenticated save/resume action can use the server-tracked checkpoint; if the run ID is gone or the process restarted, saving/resuming is unavailable. Anonymous runs that are never saved leave no history row.
- Image Solver inputs store transcription, not the uploaded image, unless a later decision requires the original.
- Storing PDFs on local media requires persistent storage and cleanup; use ownership-checked serving rather than direct static URLs.
- Account deletion, email verification, and password reset are out of scope for v1; note this to users/support if relevant.
