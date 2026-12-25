"""Shared LaTeX output contract, normalization, validation, and repair.

Both the solver and the generator ask a model for LaTeX document-body content.
This module keeps the rules in one place so the prompts and the server-side
checks cannot drift apart. The normalization step is deliberately conservative:
it removes wrappers and preamble-only commands, transliterates common Unicode
symbols, and escapes text specials, but it does not guess how to repair
unbalanced math or mismatched environments.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Environments that may safely appear in a generated document body. The
# document class, document environment, verbatim, tabular, and package-backed
# environments are intentionally excluded.
ALLOWED_ENVIRONMENTS = frozenset(
    {
        "align",
        "align*",
        "aligned",
        "array",
        "Bmatrix",
        "bmatrix",
        "cases",
        "center",
        "description",
        "displaymath",
        "enumerate",
        "equation",
        "equation*",
        "flushleft",
        "flushright",
        "gather",
        "gather*",
        "gathered",
        "itemize",
        "matrix",
        "multline",
        "multline*",
        "pmatrix",
        "quote",
        "quotation",
        "smallmatrix",
        "split",
        "Vmatrix",
        "vmatrix",
        # Generator-only extraction markers. The PDF pipeline removes these
        # blocks before compilation, so they are valid in generated content but
        # never reach pdflatex as environments.
        "mathllmanswer",
        "mathllmsolution",
    }
)

# Environments that switch the scanner into math mode. Nested environments such
# as cases, matrix, and aligned inherit the surrounding math mode.
DISPLAY_MATH_ENVIRONMENTS = frozenset(
    {
        "align",
        "align*",
        "displaymath",
        "equation",
        "equation*",
        "gather",
        "gather*",
        "multline",
        "multline*",
    }
)

# Commands that only make sense in math mode (or strongly signal a math
# expression). They let normalization wrap bare math written outside delimiters
# and let validation report remaining math-mode mistakes before pdflatex runs.
BARE_MATH_COMMANDS = frozenset(
    {
        "approx",
        "arccos",
        "arcsin",
        "arctan",
        "bar",
        "beta",
        "binom",
        "boxed",
        "cap",
        "cdot",
        "cdots",
        "circ",
        "cong",
        "cos",
        "cosh",
        "cot",
        "csc",
        "cup",
        "ddots",
        "degree",
        "delta",
        "det",
        "displaystyle",
        "div",
        "dots",
        "emptyset",
        "ell",
        "epsilon",
        "equiv",
        "eta",
        "exists",
        "exp",
        "frac",
        "forall",
        "gamma",
        "gcd",
        "ge",
        "geq",
        "hat",
        "hbar",
        "Im",
        "in",
        "infty",
        "int",
        "iota",
        "kappa",
        "lambda",
        "ldots",
        "le",
        "left",
        "leftarrow",
        "Leftarrow",
        "leftrightarrow",
        "Leftrightarrow",
        "leq",
        "lim",
        "limits",
        "ln",
        "log",
        "mapsto",
        "mathbb",
        "mathcal",
        "mathbf",
        "mathrm",
        "max",
        "mid",
        "min",
        "mp",
        "mu",
        "nabla",
        "ne",
        "neq",
        "nu",
        "nolimits",
        "not",
        "notin",
        "oint",
        "omega",
        "Omega",
        "operatorname",
        "overline",
        "parallel",
        "partial",
        "perp",
        "phi",
        "pi",
        "pm",
        "prod",
        "propto",
        "psi",
        "qquad",
        "quad",
        "Re",
        "rho",
        "right",
        "rightarrow",
        "Rightarrow",
        "sec",
        "sigma",
        "sim",
        "simeq",
        "sin",
        "sinh",
        "sqrt",
        "subset",
        "subseteq",
        "sum",
        "sup",
        "supset",
        "supseteq",
        "tan",
        "tanh",
        "tau",
        "theta",
        "times",
        "tilde",
        "to",
        "triangle",
        "uparrow",
        "varepsilon",
        "varphi",
        "varnothing",
        "vec",
        "vdots",
        "zeta",
    }
)

_MATH_COMMAND_PATTERN = re.compile(
    r"\\(" + "|".join(sorted(BARE_MATH_COMMANDS, key=len, reverse=True)) + r")\b"
)
_MATH_ENV_PATTERN = re.compile(r"\\(begin|end)\s*\{([^{}]+)\}")
_MATH_DELIMITER_PATTERN = re.compile(r"(?<!\\)\$|\\[()\[\]]")
_STRUCTURAL_LINE_PATTERN = re.compile(
    r"^[ \t]*\\(?:"
    r"begin|end|item|section|subsection|subsubsection|paragraph|caption|label|"
    r"centering|newpage|clearpage|vspace|hspace|rule|par|medskip|bigskip|"
    r"smallskip|noindent|maketitle|textbf|textit|textrm|textsf|texttt|textsc|"
    r"emph"
    r")\b"
)

# Commands that are preamble-only, require packages outside the controlled
# preamble, perform file/shell access, or otherwise do not belong in a document
# body. Unknown math commands are left to pdflatex so the contract does not
# reject legitimate notation.
FORBIDDEN_COMMANDS = frozenset(
    {
        "DeclareMathOperator",
        "SI",
        "addtolength",
        "ang",
        "author",
        "bcancel",
        "bm",
        "cancel",
        "catcode",
        "cite",
        "color",
        "csname",
        "date",
        "def",
        "definecolor",
        "directlua",
        "documentclass",
        "edef",
        "endinput",
        "eqref",
        "expandafter",
        "gdef",
        "graphicspath",
        "href",
        "hyperref",
        "hypersetup",
        "immediate",
        "include",
        "includegraphics",
        "input",
        "label",
        "let",
        "makeatletter",
        "makeatother",
        "maketitle",
        "marginpar",
        "newcommand",
        "newenvironment",
        "newwrite",
        "noexpand",
        "openout",
        "pagecolor",
        "pagenumbering",
        "pageref",
        "pagestyle",
        "protected",
        "providecommand",
        "qty",
        "read",
        "ref",
        "renewcommand",
        "renewenvironment",
        "resizebox",
        "rotatebox",
        "scalebox",
        "scantokens",
        "setlength",
        "si",
        "special",
        "string",
        "tableofcontents",
        "textcolor",
        "thanks",
        "thispagestyle",
        "title",
        "url",
        "usepackage",
        "verb",
        "verbatiminput",
        "write",
        "write18",
        "xdef",
        "xcancel",
    }
)

# Commands whose braced argument is ordinary text even when the surrounding
# context is math mode. Text specials inside these arguments must be escaped.
TEXT_ARGUMENT_COMMANDS = frozenset(
    {
        "caption",
        "fbox",
        "footnote",
        "hbox",
        "mbox",
        "operatorname",
        "paragraph",
        "part",
        "section",
        "subparagraph",
        "subsection",
        "subsubsection",
        "text",
        "textbf",
        "textit",
        "textmd",
        "textnormal",
        "textrm",
        "textsc",
        "textsf",
        "textsl",
        "texttt",
        "textup",
    }
)

# Commands whose arguments are removed during normalization.
_PREAMBLE_COMMAND_SPECS: dict[str, tuple[str, ...]] = {
    "DeclareMathOperator": ("S", "M", "M"),
    "addtolength": ("M", "M"),
    "author": ("M",),
    "date": ("M",),
    "documentclass": ("O", "M"),
    "maketitle": (),
    "newcommand": ("S", "M", "O", "O", "M"),
    "newenvironment": ("S", "M", "O", "O", "M", "M"),
    "pagenumbering": ("M",),
    "pagestyle": ("M",),
    "providecommand": ("S", "M", "O", "O", "M"),
    "renewcommand": ("S", "M", "O", "O", "M"),
    "renewenvironment": ("S", "M", "O", "O", "M", "M"),
    "setlength": ("M", "M"),
    "thispagestyle": ("M",),
    "title": ("O", "M"),
    "usepackage": ("O", "M"),
}

# Common Unicode characters mapped to portable LaTeX. \ensuremath keeps the
# replacement valid in both text and math mode.
_UNICODE_REPLACEMENTS: dict[str, str] = {
    "\u00a0": " ",
    "\u2009": r"\,",  # thin space
    "\u202f": r"\,",  # narrow no-break space
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2013": "--",
    "\u2014": "---",
    "\u2026": r"\ensuremath{\ldots}",
    "\u00b1": r"\ensuremath{\pm}",
    "\u2213": r"\ensuremath{\mp}",
    "\u00b7": r"\ensuremath{\cdot}",
    "\u22c5": r"\ensuremath{\cdot}",
    "\u00d7": r"\ensuremath{\times}",
    "\u00f7": r"\ensuremath{\div}",
    "\u2212": "-",
    "\u221e": r"\ensuremath{\infty}",
    "\u2260": r"\ensuremath{\ne}",
    "\u2261": r"\ensuremath{\equiv}",
    "\u2245": r"\ensuremath{\cong}",
    "\u2248": r"\ensuremath{\approx}",
    "\u223c": r"\ensuremath{\sim}",
    "\u221d": r"\ensuremath{\propto}",
    "\u2264": r"\ensuremath{\le}",
    "\u2265": r"\ensuremath{\ge}",
    "\u2282": r"\ensuremath{\subset}",
    "\u2286": r"\ensuremath{\subseteq}",
    "\u2283": r"\ensuremath{\supset}",
    "\u2287": r"\ensuremath{\supseteq}",
    "\u2208": r"\ensuremath{\in}",
    "\u2209": r"\ensuremath{\notin}",
    "\u222a": r"\ensuremath{\cup}",
    "\u2229": r"\ensuremath{\cap}",
    "\u2200": r"\ensuremath{\forall}",
    "\u2203": r"\ensuremath{\exists}",
    "\u2190": r"\ensuremath{\leftarrow}",
    "\u2192": r"\ensuremath{\to}",
    "\u2194": r"\ensuremath{\leftrightarrow}",
    "\u21d0": r"\ensuremath{\Leftarrow}",
    "\u21d2": r"\ensuremath{\Rightarrow}",
    "\u21d4": r"\ensuremath{\Leftrightarrow}",
    "\u222b": r"\ensuremath{\int}",
    "\u2211": r"\ensuremath{\sum}",
    "\u220f": r"\ensuremath{\prod}",
    "\u2202": r"\ensuremath{\partial}",
    "\u2207": r"\ensuremath{\nabla}",
    "\u221a": r"\ensuremath{\surd}",
    "\u2220": r"\ensuremath{\angle}",
    "\u25a1": r"\ensuremath{\square}",
    "\u2218": r"\ensuremath{\circ}",
    "\u00b0": r"\ensuremath{^\circ}",
    "\u2032": r"\ensuremath{'}",
    "\u2033": r"\ensuremath{''}",
    "\u03b1": r"\ensuremath{\alpha}",
    "\u03b2": r"\ensuremath{\beta}",
    "\u03b3": r"\ensuremath{\gamma}",
    "\u03b4": r"\ensuremath{\delta}",
    "\u03b5": r"\ensuremath{\epsilon}",
    "\u03b6": r"\ensuremath{\zeta}",
    "\u03b7": r"\ensuremath{\eta}",
    "\u03b8": r"\ensuremath{\theta}",
    "\u03b9": r"\ensuremath{\iota}",
    "\u03ba": r"\ensuremath{\kappa}",
    "\u03bb": r"\ensuremath{\lambda}",
    "\u03bc": r"\ensuremath{\mu}",
    "\u03bd": r"\ensuremath{\nu}",
    "\u03be": r"\ensuremath{\xi}",
    "\u03c0": r"\ensuremath{\pi}",
    "\u03c1": r"\ensuremath{\rho}",
    "\u03c3": r"\ensuremath{\sigma}",
    "\u03c4": r"\ensuremath{\tau}",
    "\u03c5": r"\ensuremath{\upsilon}",
    "\u03c6": r"\ensuremath{\phi}",
    "\u03c7": r"\ensuremath{\chi}",
    "\u03c8": r"\ensuremath{\psi}",
    "\u03c9": r"\ensuremath{\omega}",
    "\u0393": r"\ensuremath{\Gamma}",
    "\u0394": r"\ensuremath{\Delta}",
    "\u0398": r"\ensuremath{\Theta}",
    "\u039b": r"\ensuremath{\Lambda}",
    "\u039e": r"\ensuremath{\Xi}",
    "\u03a0": r"\ensuremath{\Pi}",
    "\u03a3": r"\ensuremath{\Sigma}",
    "\u03a6": r"\ensuremath{\Phi}",
    "\u03a8": r"\ensuremath{\Psi}",
    "\u03a9": r"\ensuremath{\Omega}",
}

LATEX_CONTRACT_PROMPT = """\
LaTeX output contract (mandatory):
- Return only document-body LaTeX. Never include \\documentclass, \\usepackage,
  \\begin{document}, \\end{document}, \\maketitle, or Markdown code fences.
