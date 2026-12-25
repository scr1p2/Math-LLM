"""Deterministic cleanup for generated LaTeX problem sets and solutions.

Small local models occasionally leak internal completion markers, reasoning
asides, self-corrections, duplicate answer blocks, or inline hints.  This module
keeps the user-facing LaTeX limited to the final document: markers are removed,
conversational artifacts are stripped, duplicate marker environments are
collapsed to their final version, and hint-only problem sets get one isolated
hints section after the problems.
"""

from __future__ import annotations

import re

from utility_scripts.latex_contract import normalize_latex
from utility_scripts.prompts.repository import strip_internal_markers

ANSWER_ENVIRONMENT = "mathllmanswer"
SOLUTION_ENVIRONMENT = "mathllmsolution"

_PROBLEM_HEADING = re.compile(
    r"(?m)^[ \t]*\\(?:section|subsection)\*?[ \t]*\{[ \t]*Problem[ \t]+(\d+)\b[^}]*\}[ \t]*$",
    re.IGNORECASE,
)
_BOLD_PROBLEM_HEADING = re.compile(
    r"(?im)^[ \t]*\\textbf\{[ \t]*Problem[ \t]+(\d+)\b[^}]*\}[ \t]*",
)
_MARKER_ENV_TOKEN = re.compile(
    r"\\(begin|end)[ \t]*\{[ \t]*(mathllmanswer|mathllmsolution)[ \t]*\}"
)
_HINTS_SECTION = re.compile(
    r"(?ims)^[ \t]*\\section\*?[ \t]*\{[ \t]*Hints?[ \t]*\}[ \t]*\n?"
    r"(.*?)(?=^[ \t]*\\section\*?[ \t]*\{|\Z)"
)
_ANSWER_SECTION = re.compile(
    r"(?ims)^[ \t]*\\section\*?[ \t]*\{[ \t]*"
    r"(?:Answer(?:[ \t]+Key)?|Answers|Solutions?|Worked[ \t]+Solutions?)"
    r"[ \t]*\}[ \t]*\n?(.*?)(?=^[ \t]*\\section\*?[ \t]*\{|\Z)"
)
_HINT_BLOCK = re.compile(
    r"(?ims)^[ \t]*(?:\\textbf|\\emph|\\paragraph)\{[ \t]*Hint[ \t]*[:.]?[ \t]*\}"
    r"(.*?)(?=\n[ \t]*\n|\n[ \t]*\\(?:section|subsection)\*?[ \t]*\{|"
    r"\n[ \t]*\\textbf\{(?:Concepts|Style|Difficulty|Problem)\b|\Z)"
)
_PLAIN_HINT_BLOCK = re.compile(
    r"(?ims)^[ \t]*Hint[ \t]*[:.][ \t]*(.*?)"
    r"(?=\n[ \t]*\n|\n[ \t]*\\(?:section|subsection)\*?[ \t]*\{|"
    r"\n[ \t]*\\textbf\{(?:Concepts|Style|Difficulty|Problem)\b|\Z)"
)

_META_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bbut\s+wait\b",
        r"^\s*wait\b",
        r"^\s*hold\s+on\b",
        r"^\s*oops\b",
        r"\blet\s+me\b",
        r"\bi\s+think\b",
        r"\bi\s+notice\b",
        r"\bi\s+realize\b",
        r"\bi\s+made\s+(?:a\s+)?mistake\b",
        r"\bi\s+was\s+wrong\b",
        r"\bi(?:'ll|\s+will)\s+(?:correct|fix|re-?check|re-?examine|re-?read|verify|double-?check|check)\b",
        r"\bi\s+(?:should|need\s+to)\s+(?:correct|fix|re-?check|re-?examine|re-?read|verify)\b",
        r"\bthe\s+(?:boxed\s+)?answer\s+above\b",
        r"\bthe\s+previous\s+(?:answer|solution)\b",
        r"\bmy\s+previous\b",
        r"\bthe\s+original\s+(?:boxed\s+)?answer\b",
        r"\bwas\s+incorrect(?:ly)?\b",
        r"\bwere\s+incorrect\b",
        r"\bafter\s+correction\b",
        r"\bafter\s+re-?checking\b",
        r"\bthere\s+was\s+a\s+typo\b",
        r"\btypo\s+in\s+the\b",
        r"\bso\s+i(?:'ll|\s+will)\s+(?:correct|fix)\b",
        r"\bupon\s+reflection\b",
        r"\bon\s+second\s+thought\b",
        r"\bre-?reading\s+the\b",
        r"\bre-?examining\s+the\b",
        r"^\s*actually,?\s+(?:the\s+)?(?:problem|question|answer|solution|statement|boxed|original)\b",
    )
)

