# Features

MathLLM has four workflows: the Solver, the Problem Generator, the Graphing
Calculator, and account-backed History. Anonymous users can use the tools and
download standalone PDFs, but saving, resuming, and viewing History require an
account.

This page describes the current user-facing behavior. For configuration and
model limits, see [configuration](configuration.md) and [Ollama](ollama.md); for
how the pieces work, see [architecture](architecture.md).

## Solver

### Input and validation

- **Typed problem:** plain text only. Links and HTML are rejected. The problem
  must be at least 10 characters and at most 4,000 characters.
- **Image upload:** one problem image, up to 15 MB. The app prepares and
  downsizes/compresses the image for the vision model (a 2 MB / 2048 px target)
  before transcription.
- The validator model checks whether the input is a math problem. A clear
  negative answer shows the validator's reason; an unusable or missing verdict
  asks you to try again rather than silently solving non-math input.
- A valid problem is then passed to the solver model.

### Guiding the solve

- Choose a mathematics branch; this is required.
- Optionally select up to five techniques. Techniques must belong to the
  selected branch. Use the additional-guidance field for a short instruction
  (up to 200 characters).
- Enable **Deeper reasoning for harder problems** when you want a more thorough
  solution. It gives the model a 65536-token working context for that run, may
  take longer, and uses more memory. It does not change the model.
- While the solver is working, you can send guidance. Each message is limited to
  500 characters, up to four can be queued, and guidance is applied after the
  current chunk. Submit with the button or Ctrl+Enter/Cmd+Enter.

### Streaming and results

The Solver streams private reasoning, a technique tracker (trying/worked/
abandoned), and the final solution. If the stream ends without a complete,
validated result, the app marks it incomplete and will not produce a PDF from
partial mathematics.

When a result is ready you can:

- copy the LaTeX or download the `.tex` source used by the PDF builder;
- view or download a PDF, which requires `pdflatex` on `PATH`.

The PDF is a branded document with the title, MathLLM name, model, elapsed time,
selected branch/techniques, and start/end times. The `.tex` download is the
document body consumed by the PDF builder, not a standalone compilable file. If
PDF compilation is unavailable, the LaTeX source should still be available.

Save options require an account:

- **Save progress** cancels the active run and stores an in-progress checkpoint.
- **Save to history** finalizes the run and creates or updates a completed entry.

Anonymous users see these controls disabled with a message that an account is
required.

### Resume and restore

From History, an in-progress Solver entry can be resumed and continued. A
completed entry can be restored, which reloads the saved inputs and output
without asking the model to solve again. History entries store the transcribed
problem text for image inputs, not the uploaded image bytes.

## Problem Generator

### Selections

- Select one or more mathematics concepts, up to 20. Use the concept search,
  per-group Select all/Clear all controls, and the live counter. Fewer concepts
  keeps the output more focused.
- Choose a style: Textbook (direct application with a scaffolded path),
  Competition (non-obvious insight, multi-step argument, or proof), or Mixed
  (the model labels each problem).
- Choose a difficulty: Easy, Medium, or Hard.
- Choose the number of problems, from 1 to 10.
- Choose whether to include full solutions. When disabled, the set includes a
  separate Hints section and no answer/solution blocks.
- Optionally enable **Deeper reasoning for harder problems**; it raises the
  generator's working context for that run and is restored with saved work.

The generator uses only the selected concepts (with limited essential
exceptions), avoids near-duplicate problems, and labels each problem's style and
difficulty. When solutions are included, the PDF pipeline extracts the answer
key and worked solutions onto separate pages. When solutions are disabled, hints
are kept in a separate Hints section.

### Generation and outputs

Generation is split into batches (default two problems per model call) and can
continue across batches or output segments. The progress panel shows batch and
completion state. Use **Cancel generation** to stop an active run. If the run
ends incomplete, the app does not produce a PDF from the partial set, but the
partial LaTeX remains available for viewing or download.

