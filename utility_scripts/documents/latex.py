"""LaTeX renderer adapter around the existing PDF assembly pipeline."""

from __future__ import annotations

from utility_scripts.documents.renderer import DocumentSource


class LatexRenderer:
    """Render validated LaTeX through :func:`generate_pdf_bytes`."""

    def render(self, source: DocumentSource) -> bytes:
        from utility_scripts.pdf import generate_pdf_bytes

        return generate_pdf_bytes(
            source.content,
            fallback_title=source.fallback_title,
            model=source.model,
            elapsed_seconds=source.elapsed_seconds,
            branch=source.branch,
            techniques=source.techniques,
            started_at=source.started_at,
            finished_at=source.finished_at,
            display_timezone=source.display_timezone,
            extract_answers=source.extract_answers,
            include_solutions=source.include_solutions,
            problem=source.problem,
        )