_MATH_SPAN = re.compile(
    r"(?s)\\begin\{[^{}]+\}.*?\\end\{[^{}]+\}|"
    r"\\\[.*?\\\]|\\\(.*?\\\)|\$\$.*?\$\$|\$[^$\n]*\$"
)
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z\\\"'(\x00])")


def strip_model_commentary(text: str) -> str:
    """Remove self-correction and conversational asides from LaTeX prose.

    The filter is deliberately conservative: it only removes sentences that
    contain first-person correction cues (``Let me...``, ``I think...``, ``the
    boxed answer above...``) or paragraphs that are entirely such commentary.
    Math and environment spans are protected so filtering never unbalances
    delimiters or environments.
    """
    if not text or not text.strip():
        return ""

    paragraphs = re.split(r"\n[ \t]*\n", text)
    kept_paragraphs: list[str] = []
    skip_next_math = False

    for paragraph in paragraphs:
        stripped = paragraph.strip()
        if not stripped:
            continue

        if skip_next_math and _is_math_only(stripped):
            skip_next_math = False
            continue
        skip_next_math = False

        if _is_math_only(stripped) or not _contains_meta(stripped):
            kept_paragraphs.append(stripped)
            continue

        sentences = _split_sentences(stripped)
        kept = [sentence for sentence in sentences if not _contains_meta(sentence)]
        if kept:
            kept_paragraphs.append(" ".join(kept).strip())
            continue

        if _announces_following_math(stripped):
            skip_next_math = True

    return "\n\n".join(kept_paragraphs).strip()


def normalize_problem_set(
    text: str,
    *,
    include_solutions: bool | None,
) -> str:
    """Clean a generated problem set and enforce the selected output mode.

    ``include_solutions=False`` means hint-only output: leaked answers and
    solutions are discarded and every hint is moved into one trailing
    ``\\section*{Hints}`` section.  ``True`` keeps answer/solution blocks but
    collapses duplicates to their final version.  ``None`` only performs the
    generic cleanup.
    """
    cleaned = strip_internal_markers(text or "")
    if not cleaned.strip():
        return ""

    cleaned = normalize_latex(cleaned)
    cleaned = strip_internal_markers(cleaned)

    hints_mode = include_solutions is False
    existing_hints: list[tuple[str | None, str]] = []
    if hints_mode:
        cleaned, hint_sections = _extract_sections(cleaned, _HINTS_SECTION)
        for section in hint_sections:
            existing_hints.extend(_parse_hints_section(section))
        cleaned, _ = _extract_sections(cleaned, _ANSWER_SECTION)

    headings = list(_PROBLEM_HEADING.finditer(cleaned))
    if not headings:
        return _normalize_without_headings(
            cleaned,
            include_solutions=include_solutions,
            existing_hints=existing_hints,
        )

    preamble = strip_model_commentary(cleaned[: headings[0].start()]).strip()
    rebuilt: list[str] = [preamble] if preamble else []
    inline_hints: list[tuple[str | None, str]] = []

    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(cleaned)
        number = heading.group(1)
        section = cleaned[heading.end() : end]

        body, answers, solutions = _extract_marker_blocks(section)
        body, labelled_answers = _extract_labelled_blocks(body, "Answer")
        body, labelled_solutions = _extract_labelled_blocks(body, "Solution")
        answers.extend(labelled_answers)
        solutions.extend(labelled_solutions)

        if hints_mode:
            body, hints = _extract_hint_blocks(body)
            inline_hints.extend((number, hint) for hint in hints)

        body = strip_model_commentary(body).strip()
        answer = _remove_marker_environments(_last_content(answers))
        solution = _remove_marker_environments(_last_content(solutions))
        answer = strip_model_commentary(answer).strip()
        solution = strip_model_commentary(solution).strip()

        parts = [heading.group(0).strip()]
        if body:
            parts.append(body)
        if include_solutions and answer:
            parts.append(_environment_block(ANSWER_ENVIRONMENT, answer))
        if include_solutions and solution:
            parts.append(_environment_block(SOLUTION_ENVIRONMENT, solution))
        rebuilt.append("\n\n".join(parts))

    result = "\n\n".join(rebuilt).strip()
    if hints_mode:
        entries = _merge_hints(existing_hints, inline_hints)
        result = _append_hints_section(result, entries)
    return result


