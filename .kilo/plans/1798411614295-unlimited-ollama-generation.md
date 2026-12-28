# Unlimited output, calculator guide, deeper reasoning, and active-run protection

## Plain-language summary

- The solver and generator can work for as long as the model needs; output is
  not cut off at a fixed length.
- The Solve and Generate pages have an optional setting,
  "Deeper reasoning for harder problems." Turn it on when a problem is
  challenging and you want the model to take more time and think more. It gives
  the model more room to work; it may be slower and use more of your computer's
  memory. Leave it off for simple or quick requests. It does not change the
  model or its reasoning mode. The setting applies to that run and is restored
  when you resume saved work.
- While the model is working, a banner says "The model is still running..." and
  explains that closing or refreshing the tab will stop the run. If you try to
  close or refresh, the browser asks you to confirm. Choosing to stay keeps the
  run going; choosing to leave stops it. A "Stay" button can hide the banner
  but keeps the protection. The warning covers transcription, solving,
  generating, and resuming saved work. On mobile or force-quit the warning may
  not appear; only saved, in-progress work can be resumed, so unsaved work is
  lost if the tab closes.
- The graphing calculator includes a visible "How animation works" guide and
  starts with an example that actually animates.

## Current state (verified)

- Unlimited output is implemented for the solver and generator; the validator
  and vision keep their existing caps. `.env`, defaults, the example, and the
  README are updated. The full suite passes (259 tests), and `manage.py check`
  reports no issues.
- The animation guide is implemented: an open-by-default panel, a default
  equation that includes the parameter, styles, and a page test. The full suite
  and system check pass.
- Solver/generator use server-sent event streams. If the tab closes or the
  request is aborted, the existing client abort and server disconnect handling
  cancel the run. Resume reconstructs inputs/metadata from saved history, and
  a `deep_reasoning` flag is stored in metadata and passed on resume.
- The deeper-reasoning option plumbing and the running banner/leave guard are
  implemented; the full suite passes (270 tests) and `manage.py check` is
  clean. The banner/guard still needs a manual browser click-through because no
  browser automation is available.
- The generation runner accepts per-request options, and the solve/generate
  entry points now pass a merged deep-reasoning option to `GenerationRun`.
- The environment has no browser automation, so browser behavior needs manual
  validation.

## Decisions (confirmed)

1. Deeper reasoning is a default-off checkbox,
   "Deeper reasoning for harder problems," on the Solve and Generate forms.
   When checked for a Solve/Generate request, it gives that request a larger
   working context than the default; output remains unlimited; the model and
   reasoning mode stay unchanged; validator/vision are unaffected. The choice is
   per run and is saved/restored on Resume. The server accepts only on/off and
   never uses an arbitrary value or silently falls back. Image transcription is
   unaffected; PDF export from completed content is unaffected unless a code
   path re-solves, in which case the same setting must be passed. Use it for
   challenging problems, not routine ones.
2. Tab protection is a shared in-app banner plus the browser's leave
   confirmation for all solver/generator model streams: transcription, Solve,
   Generate, and Resume continuations. The banner says "The model is still
   running" and explains that closing/refreshing will stop the run. "Stay"
   hides the banner but leaves the leave guard active. The browser's native
   leave confirmation is the last line of defense; its wording is
   browser-controlled, so the exact message lives in the banner. Confirming
   close/refresh triggers the existing abort/cancel behavior; the run does not
   continue after close in v1. The banner/guard are removed on completion,
   error, or user cancel. No background/browser notification in v1 (optional
   follow-up). Mobile/force-quit may not fire the warning; recovery exists only
   for saved in-progress history/resume, so unsaved runs are lost.
3. Scope is both Solver and Generator, all model streams. The deep checkbox
   appears only on Solve/Generate, not transcription.
4. The unlimited-output and animation-guide workstreams are implemented and
   remain; this plan covers the new features.

## Implementation

### Deeper reasoning

1. Add a named constant/helper for the larger working context using the
   existing project value. Do not hard-code or expose the number in the UI.
   Merge it with the role options rather than replacing them (preserve generator
   temperature etc.).