- Use only these environments: center, flushleft, flushright, itemize,
  enumerate, description, quote, quotation, equation, equation*, align,
  align*, aligned, gather, gather*, gathered, multline, multline*, split,
  cases, array, matrix, pmatrix, bmatrix, Bmatrix, vmatrix, Vmatrix,
  smallmatrix.
- Do not use verbatim, tabular, theorem/proof, tikz, or any environment that
  requires an extra package.
- Do not use \\author, \\date, \\title (except the single solver title),
  \\pagestyle, \\setlength, \\newcommand, \\def, \\let, \\includegraphics,
  \\href, \\url, \\textcolor, \\color, \\cancel, \\bm, \\SI, \\qty, \\input,
  \\include, \\verb, or any file/shell/package command.
- Do not use \\label, \\ref, \\pageref, \\cite, or \\tableofcontents. A single
  pdflatex pass must be sufficient.
- Escape literal text specials as \\%, \\&, \\#, and \\_. Use \\text{...} for
  words inside math and escape specials inside it too.
- Wrap every math expression in \\(...\\) or \\[...\\]. Never write bare math
  commands, underscores, or carets in text mode, including inside
  mathllmanswer and mathllmsolution blocks.
- Never write % comments or internal marker lines such as %% MATHLLM-BEGIN or
  %% MATHLLM-END; the system appends the completion marker itself. Use blank
  lines for paragraphs and use \\\\ only inside align/array/matrix/cases rows.