def contains_hint_blocks(text: str) -> bool:
    """Return whether text contains an inline or dedicated hint block."""
    return bool(_HINT_BLOCK.search(text or "") or _PLAIN_HINT_BLOCK.search(text or ""))


def _normalize_without_headings(
    text: str,
    *,
    include_solutions: bool | None,
    existing_hints: list[tuple[str | None, str]],
) -> str:
    body = strip_model_commentary(text).strip()
    if include_solutions is False:
        body, hints = _extract_hint_blocks(body)
        entries = _merge_hints(
            existing_hints,
            [(None, hint) for hint in hints],
        )
        return _append_hints_section(body, entries)
    return body


def _extract_sections(
    text: str,
    pattern: re.Pattern[str],
) -> tuple[str, list[str]]:
    """Remove named sections and return their contents in order."""
    contents: list[str] = []
    pieces: list[str] = []
    cursor = 0
    for match in pattern.finditer(text):
        if match.start() < cursor:
            continue
        pieces.append(text[cursor : match.start()])
        contents.append(match.group(1).strip())
        cursor = match.end()
    pieces.append(text[cursor:])
    return "".join(pieces), contents


def _parse_hints_section(content: str) -> list[tuple[str | None, str]]:
    """Split a trailing hints section into per-problem entries."""
    headings = list(_PROBLEM_HEADING.finditer(content))
    if not headings:
        headings = list(_BOLD_PROBLEM_HEADING.finditer(content))
    if not headings:
        stripped = content.strip()
        return [(None, stripped)] if stripped else []

    entries: list[tuple[str | None, str]] = []
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(content)
        hint = strip_model_commentary(content[heading.end() : end]).strip()
        if hint:
            entries.append((heading.group(1), hint))
    return entries


def _extract_marker_blocks(
    text: str,
) -> tuple[str, list[tuple[int, str]], list[tuple[int, str]]]:
    """Remove marker environments and return their contents with positions."""
    tokens = list(_MARKER_ENV_TOKEN.finditer(text))
    body_parts: list[str] = []
    answers: list[tuple[int, str]] = []
    solutions: list[tuple[int, str]] = []
    cursor = 0
    index = 0

    while index < len(tokens):
        token = tokens[index]
        if token.group(1) != "begin":
            index += 1
            continue

        depth = 1
        end_index = index + 1
        while end_index < len(tokens):
            if tokens[end_index].group(1) == "begin":
                depth += 1
            else:
                depth -= 1
                if depth == 0:
                    break
            end_index += 1

        if end_index >= len(tokens):
            index += 1
            continue

        end_token = tokens[end_index]
        content = text[token.end() : end_token.start()]
        body_parts.append(text[cursor : token.start()])
        cursor = end_token.end()

        if token.group(2) == SOLUTION_ENVIRONMENT:
            nested_body, nested_answers, nested_solutions = _extract_marker_blocks(content)
            solutions.append((token.start(), nested_body.strip()))
            for nested_start, nested_content in nested_answers:
                answers.append((token.end() + nested_start, nested_content))
            for nested_start, nested_content in nested_solutions:
                solutions.append((token.end() + nested_start, nested_content))
        else:
            answers.append((token.start(), content.strip()))

        index = end_index + 1

    body_parts.append(text[cursor:])
    return "".join(body_parts), answers, solutions


def _extract_labelled_blocks(
    text: str,
    label: str,
) -> tuple[str, list[tuple[int, str]]]:
    """Remove one-line ``\\textbf{Answer:}``-style fallbacks."""
    pattern = re.compile(
        r"(?ims)^[ \t]*\\textbf\{[ \t]*" + re.escape(label)
        + r"[ \t]*[:.]?[ \t]*\}(.*?)"
        r"(?=\n[ \t]*\n|\n[ \t]*\\(?:section|subsection)\*?[ \t]*\{|\Z)"
    )
    blocks: list[tuple[int, str]] = []
    pieces: list[str] = []
    cursor = 0
    for match in pattern.finditer(text):
        if match.start() < cursor:
            continue
        pieces.append(text[cursor : match.start()])
        content = match.group(1).strip()
        if content:
            blocks.append((match.start(), content))
        cursor = match.end()
    pieces.append(text[cursor:])
    return "".join(pieces), blocks


