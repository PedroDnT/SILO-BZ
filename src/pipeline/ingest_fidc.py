"""FIDC ingest module — thin wrapper around declarative field maps.

Handles:
  - fidc_mensal  (current 2025+ monthly snapshot via tab_IV, totals merged
                  from tab_VI and tab_II)
  - fidc_tranche (tabs X_2 + X_3 + X_6 joined)
  - fidc_tranche_flows (tab_X_4)
  - fidc_aging   (tab_VI)
  - fidc_setor   (tab_II, portfolio by sector — both eras)
  - fidc_scr     (tab_X, SCR grade ladder — both eras)
  - fidc_sacado  (tab_VIII, 25 largest sacados — both eras)
  - fidc_cedente (tab_I cedente slots, unpivoted — both eras)
  - fidc_garantia (tab_X_7, guarantees on the credit rights — both eras)
  - fund_registry seed from HIST tab_II DENOM_SOCIAL
"""
from __future__ import annotations

import logging
import math
import os
from collections import Counter
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Sequence

from src import cnpj as cnpj_text
from src.parsers.mapping import (
    _NULLISH,
    FieldMapMismatch,
    _norm,
    apply_map,
    assert_map_matches,
    coerce,
    row_hash,
)
from src.parsers.field_maps import fidc_garantia as _garantia
from src.parsers.field_maps import fidc_mensal as _mensal
from src.parsers.field_maps import fidc_tranche as _tranche
from src.parsers.field_maps import fidc_tranche_flows as _flows
from src.parsers.field_maps import fidc_aging as _aging
from src.parsers.field_maps import fidc_setor as _setor
from src.parsers.field_maps import fidc_scr as _scr
from src.parsers.field_maps import fidc_sacado as _sacado
from src.parsers.field_maps import fidc_cedente as _cedente
from src.parsers.field_maps import fund_registry as _reg
from src.parsers.validation import DataValidator
from src.store.pg_client import upsert_rows

logger = logging.getLogger(__name__)

_validator = DataValidator()

# RCVM 175 subclass identifier headers that are NOT part of cvm_fidc_* natural
# keys yet. If CVM introduces and populates any of these columns in FIDC monthly
# tabs, upserting on (cnpj, period[, ...]) would silently collide across
# subclasses. Fail loudly with SubclassDriftError instead.
_SUBCLASS_HEADERS = frozenset({"id_subclasse", "cd_subclasse", "cnpj_subclasse"})
_PIT_TABLE = "cvm_fidc_pit_revision"
_PIT_CONFLICT = (
    "source_table",
    "cnpj",
    "period",
    "natural_key_extra",
    "payload_sha256",
)


class SubclassDriftError(FieldMapMismatch):
    """CVM FIDC source introduced subclass-level rows that would collide on natural keys."""


def assert_no_fidc_subclass_drift(
    rows: Sequence[Dict[str, Any]] | None,
    *,
    dataset: str,
) -> None:
    """Guard against CVM RCVM 175 adding populated subclass columns to FIDC tabs.

    - Absent header: no-op.
    - Present header with all blank/nullish values: log a warning so operators
      prepare a schema migration before CVM starts populating subclasses.
    - Present header with any populated value: raise SubclassDriftError so
      multiple subclasses never silently overwrite each other on
      ON CONFLICT (cnpj, period[, ...]) DO UPDATE.
    """
    if not rows:
        return

    matched_cols: List[str] = []
    seen_norm: set[str] = set()
    for row in rows[:10]:
        for key in row.keys():
            nk = _norm(key)
            if nk in _SUBCLASS_HEADERS and nk not in seen_norm:
                seen_norm.add(nk)
                matched_cols.append(key)

    if not matched_cols:
        return

    populated_samples: List[str] = []
    populated_rows = 0
    for row in rows:
        row_has_value = False
        for col in matched_cols:
            raw_val = row.get(col)
            if raw_val is None:
                continue
            cleaned = str(raw_val).strip()
            if cleaned and cleaned.upper() not in _NULLISH:
                row_has_value = True
                if len(populated_samples) < 5 and cleaned not in populated_samples:
                    populated_samples.append(cleaned)
        if row_has_value:
            populated_rows += 1

    if populated_rows > 0:
        raise SubclassDriftError(
            f"{dataset}: detected populated RCVM 175 subclass column(s) {matched_cols} "
            f"on {populated_rows} row(s) (samples={populated_samples}). "
            f"cvm_fidc_* natural keys do not include id_subclasse yet; refusing to "
            f"silently collide on ON CONFLICT. Add an id_subclasse migration first."
        )

    logger.warning(
        "%s: source header introduced subclass column(s) %s (all blank in this slice) — "
        "prepare id_subclasse natural-key migration before CVM populates subclasses",
        dataset,
        matched_cols,
    )


