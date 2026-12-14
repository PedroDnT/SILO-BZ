"""Helpers every section's view projection shares (provenance ids, line ids, picked keys, reason texts)."""

from __future__ import annotations

from typing import Any

from src.portfolio.sections import codes_text as _codes_text, reason_text


def _prov(*sources_lists: Any) -> list[str]:
    """Provenance ids (``p<call_id>``) of every non-statement source found in the given source lists."""
    out: list[str] = []
    for lst in sources_lists:
        for s in lst or []:
            if isinstance(s, dict) and s.get("tool") != "statement" and s.get("call_id") is not None:
                pid = f"p{s['call_id']}"
                if pid not in out:
                    out.append(pid)
    return out


def _line_ids(nos: Any) -> list[str]:
    return [f"L{n}" for n in nos or []]


def _pick(src: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: src.get(k) for k in keys}


def _opt_reason(code: Any) -> str | None:
    return reason_text(code) if code else None


def _section_reason(section: dict[str, Any]) -> str | None:
    return _codes_text(section.get("reason_codes")) if section.get("status") in ("partial", "unknown") else None
