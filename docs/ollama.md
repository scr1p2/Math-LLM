# Ollama and models

The Solver and Generator use models served by Ollama. The app does not expose
in-app model selection: choose models with environment variables and restart
the server. The `/llms/` page shows the currently configured models and is
informational only.

This page covers model roles, setup, streaming behavior, context/output limits,
timeouts, and cancellation. For configuration variables in one place, see
[configuration](configuration.md); for fixes, see
[troubleshooting](troubleshooting.md).

## Model roles

| Role | Environment variable | Default | Used for |
| --- | --- | --- | --- |
| Vision | `OLLAMA_VISION_MODEL` | `qwen2.5vl:7b` | Transcribing an uploaded problem image. |
| Solver/text | `OLLAMA_TEXT_MODEL` | `deepseek-r1:8b` | Solving typed or transcribed problems. |
| Validator | `OLLAMA_VALIDATOR_MODEL` | Same as the text model | Classifying whether input is a math problem before solving. |
| Generator | `OLLAMA_GENERATOR_MODEL` | Same as the text model | Writing practice problem sets. |

Leaving `OLLAMA_VALIDATOR_MODEL` or `OLLAMA_GENERATOR_MODEL` empty makes that
role use `OLLAMA_TEXT_MODEL`. Point the validator at a small, non-reasoning
instruct model for faster validation; a reasoning validator can consume most of
its output budget before returning a verdict.

The vision model must report the `vision` capability. The startup and
`check_ollama` checks verify the text and vision models and that capability; if
you configure a separate generator model, pull and verify that model too.

## Start and connect

Start the Ollama application or run `ollama serve`. The default API address is
`http://localhost:11434`.

- Set `OLLAMA_HOST` when Ollama listens on another address or port.
- Set `OLLAMA_API_KEY` for a remote or authenticated Ollama endpoint. The app
  sends it as a Bearer token.
- Pull pinned model tags rather than `:latest`:

  ```powershell
  ollama pull qwen2.5vl:7b
  ollama pull deepseek-r1:8b
  ```

  Use `ollama list` to see what is installed.

Verify the service and model configuration:

```powershell
.\dev.ps1 check_ollama
.\dev.ps1 check_ollama --probe
```

The plain check reports reachability, missing models, and a missing vision
capability. The probe sends a tiny request to the solver and generator roles and
reports whether reasoning is emitted separately from final-answer content. If a
role emits reasoning but no final answer, it warns you to increase the output
budget or use a non-reasoning model for that role.

At startup, `runserver` in debug mode performs the same check with a bounded
wait. Missing models are logged as actionable warnings; a stopped Ollama service
does not block startup forever. Set `SKIP_OLLAMA_CHECK=True` or pass
`--skip-ollama-check` to skip the preflight. The wait is bounded by
`OLLAMA_STARTUP_ATTEMPTS` and `OLLAMA_RETRY_INTERVAL_SECONDS`, with
`OLLAMA_REQUEST_TIMEOUT_SECONDS` for each request.

## Streaming, reasoning, and output

The Solver streams the model's private reasoning separately from the final
LaTeX solution. The interface can show the reasoning and the techniques the
model reports trying; those technique markers are kept out of the final
mathematics. The Generator streams the problem set itself. Generator reasoning
is off by default, and the Generator UI does not present a separate reasoning
panel.

The Solver and Generator "Deeper reasoning for harder problems" checkbox raises
that run's working context to 65536 tokens and quadruples its output budget
(`num_predict`). It does not change the model or its reasoning mode, and it is
saved/restored with the workflow. Leave it off for simple requests; it may be
slower and use more memory.

Prompts live in `prompts/`. The Solver prompt asks for a titled, step-by-step
LaTeX document and private technique markers; the Generator prompt asks for a
numbered problem set with optional answers, worked solutions, or hints. The
shared completion marker marks the end of a response, and a missing marker is
treated as an incomplete stream even if the transport closes cleanly.

### Context and output limits

| Variable | Default | Purpose |
| --- | --- | --- |
| `OLLAMA_TEXT_NUM_CTX` | `32768` | Context window for the solver/text role. |
| `OLLAMA_TEXT_NUM_PREDICT` | `-1` | Maximum solver output tokens; `-1` or `0` means unlimited. |
| `OLLAMA_GENERATOR_NUM_CTX` | `32768` | Context window for the generator role. |
| `OLLAMA_GENERATOR_NUM_PREDICT` | `-1` | Maximum generator output tokens; `-1` or `0` means unlimited. |
| `OLLAMA_GENERATOR_TEMPERATURE` | `0.7` | Generator sampling temperature. |
| `OLLAMA_VALIDATOR_NUM_CTX` | `8192` | Context window for the validator. |
| `OLLAMA_VALIDATOR_NUM_PREDICT` | `8192` | Validator output budget. |
| `OLLAMA_VISION_NUM_CTX` | `8000` | Context window for the vision model. |
| `OLLAMA_VISION_NUM_PREDICT` | `4000` | Vision output budget. |
| `OLLAMA_GENERATOR_BATCH_SIZE` | `2` | Problems per generator model call. |
| `OLLAMA_GENERATION_MAX_ATTEMPTS` | `2` | Maximum model attempts/continuations for one generation. |
| `OLLAMA_GENERATION_DEADLINE_SECONDS` | `0` | Overall deadline for one solver/generator model call; `0` means no deadline. |