def _extract_hint_blocks(text: str) -> tuple[str, list[str]]:
    """Remove inline hint blocks and return their contents."""
    hints: list[str] = []
    for pattern in (_HINT_BLOCK, _PLAIN_HINT_BLOCK):
        pieces: list[str] = []
        cursor = 0
        for match in pattern.finditer(text):
            if match.start() < cursor:
                continue
            pieces.append(text[cursor : match.start()])
            content = match.group(1).strip()
            if content:
                hints.append(content)
            cursor = match.end()
        pieces.append(text[cursor:])
        text = "".join(pieces)
    return text, hints


def _last_content(blocks: list[tuple[int, str]]) -> str:
    """Return the final non-empty block, matching the model's corrected output."""
    ordered = sorted(
        ((position, content) for position, content in blocks if content.strip()),
        key=lambda item: item[0],
    )
    return ordered[-1][1] if ordered else ""


def _remove_marker_environments(text: str) -> str:
    """Strip any residual marker environments from extracted content."""
    if not text:
        return ""
    body, _, _ = _extract_marker_blocks(text)
    return body.strip()


def _environment_block(environment: str, content: str) -> str:
    return "\n".join(
        (
            r"\begin{" + environment + "}",
            content.strip(),
            r"\end{" + environment + "}",
        )
    )


def _merge_hints(
    existing: list[tuple[str | None, str]],
    inline: list[tuple[str | None, str]],
) -> list[tuple[str | None, str]]:
    """Prefer the model's dedicated hints section, then fill missing entries."""
    numbered: dict[str, str] = {}
    unnumbered: list[str] = []
    for number, content in existing:
        if not content.strip():
            continue
        if number is None:
            unnumbered.append(content.strip())
        else:
            numbered.setdefault(str(number), content.strip())
    for number, content in inline:
        if not content.strip():
            continue
        if number is None:
            unnumbered.append(content.strip())
        elif str(number) not in numbered:
            numbered[str(number)] = content.strip()

    ordered = [
        (number, numbered[number])
        for number in sorted(numbered, key=lambda value: int(value))
    ]
    ordered.extend((None, content) for content in unnumbered)
    return ordered


def _append_hints_section(
    body: str,
    entries: list[tuple[str | None, str]],
) -> str:
    if not entries:
        return body.strip()
    parts = [body.strip(), r"\newpage", r"\section*{Hints}"]
    for number, content in entries:
        if number is not None:
            parts.append(r"\subsection*{Problem " + str(number) + "}")
        parts.append(content.strip())
    return "\n\n".join(part for part in parts if part).strip()


def _split_sentences(paragraph: str) -> list[str]:
    protected, spans = _protect_math(paragraph)
    sentences = _SENTENCE_BREAK.split(protected)
    return [_restore_math(sentence, spans) for sentence in sentences]


def _contains_meta(text: str) -> bool:
    return any(pattern.search(text) for pattern in _META_PATTERNS)


def _announces_following_math(text: str) -> bool:
    stripped = text.rstrip()
    return stripped.endswith(":") or bool(
        re.search(r"\b(?:answer|correct|boxed|solution)\b", stripped, re.IGNORECASE)
    )


def _is_math_only(text: str) -> bool:
    protected, _ = _protect_math(text)
    remainder = re.sub(r"\x00\d+\x00", "", protected)
    remainder = re.sub(r"\\[A-Za-z]+", "", remainder)
    return not re.search(r"[A-Za-z]{2,}", remainder)


def _protect_math(text: str) -> tuple[str, list[str]]:
    spans: list[str] = []

    def replace(match: re.Match[str]) -> str:
        spans.append(match.group(0))
        return f"\x00{len(spans) - 1}\x00"

    return _MATH_SPAN.sub(replace, text), spans


def _restore_math(text: str, spans: list[str]) -> str:
    def replace(match: re.Match[str]) -> str:
        return spans[int(match.group(1))]

    return re.sub(r"\x00(\d+)\x00", replace, text)