When complete, you can copy the LaTeX, download the `.tex` source, or view/
download a PDF. The PDF contains the problem set and, when enabled, extracted
answers and worked solutions on separate pages.

Save options require an account and behave like the Solver: **Save progress**
cancels the run and stores an in-progress checkpoint; **Save to history**
finalizes the run. Anonymous users cannot save.

### Resume and restore

History can resume an in-progress generator entry, continuing from completed
parts and the pending batch position, or restore a completed entry without
re-running the model. A restored completed set is shown as LaTeX; PDF is
available when the entry has a stored PDF or can be rendered from complete
content. An in-progress resume has partial content and no final PDF until it
completes.

## Graphing Calculator

The Graphing Calculator at `/graph/` is a client-side 2D tool. It does not use
Ollama or generate content with a model.

- Enter one or more explicit `y = ...` expressions, one per line.
- Set a parameter name, minimum, maximum, and current value. Animate the
  parameter between its minimum and maximum; pause/resume and reset the view.
- Zoom/pan, trace points, inspect a table of values, and use the legend.
- Reset the axes without changing the parameter value.
- Save the graph to History when signed in. Saving stores the expressions,
  parameter, and view settings that affect the mathematical result, not
  transient pan/zoom/trace state.
- Restore a saved graph from History. A graph entry has no PDF export in this
  build.

Anonymous users can use the calculator, but the Save action is disabled with a
message that an account is required.

## History

History is available at `/history/` after sign-in. Each entry represents one
explicitly saved workflow, not every stream chunk or pan/zoom gesture.

- Entries can be Solver solutions, Generator problem sets, or saved graphs.
- The list shows kind, title, status, progress, and timestamps. Filter by kind
  and status, and paginate (25 entries per page by default).
- **Save progress** during a Solver/Generator run cancels the run and creates or
  updates an in-progress entry. **Save to history** after completion creates or
  updates a completed entry. Saving the same workflow again updates the same
  entry instead of creating a duplicate.
- Open an entry to view its content or graph preview. Resume in-progress entries,
  restore completed entries (without re-running the model), download a stored
  PDF when one exists, delete one entry, or clear all entries.
- Solver/Generator entries can have a PDF attached. If the PDF is missing, the
  history action can render a PDF from complete stored content. Graph entries do
  not have a PDF export, and incomplete entries have no final PDF.
- History is private to the signed-in user. Anonymous users have no entries and
  cannot save.
- Entries are subject to the retention window (30 days by default).
  `purge_old_history` deletes expired rows and their PDFs; it is not run
  automatically. See [configuration](configuration.md) and
  [development](development.md).

## Accounts

- Sign up with a username, optional email, and password confirmation. Signup
  signs you in.
- Log in and out from the header. Login is required for History and for saving
  work; the Solver, Generator, Graphing Calculator, and standalone PDF downloads
  remain available without an account.
- This build has username/password authentication only. It does not include
  email verification, password reset, or account deletion.

## Shared PDF and LaTeX behavior

Both Solver and Generator exports use the same PDF pipeline:

- Content is validated and must be complete before compilation. Partial or
  rejected content is not turned into a PDF.
- The PDF builder removes the model's `\title`, builds a branded header, and
  compiles the body with `pdflatex` in a temporary directory. The header records
  the title, MathLLM, model, elapsed time, branch/techniques when applicable,
  and start/end times. Solver exports also include the original problem text in
  a leading Problem section before the worked solution.
- Generator answer/solution marker blocks are extracted so answers and worked
  solutions can appear on separate pages. Solver answer/solution prose stays in
  the solution document.
- Text is escaped and LaTeX is validated before compilation; unsupported
  commands or unbalanced delimiters produce a clear error instead of a broken
  PDF.
- Export filenames include the feature and the selections that shaped the document
  (branch, techniques, concepts, style, difficulty, count, solutions/hints) plus
  a timestamp. History PDFs use a stable history-specific name.
- Result tokens used by the PDF endpoint and preview files expire after about an
  hour. If a preview or result has expired, regenerate or retry the export.
