"""WeasyPrint PDF adapter for rendered portfolio report HTML.

Kept separate from ``render.py`` so HTML rendering has no external PDF engine
dependency and WeasyPrint is imported only when PDF output is requested.
"""

from __future__ import annotations

from pathlib import Path

TEMPLATES = Path(__file__).parent / "templates"


def html_to_pdf(html_text: str, out_path: str | Path) -> Path:
    """Render HTML to PDF with WeasyPrint (imported here so HTML works where pango is absent)."""
    from weasyprint import HTML

    out = Path(out_path)
    HTML(string=html_text, base_url=str(TEMPLATES)).write_pdf(str(out))
    return out
