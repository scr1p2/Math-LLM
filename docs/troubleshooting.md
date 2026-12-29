# Troubleshooting

Use this page when a request fails, a model/PDF step is unavailable, or data
seems missing. Each entry starts with the symptom, likely cause, and practical
fix. For configuration values, see [configuration](configuration.md); for model
behavior, see [Ollama](ollama.md).

General guidance: check the server console first, then reproduce with a minimal
problem/selection. If a run is incomplete, cancel or restart it rather than
retrying a partial PDF export. For model/content failures, regenerate the result
after fixing the cause; for stale tokens or expired previews, retry the export
or regenerate.

## Ollama is unreachable

**Symptom:** connection errors, `check_ollama` fails, or the UI reports that it
could not reach Ollama.

**Likely cause:** Ollama is not running, is listening on another address/port,
or the app cannot reach it (firewall/VPN/container networking).

**Try:**

- Start the Ollama application or run `ollama serve`.
- Confirm `OLLAMA_HOST` matches the endpoint (default
  `http://localhost:11434`).
- For a remote Ollama, verify network access and any API key
  (`OLLAMA_API_KEY`).
- Run `.\dev.ps1 check_ollama` (or `./dev.sh check_ollama`) after restarting
  the app.

If Ollama is intentionally stopped, the development server should still start
after its bounded startup wait; model requests will fail until it is available.

## A model is missing

**Symptom:** `check_ollama` reports a model is not installed, or a request
returns a 404/model-not-found error.

**Likely cause:** the configured model has not been pulled, or the model name
changed without pulling the new tag.

**Try:**

- Run `ollama list` to see installed tags.
- Pull the configured model, for example:
  `ollama pull qwen2.5vl:7b` and `ollama pull deepseek-r1:8b`.
- If you set a separate `OLLAMA_GENERATOR_MODEL`, pull that model too; the
  startup/check focus is on the text and vision models.
- Restart the app after changing model variables.
- Use explicit tags rather than `:latest` so the same model is used.

## The vision model lacks image support

**Symptom:** image transcription fails with an unsupported-image/mmproj error,
or `check_ollama` says the vision model does not report the `vision`
capability.

**Likely cause:** `OLLAMA_VISION_MODEL` points to a text-only model, or the
model is installed without its multimodal projection.

**Try:**

- Install a multimodal/vision model and set `OLLAMA_VISION_MODEL` to it.
- Re-run `check_ollama` and, if needed, pull the full model package.
- Use text input as a workaround while the vision model is fixed.

Do not set the vision role's output budget to `-1`; keep it bounded.

## Validation is slow or fails

**Symptom:** solves take much longer than expected, time out, or return "could
not verify that this is a math problem."

**Likely cause:** the validator is a reasoning model that spends its output
budget on hidden reasoning, or its timeout/output cap is too small for that
model.

**Try:**

- Set `OLLAMA_VALIDATOR_MODEL` to a small, non-reasoning instruct model (for
  example a 3B-class model) and restart.
- If the validator must be a reasoning model, raise
  `OLLAMA_VALIDATOR_TIMEOUT_SECONDS` and give it enough output budget; expect
  slower validation.
- Check the server logs for validator timeout/unparseable verdicts.
- Retry once with a clean problem. If it persists, fix the validator model before
  retrying repeatedly.

## Timeouts and stalled requests

**Symptom:** requests hang, stream idle errors appear, generation stops, or the
web server returns a gateway/timeout error.

**Likely cause:** a model is loading/slow, a timeout is too small, generation is
unlimited, or an upstream WSGI/ASGI server has a shorter request timeout.

**Try:**

- Distinguish the timeout: stream idle (first chunk/between chunks), validator
  whole-request, generation deadline, or `pdflatex`.
- Increase the relevant setting or use a smaller/faster model. `0` means
  unlimited for the model/PDF timeouts; positive values cap them.
