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
from collections import Counter
from typing import Any, Dict, List

from src import cnpj as cnpj_text
from src.parsers.mapping import _norm, apply_map, assert_map_matches, coerce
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
from src.parsers.validation import DataValidator, validate_cnpj, validate_cpf
from src.pipeline.mapped_ingest import ingest_mapped_rows
from src.store.pg_client import upsert_rows

logger = logging.getLogger(__name__)

_validator = DataValidator()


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
        candidates.append((digits, validate_cnpj))
    if len(digits) == 11:
        candidates.append((digits, validate_cpf))
    if len(digits) < 14:
        candidates.append((digits.zfill(14), validate_cnpj))
    if len(digits) < 11:
        candidates.append((digits.zfill(11), validate_cpf))
    for candidate, check in candidates:
        if check(candidate):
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


# What ingest_fidc_mensal reads from each member of the monthly ZIP: the
# natural key plus the one value column that tab supplies. The mensal map lists
# candidates from all three tabs, so checking tab_IV against the whole map
# always warned "matched only 3/7" (#1197). Each tab is checked against its own
# columns instead. Measured on every month 2013-01..2024-12 and four 2025-2026
# months (148 in all): every tab_IV, tab_VI and tab_II header matches its
# contract in full, key column CNPJ_FUNDO through 2020 and CNPJ_FUNDO_CLASSE
# after.
MENSAL_TAB_CONTRACTS: Dict[str, Dict[str, Any]] = {
    "tab_IV": {c: _mensal.FIELD_MAP[c] for c in ("cnpj", "period", "vl_patrim_liq")},
    "tab_VI": {c: _aging.FIELD_MAP[c] for c in ("cnpj", "period", "vl_total_inad")},
    "tab_II": {c: _setor.FIELD_MAP[c] for c in ("cnpj", "period", "vl_carteira")},
}


def check_mensal_headers(
    rows_iv: List[Dict[str, Any]] | None,
    rows_vi: List[Dict[str, Any]] | None,
    rows_ii: List[Dict[str, Any]] | None,
) -> None:
    """Check each tab ingest_fidc_mensal reads against its own header contract.

    A tab whose header lost a natural-key column raises FieldMapMismatch: for
    tab_IV every row would be dropped, and for a sibling every fund's merged
    value would be NULL, overwriting the stored one (#1104). A tab whose
    header lost its value column warns, naming the tab and the column: the
    month still loads, with that column NULL, never zero. A tab that is
    absent (None) or empty is not drift and is not checked.
    """
    for tab, rows in (("tab_IV", rows_iv), ("tab_VI", rows_vi), ("tab_II", rows_ii)):
        cov = assert_map_matches(
            rows or [], MENSAL_TAB_CONTRACTS[tab],
            dataset=f"fidc/mensal {tab}", required=("cnpj", "period"),
            warn_below=0.0,
        )
        if cov.unmatched:
            logger.warning(
                "fidc/mensal %s: header has no candidate for %s, possible source "
                "drift; the column stays NULL for this month",
                tab, sorted(cov.unmatched),
            )


def mensal_row_error(row: Dict[str, Any]) -> str | None:
    """Why a tab_IV row fails validation, or None when it passes.

    DataValidator on the source cells: the fund CNPJ must be 14 digits with
    valid check digits, the competence date must parse, and the filed PL
    (TAB_IV_A_VL_PL) must be blank (stored NULL) or a non-negative number.
    Measured on every HIST tab_IV 2013-2024: 605 of 160,241 rows fail, all
    on a negative PL; 36 have a blank PL and are kept with PL NULL (#1120).
    """
    fmap = _mensal.FIELD_MAP
    ok, msg = _validator.validate_field("cnpj", _source_cell(row, fmap["cnpj"][0]), "cnpj")
    if not ok:
        return f"cnpj: {msg}"
    ok, msg = _validator.validate_field("period", _source_cell(row, fmap["period"][0]), "date")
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
    date, negative PL) is dropped and counted, never coerced. Each tab's
    header is checked against its own columns (check_mensal_headers).

    Args:
        raw_rows -- tab_IV rows
        rows_vi  -- tab_VI rows, or None to leave vl_inadimpl NULL
        rows_ii  -- tab_II rows, or None to leave vl_total NULL
    Returns:
        number of rows upserted
    """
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

    dropped: Counter = Counter()

    def _validate(row: Dict[str, Any]) -> bool:
        # Validated on the source cells before apply_map coerces anything, so a
        # row with a blank or bad key is counted too, and a cell that would make
        # coercion raise (an overflowing NR_COTST) cannot abort the slice.
        error = mensal_row_error(row)
        if error is not None:
            dropped[error.split(":", 1)[0]] += 1
            return False
        return True

    def _prepare(typed: Dict[str, Any], _residual: Dict[str, Any], _row: Dict[str, Any]) -> Dict[str, Any] | None:
        if not typed.get("cnpj") or not typed.get("period"):
            dropped["key"] += 1
            return None
        if typed.get("vl_inadimpl") is None:
            typed["vl_inadimpl"] = inadimpl.get((typed["cnpj"], typed["period"]))
        if typed.get("vl_total") is None:
            typed["vl_total"] = carteira_by_key.get((typed["cnpj"], typed["period"]))
        return typed

    def _log_drops(_total: int, _kept: int) -> None:
        if dropped:
            logger.info(
                "fidc/mensal: %d row(s) dropped by validation %s",
                sum(dropped.values()), dict(dropped),
            )

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_mensal.FIELD_MAP,
        table=_mensal.TABLE,
        conflict=_mensal.CONFLICT,
        dataset="fidc/mensal",
        required=("cnpj", "period"),
        header_check=lambda rows: check_mensal_headers(rows, rows_vi, rows_ii),
        validate=_validate,
        transform=_prepare,
        on_complete=_log_drops,
        upsert=upsert_rows,
    )


def ingest_fidc_tranche(
    conn: Any,
    rows_x2: List[Dict[str, Any]],
    rows_x3: List[Dict[str, Any]],
    rows_x6: List[Dict[str, Any]],
    year: int,
    month: int,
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

    return upsert_rows(
        conn,
        _tranche.TABLE,
        records,
        conflict_columns=",".join(_tranche.CONFLICT),
    )


def ingest_fidc_tranche_flows(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse and upsert per-tranche flows (tab_X_4).

    Returns:
        number of rows upserted
    """
    def _prepare(typed: Dict[str, Any], _residual: Dict[str, Any], _row: Dict[str, Any]) -> Dict[str, Any]:
        # Ensure non-null key parts per CONFLICT
        if not typed.get("classe_serie"):
            typed["classe_serie"] = ""
        if not typed.get("tp_oper"):
            typed["tp_oper"] = ""
        return typed

    # schema has no `raw` JSONB column on cvm_fidc_tranche_flows
    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_flows.FIELD_MAP,
        table=_flows.TABLE,
        conflict=_flows.CONFLICT,
        dataset="fidc/tab_X_4",
        required=("cnpj", "period", "classe_serie", "tp_oper"),
        keep_raw=False,
        require_truthy=("cnpj",),
        transform=_prepare,
        upsert=upsert_rows,
    )


