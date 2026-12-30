"""Shared LaTeX document assembly and PDF compilation.

Both the solver solution and the generated problem set render through this
module so every downloaded document carries the same MathLLM header, model
attribution, and timing metadata.
"""

from __future__ import annotations

import logging
import re
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.utils import timezone

from utility_scripts.latex_contract import (
    LatexValidationError,
    escape_latex_text_segments,
    normalize_latex,
    normalize_unicode,
    validate_latex,
)
from utility_scripts.generation_cleanup import (
    contains_hint_blocks,
    normalize_problem_set,
    strip_model_commentary,
)
from utility_scripts.prompts.repository import strip_internal_markers

logger = logging.getLogger(__name__)

# A positive limit bounds external LaTeX compilation. Zero or a negative value
# means compile without a wall-clock limit so large documents can finish.
PDFLATEX_TIMEOUT_SECONDS = settings.PDFLATEX_TIMEOUT_SECONDS
DEFAULT_FALLBACK_TITLE = "Step-by-Step Mathematical Solution"
MAX_DOCUMENT_ELAPSED_SECONDS = 6 * 3600

# Generator output uses these marker environments so the answer key and the
# worked solutions can be moved off the problem pages before compilation.
ANSWER_ENVIRONMENT = "mathllmanswer"
SOLUTION_ENVIRONMENT = "mathllmsolution"