- For a WSGI/ASGI server, raise or disable its request timeout as well (for
  example, gunicorn's `--timeout 0` or a larger value).
- Use the cancel control to stop a run you no longer need, then retry.
- If PDF compilation is the stall, check `PDFLATEX_TIMEOUT_SECONDS` and the
  compiler log; a huge document may need more time or a smaller input.

## Context length, incomplete runs, and repeated continuations

**Symptom:** "context length"/too-large errors, a run ends incomplete, the UI
says it is continuing, or the continuation limit is reached.

**Likely cause:** the prompt plus reasoning plus answer exceeds `num_ctx`, the
output limit is hit repeatedly, or the continuation budget is exhausted.

**Try:**

- Raise `OLLAMA_TEXT_NUM_CTX` or `OLLAMA_GENERATOR_NUM_CTX` (for example
  `65536`) when VRAM allows; the deep-reasoning option uses 65536 for its run.
- Reduce the number of generator problems/concepts or simplify the solver
  problem.
- Keep the deep-reasoning option for genuinely hard work; it adds context but
  may use more memory/time.
- If the continuation limit is reached, the run is incomplete. Fix the context
  or input size, then regenerate/retry; do not expect a PDF from partial math.
- Repeated continuations are fragile. Prefer a larger context for the full
  answer when possible.

## Empty output, malformed LaTeX, or PDF compile errors

**Symptom:** the model returns empty content, the result is marked invalid, or
PDF export fails with a LaTeX/compilation error.

**Likely cause:** an empty/unusable model response, a LaTeX validation failure,
a missing `pdflatex`, or a compiler error in the generated body.

**Try:**

- Check the server log for the validation/compilation diagnostic and line
  number.
- Retry the solve/generation, or use a different/more capable model and
  appropriate settings. For generators, reduce the batch/count if the output is
  oversized.
- If `pdflatex` is missing, install a TeX distribution and ensure it is on
  `PATH`; restart the app.
- If compilation fails, the LaTeX source may still be available for inspection
  or download, but the PDF should not be used. Regenerate after correcting the
  cause.
- Avoid treating a partial stream as complete; PDF export refuses partial
  mathematics.

Missing `pdflatex` is a local environment issue, not a model failure. PDF
compilation has no default wall-clock limit; set `PDFLATEX_TIMEOUT_SECONDS` if
you need a cap.

## Expired PDF result or preview

**Symptom:** the PDF endpoint says the result/preview expired or does not exist.

**Likely cause:** the short-lived result token or preview file expired (about
one hour) or was cleaned up.

**Try:**

- Re-run the export/PDF action from the current result, or regenerate the
  solution/problem set if the original result is gone.
- For a complete history entry, retry the history PDF action; it can render
  from stored content when no PDF is attached.
- Graph entries do not have a PDF export in this build.

## Database and migration errors

**Symptom:** startup/migrate errors, "no such table", PostgreSQL connection
failures, or data missing after switching databases.

**Likely cause:** wrong `DB_ENGINE`/`DB_NAME`/credentials, PostgreSQL not
running, migrations not applied, or expecting an engine switch to copy data.

**Try:**

- Check `DB_ENGINE`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, and
  `DB_PORT` in the environment actually loaded by the app.
- Ensure PostgreSQL is running and the role/database exist.
- Run `.\dev.ps1 migrate` (or `./dev.sh migrate`) against the selected database.
- Remember that changing `DB_ENGINE` does not copy data. Back up `db.sqlite3`
  and `media/`, then migrate/recreate accounts and history, or use
  `dumpdata`/`loaddata` with content types/permissions and verify logins and
  history. PDF/media files are separate from the database.
- Confirm the app and any scheduled purge command use the same database.

## Image upload problems

**Symptom:** the image is rejected, the upload fails, or transcription errors.

**Likely cause:** the file exceeds the 15 MB upload limit, is not a readable
image, is corrupted, or is too large/complex for the vision payload.

**Try:**

- Use a smaller PNG/JPEG screenshot or crop to the single problem.
- Retry with a different file/format supported by the browser/server.
- Check the server log for image/vision errors.
- If the image is very large, the app prepares/downsizes it, but a severely
  large or corrupted file may still fail. Use text input as a workaround.

## History entries missing or retention

**Symptom:** an entry is absent, pagination looks short, or old work disappeared.

**Likely cause:** you are not signed in as the owner, the entry was deleted,
or it is older than `HISTORY_RETENTION_DAYS` and a purge ran. Purging is not
automatic; `purge_old_history` must be run.

**Try:**

- Confirm you are signed in and looking at your own History; entries are
  user-scoped.
- Run `.\dev.ps1 purge_old_history` (or `./dev.sh ...`) only when you intend to
  purge; use `--days` for a one-off override.
- Check retention settings and any scheduled purge job.
- Deleted entries and their PDFs are not recoverable from the app. Export or
  save important work sooner.

## Static files, theme, or console assets

**Symptom:** unstyled pages, missing scripts, a theme flash, or 404s for CSS/JS.

**Likely cause:** stale browser cache, static files not served, or the server
was not restarted after asset changes.

**Try:**

- Hard-refresh the browser and clear cached CSS/JS if needed.
- Ensure the development server is running and static serving is available.
- Check the browser network/console for the exact 404 path.
- Restart the app after server-side changes; static changes usually need a
  hard refresh rather than a restart.

## Logs are not visible

**Symptom:** the console is silent despite activity.

**Likely cause:** `DJANGO_DEBUG` is false, which disables the development
console handler, or the log level filters the messages.

**Try:**

- Set `DJANGO_DEBUG=True` locally to see development logs (do not use debug
  mode outside local development).
- Adjust `DJANGO_LOG_LEVEL` if needed.
- Check the process terminal/log capture; some deployments redirect logs
  elsewhere. This documentation covers local development, not production log
  shipping.

## Anonymous save is disabled

**Symptom:** the Save controls are disabled or show that an account is
required.

**Expected behavior:** anonymous users can use the Solver, Generator, and
Graphing Calculator and download standalone PDFs, but saving/resuming and
History require an account. Sign up or log in, then save. If you are signed in
and the controls are still disabled, reload the page so the auth state is
reflected.