def assert_no_conflicting_key_collisions(
    records: Sequence[Dict[str, Any]],
    conflict_cols: Sequence[str],
    *,
    dataset: str,
    ignore_cols: Sequence[str] = ("raw", "fetched_at"),
) -> None:
    """Fail loudly if two rows in one batch share a natural key with different values.

    Exact duplicates (such as CVM's occasional identical 'Fundo' + 'Classe' pair
    on tab_X_7) are permitted and deduplicated by upsert_rows. Differing payloads
    under the same natural key indicate multi-subclass or grain drift and raise
    SubclassDriftError rather than silently overwriting the earlier row.
    """
    seen: Dict[tuple, Dict[str, Any]] = {}
    ignored = set(ignore_cols)
    for rec in records:
        key = tuple(rec.get(c) for c in conflict_cols)
        comparable = {k: v for k, v in rec.items() if k not in ignored}
        prev = seen.get(key)
        if prev is None:
            seen[key] = comparable
        elif prev != comparable:
            diff_cols = sorted(
                k for k in set(prev) | set(comparable) if prev.get(k) != comparable.get(k)
            )
            raise SubclassDriftError(
                f"{dataset}: conflicting duplicate natural key {dict(zip(conflict_cols, key))} "
                f"differs on columns {diff_cols[:8]} — refusing to silently overwrite"
            )