2. `utility_scripts/solver.py`: add a boolean to `solve_events`; pass the
   merged options to `GenerationRun`; keep default/direct paths unchanged unless
   they re-solve. `utility_scripts/generator.py`: add the boolean to
   `generate_events`; pass the merged options to every per-batch
   `GenerationRun`; add it to `GeneratorRequest`/inputs/metadata so resume and
   saved entries carry it.
3. `mainapp/views.py`: solver `action=solve` and `generator_generate` read and
   validate the boolean (on/off allowlist) and pass it. `mainapp/forms.py` /
   `parse_generator_request` parse it consistently; do not trust an arbitrary
   value.
4. Resume: `mainapp/resume_views.py` reads the stored flag/metadata and passes
   it to `solve_events`/`generate_events`; `history_resume_data` returns it;
   save endpoints store it. Old entries default to off. The resume UI
   checks/prefills the box.
5. Templates/JS: `solver.html`/`generator.html` add the checkbox/helper;
   `solver.js`/`generator.js` include it in form data/resume and save metadata.
   PDF export uses the existing content/result token; no re-solve unless
   verified.
6. Tests: deep uses the larger context, default uses the default; resume
   preserves; invalid flag rejected; validator/vision unchanged; template/form
   includes the control; run focused and full suites.

### Tab protection

1. Add a shared JS module (or extend the existing cancellation helper) with
   start/end notice functions. It shows a non-modal, accessible banner:
   "The model is still running..." plus model/status/elapsed, "Stay" (hides the
   banner; the leave guard remains), and optionally "Save progress" using the
   existing authenticated save endpoint. It installs a leave-page guard while a
   run is active and removes it on end.
2. Keep the existing page-hide abort/server cancel. Integrate in `solver.js`
   (read/solve/resume) and `generator.js` (generate/resume) with try/finally;
   start when the model stream/request begins, end on completion/error/abort;
   do not show it for non-model actions or PDF-only compilation.
3. Add CSS/partials and include them in both pages; ensure the banner does not
   block controls/actions; make it keyboard accessible and responsive.
4. Behavior: "Stay" hides the banner but the guard stays; on return from a
   hidden tab, update elapsed/status; on completion/error/cancel hide and remove
   the guard. The browser's leave prompt appears on close/refresh; cancelling
   the prompt keeps the run/banner, while confirming stops the run/server
   cancels. The banner must not claim the run continues.
5. Manual browser validation (no browser automation installed): banner on all
   streams; Stay + refresh prompts; cancel prompt keeps the run; confirm stops;
   completion hides; deep checkbox/resume; mobile limitation. Python tests for
   deeper reasoning; run focused and full suites.

### Rollout

Template/JS/Python changes; no `.env` change; restart Django if needed;
hard-refresh static assets; roll back by reverting the new UI/JS/Python changes
while keeping the existing unlimited-output/guide changes.

### Risks / edge cases

A larger working context may use more memory, be slower, or fail; show an
actionable error and suggest the default, with no silent fallback. The leave
guard has browser limitations: generic wording, may not fire on mobile/force
quit, requires interaction, and may be ignored. Closing cancels unsaved work;
banner dismissal must not disable the guard. Resume metadata and old entries
need consistent defaults. Generator batches share the setting. Multiple tabs
are local per tab. Handle static caching and banner accessibility.

### Validation

Default off uses the default; on uses the larger context; resume preserves;
invalid value rejected; validator/vision unchanged; failure is actionable; PDF
export unaffected. The banner appears on all streams; Stay + refresh prompts;
cancelling the prompt keeps the run; confirming stops it; completion hides the
banner; mobile limitation documented; saved resume recovery works. Run the full
suite and a manual browser pass.

### Assumptions / open items

Deeper reasoning is context-only; it does not change the model or thinking
settings. Generator reasoning remains off unless explicitly requested. There is
no background notification or server-side continuation in v1. All model streams
are covered. Mobile/force-quit limitations are accepted. Old resume entries
default to off. No browser automation is available, so manual browser validation
is required. The unlimited-output and guide workstreams are already implemented.