def _compile_timeout() -> float | None:
    """Resolve the pdflatex timeout per call; non-positive means unlimited."""
    value = getattr(settings, "PDFLATEX_TIMEOUT_SECONDS", 0)
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _compile_pdf(tex_path: Path) -> bytes:
    """Run pdflatex beside its input file and return the generated PDF bytes.

    Using the temporary directory as the working directory keeps auxiliary
    files next to the source and passing only the filename handles paths with
    spaces consistently. Compiler errors and timeouts are surfaced to callers.
    """
    started_at = time.monotonic()
    timeout = _compile_timeout()
    logger.info(
        "pdf.compile.begin source=%s timeout_seconds=%s",
        tex_path.name,
        "unlimited" if timeout is None else timeout,
    )
    try:
        completed = subprocess.run(
            [
                "pdflatex",
                # Keep compiler output non-interactive and stop at the first error.
                "-interaction=nonstopmode",
                "-halt-on-error",
                "-file-line-error",
                "-no-shell-escape",
                tex_path.name,
            ],
            cwd=tex_path.parent,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        logger.exception("pdf.compile.failed reason=pdflatex_not_found")
        raise RuntimeError("pdflatex is not installed or not available on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        logger.error(
            "pdf.compile.failed reason=timeout timeout_seconds=%s",
            timeout,
        )
        if timeout is None:
            raise RuntimeError("PDF generation timed out.") from exc
        raise RuntimeError(
            f"PDF generation timed out after {timeout:g} seconds."
        ) from exc

    if completed.returncode != 0:
        # Include both output streams because TeX diagnostics can appear in either.
        error_output = "\n".join(
            stream.strip()
            for stream in (completed.stdout, completed.stderr)
            if stream.strip()
        ) or "Unknown LaTeX error"
        line_match = re.search(r"(?m)^(.+?):(\d+):\s*(!.*)$", error_output)
        if line_match:
            diagnostic = line_match.group(3).strip()
            line_number = line_match.group(2)
        else:
            diagnostic = next(
                (
                    line.strip()
                    for line in error_output.splitlines()
                    if line.lstrip().startswith("!")
                ),
                "Unknown LaTeX error",
            )
            fallback_line_match = re.search(r"(?m)^l\.(\d+)", error_output)
            line_number = (
                fallback_line_match.group(1) if fallback_line_match else None
            )
        location = (
            f" at generated LaTeX line {line_number}" if line_number else ""
        )
        logger.error(
            "pdf.compile.failed return_code=%s diagnostic=%s",
            completed.returncode,
            diagnostic,
        )
        raise RuntimeError(
            f"PDF generation failed{location}: {diagnostic} "
            "Check math delimiters and special characters in the generated solution."
        )

    pdf_path = tex_path.with_suffix(".pdf")
    if not pdf_path.exists():
        logger.error("pdf.compile.failed reason=output_missing")
        raise FileNotFoundError(
            "The PDF file was not created in the temporary output directory."
        )
    pdf_bytes = pdf_path.read_bytes()
    logger.info(
        "pdf.compile.complete output_size_bytes=%s elapsed_seconds=%.2f",
        len(pdf_bytes),
        time.monotonic() - started_at,
    )
    return pdf_bytes


def _escape_latex_text_specials(solution_latex: str) -> str:
    """Escape text-only TeX specials while preserving math regions."""
    return escape_latex_text_segments(solution_latex)


def _extract_latex_title(solution_latex: str) -> tuple[str | None, str]:
    """Return the first title and the remaining solution content.

    A character-by-character scan is used instead of a simple brace regex so
    titles containing nested groups remain intact. Backslash-escaped characters
    are skipped while locating the matching closing brace.
    """
    title_command = re.search(r"\\title\s*(?:\[[^\]]*\]\s*)?\{", solution_latex)
    if title_command is None:
        return None, solution_latex

    title_start = title_command.end()
    depth = 1
    index = title_start
    while index < len(solution_latex) and depth:
        if solution_latex[index] == "\\":
            index += 2
            continue
        if solution_latex[index] == "{":
            depth += 1
        elif solution_latex[index] == "}":
            depth -= 1
        index += 1

    if depth:
        raise ValueError("The generated LaTeX title has unbalanced braces.")

    title = solution_latex[title_start:index - 1].strip()
    remaining = solution_latex[:title_command.start()] + solution_latex[index:]
    return title, remaining


def _ensure_aware(value: datetime | None) -> datetime | None:
    """Return a timezone-aware datetime, interpreting naive values locally."""
    if value is None:
        return None
    if timezone.is_naive(value):
        return timezone.make_aware(value, timezone.get_current_timezone())
    return value


def _normalize_elapsed(elapsed_seconds: float | None) -> float | None:
    """Clamp caller-supplied workflow timing to a sane, displayable value."""
    if elapsed_seconds is None:
        return None
    try:
        value = float(elapsed_seconds)
    except (TypeError, ValueError):
        return None
    if value != value:  # NaN
        return None
    return round(min(max(value, 0.0), MAX_DOCUMENT_ELAPSED_SECONDS), 2)


def _format_elapsed(elapsed_seconds: float | None) -> str:
    """Render elapsed seconds as a short minutes/hours phrase."""
    if elapsed_seconds is None:
        return ""
    total_seconds = int(round(max(elapsed_seconds, 0.0)))
    if total_seconds < 60:
        return "less than a minute"
    if total_seconds < 3600:
        minutes, seconds = divmod(total_seconds, 60)
        return f"{minutes} min {seconds} s" if seconds else f"{minutes} min"
    hours, remainder = divmod(total_seconds, 3600)
    minutes = remainder // 60
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"


def _resolve_display_timezone(name: str | None) -> ZoneInfo:
    """Resolve the browser-supplied IANA timezone with a safe fallback."""
    candidate = (name or "").strip() or settings.TIME_ZONE or "UTC"
    try:
        return ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        logger.warning(
            "pdf.timezone.invalid name=%s; falling back to %s",
            candidate,
            settings.TIME_ZONE or "UTC",
        )
    fallback = settings.TIME_ZONE or "UTC"
    try:
        return ZoneInfo(fallback)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return ZoneInfo("UTC")


def _format_timestamp(value: datetime, display_timezone: ZoneInfo) -> str:
    """Format a workflow timestamp in the user's display timezone."""
    local = timezone.localtime(value, timezone=display_timezone)
    return f"{local:%Y-%m-%d %H:%M} ({display_timezone.key})"


def _problem_number_before(text: str, index: int) -> str | None:
    """Return the most recent Problem number before a position, if any."""
    pattern = re.compile(
        r"\\(?:section|subsection)\*?\s*\{\s*Problem\s+([0-9]+)\b"
        r"|\\textbf\{\s*Problem\s+([0-9]+)\b",
        re.IGNORECASE,
    )
    number = None
    for match in pattern.finditer(text, 0, index):
        number = match.group(1) or match.group(2)
    return number


def _extract_environment_blocks(
    text: str,
    environment: str,
) -> tuple[str, list[tuple[str | None, str]]]:
    """Remove marker environments and return their contents in order."""
    pattern = re.compile(
        r"\\begin\{" + re.escape(environment) + r"\}(.*?)\\end\{"
        + re.escape(environment) + r"\}",
        re.DOTALL,
    )
    blocks: list[tuple[str | None, str]] = []
    pieces: list[str] = []
    cursor = 0
    for match in pattern.finditer(text):
        pieces.append(text[cursor : match.start()])
        cursor = match.end()
        content = match.group(1).strip()
        if content:
            blocks.append((_problem_number_before(text, match.start()), content))
    pieces.append(text[cursor:])
    return "".join(pieces), blocks


def _extract_labeled_blocks(
    text: str,
    label: str,
) -> tuple[str, list[tuple[str | None, str]]]:
    """Fallback for models that ignore markers and write ``Answer:`` lines."""
    pattern = re.compile(
        r"(?m)^[ \t]*\\textbf\{\s*" + re.escape(label) + r"\s*[:.]?\s*\}"
        r"[ \t]*(?P<content>[^\n]*)[ \t]*(?:\n|$)",
        re.IGNORECASE,
    )
    blocks: list[tuple[str | None, str]] = []
    pieces: list[str] = []
    cursor = 0
    for match in pattern.finditer(text):
        pieces.append(text[cursor : match.start()])
        cursor = match.end()
        content = re.sub(
            r"\\\\(?:\[[^\]]*\])?\s*$",
            "",
            match.group("content"),
        ).strip()
        if content:
            blocks.append((_problem_number_before(text, match.start()), content))
    pieces.append(text[cursor:])
    return "".join(pieces), blocks


def _inline_answer(content: str) -> str:
    """Keep a short display-math answer beside its label in the key.

    Longer answers stay as display math so they can use the full line width
    instead of overflowing as unbreakable inline math.
    """
    stripped = content.strip()
    match = re.fullmatch(r"\\\[(.*)\\\]", stripped, re.DOTALL)
    if match:
        inner = match.group(1).strip()
        if len(inner) <= 60 and "\n" not in inner:
            return r"\(\displaystyle " + inner + r"\)"
    return content


def _answer_key_section(blocks: list[tuple[str | None, str]]) -> str:
    """Build a separate answer-key page from extracted answers."""
    if not blocks:
        return ""
    items = []
    for number, content in blocks:
        label = f"Problem {number}" if number else "Answer"
        items.append(r"\item[" + label + r"] " + _inline_answer(content))
    return "\n".join(
        (
            r"\newpage",
            r"\section*{Answer Key}",
            r"\begin{description}",
            *items,
            r"\end{description}",
        )
    )


def _solutions_section(blocks: list[tuple[str | None, str]]) -> str:
    """Build a separate worked-solutions page from extracted solutions."""
    if not blocks:
        return ""
    parts = [r"\newpage", r"\section*{Worked Solutions}"]
    for number, content in blocks:
        heading = f"Problem {number}" if number else "Solution"
        parts.append(r"\subsection*{" + heading + r"}")
        parts.append(content)
    return "\n".join(parts)


def _merge_blocks(
    primary: list[tuple[str | None, str]],
    fallback: list[tuple[str | None, str]],
) -> list[tuple[str | None, str]]:
    """Merge marker blocks with labelled-line fallbacks without duplicates."""
    merged = list(primary)
    seen = {number for number, _ in primary if number}
    for number, content in fallback:
        if number and number in seen:
            continue
        merged.append((number, content))
    return merged


def _ordered_blocks(
    blocks: list[tuple[str | None, str]],
) -> list[tuple[str | None, str]]:
    """Sort numbered blocks while keeping unnumbered blocks in order."""
    numbered = [block for block in blocks if block[0] is not None]
    unnumbered = [block for block in blocks if block[0] is None]
    numbered.sort(key=lambda block: int(block[0]))
    return numbered + unnumbered


def _split_answers_and_solutions(
    normalized_body: str,
    *,
    allow_labeled_fallback: bool = True,
) -> tuple[str, list[tuple[str | None, str]], list[tuple[str | None, str]]]:
    """Remove answer/solution blocks from the problem body.

    Marker environments are preferred and are always removed. Labelled lines
    are a heuristic fallback that only generator output opts into, because a
    solver document may legitimately contain ``\\textbf{Solution:}`` prose.
    Both sources are merged because a model may use markers for some problems
    and labelled lines for others.
    """
    body, answers = _extract_environment_blocks(
        normalized_body,
        ANSWER_ENVIRONMENT,
    )
    body, solutions = _extract_environment_blocks(
        body,
        SOLUTION_ENVIRONMENT,
    )
    if allow_labeled_fallback:
        body, answer_fallback = _extract_labeled_blocks(body, "Answer")
        body, solution_fallback = _extract_labeled_blocks(body, "Solution")
        answers = _merge_blocks(answers, answer_fallback)
        solutions = _merge_blocks(solutions, solution_fallback)
    return (
        body,
        _ordered_blocks(answers),
        _ordered_blocks(solutions),
    )


def _document_header(
    *,
    title: str,
    app_name: str,
    model: str,
    elapsed_seconds: float | None,
    branch: str | None,
    techniques: tuple[str, ...],
    started_at: datetime,
    finished_at: datetime,
    display_timezone: ZoneInfo,
) -> str:
    """Build the branded MathLLM header shared by every exported PDF."""
    escape = _escape_latex_text_specials
    separator = r" \hspace{0.6em}\textbullet\hspace{0.6em} "

    model_line = ""
    if model:
        model_line = r"{\small Generated with \texttt{" + escape(model) + r"}"
        if elapsed_seconds is not None:
            model_line += separator + "Elapsed: " + _format_elapsed(elapsed_seconds)
        model_line += r"}"
    elif elapsed_seconds is not None:
        model_line = r"{\small Elapsed: " + _format_elapsed(elapsed_seconds) + r"}"

    detail_line = ""
    if branch:
        detail_line = r"{\small Branch: " + escape(branch)
        if techniques:
            detail_line += separator + "Techniques: " + escape(", ".join(techniques))
        detail_line += r"}"
    elif techniques:
        detail_line = r"{\small Techniques: " + escape(", ".join(techniques)) + r"}"

    timestamp_line = (
        r"{\small Start: "
        + escape(_format_timestamp(started_at, display_timezone))
        + separator
        + "End: "
        + escape(_format_timestamp(finished_at, display_timezone))
        + r"}"
    )

    lines = [
        r"\begin{center}",
        r"{\Large\bfseries " + title + r"}\par\vspace{0.35em}",
    ]
    if app_name:
        lines.append(
            r"{\large\scshape " + escape(app_name) + r"}\par\vspace{0.5em}"
        )
    if model_line:
        lines.append(model_line + r"\par")
    if detail_line:
        lines.append(detail_line + r"\par")
    lines.extend(
        (
            timestamp_line + r"\par",
            r"\end{center}",
            r"\vspace{0.35em}",
            r"\noindent\rule{\linewidth}{0.4pt}",
            r"\vspace{0.6em}",
        )
    )
    return "\n".join(lines)


_PROBLEM_DOCUMENT_ENV = re.compile(
    r"\\(?:begin|end)\s*\{\s*document\s*\}"
)
_PROBLEM_PREAMBLE = re.compile(
    r"\\(?:documentclass|usepackage)\s*(?:\[[^\]]*\]\s*)?\{[^{}]*\}"
)
_PROBLEM_CODE_FENCE = re.compile(r"(?m)^[ \t]*(?:`{3,}|~{3,})[ \t]*$")
_DISPLAY_DOLLARS = re.compile(r"\$\$(.+?)\$\$", re.DOTALL)


def _problem_section(problem: str) -> str:
    """Build a leading Problem section from the raw solver problem text.

    Problem text is user input, so it is normalized and its text specials are
    escaped while math regions are preserved. Bare math is not rewritten into
    display math, which would alter words such as ``Solve x^2 = 4``; delimited
    math and LaTeX commands keep their meaning. The section sits after the
    generated document header and before the worked solution.
    """
    cleaned = strip_internal_markers(problem or "").strip()
    if not cleaned:
        return ""
    cleaned = _PROBLEM_DOCUMENT_ENV.sub("", cleaned)
    cleaned = _PROBLEM_PREAMBLE.sub("", cleaned)
    cleaned = _PROBLEM_CODE_FENCE.sub("", cleaned)
    cleaned = _DISPLAY_DOLLARS.sub(r"\[\1\]", cleaned)
    cleaned = normalize_unicode(cleaned)
    escaped = escape_latex_text_segments(cleaned)
    return "\n\n" + r"\section*{Problem}" + "\n\n" + escaped + "\n"


def _prepare_title(candidate: str, fallback: str) -> str:
    """Normalize and validate a document title before inserting it."""
    def clean(value: str) -> str:
        return escape_latex_text_segments(normalize_unicode(value)).strip()

    title = clean(candidate)
    issues = validate_latex(title)
    if not issues:
        return title

    logger.warning(
        "pdf.prepare.title_rejected issues=%s; using fallback title",
        [issue.code for issue in issues],
    )
    title = clean(fallback)
    fallback_issues = validate_latex(title)
    if fallback_issues:
        raise LatexValidationError(fallback_issues)
    return title


def generate_pdf_bytes(
    solution_latex: str,
    *,
    problem: str | None = None,
    problem_text: str | None = None,
    fallback_title: str = DEFAULT_FALLBACK_TITLE,
    model: str = "",
    elapsed_seconds: float | None = None,
    app_name: str = "MathLLM",
    branch: str | None = None,
    techniques: tuple[str, ...] = (),
    started_at: datetime | None = None,
    finished_at: datetime | None = None,
    display_timezone: str | None = None,
    extract_answers: bool = True,
    include_solutions: bool | None = None,
) -> bytes:
    """Wrap generated LaTeX in a branded document and compile it to a PDF.

    The title is removed from the body and rendered in the controlled header;
    if absent or empty, the caller-supplied fallback title is used.

    When ``problem`` (or the ``problem_text`` alias) is supplied (the solver
    export path), it is rendered in a leading "Problem" section before the
    solution, so the downloaded PDF states the question that was answered rather
    than only the solution.

    Generator output may contain ``mathllmanswer`` and ``mathllmsolution``
    marker environments. They are extracted before compilation so the answer
    key and worked solutions can be placed on their own pages. Set
    ``extract_answers`` to ``False`` for solver documents, where labelled
    answer/solution prose should stay inline.

    The header records the application name, the model, the selected branch
    and techniques, the real workflow window, and a minutes/hours elapsed
    phrase. When no window is supplied, the document-preparation time is used.
    """
    if problem is None:
        problem = problem_text
    if not solution_latex:
        logger.warning("pdf.prepare.rejected reason=empty_solution")
        raise ValueError("No solution content was provided to generate a PDF.")

    logger.info("pdf.prepare.begin content_length=%s", len(solution_latex))
    solution_latex = strip_internal_markers(solution_latex)
    assembly_started_at = _ensure_aware(timezone.now())
    title, solution_without_title = _extract_latex_title(solution_latex)
    title = _prepare_title(title or fallback_title, fallback_title)

    normalized_body = normalize_latex(solution_without_title)
    hints_only = include_solutions is False
    if include_solutions is not None:
        normalized_body = normalize_problem_set(
            normalized_body,
            include_solutions=include_solutions,
        )
    elif (
        extract_answers
        and contains_hint_blocks(normalized_body)
        and not re.search(
            r"\\begin\s*\{\s*mathllm(?:answer|solution)\s*\}",
            normalized_body,
        )
    ):
        # Legacy or directly-posted hint-only output: isolate the hints even
        # when the caller did not send the include_solutions flag.
        hints_only = True
        normalized_body = normalize_problem_set(
            normalized_body,
            include_solutions=False,
        )
    else:
        normalized_body = strip_model_commentary(normalized_body)

    if hints_only:
        body, answers, solutions = normalized_body, [], []
    else:
        body, answers, solutions = _split_answers_and_solutions(
            normalized_body,
            allow_labeled_fallback=extract_answers,
        )
    if (
        not body.strip()
        and not answers
        and not solutions
        and not (problem or "").strip()
    ):
        logger.warning("pdf.prepare.rejected reason=empty_document_body")
        raise ValueError("The solution contains no LaTeX document body to render.")

    escaped_body = escape_latex_text_segments(body)
    escaped_answers = [
        (number, escape_latex_text_segments(strip_internal_markers(content)))
        for number, content in answers
    ]
    escaped_solutions = [
        (number, escape_latex_text_segments(strip_internal_markers(content)))
        for number, content in solutions
    ]
    answer_section = _answer_key_section(escaped_answers)
    solutions_section = _solutions_section(escaped_solutions)
    problem_section = _problem_section(problem or "")
    solution_body = "\n\n".join(
        part
        for part in (problem_section, escaped_body, answer_section, solutions_section)
        if part.strip()
    )

    issues = validate_latex(solution_body)
    if issues:
        logger.warning(
            "pdf.prepare.rejected reason=latex_validation issues=%s",
            [issue.code for issue in issues],
        )
        raise LatexValidationError(issues)

    assembly_finished_at = _ensure_aware(timezone.now())
    requested_started_at = _ensure_aware(started_at)
    requested_finished_at = _ensure_aware(finished_at)
    window_start = requested_started_at or assembly_started_at
    window_end = requested_finished_at or assembly_finished_at
    if window_end < window_start:
        logger.warning(
            "pdf.time.window_invalid start=%s end=%s; using assembly window",
            window_start,
            window_end,
        )
        window_start, window_end = assembly_started_at, assembly_finished_at

    if (
        requested_started_at is None
        and requested_finished_at is None
        and elapsed_seconds is not None
    ):
        normalized_elapsed = _normalize_elapsed(elapsed_seconds)
    else:
        normalized_elapsed = _normalize_elapsed(
            (window_end - window_start).total_seconds()
        )

    display_tz = _resolve_display_timezone(display_timezone)
    metadata_block = _document_header(
        title=title,
        app_name=app_name,
        model=model,
        elapsed_seconds=normalized_elapsed,
        branch=branch,
        techniques=tuple(techniques),
        started_at=window_start,
        finished_at=window_end,
        display_timezone=display_tz,
    )

    # Build a controlled preamble so model-generated package/class declarations
    # cannot conflict with the document structure maintained by this module.
    document = "\n".join(
        (
            r"\documentclass{article}",
            r"\pdfcompresslevel=9",
            r"\pdfobjcompresslevel=3",
            r"\usepackage[T1]{fontenc}",
            r"\usepackage[margin=1in]{geometry}",
            r"\usepackage{amsmath,amssymb}",
            r"\setlength{\parindent}{0pt}",
            r"\setlength{\parskip}{0.55\baselineskip plus 0.15\baselineskip minus 0.1\baselineskip}",
            r"\linespread{1.08}",
            r"\begin{document}",
            metadata_block,
            solution_body,
            r"\end{document}",
        )
    )

    with tempfile.TemporaryDirectory(prefix="mathllm_") as temp_dir:
        tex_path = Path(temp_dir) / "solution.tex"
        tex_path.write_text(document, encoding="utf-8")
        pdf_bytes = _compile_pdf(tex_path)
    logger.info("pdf.prepare.complete output_size_bytes=%s", len(pdf_bytes))
    return pdf_bytes