def _pit_tracking_enabled(track_pit: bool | None) -> bool:
    if track_pit is not None:
        return bool(track_pit)
    return os.environ.get("SILO_FIDC_PIT_TRACKING", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def _json_safe_value(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def build_pit_revision_records(
    source_table: str,
    records: Sequence[Dict[str, Any]],
    *,
    extra_key_cols: Sequence[str] = (),
    ingested_at: datetime | None = None,
) -> List[Dict[str, Any]]:
    """Build append-only point-in-time revision records for rolling CVM FIDC files.

    Each distinct canonical payload for (source_table, cnpj, period, natural_key_extra)
    produces a deterministic payload_sha256. Re-ingesting an unchanged file hits the
    same conflict key (updating only last_ingested_at, preserving first_ingested_at);
    a CVM restatement produces a new payload_sha256 and retains the prior snapshot.
    NULL values stay NULL and are never coerced.
    """
    ts = ingested_at or datetime.now(timezone.utc)
    pit_rows: List[Dict[str, Any]] = []
    for rec in records:
        cnpj = rec.get("cnpj")
        period = rec.get("period")
        if not cnpj or not period:
            continue
        canonical = {
            k: _json_safe_value(v)
            for k, v in sorted(rec.items())
            if k not in ("raw", "fetched_at")
        }
        extra = "|".join(
            "" if rec.get(c) is None else str(rec.get(c)) for c in extra_key_cols
        )
        pit_rows.append({
            "source_table": source_table,
            "cnpj": cnpj,
            "period": period,
            "natural_key_extra": extra,
            "payload_sha256": row_hash(canonical),
            "vl_patrim_liq": rec.get("vl_patrim_liq"),
            "vl_total": rec.get("vl_total"),
            "vl_inadimpl": rec.get("vl_inadimpl")
            if rec.get("vl_inadimpl") is not None
            else rec.get("vl_total_inad"),
            "payload": canonical,
            "last_ingested_at": ts,
        })
    return pit_rows


def record_fidc_pit_revisions(
    conn: Any,
    source_table: str,
    records: Sequence[Dict[str, Any]],
    *,
    extra_key_cols: Sequence[str] = (),
    ingested_at: datetime | None = None,
) -> int:
    """Upsert point-in-time revision rows into cvm_fidc_pit_revision."""
    pit_rows = build_pit_revision_records(
        source_table,
        records,
        extra_key_cols=extra_key_cols,
        ingested_at=ingested_at,
    )
    if not pit_rows:
        return 0
    return upsert_rows(
        conn,
        _PIT_TABLE,
        pit_rows,
        conflict_columns=",".join(_PIT_CONFLICT),
    )


def cedente_identifier(raw: Any) -> str | None:
    """The cedente's CPF/CNPJ from a tab_I slot, or None when it does not validate.

    The slot is free text and the published files carry three things besides
    real identifiers: blanks (the normal case), placeholders (all-zero and
    all-nine — 2,959 slots in 2024-12), and identifiers that lost leading
    zeros somewhere upstream (6084614000185 for 06084614000185; 37 such slots
    in 2026-07). A placeholder is not an identifier. A short one is kept
    only when zero-padding yields a CNPJ — or, when it could be one, a CPF —
    whose check digits verify: that is a recovered formatting loss, which the
    checksum makes verifiable, not a guess. Everything else is dropped.
    """
    digits = cnpj_text.digits(raw)
    if not digits:
        return None
    candidates = []
    if len(digits) == 14:
        candidates.append((digits, _validator._validate_cnpj))
    if len(digits) == 11:
        candidates.append((digits, _validator._validate_cpf))
    if len(digits) < 14:
        candidates.append((digits.zfill(14), _validator._validate_cnpj))
    if len(digits) < 11:
        candidates.append((digits.zfill(11), _validator._validate_cpf))
    for candidate, check in candidates:
        if check(candidate)[0]:
            return candidate
    return None


def inadimpl_by_key(rows_vi: List[Dict[str, Any]] | None) -> Dict[tuple, Any]:
    """Tab_VI's delinquent-credit total per (cnpj, period), as filed.

    TAB_VI_B_VL_DIRCRED_INAD read through the aging map, never the sum of the
    B1..B10 buckets. Shared by the 2025+ path and the 2013-2024 HIST path, so
    both eras carry the same column. A blank cell is absent, not zero.
    """
    out: Dict[tuple, Any] = {}
    for row in rows_vi or []:
        typed_vi, _ = apply_map(row, _aging.FIELD_MAP)
        cnpj, period = typed_vi.get("cnpj"), typed_vi.get("period")
        if not cnpj or not period:
            continue
        total = typed_vi.get("vl_total_inad")
        if total is not None:
            out[(cnpj, period)] = total
    return out


def mensal_row_error(row: Dict[str, Any]) -> str | None:
    """Why a tab_IV row fails validation, or None when it passes.

    DataValidator on the source cells: the fund CNPJ must be 14 digits with
    valid check digits, the competence date must parse, and the filed PL
    (TAB_IV_A_VL_PL) must be blank (stored NULL) or a non-negative number.
    Measured on every HIST tab_IV 2013-2024: 605 of 160,241 rows fail, all
    on a negative PL; 36 have a blank PL and are kept with PL NULL (#1120).
    """
    fmap = _mensal.FIELD_MAP
    ok, msg = _validator._validate_cnpj(_source_cell(row, fmap["cnpj"][0]))
    if not ok:
        return f"cnpj: {msg}"
    ok, msg = _validator._validate_date(_source_cell(row, fmap["period"][0]))
    if not ok:
        return f"period: {msg}"
    cell = _source_cell(row, fmap["vl_patrim_liq"][0])
    if cell is not None:
        # The same coercion the stored column goes through, so a value the
        # map would store as a number (a decimal comma included) is judged
        # as that number, and one it cannot parse is dropped, not NULLed.
        value = coerce(cell, "numeric")
        if value is None or not math.isfinite(value):
            return f"vl_patrim_liq: not a number ({cell})"
        if value < 0:
            return f"vl_patrim_liq: negative ({cell})"
    return None


def ingest_fidc_mensal(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    rows_vi: List[Dict[str, Any]] | None = None,
    rows_ii: List[Dict[str, Any]] | None = None,
    *,
    track_pit: bool | None = None,
) -> int:
    """Parse and upsert FIDC monthly snapshot (2025+ tab_IV format).

    tab_IV carries only the PL figures. Two totals downstream reads live in
    sibling members of the same monthly ZIP and are merged in on (cnpj,
    period): `vl_inadimpl` from tab_VI (TAB_VI_B_VL_DIRCRED_INAD) and
    `vl_total` from tab_II (TAB_II_VL_CARTEIRA — the same column the HIST
    path reads for 2013-2024). A fund absent from a sibling keeps that column
    NULL — never a guess. A sibling that failed to load never reaches here:
    the caller raises, so a month is not upserted with NULLs over stored
    values (#1104). A tab_IV row that fails mensal_row_error (bad CNPJ or
    date, negative PL) is dropped and counted, never coerced.

    Args:
        raw_rows -- tab_IV rows
        rows_vi  -- tab_VI rows, or None to leave vl_inadimpl NULL
        rows_ii  -- tab_II rows, or None to leave vl_total NULL
    Returns:
        number of rows upserted
    """
    records: List[Dict[str, Any]] = []

    inadimpl = inadimpl_by_key(rows_vi)

    carteira_by_key: Dict[tuple, Any] = {}
    for row in rows_ii or []:
        typed_ii, _ = apply_map(row, _setor.FIELD_MAP)
        cnpj, period = typed_ii.get("cnpj"), typed_ii.get("period")
        if not cnpj or not period:
            continue
        carteira = typed_ii.get("vl_carteira")
        if carteira is not None:
            carteira_by_key[(cnpj, period)] = carteira

    assert_no_fidc_subclass_drift(raw_rows, dataset="fidc/mensal")
    assert_no_fidc_subclass_drift(rows_vi, dataset="fidc/mensal_tab_vi")
    assert_no_fidc_subclass_drift(rows_ii, dataset="fidc/mensal_tab_ii")

    assert_map_matches(
        raw_rows, _mensal.FIELD_MAP, dataset="fidc/mensal",
        required=("cnpj", "period"),
    )
    dropped: Counter = Counter()
    for row in raw_rows:
        # Validated first, so a row with a blank or bad key is counted too.
        error = mensal_row_error(row)
        if error is not None:
            dropped[error.split(":", 1)[0]] += 1
            continue
        typed, residual = apply_map(row, _mensal.FIELD_MAP)
        typed["raw"] = residual

        if not typed.get("cnpj") or not typed.get("period"):
            dropped["key"] += 1
            continue

        if typed.get("vl_inadimpl") is None:
            typed["vl_inadimpl"] = inadimpl.get(
                (typed["cnpj"], typed["period"])
            )
        if typed.get("vl_total") is None:
            typed["vl_total"] = carteira_by_key.get(
                (typed["cnpj"], typed["period"])
            )

        records.append(typed)

    if dropped:
        logger.info(
            "fidc/mensal: %d row(s) dropped by validation %s",
            sum(dropped.values()), dict(dropped),
        )

    if not records:
        return 0

    assert_no_conflicting_key_collisions(
        records, _mensal.CONFLICT, dataset="fidc/mensal",
    )

    count = upsert_rows(
        conn,
        _mensal.TABLE,
        records,
        conflict_columns=",".join(_mensal.CONFLICT),
    )
    if _pit_tracking_enabled(track_pit):
        record_fidc_pit_revisions(conn, _mensal.TABLE, records)
    return count


def ingest_fidc_tranche(
    conn: Any,
    rows_x2: List[Dict[str, Any]],
    rows_x3: List[Dict[str, Any]],
    rows_x6: List[Dict[str, Any]],
    year: int,
    month: int,
    *,
    track_pit: bool | None = None,
) -> int:
    """Join tab_X_2 + X_3 + X_6 and upsert tranche-level characteristics.

    The join key is (cnpj, period, classe_serie).  apply_map is called on the
    merged row so all candidates are checked in one pass.

    Returns:
        number of rows upserted
    """
    # Every tab carries the join key; a tab whose header lost it would leave
    # its columns NULL on every tranche, so check all three before the join.
    for tab, rows in (("X_2", rows_x2), ("X_3", rows_x3), ("X_6", rows_x6)):
        assert_no_fidc_subclass_drift(rows, dataset=f"fidc/tab_{tab}")
        assert_map_matches(
            rows, _tranche.FIELD_MAP, dataset=f"fidc/tab_{tab}",
            required=("cnpj", "period", "classe_serie"),
        )

    def _key(row: Dict[str, Any]) -> tuple:
        # Build key directly from raw row using apply_map on the key columns only
        typed, _ = apply_map(row, _tranche.FIELD_MAP)
        return (typed.get("cnpj") or "", typed.get("period"), typed.get("classe_serie") or "")

    x3_index = {_key(r): r for r in rows_x3}
    x6_index = {_key(r): r for r in rows_x6}

    records: List[Dict[str, Any]] = []
    for row in rows_x2:
        k = _key(row)
        merged = {**x6_index.get(k, {}), **x3_index.get(k, {}), **row}
        typed, residual = apply_map(merged, _tranche.FIELD_MAP)
        typed["raw"] = residual

        if not typed.get("cnpj"):
            continue

        records.append(typed)

    if not records:
        return 0

    assert_no_conflicting_key_collisions(
        records, _tranche.CONFLICT, dataset="fidc/tranche",
    )

    count = upsert_rows(
        conn,
        _tranche.TABLE,
        records,
        conflict_columns=",".join(_tranche.CONFLICT),
    )
    if _pit_tracking_enabled(track_pit):
        record_fidc_pit_revisions(
            conn, _tranche.TABLE, records, extra_key_cols=("classe_serie",),
        )
    return count


def ingest_fidc_tranche_flows(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse and upsert per-tranche flows (tab_X_4).

    Returns:
        number of rows upserted
    """
    records: List[Dict[str, Any]] = []

    assert_no_fidc_subclass_drift(raw_rows, dataset="fidc/tab_X_4")
    assert_map_matches(
        raw_rows, _flows.FIELD_MAP, dataset="fidc/tab_X_4",
        required=("cnpj", "period", "classe_serie", "tp_oper"),
    )
    for row in raw_rows:
        typed, residual = apply_map(row, _flows.FIELD_MAP)
        # flows table has no raw column per schema — omit residual
        # (schema has no `raw` JSONB column on cvm_fidc_tranche_flows)

        if not typed.get("cnpj"):
            continue

        # Ensure non-null key parts per CONFLICT
        if not typed.get("classe_serie"):
            typed["classe_serie"] = ""
        if not typed.get("tp_oper"):
            typed["tp_oper"] = ""

        records.append(typed)

    if not records:
        return 0

    return upsert_rows(
        conn,
        _flows.TABLE,
        records,
        conflict_columns=",".join(_flows.CONFLICT),
    )


def ingest_fidc_aging(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    *,
    track_pit: bool | None = None,
) -> int:
    """Parse and upsert FIDC delinquency aging buckets (tab_VI).

    Returns:
        number of rows upserted
    """
    records: List[Dict[str, Any]] = []

    assert_no_fidc_subclass_drift(raw_rows, dataset="fidc/aging")
    assert_map_matches(
        raw_rows, _aging.FIELD_MAP, dataset="fidc/aging",
        required=("cnpj", "period"),
    )
    for row in raw_rows:
        typed, residual = apply_map(row, _aging.FIELD_MAP)
        typed["raw"] = residual

        if not typed.get("cnpj") or not typed.get("period"):
            continue

        records.append(typed)

    if not records:
        return 0

    assert_no_conflicting_key_collisions(
        records, _aging.CONFLICT, dataset="fidc/aging",
    )

    count = upsert_rows(
        conn,
        _aging.TABLE,
        records,
        conflict_columns=",".join(_aging.CONFLICT),
    )
    if _pit_tracking_enabled(track_pit):
        record_fidc_pit_revisions(conn, _aging.TABLE, records)
    return count


def _ingest_fidc_wide(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    fmap: Any,
    dataset: str,
    *,
    keep_raw: bool,
    track_pit: bool | None = None,
) -> int:
    """Shared body for the one-row-per-(fund, month) FIDC tabs.

    Same guard as ingest_fidc_aging: the map must still match the source
    header, a row missing either natural-key part is dropped (a NULL period
    would fail NOT NULL and roll back the month), and nothing is coerced.
    """
    assert_no_fidc_subclass_drift(raw_rows, dataset=dataset)
    assert_map_matches(
        raw_rows, fmap.FIELD_MAP, dataset=dataset, required=("cnpj", "period"),
    )
    records: List[Dict[str, Any]] = []
    for row in raw_rows:
        typed, residual = apply_map(row, fmap.FIELD_MAP)
        if keep_raw:
            typed["raw"] = residual
        if not typed.get("cnpj") or not typed.get("period"):
            continue
        records.append(typed)

    if not records:
        return 0

    assert_no_conflicting_key_collisions(
        records, fmap.CONFLICT, dataset=dataset,
    )

    count = upsert_rows(
        conn, fmap.TABLE, records, conflict_columns=",".join(fmap.CONFLICT),
    )
    if _pit_tracking_enabled(track_pit):
        record_fidc_pit_revisions(conn, fmap.TABLE, records)
    return count


def ingest_fidc_setor(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse and upsert the receivables portfolio by sector (tab_II).

    Returns:
        number of rows upserted
    """
    return _ingest_fidc_wide(conn, raw_rows, _setor, "fidc/setor", keep_raw=True)


def ingest_fidc_scr(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse and upsert the SCR risk-rating ladder (tab_X).

    Returns:
        number of rows upserted
    """
    return _ingest_fidc_wide(conn, raw_rows, _scr, "fidc/scr", keep_raw=True)


def _source_cell(row: Dict[str, Any], candidates: List[str]) -> str | None:
    """The raw source string apply_map would read for `candidates`, uncoerced.

    Same lookup as apply_map (case-insensitive header, first candidate with a
    non-empty value; "", NULL and NA count as absent), so validation sees the
    exact cell the typed column is built from, before `cnpj` zero-pads it or
    `numeric` turns an unparseable string into None.
    """
    index = {_norm(k): k for k in row.keys()}
    for cand in candidates:
        real = index.get(_norm(cand))
        if real is None:
            continue
        value = row.get(real)
        if value is not None and str(value).strip() not in ("", "NULL", "NA"):
            return str(value).strip()
    return None


def garantia_row_error(row: Dict[str, Any]) -> str | None:
    """Why a tab_X_7 row fails validation, or None when it passes.

    DataValidator on the source cells: the fund CNPJ must be 14 digits with
    valid check digits (a short one is NOT zero-padded into a guess), the
    competence date must parse, and each value must be blank (stored NULL) or
    a non-negative number. Measured on 2019-11..2026-08: 4 of 188,476 rows fail,
    all on a negative value.
    """
    fmap = _garantia.FIELD_MAP
    ok, msg = _validator._validate_cnpj(_source_cell(row, fmap["cnpj"][0]))
    if not ok:
        return f"cnpj: {msg}"
    ok, msg = _validator._validate_date(_source_cell(row, fmap["period"][0]))
    if not ok:
        return f"period: {msg}"
    for col in ("vl_garantia", "pr_garantia"):
        cell = _source_cell(row, fmap[col][0])
        if cell is None:
            continue
        ok, msg = _validator._validate_numeric(cell)
        value = coerce(cell, "numeric") if ok else None
        if value is None:
            return f"{col}: {msg or 'not a number'}"
        if value < 0:
            return f"{col}: negative ({cell})"
    return None


def ingest_fidc_garantia(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse, validate and upsert guarantees on the credit rights (tab_X_7).

    One row per (fund, month), values as filed. A row that fails
    garantia_row_error is dropped and counted, never coerced. The source repeats
    (cnpj, period) on 0.11% of rows, always with the same values (a 'Fundo'
    and a 'Classe' line of one CNPJ); upsert_rows collapses them.

    Returns:
        number of rows upserted
    """
    assert_no_fidc_subclass_drift(raw_rows, dataset="fidc/garantia")
    assert_map_matches(
        raw_rows, _garantia.FIELD_MAP, dataset="fidc/garantia",
        required=("cnpj", "period", "vl_garantia", "pr_garantia"),
    )
    records: List[Dict[str, Any]] = []
    dropped: Counter = Counter()
    for row in raw_rows:
        error = garantia_row_error(row)
        if error is not None:
            dropped[error.split(":", 1)[0]] += 1
            continue
        typed, residual = apply_map(row, _garantia.FIELD_MAP)
        typed["raw"] = residual
        records.append(typed)
    if dropped:
        logger.info(
            "fidc/garantia: %d row(s) dropped by validation %s",
            sum(dropped.values()), dict(dropped),
        )

    if not records:
        return 0

    return upsert_rows(
        conn, _garantia.TABLE, records, conflict_columns=",".join(_garantia.CONFLICT),
    )


def ingest_fidc_sacado(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    *,
    track_pit: bool | None = None,
) -> int:
    """Parse and upsert the 25 largest sacados (tab_VIII), one row per rank.

    `seq` is CVM's rank as filed and is part of the key; a row without it
    cannot be placed and is dropped. Nothing is re-ranked from `valor`.

    Returns:
        number of rows upserted
    """
    assert_no_fidc_subclass_drift(raw_rows, dataset="fidc/sacado")
    assert_map_matches(
        raw_rows, _sacado.FIELD_MAP, dataset="fidc/sacado",
        required=("cnpj", "period", "seq"),
    )
    records: List[Dict[str, Any]] = []
    for row in raw_rows:
        typed, _ = apply_map(row, _sacado.FIELD_MAP)
        if not typed.get("cnpj") or not typed.get("period") or typed.get("seq") is None:
            continue
        records.append(typed)

    if not records:
        return 0

    assert_no_conflicting_key_collisions(
        records, _sacado.CONFLICT, dataset="fidc/sacado",
    )

    count = upsert_rows(
        conn, _sacado.TABLE, records, conflict_columns=",".join(_sacado.CONFLICT),
    )
    if _pit_tracking_enabled(track_pit):
        record_fidc_pit_revisions(
            conn, _sacado.TABLE, records, extra_key_cols=("seq",),
        )
    return count


def ingest_fidc_cedente(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Unpivot tab_I's cedente slots and upsert one row per (fund, month, block, slot).

    A slot is emitted only when its CPF/CNPJ validates (see
    cedente_identifier); a filled slot that does not is dropped and counted,
    never coerced. The share is kept as filed (NULL if the fund left it blank
    beside an identifier).

    Returns:
        number of rows upserted
    """
    assert_no_fidc_subclass_drift(raw_rows, dataset="fidc/cedente")
    assert_map_matches(
        raw_rows, _cedente.FIELD_MAP, dataset="fidc/cedente",
        required=("cnpj", "period", "cedente_a_1", "cedente_b_1"),
    )
    records: List[Dict[str, Any]] = []
    dropped = 0
    for row in raw_rows:
        typed, _ = apply_map(row, _cedente.FIELD_MAP)
        cnpj, period = typed.get("cnpj"), typed.get("period")
        if not cnpj or not period:
            continue
        for blk in _cedente.BLOCKS:
            for i in _cedente.SLOTS:
                filed = typed.get(f"cedente_{blk.lower()}_{i}")
                if filed is None:
                    continue
                ident = cedente_identifier(filed)
                if ident is None:
                    dropped += 1
                    continue
                records.append({
                    "cnpj":             cnpj,
                    "period":           period,
                    "bloco":            blk,
                    "seq":              i,
                    "cpf_cnpj_cedente": ident,
                    "pr_cedente":       typed.get(f"pr_{blk.lower()}_{i}"),
                })
    if dropped:
        logger.info("fidc/cedente: %d filled slot(s) dropped — identifier did not validate", dropped)

    if not records:
        return 0

    return upsert_rows(
        conn, _cedente.TABLE, records, conflict_columns=",".join(_cedente.CONFLICT),
    )


def seed_fund_registry_from_hist(conn: Any, rows_ii: List[Dict[str, Any]]) -> int:
    """Seed cvm_fund_registry with FIDC fund names from HIST tab_II rows.

    tab_II carries DENOM_SOCIAL — use it to populate the registry without a
    dedicated cadastral fetch.

    Returns:
        number of rows upserted
    """
    seen: set = set()
    records: List[Dict[str, Any]] = []

    for row in rows_ii:
        typed, _ = apply_map(row, _reg.FIELD_MAP)
        cnpj = typed.get("cnpj")
        if not cnpj or cnpj in seen:
            continue
        seen.add(cnpj)
        name = typed.get("fund_name") or row.get("DENOM_SOCIAL")
        if name:
            records.append({
                "cnpj":        cnpj,
                "entity_type": "fidc",
                "fund_name":   name,
                "raw":         {},
            })

    if not records:
        return 0

    return upsert_rows(
        conn,
        _reg.TABLE,
        records,
        conflict_columns=",".join(_reg.CONFLICT),
    )