- Output only the final content. Never include reasoning, hypotheticals,
  self-corrections, or conversational asides; if you revise something, silently
  return only the final corrected version once.
- Balance every brace, math delimiter, \\begin/\\end pair, and \\left/\\right
  pair. Do not nest display math inside another math environment.
- Write ASCII text only. Use LaTeX commands for symbols: \\times, \\div, \\le,
  \\ge, \\ne, \\pi, \\to, \\infty, \\pm, and similar.
- Never use Markdown syntax. Do not write **bold**, *italic*, # headings, or
  - bullets. Use \\textbf{...}, \\section*{...}, \\subsection*{...}, and
  itemize/enumerate instead.
- Separate blocks with blank lines. Do not use \\\\ as a paragraph break.
- Prefer \\section* and \\subsection* headings, and put each derivation in a
  display math environment.
- Generator exports may additionally use mathllmanswer and mathllmsolution
  blocks; the PDF pipeline extracts them before compilation. Their contents
  must still wrap every math expression in \\(...\\) or \\[...\\].
- Before returning, re-read your output and verify every rule above.
"""


@dataclass(frozen=True)
class LatexIssue:
    """One contract violation found before compilation."""

    code: str
    message: str
    line: int | None = None

    def user_message(self) -> str:
        location = f" (line {self.line})" if self.line else ""
        return f"{self.message}{location}"


class LatexValidationError(ValueError):
    """Raised when generated LaTeX cannot be made safe to compile."""

    def __init__(self, issues: list[LatexIssue]):
        self.issues = tuple(issues)
        first = issues[0].user_message() if issues else "Unknown LaTeX error."
        extra = len(issues) - 1
        if extra > 0:
            first = f"{first} Also found {extra} more LaTeX issue(s)."
        super().__init__(first)


def normalize_unicode(text: str) -> str:
    """Map common Unicode symbols and strip accents to keep pdflatex happy."""
    for source, replacement in _UNICODE_REPLACEMENTS.items():
        text = text.replace(source, replacement)
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(character for character in decomposed if not unicodedata.combining(character))


def _strip_code_fences(text: str) -> str:
    return re.sub(
        r"```(?:latex|tex)?\s*|\s*```",
        "",
        text,
        flags=re.IGNORECASE,
    )


def _skip_whitespace(text: str, index: int) -> int:
    while index < len(text) and text[index].isspace():
        index += 1
    return index


def _consume_group(text: str, index: int) -> int | None:
    """Return the index just past the balanced brace group starting at index."""
    if index >= len(text) or text[index] != "{":
        return None
    depth = 1
    index += 1
    while index < len(text):
        character = text[index]
        if character == "\\":
            index += 2
            continue
        if character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    return None


def _consume_optional(text: str, index: int) -> int:
    if index >= len(text) or text[index] != "[":
        return index
    end = text.find("]", index + 1)
    return len(text) if end == -1 else end + 1


def _remove_preamble_commands(text: str) -> str:
    """Strip known preamble-only commands and their arguments."""
    previous = None
    while previous != text:
        previous = text
        text = _remove_preamble_command_pass(text)
    return text


def _remove_preamble_command_pass(text: str) -> str:
    output: list[str] = []
    index = 0
    while index < len(text):
        if text[index] != "\\":
            output.append(text[index])
            index += 1
            continue

        match = re.match(r"\\([A-Za-z@]+)", text[index:])
        if not match:
            output.append(text[index : index + 2])
            index += 2
            continue

        command = match.group(1)
        spec = _PREAMBLE_COMMAND_SPECS.get(command)
        if spec is None:
            output.append(match.group(0))
            index += len(match.group(0))
            continue

        cursor = index + len(match.group(0))
        consumed = True
        for argument in spec:
            if argument == "S":
                cursor = _skip_whitespace(text, cursor)
                if cursor < len(text) and text[cursor] == "*":
                    cursor += 1
                continue
            if argument == "O":
                cursor = _skip_whitespace(text, cursor)
                cursor = _consume_optional(text, cursor)
                continue
            cursor = _skip_whitespace(text, cursor)
            end = _consume_group(text, cursor)
            if end is None:
                consumed = False
                break
            cursor = end

        if consumed:
            index = cursor
        else:
            output.append(match.group(0))
            index += len(match.group(0))

    return "".join(output)


def _convert_display_dollars(text: str) -> str:
    output: list[str] = []
    index = 0
    in_display = False
    while index < len(text):
        if text[index] == "\\" and index + 1 < len(text):
            output.append(text[index : index + 2])
            index += 2
            continue
        if text.startswith("$$", index):
            output.append(r"\]" if in_display else r"\[")
            in_display = not in_display
            index += 2
            continue
        output.append(text[index])
        index += 1
    return "".join(output)


def _convert_markdown(text: str) -> str:
    """Convert the Markdown emphasis small models sometimes leak.

    The conversion is intentionally conservative: it only handles same-line
    bold spans and ATX headings. Single asterisks and bullet lists are left
    alone because they can be legitimate mathematics or LaTeX structure.
    """
    text = re.sub(r"\*\*([^*\n]+?)\*\*", r"\\textbf{\1}", text)
    text = re.sub(
        r"(?m)^[ \t]*#{1,6}[ \t]+(.+?)[ \t]*$",
        r"\\subsection*{\1}",
        text,
    )
    # Legacy output often writes "**Problem 1:** text" on one line. Promote
    # that label to a real heading so every problem starts the same way.
    text = re.sub(
        r"(?m)^[ \t]*\\textbf\{\s*(Problem\s+\d+)\s*[:.]?\s*\}[ \t]*",
        lambda match: r"\subsection*{" + match.group(1) + "}\n\n",
        text,
    )
    return re.sub(r"\n{3,}", "\n\n", text)


def _line_has_prose_words(line: str) -> bool:
    """Return True when a line still looks like a sentence after commands."""
    without_groups = line
    while True:
        updated = re.sub(r"\{[^{}]*\}", " ", without_groups)
        if updated == without_groups:
            break
        without_groups = updated
    without_commands = re.sub(r"\\[A-Za-z@]+\*?", " ", without_groups)
    words = re.findall(r"[A-Za-z]{2,}", without_commands)
    # A lone multi-letter token can be a variable name (xy, Area); two or more
    # separate words are prose and should not be turned into an equation.
    return len(words) >= 2


def _line_looks_like_bare_math(line: str) -> bool:
    """Return True for an undelimited line that contains LaTeX math syntax."""
    stripped = line.strip()
    if not stripped:
        return False
    if _STRUCTURAL_LINE_PATTERN.match(stripped):
        return False
    if "\\begin" in stripped or "\\end" in stripped:
        return False
    if _MATH_DELIMITER_PATTERN.search(stripped):
        return False
    has_math = bool(re.search(r"(?<!\\)[_^]", stripped))
    if not has_math:
        has_math = bool(_MATH_COMMAND_PATTERN.search(stripped))
    if not has_math:
        return False
    return not _line_has_prose_words(stripped)


def _math_delimiter_state_after(line: str, in_math: bool) -> bool:
    """Update inline math delimiter state across one line."""
    index = 0
    while index < len(line):
        if line[index] == "\\":
            if line.startswith(r"\(", index) or line.startswith(r"\[", index):
                in_math = True
                index += 2
                continue
            if line.startswith(r"\)", index) or line.startswith(r"\]", index):
                in_math = False
                index += 2
                continue
            match = re.match(r"\\[A-Za-z@]+\*?", line[index:])
            if match:
                index += len(match.group(0))
                continue
            index += 2
            continue
        if line[index] == "$":
            if line.startswith("$$", index):
                in_math = not in_math
                index += 2
                continue
            in_math = not in_math
            index += 1
            continue
        index += 1
    return in_math


def _wrap_bare_math_blocks(text: str) -> str:
    """Wrap standalone undelimited math lines in display-math delimiters.

    Models occasionally put answer math directly inside marker environments (or
    in the body) without ``$``, ``\\(...\\)``, or ``\\[...\\]``. Escaping later
    would then treat ``_`` and ``^`` as prose. Only lines that look like math
    and contain no prose are wrapped, so ordinary text is left untouched.
    """
    lines = text.splitlines()
    output: list[str] = []
    pending: list[str] = []
    math_environment_depth = 0
    in_math_delimiters = False

    def flush_pending() -> None:
        if not pending:
            return
        output.append(r"\[")
        output.extend(pending)
        output.append(r"\]")
        pending.clear()

    for line in lines:
        environment_events = [
            (command, name.strip())
            for command, name in _MATH_ENV_PATTERN.findall(line)
            if name.strip() in DISPLAY_MATH_ENVIRONMENTS
        ]
        depth_delta = sum(
            1 if command == "begin" else -1
            for command, _ in environment_events
        )
        line_has_delimiters = bool(_MATH_DELIMITER_PATTERN.search(line))
        protected = (
            in_math_delimiters
            or math_environment_depth > 0
            or depth_delta != 0
            or line_has_delimiters
        )
        if protected:
            flush_pending()
            output.append(line)
        elif _line_looks_like_bare_math(line):
            pending.append(line.strip())
        else:
            flush_pending()
            output.append(line)

        math_environment_depth = max(0, math_environment_depth + depth_delta)
        in_math_delimiters = _math_delimiter_state_after(
            line,
            in_math_delimiters,
        )

    flush_pending()
    return "\n".join(output)


def normalize_latex(text: str) -> str:
    """Remove wrappers and known unsafe constructs from generated LaTeX."""
    text = _strip_code_fences(text)

    document_start = re.search(r"\\begin\s*\{\s*document\s*\}", text)
    if document_start:
        text = text[document_start.end() :]
    document_end = re.search(r"\\end\s*\{\s*document\s*\}", text)
    if document_end:
        text = text[: document_end.start()]

    text = _remove_preamble_commands(text)
    text = re.sub(
        r"\\(?:begin|end)\s*\{\s*document\s*\}",
        "",
        text,
    )
    text = normalize_unicode(text)
    text = _convert_display_dollars(text)
    text = _convert_markdown(text)
    text = _wrap_bare_math_blocks(text)
    return text.strip()


def _find_matching_brace(text: str, start: int) -> int | None:
    return _consume_group(text, start)


def _escape_text_group(text: str) -> str:
    """Escape a text-valued argument while preserving math inside it."""
    return escape_latex_text_segments(text)


def escape_latex_text_segments(text: str) -> str:
    """Escape text-only specials while preserving math and alignment ampersands."""
    output: list[str] = []
    index = 0
    in_math = False

    while index < len(text):
        character = text[index]

        if character == "\\":
            environment = re.match(
                r"\\(begin|end)\s*\{([^{}]+)\}",
                text[index:],
            )
            if environment:
                command, name = environment.groups()
                output.append(environment.group(0))
                if name.strip() in DISPLAY_MATH_ENVIRONMENTS:
                    in_math = command == "begin"
                index += len(environment.group(0))
                continue

            if text.startswith(r"\(", index):
                in_math = True
                output.append(r"\(")
                index += 2
                continue
            if text.startswith(r"\)", index):
                in_math = False
                output.append(r"\)")
                index += 2
                continue
            if text.startswith(r"\[", index):
                in_math = True
                output.append(r"\[")
                index += 2
                continue
            if text.startswith(r"\]", index):
                in_math = False
                output.append(r"\]")
                index += 2
                continue

            command_match = re.match(r"\\([A-Za-z@]+)\*?\s*", text[index:])
            if command_match:
                command = command_match.group(1)
                cursor = index + len(command_match.group(0))
                if command in TEXT_ARGUMENT_COMMANDS:
                    argument_start = _skip_whitespace(text, cursor)
                    if argument_start < len(text) and text[argument_start] == "{":
                        end = _find_matching_brace(text, argument_start)
                        if end is not None:
                            inner = text[argument_start + 1 : end - 1]
                            output.append(
                                command_match.group(0)
                                + "{"
                                + _escape_text_group(inner)
                                + "}"
                            )
                            index = end
                            continue
                output.append(command_match.group(0))
                index = cursor
                continue

            output.append(text[index : index + 2])
            index += 2
            continue

        if character == "$":
            delimiter = "$$" if text.startswith("$$", index) else "$"
            in_math = not in_math
            output.append(delimiter)
            index += len(delimiter)
            continue

        if character == "%":
            output.append(r"\%")
            index += 1
            continue

        if not in_math and character in {"_", "&", "#"}:
            output.append("\\" + character)
            index += 1
            continue

        if not in_math and character == "^":
            output.append(r"\textasciicircum{}")
            index += 1
            continue

        output.append(character)
        index += 1

    return "".join(output)


def _iter_commands(text: str):
    index = 0
    while index < len(text):
        if text[index] != "\\":
            index += 1
            continue
        match = re.match(r"\\([A-Za-z@]+)", text[index:])
        if match:
            yield match.group(1), index
            index += len(match.group(0))
            continue
        index += 2


def _line_at(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _validate_braces(text: str) -> list[LatexIssue]:
    issues: list[LatexIssue] = []
    open_positions: list[int] = []
    index = 0
    while index < len(text):
        if text[index] == "\\":
            index += 2
            continue
        if text[index] == "{":
            open_positions.append(index)
        elif text[index] == "}":
            if open_positions:
                open_positions.pop()
            else:
                issues.append(
                    LatexIssue(
                        "unbalanced_brace",
                        "The generated LaTeX has an unmatched closing brace.",
                        _line_at(text, index),
                    )
                )
        index += 1
    for position in open_positions:
        issues.append(
            LatexIssue(
                "unbalanced_brace",
                "The generated LaTeX has an unmatched opening brace.",
                _line_at(text, position),
            )
        )
    return issues


def _validate_math_delimiters(text: str) -> list[LatexIssue]:
    issues: list[LatexIssue] = []
    dollar_count = 0
    parenthesis_open = 0
    parenthesis_close = 0
    bracket_open = 0
    bracket_close = 0
    index = 0
    while index < len(text):
        if text[index] == "\\":
            if text.startswith(r"\(", index):
                parenthesis_open += 1
            elif text.startswith(r"\)", index):
                parenthesis_close += 1
            elif text.startswith(r"\[", index):
                bracket_open += 1
            elif text.startswith(r"\]", index):
                bracket_close += 1
            index += 2
            continue
        if text[index] == "$":
            dollar_count += 1
        index += 1

    if dollar_count % 2:
        issues.append(
            LatexIssue(
                "unbalanced_math",
                "The generated LaTeX has an unmatched $ math delimiter.",
            )
        )
    if parenthesis_open != parenthesis_close:
        issues.append(
            LatexIssue(
                "unbalanced_math",
                "The generated LaTeX has an unmatched \\( or \\) delimiter.",
            )
        )
    if bracket_open != bracket_close:
        issues.append(
            LatexIssue(
                "unbalanced_math",
                "The generated LaTeX has an unmatched \\[ or \\] delimiter.",
            )
        )
    return issues


def _validate_environments(text: str) -> list[LatexIssue]:
    issues: list[LatexIssue] = []
    stack: list[tuple[str, int]] = []
    pattern = re.compile(r"\\(begin|end)\s*\{([^{}]+)\}")
    for match in pattern.finditer(text):
        command, raw_name = match.groups()
        name = raw_name.strip()
        if name not in ALLOWED_ENVIRONMENTS:
            issues.append(
                LatexIssue(
                    "unsupported_environment",
                    f"The generated LaTeX uses an unsupported environment: {name}.",
                    _line_at(text, match.start()),
                )
            )
            continue
        if command == "begin":
            stack.append((name, _line_at(text, match.start())))
            continue
        if not stack:
            issues.append(
                LatexIssue(
                    "mismatched_environment",
                    f"The generated LaTeX closes {name} before opening it.",
                    _line_at(text, match.start()),
                )
            )
            continue
        opened, line = stack.pop()
        if opened != name:
            issues.append(
                LatexIssue(
                    "mismatched_environment",
                    f"The generated LaTeX opens {opened} but closes {name}.",
                    _line_at(text, match.start()),
                )
            )
    for name, line in stack:
        issues.append(
            LatexIssue(
                "mismatched_environment",
                f"The generated LaTeX never closes the {name} environment.",
                line,
            )
        )
    return issues


def _validate_commands(text: str) -> list[LatexIssue]:
    issues: list[LatexIssue] = []
    seen: set[str] = set()
    for command, index in _iter_commands(text):
        if command in {"begin", "end"}:
            continue
        if command not in FORBIDDEN_COMMANDS:
            continue
        if command in seen:
            continue
        seen.add(command)
        issues.append(
            LatexIssue(
                "unsupported_command",
                f"The generated LaTeX uses an unsupported command: \\{command}.",
                _line_at(text, index),
            )
        )
    return issues


def _validate_left_right(text: str) -> list[LatexIssue]:
    depth = 0
    for command, index in _iter_commands(text):
        if command == "left":
            depth += 1
        elif command == "right":
            depth -= 1
            if depth < 0:
                return [
                    LatexIssue(
                        "unmatched_left_right",
                        "The generated LaTeX has a \\right without a matching \\left.",
                        _line_at(text, index),
                    )
                ]
    if depth:
        return [
            LatexIssue(
                "unmatched_left_right",
                "The generated LaTeX has a \\left without a matching \\right.",
            )
        ]
    return []


def _validate_unicode(text: str) -> list[LatexIssue]:
    issues: list[LatexIssue] = []
    seen: set[str] = set()
    for index, character in enumerate(text):
        if ord(character) < 128 or character in seen:
            continue
        seen.add(character)
        issues.append(
            LatexIssue(
                "unsupported_unicode",
                f"The generated LaTeX contains an unsupported character: {character!r}.",
                _line_at(text, index),
            )
        )
        if len(issues) >= 5:
            break
    return issues


def _validate_bare_math(text: str) -> list[LatexIssue]:
    """Flag math-only commands that are left outside math delimiters."""
    issues: list[LatexIssue] = []
    in_math = False
    index = 0
    while index < len(text):
        character = text[index]
        if character == "\\":
            environment = _MATH_ENV_PATTERN.match(text, index)
            if environment:
                command, name = environment.groups()
                index = environment.end()
                if name.strip() in DISPLAY_MATH_ENVIRONMENTS:
                    in_math = command == "begin"
                continue
            if text.startswith(r"\(", index) or text.startswith(r"\[", index):
                in_math = True
                index += 2
                continue
            if text.startswith(r"\)", index) or text.startswith(r"\]", index):
                in_math = False
                index += 2
                continue
            command_match = re.match(r"\\([A-Za-z@]+)", text[index:])
            if command_match:
                command = command_match.group(1)
                if (
                    not in_math
                    and command in BARE_MATH_COMMANDS
                    and command not in {"begin", "end"}
                ):
                    issues.append(
                        LatexIssue(
                            "bare_math",
                            f"The generated LaTeX uses \\{command} outside math "
                            "mode. Wrap math expressions in \\(...\\) or "
                            "\\[...\\].",
                            _line_at(text, index),
                        )
                    )
                index += len(command_match.group(0))
                continue
            index += 2
            continue
        if character == "$":
            if text.startswith("$$", index):
                index += 2
            else:
                index += 1
            in_math = not in_math
            continue
        index += 1
    return issues


def validate_latex(text: str) -> list[LatexIssue]:
    """Return every contract violation that can be detected before compiling."""
    issues: list[LatexIssue] = []
    issues.extend(_validate_braces(text))
    issues.extend(_validate_math_delimiters(text))
    issues.extend(_validate_environments(text))
    issues.extend(_validate_commands(text))
    issues.extend(_validate_left_right(text))
    issues.extend(_validate_unicode(text))
    issues.extend(_validate_bare_math(text))
    return issues


def prepare_latex(text: str) -> str:
    """Normalize, escape, and validate a generated document body.

    Raises ``LatexValidationError`` when issues remain after deterministic
    repair. Callers can catch it and surface the first user-facing message.
    """
    normalized = normalize_latex(text)
    escaped = escape_latex_text_segments(normalized)
    issues = validate_latex(escaped)
    if issues:
        raise LatexValidationError(issues)
    return escaped
