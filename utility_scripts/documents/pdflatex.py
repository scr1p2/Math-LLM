"""pdflatex compiler adapter."""

from __future__ import annotations

from utility_scripts.pdf import _compile_pdf


class PdflatexCompiler:
    """Compile a prepared ``.tex`` file with the configured pdflatex binary."""

    def compile(self, source_path) -> bytes:
        return _compile_pdf(source_path)