def ingest_fidc_aging(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse and upsert FIDC delinquency aging buckets (tab_VI).

    Returns:
        number of rows upserted
    """
    return _ingest_fidc_wide(conn, raw_rows, _aging, "fidc/aging", keep_raw=True)


def _ingest_fidc_wide(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    fmap: Any,
    dataset: str,
    *,
    keep_raw: bool,
) -> int:
    """Shared body for the one-row-per-(fund, month) FIDC tabs.

    The map must still match the source header, a row missing either
    natural-key part is dropped (a NULL period would fail NOT NULL and roll
    back the month), and nothing is coerced.
    """
    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=fmap.FIELD_MAP,
        table=fmap.TABLE,
        conflict=fmap.CONFLICT,
        dataset=dataset,
        required=("cnpj", "period"),
        keep_raw=keep_raw,
        require_truthy=("cnpj", "period"),
        upsert=upsert_rows,
    )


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
    ok, msg = _validator.validate_field("cnpj", _source_cell(row, fmap["cnpj"][0]), "cnpj")
    if not ok:
        return f"cnpj: {msg}"
    ok, msg = _validator.validate_field("period", _source_cell(row, fmap["period"][0]), "date")
    if not ok:
        return f"period: {msg}"
    for col in ("vl_garantia", "pr_garantia"):
        cell = _source_cell(row, fmap[col][0])
        if cell is None:
            continue
        ok, msg = _validator.validate_field(col, cell, "numeric")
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
    dropped: Counter = Counter()

    def _prepare(typed: Dict[str, Any], _residual: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any] | None:
        error = garantia_row_error(row)
        if error is not None:
            dropped[error.split(":", 1)[0]] += 1
            return None
        return typed

    def _log_drops(_total: int, _kept: int) -> None:
        if dropped:
            logger.info(
                "fidc/garantia: %d row(s) dropped by validation %s",
                sum(dropped.values()), dict(dropped),
            )

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_garantia.FIELD_MAP,
        table=_garantia.TABLE,
        conflict=_garantia.CONFLICT,
        dataset="fidc/garantia",
        required=("cnpj", "period", "vl_garantia", "pr_garantia"),
        transform=_prepare,
        on_complete=_log_drops,
        upsert=upsert_rows,
    )


def ingest_fidc_sacado(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse and upsert the 25 largest sacados (tab_VIII), one row per rank.

    `seq` is CVM's rank as filed and is part of the key; a row without it
    cannot be placed and is dropped. Nothing is re-ranked from `valor`.

    Returns:
        number of rows upserted
    """
    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_sacado.FIELD_MAP,
        table=_sacado.TABLE,
        conflict=_sacado.CONFLICT,
        dataset="fidc/sacado",
        required=("cnpj", "period", "seq"),
        keep_raw=False,
        require_truthy=("cnpj", "period"),
        require_not_none=("seq",),
        upsert=upsert_rows,
    )


def ingest_fidc_cedente(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Unpivot tab_I's cedente slots and upsert one row per (fund, month, block, slot).

    A slot is emitted only when its CPF/CNPJ validates (see
    cedente_identifier); a filled slot that does not is dropped and counted,
    never coerced. The share is kept as filed (NULL if the fund left it blank
    beside an identifier).

    Returns:
        number of rows upserted
    """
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
