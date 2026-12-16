"""Parse a bond page's 6-month price chart into gap rows (#1386).

Input is a ``ChartCapture`` from ``src.fetchers.anbima_chart_fetcher``: the
JSON the price page loaded for its chart. Each point is one session with the
indicative PU as the chart draws it, rounded to 1 decimal, and no rate. Only
the sessions of the window (the gap of the 5-session tables) are kept:

* a PU the chart sends with more than 1 decimal is rounded half-up to 1
  decimal by SILO (owner decision, 2026-12-15, #1447), and its row carries
  ``ROUNDED_NOTE`` instead of ``PRECISION_NOTE`` so the note stays true;
* a session with no PU stays absent, never zero;
* nothing is computed: no rate, no interpolation, no full-precision PU;
* the chart must cover the whole window, or all of the bond's history inside
  it, or the parse fails, so a partial gap is never stored as if it were
  complete (the 6-month chart slides forward).

A chart whose shape is not the one this parser knows (no ``pus``, another
period, a date that does not parse, a PU that is not a positive plain decimal,
a duplicate session) raises ``AnbimaParseError``.
"""

from __future__ import annotations

import json
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from src.parsers.anbima_debenture import AnbimaParseError
from src.parsers.validation import DataValidator

_VALIDATOR = DataValidator()
CHART_PERIOD = 6
WHOLE_HISTORY = 0
# The chart usually sends the PU with at most 1 decimal. Some charts send more
# (554.834111): SILO rounds those half-up to 1 decimal and gives the row its
# own note, since "as the chart draws it" would not be true of it (#1447).
_PU = re.compile(r"^\d+(\.\d+)?$")
_ONE_DECIMAL = Decimal("0.1")
PRECISION_NOTE = ("Indicative PU as the bond page's 6-month price chart draws it: rounded to 1 decimal. "
                  "No rate, bid, ask, duration or NTN-B reference is published there.")
ROUNDED_NOTE = ("Indicative PU from the bond page's 6-month price chart, which sent more than 1 decimal; "
                "SILO rounded it half-up to 1 decimal. "
                "No rate, bid, ask, duration or NTN-B reference is published there.")


def _date(value: Any, codigo: str, what: str) -> date:
    ok, msg = _VALIDATOR.validate_field(what, value, "date")
    if not ok:
        raise AnbimaParseError(f"{codigo}: chart {what} {value!r}: {msg}")
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise AnbimaParseError(f"{codigo}: chart {what} {value!r} is not yyyy-mm-dd") from exc


def _pu(value: Any, codigo: str, session: date) -> tuple[Decimal, str]:
    """The PU at 1 decimal and the precision note that is true of it."""
    text = str(value).strip()
    ok, msg = _VALIDATOR.validate_field("valor_pu_indicativo", text, "numeric")
    if not ok or not _PU.match(text):
        raise AnbimaParseError(f"{codigo}: chart PU {value!r} on {session}: {msg or 'not a plain decimal PU'}")
    pu = Decimal(text)
    if pu <= 0:
        raise AnbimaParseError(f"{codigo}: chart PU {value!r} on {session} is not positive")
    if pu.as_tuple().exponent >= -1:
        return pu, PRECISION_NOTE
    rounded = pu.quantize(_ONE_DECIMAL, rounding=ROUND_HALF_UP)
    if rounded <= 0:  # 0.04 would land as a zero PU: refused, never stored
        raise AnbimaParseError(f"{codigo}: chart PU {value!r} on {session} is not positive at 1 decimal")
    return rounded, ROUNDED_NOTE


def parse_chart(capture, start: date, end: date) -> list[dict[str, Any]]:
    """Rows ``{codigo, data_referencia, pu_indicativo_rounded_brl,
    precision_note}`` for the sessions from ``start`` to ``end`` (both
    included) that have a PU."""
    if start > end:
        raise ValueError(f"window start {start} is after its end {end}")
    codigo = capture.codigo
    try:
        data = json.loads(capture.body)
    except ValueError as exc:
        raise AnbimaParseError(f"{codigo}: chart body is not JSON") from exc
    if not isinstance(data, dict) or not isinstance(data.get("pus"), list):
        raise AnbimaParseError(f"{codigo}: chart has no 'pus' list")
    # The page asks for 6 months; a bond younger than that gets its whole
    # history instead, labelled period 0 ("Total").
    if data.get("periodo") not in (CHART_PERIOD, WHOLE_HISTORY):
        raise AnbimaParseError(f"{codigo}: chart period {data.get('periodo')!r}, expected {CHART_PERIOD}")
    shown = data.get("datas_filtradas")
    if not isinstance(shown, dict):
        raise AnbimaParseError(f"{codigo}: chart has no 'datas_filtradas'")
    first = _date(shown.get("data_inicio"), codigo, "data_inicio")
    last = _date(shown.get("data_fim"), codigo, "data_fim")
    # The chart clamps its range to the bond's own history: a bond first priced
    # inside the window starts there, and nothing older exists to miss. Any
    # other short range means the 6-month chart has slid past the window.
    held = data.get("datas_disponiveis")
    if not isinstance(held, dict):
        raise AnbimaParseError(f"{codigo}: chart has no 'datas_disponiveis'")
    held_first = _date(held.get("data_inicio"), codigo, "first available date")
    held_last = _date(held.get("data_fim"), codigo, "last available date")
    if (first > start and first != held_first) or (last < end and last != held_last):
        raise AnbimaParseError(f"{codigo}: chart covers {first} to {last}, not the whole window {start} to {end}")

    rows, seen = [], set()
    for point in data["pus"]:
        if not isinstance(point, dict):
            raise AnbimaParseError(f"{codigo}: chart point is not an object: {point!r}")
        session = _date(point.get("data"), codigo, "data")
        if "valor_pu_indicativo" not in point:
            # A published null is a session without PU; a missing field is a
            # changed layout, never read as "no price".
            raise AnbimaParseError(f"{codigo}: chart point {session} has no 'valor_pu_indicativo' field")
        if session in seen:
            raise AnbimaParseError(f"{codigo}: chart repeats session {session}")
        seen.add(session)
        if not start <= session <= end:
            continue
        value = point.get("valor_pu_indicativo")
        if value is None or str(value).strip() in ("", "-", "--"):
            continue  # no PU that session: absent, never zero
        pu, note = _pu(value, codigo, session)
        rows.append({"codigo": codigo, "data_referencia": session,
                     "pu_indicativo_rounded_brl": pu, "precision_note": note})
    return rows