Ollama treats a negative `num_predict` as unlimited. The app also treats `0`
and non-numeric output values as unlimited when deciding how to report a budget.
`num_ctx` is the hard ceiling for the prompt plus reasoning plus answer. For
deeper reasoning, raise the text/generator contexts to `65536` when VRAM allows;
the deep-reasoning option uses `65536` for its run and multiplies the configured
output budget by four (`num_predict * 4`). A `-1` unlimited value becomes `-4`,
which remains unlimited.

The validator and vision roles keep their smaller caps. Do not set those to
`-1` unless you have deliberately chosen unbounded validation or transcription.
The Solver and Generator default to literal unlimited output with a 32768-token
context. Unlimited generation has no total wall-clock cap, so use the cancel
control or set `OLLAMA_GENERATION_DEADLINE_SECONDS` for shared or CI use.
Unlimited runs do not report token budget/usage metrics in the live status log.

When a response reaches the output/context limit, the app treats it as a
continuation checkpoint and resumes from the prior reasoning, draft, and any
live guidance instead of starting over. Reaching the limit is expected when a
problem needs more room; repeated continuations are fragile, so size the context
for the full answer when possible. If the continuation limit is reached, the run
is reported incomplete and a PDF will not be produced from partial mathematics.
Generator requests are split into batches so one long response cannot consume
the whole output budget; completed batches are assembled and normalized before
the result is stored.

## Timeouts

| Variable | Default | Purpose |
| --- | --- | --- |
| `OLLAMA_CONNECT_TIMEOUT_SECONDS` | `10` | Connection timeout for Ollama requests. |
| `OLLAMA_WRITE_TIMEOUT_SECONDS` | `30` | Write timeout for Ollama requests. |
| `OLLAMA_POOL_TIMEOUT_SECONDS` | `10` | Connection-pool timeout. |
| `OLLAMA_STREAM_IDLE_TIMEOUT_SECONDS` | `0` | Idle timeout for solver, generator, and vision streams; `0` means unlimited. A positive value caps waiting for the first chunk and between chunks. |
| `OLLAMA_VALIDATOR_TIMEOUT_SECONDS` | `0` | Whole non-streaming validator request; `0` means unlimited. |
| `OLLAMA_GENERATION_DEADLINE_SECONDS` | `0` | Overall deadline for one solver/generator model call; `0` means unlimited. |
| `PDFLATEX_TIMEOUT_SECONDS` | `0` | Wall-clock limit for `pdflatex`; `0` means unlimited. |
| `OLLAMA_REQUEST_TIMEOUT_SECONDS` | `10` | Request timeout used by the startup preflight and `check_ollama`. |

Set a positive timeout when you want to stop stalled model calls automatically.
Unlimited generation has no total wall-clock cap, so a hung model can keep a
request running until you cancel it. When running behind a WSGI/ASGI server,
raise or disable that server's request timeout as well; for example, gunicorn's
default 30-second timeout still applies unless you pass `--timeout 0` or a
larger value. This documentation covers local development, not production
tuning.

## Cancellation and steering

- Closing or refreshing a tab during an active model stream aborts the request.
  The server logs the disconnect, cancels the model stream, and closes the Ollama
  response stream when the worker processes it.
- Use the visible cancel control while a run is active. The browser may also ask
  you to confirm leaving/refreshing; the in-app banner says the run will stop.
- "Save progress" cancels the active run and stores a checkpoint. Resume later
  continues from that checkpoint; a completed entry can be restored without
  re-running the model.
- Live guidance is queued and applied after the current chunk. Each message is
  limited to 500 characters, up to four can be queued, and the queue returns a
  busy response when full. Submit with the Send guidance button or
  Ctrl+Enter/Cmd+Enter.
- A resume reconstructs the saved inputs, content/reasoning (Solver) or
  completed parts/batch position (Generator). If a Generator batch was still
  pending when progress was saved, that batch is regenerated on resume.

See [troubleshooting](troubleshooting.md) for model, vision, timeout, and PDF
failures.
