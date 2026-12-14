"""Helpers every section's HTML shares (escaping, formatted values, the table, shared labels)."""

from __future__ import annotations

import html
from typing import Any

from src.portfolio.report.values import format_value


SECTION_STATUS_LABELS = {"complete": "avaliada", "partial": "avaliada em parte", "unknown": "não avaliada"}


def e(s: Any) -> str:
    return html.escape("" if s is None else str(s))


def v(view: dict, path: str) -> str:
    """Escaped, formatted value at ``path``."""
    return e(format_value(view, path))


def _table(headers: list[tuple[str, bool]], rows: list[list[str]]) -> str:
    if not rows:
        return '<p class="indisponivel">Sem linhas.</p>'
    th = "".join(f'<th{" class=n" if num else ""}>{e(h)}</th>' for h, num in headers)
    body = []
    for r in rows:
        body.append("<tr>" + "".join(
            f'<td{" class=n" if headers[i][1] else ""}>{c}</td>' for i, c in enumerate(r)) + "</tr>")
    return f"<table><thead><tr>{th}</tr></thead><tbody>{''.join(body)}</tbody></table>"


WINDOW_LABEL = {"12m": "12 meses", "6m": "6 meses"}


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]
