"""FI ingest module — thin wrapper around declarative field maps.

Handles inf_diario (daily snapshot), cda (portfolio composition), and
perfil_mensal (investor profile).

Each public function is called by CVMIngestor and returns the number of rows
upserted. A complete monthly daily ZIP can supersede reviewed natural keys.
Historical daily chunks cannot withdraw records or write into this interval.
"""
from __future__ import annotations

import logging
import math
from datetime import date as _date, datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.parsers.mapping import assert_map_matches, coerce, derive_is_active, map_rows, row_hash
from src.parsers.field_maps import fi_diario as _diario
from src.store.fi_diario import CompleteRevision, Predecessor, store_month
from src.parsers.field_maps import fi_cda as _cda
from src.parsers.field_maps import fi_cda_acoes as _cda_acoes
from src.parsers.field_maps import fi_cda_cotas as _cda_cotas
from src.parsers.field_maps import fi_cda_debentures as _cda_deb
from src.parsers.field_maps import fi_perfil as _perfil
from src.parsers.field_maps import fi_lamina as _lamina
from src.parsers.field_maps import fi_extrato as _extrato
from src.parsers.field_maps import fi_balancete as _balancete
from src.parsers.field_maps import fi_cad_hist as _hist
from src.parsers.field_maps import fund_registry as _reg
from src.parsers.streaming import RAGGED_ROW
from src.parsers.validation import validate_cnpj
from src.pipeline.mapped_ingest import ingest_mapped_rows
from src.pipeline import ingest_log
from src.store.pg_client import replace_scoped_rows, upsert_rows

logger = logging.getLogger(__name__)


def _period_for(row: Dict[str, Any], typed: Dict[str, Any], fallback: Optional[_date]) -> Optional[_date]:
    """First-of-month for a CDA row, from the row itself when the caller cannot say.

    The monthly archives are one competency month per file, so the caller knows
    the period and passes it as `fallback`. The yearly HIST archives are twelve
    months in one file, and there the period has to come from each row's own
    DT_COMPTC — passing a single month for the whole file stamps every row with
    it, and the unique key then collapses December onto January.

    That is not hypothetical: ingest_fi_hist_cda called ingest_fi_cda(rows,
    year, 1) and cvm_fi_cda's key is (cnpj, period, tp_aplic, tp_ativo), so
    every pre-2023 year held one month instead of twelve.

    A row whose date will not parse returns None and is dropped by the caller.
    Guessing a month here would be inventing the one column that says when the
    position was held.
    """
    if fallback is not None:
        return fallback
    value = typed.get("period") or row.get("DT_COMPTC")
    if isinstance(value, _date):
        return value.replace(day=1)
    if not value:
        return None
    try:
        parsed = _date.fromisoformat(str(value)[:10])
    except ValueError:
        return None
    return parsed.replace(day=1)


def ingest_fi_month(
    conn: Any, period: _date, archive: bytes, source_url: str, modified: datetime | None,
    expected: Predecessor, review: CompleteRevision | None, check_count: Callable[[int, int], None], run_id: str,
) -> tuple[int, int]:
    """Only a whole ZIP can replace FI days. HIST continues to upsert chunks."""
    def finish(cur, rows, removed):
        ingest_log.finish(cur, run_id, "fi", "inf_diario", status="ok", rows=rows,
                          period_year=period.year, period_month=period.month,
                          rows_deleted=removed, upsert=ingest_log.terminal_once)

    return store_month(conn, period, archive, source_url, modified, expected, review, check_count, finish)


def check_hist_month(raw_rows: List[Dict[str, Any]], period: _date) -> None:
    """Validate the whole HIST member before the first legacy chunk lands."""
    if period.year >= 2021 or not raw_rows:
        raise ValueError("HIST daily requires a nonempty pre-2021 month")
    for row in raw_rows:
        day = coerce(row.get("DT_COMPTC"), "date")
        if not day or day.replace(day=1) != period:
            raise ValueError("HIST daily row outside requested month")


def ingest_fi_diario(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse and upsert legacy HIST chunks without inferring withdrawals.

    Returns:
        number of rows upserted
    """
    def _prepare(typed: Dict[str, Any], _residual: Dict[str, Any], _row: Dict[str, Any]) -> Dict[str, Any]:
        if typed["dt_comptc"].year >= 2021:
            raise ValueError("FI daily monthly dates require a complete ZIP")
        # "text" coercion turns a blank ID_SUBCLASSE into None; the column is
        # NOT NULL DEFAULT '' precisely so the (cnpj, dt_comptc, id_subclasse)
        # UNIQUE constraint still catches duplicates for non-subclassed funds
        # (Postgres treats NULL as distinct from NULL in a UNIQUE constraint).
        typed["id_subclasse"] = typed.get("id_subclasse") or ""
        return typed

    def _sort_cvm175_last(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        # Some CNPJs are filed twice on the same day under both the legacy
        # ("FI") and CVM-175 ("CLASSES - FIF") tp_fundo label, same (empty)
        # subclasse — a CVM-side transition artifact, not a distinct fund.
        # upsert_rows() dedupes same-key rows "last write wins", so sort the
        # CVM-175 label last to make the winner deterministic (current regime)
        # rather than dependent on the CSV's own row order.
        # Diario-only: a June-2026 header+row audit of cda BLC_1, perfil_mensal
        # and balancete found no ID_SUBCLASSE column and zero same-key dual
        # labels, so those ingests do not apply this sort.
        records.sort(key=lambda r: "CLASSE" in (r.get("tp_fundo") or ""))
        return records

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_diario.FIELD_MAP,
        table=_diario.TABLE,
        conflict=_diario.CONFLICT,
        dataset="fi/inf_diario",
        required=("cnpj", "dt_comptc"),
        require_truthy=("cnpj", "dt_comptc"),
        transform=_prepare,
        post_process=_sort_cvm175_last,
        upsert=upsert_rows,
    )


def ingest_fi_cda(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    year: int,
    month: Optional[int],
    stats: Optional[Dict[str, int]] = None,
) -> int:
    """Parse and upsert FI portfolio composition rows.

    period is normalised to first-of-month (YYYY-MM-01). Pass month=None for a
    yearly HIST archive, where each row carries its own competency month and a
    single value for the file would collapse the year — see _period_for.

    For a month, each fund in the file replaces its stored rows of that month
    (_store_cda_block); `stats["rows_deleted"]` counts what that removed.

    Returns:
        number of rows upserted
    """
    first_of_month = _date(year, month, 1) if month is not None else None
    records: List[Dict[str, Any]] = []
    undated = 0

    assert_map_matches(
        raw_rows, _cda.FIELD_MAP, dataset="fi/cda_blc_1",
        required=("cnpj", "period"),
    )
    for row, typed, residual in map_rows(raw_rows, _cda.FIELD_MAP):
        typed["raw"] = residual
        period = _period_for(row, typed, first_of_month)
        if period is None:
            undated += 1
            continue
        typed["period"] = period

        if not typed.get("cnpj"):
            continue

        records.append(typed)

    if undated:
        logger.warning(
            "%s: dropped %d of %d rows with no parseable DT_COMPTC",
            _cda.TABLE, undated, len(raw_rows),
        )

    if not records:
        return 0

    records = _drop_relabelled_twins(records)
    # The names go first: if the holdings upsert then fails, no row has lost
    # its name without it being stored (the strip script's order too).
    _upsert_fund_names(conn, take_fund_names(records))
    return _store_cda_block(conn, _cda, records, month, stats)


FUND_NAME_TABLE = "cvm_fi_cda_fund_name"
FUND_NAME_CONFLICT = "cnpj,period,denom_social"


def take_fund_names(records: List[Dict[str, Any]]) -> set:
    """Pop DENOM_SOCIAL out of each record's raw; return {(cnpj, period, name)}.

    CVM repeats the filing fund's name on every CDA row. It is kept once per
    fund, month and name in cvm_fi_cda_fund_name (migration 60) instead of on
    every holding row.
    """
    names = set()
    for r in records:
        raw = r.get("raw")
        if isinstance(raw, dict):
            name = raw.pop("DENOM_SOCIAL", None)
            if name:
                names.add((r["cnpj"], r["period"], name))
    return names


def _upsert_fund_names(conn: Any, names: set) -> None:
    if names:
        upsert_rows(
            conn,
            FUND_NAME_TABLE,
            [{"cnpj": c, "period": p, "denom_social": d} for c, p, d in sorted(names)],
            conflict_columns=FUND_NAME_CONFLICT,
        )


def _store_cda_block(
    conn: Any,
    field_map_module: Any,
    records: List[Dict[str, Any]],
    month: Optional[int],
    stats: Optional[Dict[str, int]],
) -> int:
    """Write one parsed CDA block: per-fund replace for a month, upsert for a year.

    A monthly archive is re-read until month M+5 ends (#551), and a fund may
    re-file in that time: drop a position, or change a block-6 row (whose key
    ends in row_hash, so the changed row would land beside the old one). So for
    a month, every fund present in the new file ends up holding exactly the
    rows the file carries for it (pg_client.replace_scoped_rows). A fund absent
    from the file keeps every stored row: a partial or truncated file must
    never erase data. Called only after the whole file has parsed and
    validated, so a parse failure deletes nothing.

    A yearly HIST archive (month None) is final and is only upserted.
    """
    conflict = ",".join(field_map_module.CONFLICT)
    if month is None:
        return upsert_rows(conn, field_map_module.TABLE, records, conflict_columns=conflict)
    return replace_scoped_rows(
        conn,
        field_map_module.TABLE,
        records,
        conflict_columns=conflict,
        nulls_distinct=field_map_module.NULLS_DISTINCT,
        stats=stats,
    )


# The same position filed twice in one month, once per fund-type label.
# Measured on block 1: HIST 2005 has 144 groups under two labels (FI/FIF,
# FI/FITVM), 128 with identical quantity and value; 202503 has 34 (FI and
# CLASSES - FIF across the CVM-175 transition), 33 identical. tp_fundo is in
# the key so the few twins with DIFFERENT positions both survive, but an
# identical twin is one holding reported twice, and keeping both would double
# it in every sum.
_POSITION_COLS = ("qt_pos_final", "vl_merc_pos_final", "cd_selic", "tp_titpub", "dt_venc")


def _label_rank(tp_fundo: Optional[str]) -> tuple:
    # The CVM-175 label ("CLASSES - ...") is the current regime and wins; any
    # other tie breaks on the label text, so the survivor never depends on the
    # CSV's row order.
    return (not (tp_fundo or "").startswith("CLASSES"), tp_fundo or "")


def _drop_relabelled_twins(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    key_wo_label = [c for c in _cda.CONFLICT if c != "tp_fundo"]
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for r in records:
        groups.setdefault(tuple(r.get(c) for c in key_wo_label), []).append(r)

    kept: List[Dict[str, Any]] = []
    dropped = 0
    for group in groups.values():
        label_of: Dict[tuple, Optional[str]] = {}   # position -> label kept
        for r in sorted(group, key=lambda r: _label_rank(r.get("tp_fundo"))):
            position = tuple(r.get(c) for c in _POSITION_COLS)
            label = r.get("tp_fundo")
            if position in label_of and label_of[position] != label:
                dropped += 1
                continue
            label_of.setdefault(position, label)
            kept.append(r)

    if dropped:
        logger.info(
            "%s: kept once %d position(s) filed under two fund-type labels",
            _cda.TABLE, dropped,
        )
    return kept


def _ingest_cda_holdings(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    year: int,
    month: Optional[int],
    field_map_module: Any,
    required: str,
    stats: Optional[Dict[str, int]] = None,
) -> int:
    """Shared body for the CDA holdings blocks (4 and 2).

    They differ only in their field map and in which column must be present for
    a row to be worth keeping, so the parse/upsert shape is factored out rather
    than duplicated.

    `required` is the identifier that makes the row joinable — the ticker for
    equities, the held fund's CNPJ for fund quotas. A row missing it is dropped
    and counted, never written with a synthesised value: an equity holding with
    no ticker cannot be joined to the tape, and inventing one would be exactly
    the fabrication the ingest rules forbid.

    period is normalised to first-of-month, matching every other monthly table.
    Pass month=None for a yearly HIST archive so each row keeps its own
    competency month; see _period_for for what a single value costs there.
    """
    first_of_month = _date(year, month, 1) if month is not None else None
    records: List[Dict[str, Any]] = []
    dropped = 0
    undated = 0

    assert_map_matches(
        raw_rows, field_map_module.FIELD_MAP, dataset=f"fi/{field_map_module.TABLE}",
        required=("cnpj", "period", required),
    )
    for row, typed, residual in map_rows(raw_rows, field_map_module.FIELD_MAP):
        typed["raw"] = residual

        period = _period_for(row, typed, first_of_month)
        if period is None:
            undated += 1
            continue
        typed["period"] = period

        if not typed.get("cnpj") or not typed.get(required):
            dropped += 1
            continue

        records.append(typed)

    if dropped or undated:
        logger.info(
            "%s: dropped %d of %d rows with no %s, %d with no parseable DT_COMPTC",
            field_map_module.TABLE, dropped, len(raw_rows), required, undated,
        )

    if not records:
        return 0

    _upsert_fund_names(conn, take_fund_names(records))   # names first, see ingest_fi_cda
    return _store_cda_block(conn, field_map_module, records, month, stats)


def ingest_fi_cda_acoes(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    year: int,
    month: Optional[int],
    stats: Optional[Dict[str, int]] = None,
) -> int:
    """Parse and upsert FI equity holdings (CDA block 4).

    cd_ativo is the published B3 ticker; it is what joins these rows to
    b3_cotahist, so a row without one is dropped rather than stored unjoinable.
    """
    return _ingest_cda_holdings(conn, raw_rows, year, month, _cda_acoes, "cd_ativo", stats)


def ingest_fi_cda_cotas(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    year: int,
    month: Optional[int],
    stats: Optional[Dict[str, int]] = None,
) -> int:
    """Parse and upsert FI fund-of-fund holdings (CDA block 2).

    cnpj_cota identifies the held fund and is NOT NULL in the target table, so a
    row without it cannot be written at all.
    """
    return _ingest_cda_holdings(conn, raw_rows, year, month, _cda_cotas, "cnpj_cota", stats)


def ingest_fi_cda_debentures(
    conn: Any,
    raw_rows: List[Dict[str, Any]],
    year: int,
    month: Optional[int],
    stats: Optional[Dict[str, int]] = None,
) -> int:
    """Parse and upsert FI debenture holdings (CDA block 6).

    Unlike blocks 4 and 2 this one has no single published column naming the
    instrument — a debenture has no CD_ATIVO — so the key ends in row_hash and
    the shared _ingest_cda_holdings body does not fit. See the field map for the
    audit that produced the key.

    cpf_cnpj_emissor is what makes the row joinable to the issuer universe, so a
    row without one is dropped and counted rather than stored unjoinable. It is
    NOT validated as a CNPJ: PF_PJ_EMISSOR says the same column may hold a CPF,
    and rejecting those would discard real filings.
    """
    first_of_month = _date(year, month, 1) if month is not None else None
    records: List[Dict[str, Any]] = []
    dropped = 0
    undated = 0

    assert_map_matches(
        raw_rows, _cda_deb.FIELD_MAP, dataset="fi/cda_blc_6",
        required=("cnpj", "period", "cpf_cnpj_emissor"),
    )
    for row, typed, residual in map_rows(raw_rows, _cda_deb.FIELD_MAP):
        typed["raw"] = residual

        period = _period_for(row, typed, first_of_month)
        if period is None:
            undated += 1
            continue
        typed["period"] = period

        if not typed.get("cnpj") or not typed.get("cpf_cnpj_emissor"):
            dropped += 1
            continue

        # Over the SOURCE row, not the typed one: the digest must be a function
        # of what CVM published, so re-reading an unchanged file is an exact
        # no-op regardless of how the field map later evolves.
        typed["row_hash"] = row_hash(row)

        records.append(typed)

    if dropped or undated:
        logger.info(
            "%s: dropped %d of %d rows with no issuer CPF/CNPJ, %d with no "
            "parseable DT_COMPTC",
            _cda_deb.TABLE, dropped, len(raw_rows), undated,
        )

    if not records:
        return 0

    return _store_cda_block(conn, _cda_deb, records, month, stats)


def ingest_fi_perfil(conn: Any, raw_rows: List[Dict[str, Any]], year: int, month: int) -> int:
    """Parse and upsert FI monthly investor profile rows.

    `period` is the date the source publishes in DT_COMPTC, stored as published:
    the last day of the competency month, not the first. The key is
    (cnpj, period), so a second date for the same fund and month is a second row.

    A row whose DT_COMPTC is blank or does not parse is dropped and counted, as
    the CDA path does. Until #1121 such a row was stamped with the first of the
    requested month; that invented the date and left a second row beside the
    month-end one when a later file carried it (9,204 stored rows on day 1).
    `year` and `month` only name the file in the log line.

    Returns:
        number of rows upserted
    """
    undated = 0

    def _prepare(typed: Dict[str, Any], _residual: Dict[str, Any], _row: Dict[str, Any]) -> Dict[str, Any] | None:
        nonlocal undated
        if not isinstance(typed.get("period"), _date):
            undated += 1
            return None
        if not typed.get("cnpj"):
            return None
        return typed

    def _log_drops(total: int, _kept: int) -> None:
        if undated:
            logger.warning(
                "%s %04d-%02d: dropped %d of %d rows with no parseable DT_COMPTC",
                _perfil.TABLE, year, month, undated, total,
            )

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_perfil.FIELD_MAP,
        table=_perfil.TABLE,
        conflict=_perfil.CONFLICT,
        dataset="fi/perfil_mensal",
        required=("cnpj",),
        transform=_prepare,
        on_complete=_log_drops,
        upsert=upsert_rows,
    )


def _unparsed_cells(row: Dict[str, Any], field_map: Dict[str, Any], typed: Dict[str, Any]) -> Dict[str, str]:
    """Source cells a typed numeric or date column could not parse.

    apply_map consumes a mapped header out of the residual `raw` whether or not
    the value coerced, so a malformed number would vanish without trace. They are
    returned here to be kept in `raw` under `_unparsed`, never guessed.
    """
    index = {k.strip().upper(): k for k in row}
    out: Dict[str, str] = {}
    for col, (candidates, type_) in field_map.items():
        if type_ not in ("numeric", "int", "date") or typed.get(col) is not None:
            continue
        for cand in candidates:
            real = index.get(cand.strip().upper())
            if real is None:
                continue
            value = str(row.get(real) or "").strip()
            if value and value.upper() not in ("NULL", "NA", "N/A", "-"):
                out[real] = value
            break
    return out


def ingest_fi_lamina(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse and upsert the main member of one monthly lamina zip.

    Keyed on the source's own (CNPJ_FUNDO_CLASSE, DT_COMPTC, ID_SUBCLASSE); the
    month comes from each row's DT_COMPTC, not from the file name. A row whose CNPJ
    fails DataValidator or whose DT_COMPTC does not parse is dropped and counted.
    Fee text is kept as filed: TAXA_PERFM is text, and a numeric cell that does
    not parse lands in `raw["_unparsed"]` instead of being guessed.

    Returns:
        number of rows upserted
    """
    bad_cnpj = bad_date = n_unparsed = 0

    def _prepare(typed: Dict[str, Any], residual: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any] | None:
        nonlocal bad_cnpj, bad_date, n_unparsed
        if not typed.get("cnpj") or not validate_cnpj(typed["cnpj"]):
            bad_cnpj += 1
            return None
        if typed.get("dt_comptc") is None:
            bad_date += 1
            return None
        unparsed = _unparsed_cells(row, _lamina.FIELD_MAP, typed)
        if unparsed:
            n_unparsed += 1
            typed["raw"] = {**residual, "_unparsed": unparsed}
        return typed

    def _log_drops(total: int, _kept: int) -> None:
        if bad_cnpj or bad_date:
            logger.warning(
                "cvm_fi_lamina: dropped %d row(s) with an invalid CNPJ and %d with no parseable "
                "DT_COMPTC, of %d", bad_cnpj, bad_date, total,
            )
        if n_unparsed:
            logger.warning(
                "cvm_fi_lamina: %d row(s) have a numeric or date cell that did not parse; "
                "kept as text in raw['_unparsed']", n_unparsed,
            )

    def _warn_dups(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        keys = {(r["cnpj"], r["dt_comptc"], r["id_subclasse"]) for r in records}
        if len(keys) < len(records):
            logger.warning(
                "cvm_fi_lamina: %d source row(s) share a (cnpj, dt_comptc, id_subclasse) key; "
                "the last one in the file is kept", len(records) - len(keys),
            )
        return records

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_lamina.FIELD_MAP,
        table=_lamina.TABLE,
        conflict=_lamina.CONFLICT,
        dataset="fi/lamina",
        required=("cnpj", "dt_comptc"),
        transform=_prepare,
        on_complete=_log_drops,
        post_process=_warn_dups,
        upsert=upsert_rows,
    )


def ingest_fi_extrato(conn: Any, raw_rows: List[Dict[str, Any]], source_file: str) -> int:
    """Parse and upsert one Extrato das Informacoes CSV (current file or one year).

    Keyed on the source's own (CNPJ_FUNDO_CLASSE, DT_COMPTC). A row whose CNPJ
    fails DataValidator or whose DT_COMPTC does not parse is dropped and counted.
    TAXA_ADM is stored exactly as filed: a 0 and a value above 5 are kept (the API
    reads them, this never rewrites them), and a cell that is not a number lands in
    `raw["_unparsed"]` instead of being guessed. A repeated (cnpj, dt_comptc) keeps
    the last row in the file and says so: whether a yearly file repeats the pair
    was not measured.

    Args:
        source_file: the CSV name (extrato_fi.csv or extrato_fi_YYYY.csv), stored
            on every row as its provenance.

    Returns:
        number of rows upserted
    """
    bad_cnpj = bad_date = n_unparsed = 0

    def _prepare(typed: Dict[str, Any], residual: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any] | None:
        nonlocal bad_cnpj, bad_date, n_unparsed
        if not typed.get("cnpj") or not validate_cnpj(typed["cnpj"]):
            bad_cnpj += 1
            return None
        if typed.get("dt_comptc") is None:
            bad_date += 1
            return None
        unparsed = _unparsed_cells(row, _extrato.FIELD_MAP, typed)
        if unparsed:
            n_unparsed += 1
            typed["raw"] = {**residual, "_unparsed": unparsed}
        return typed

    def _log_drops(total: int, _kept: int) -> None:
        if bad_cnpj or bad_date:
            logger.warning(
                "cvm_fi_extrato %s: dropped %d row(s) with an invalid CNPJ and %d with no "
                "parseable DT_COMPTC, of %d", source_file, bad_cnpj, bad_date, total,
            )
        if n_unparsed:
            logger.warning(
                "cvm_fi_extrato %s: %d row(s) have a numeric or date cell that did not parse; "
                "kept as text in raw['_unparsed']", source_file, n_unparsed,
            )

    def _warn_dups(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        keys = {(r["cnpj"], r["dt_comptc"]) for r in records}
        if len(keys) < len(records):
            logger.warning(
                "cvm_fi_extrato %s: %d source row(s) repeat a (cnpj, dt_comptc) key; "
                "the last one in the file is kept", source_file, len(records) - len(keys),
            )
        return records

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_extrato.FIELD_MAP,
        table=_extrato.TABLE,
        conflict=_extrato.CONFLICT,
        dataset="fi/extrato",
        required=("cnpj", "dt_comptc"),
        extra_fields={"source_file": source_file},
        transform=_prepare,
        on_complete=_log_drops,
        post_process=_warn_dups,
        upsert=upsert_rows,
    )


def ingest_fi_balancete(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse FI monthly balance-sheet (BALANCETE) rows and upsert their summary.

    Keyed on the source DT_COMPTC (no first-of-month override) — the natural
    key is (cnpj, dt_comptc, cd_conta_balcte).  Rows missing cnpj or dt_comptc
    are dropped (they can't satisfy the UNIQUE constraint).

    Only cvm_fi_balancete_resumo is written: the account-level table was
    retired (migration 62) once the summary covered every stored month.

    Returns:
        number of summary rows (fund-months) upserted
    """
    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_balancete.FIELD_MAP,
        table=_balancete.RESUMO_TABLE,
        conflict=_balancete.RESUMO_CONFLICT,
        dataset="fi/balancete",
        required=("cnpj", "dt_comptc"),
        require_truthy=("cnpj", "dt_comptc", "cd_conta_balcte"),
        post_process=balancete_resumo,
        upsert=upsert_rows,
    )


def balancete_resumo(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One cvm_fi_balancete_resumo row per (cnpj, dt_comptc) of typed balancete rows.

    Each COFI account in RESUMO_ACCOUNTS lands in its column as filed; an account
    the fund did not file stays NULL. n_contas counts distinct account codes, and
    a code repeated in the file counts once with its last value, as the
    account table's key kept it.
    """
    accounts: Dict[tuple, Dict[str, Any]] = {}
    meta: Dict[tuple, Dict[str, Any]] = {}
    for rec in records:
        key = (rec["cnpj"], rec["dt_comptc"])
        accounts.setdefault(key, {})[rec["cd_conta_balcte"]] = rec.get("vl_saldo_balcte")
        meta[key] = rec

    out: List[Dict[str, Any]] = []
    for key, by_code in accounts.items():
        last = meta[key]
        row: Dict[str, Any] = {
            "cnpj": key[0],
            "dt_comptc": key[1],
            "tp_fundo_classe": last.get("tp_fundo_classe"),
            "plano_conta_balcte": last.get("plano_conta_balcte"),
            "n_contas": len(by_code),
        }
        for code, column in _balancete.RESUMO_ACCOUNTS.items():
            row[column] = by_code.get(code)
        out.append(row)
    return out


def ingest_fund_registry_fi(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse and upsert FI fund registry (cadastral) rows.

    Returns:
        number of rows upserted
    """
    def _prepare(typed: Dict[str, Any], _residual: Dict[str, Any], _row: Dict[str, Any]) -> Dict[str, Any]:
        typed["is_active"] = derive_is_active(typed.get("status"))
        return typed

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_reg.FIELD_MAP,
        table=_reg.TABLE,
        conflict=_reg.CONFLICT,
        dataset="fi/cad",
        required=("cnpj",),
        extra_fields={"entity_type": "fi"},
        require_truthy=("cnpj",),
        transform=_prepare,
        upsert=upsert_rows,
    )


def ingest_fi_cad_hist(conn: Any, raw_rows: List[Dict[str, Any]], attribute: str) -> int:
    """Parse and store one member of the legacy FI registry history (#1287).

    One call per member of cad_fi_hist.zip; ``attribute`` names the member
    (see ``field_maps.fi_cad_hist.MEMBERS``). Values are kept as published text.
    A row is dropped and counted, never repaired, when its CNPJ is not 14
    digits, a non-empty date (DT_REG, start, end) does not parse, or the line
    has more or fewer fields than the header (a truncated end date must not
    become an open interval). Every mapped column must be in the header.

    Upsert only, never a delete: a truncated or damaged file can add rows but
    never remove stored history. When CVM closes an interval (fills the end
    date), the closed row is added beside the open one; a reader drops an open
    row (dt_fim NULL) that has a closed row with the same cnpj, attribute,
    dt_ini and value. An empty member raises.

    Returns:
        number of rows written
    """
    date_cols = _hist.raw_date_columns(attribute)

    def _valid(row: Dict[str, Any]) -> bool:
        if row.get(RAGGED_ROW) or not validate_cnpj(row.get("CNPJ_FUNDO")):
            return False
        return all(
            not (row.get(col) or "").strip() or coerce(row[col], "iso_date") is not None
            for col in date_cols
        )

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_hist.field_map(attribute),
        table=_hist.TABLE,
        conflict=_hist.CONFLICT,
        dataset=f"fi/cad_hist_{attribute}",
        required=_hist.required_columns(attribute),
        strict_headers=True,
        reject_empty=True,
        extra_fields={"attribute": attribute},
        validate=_valid,
        require_truthy=("cnpj",),
        require_not_none=("dt_ini",),
        upsert=upsert_rows,
    )


_ME_NUMERIC = ("vl_quota", "vl_patrim_liq", "vl_total", "nr_cotst", "captc_dia", "resg_dia")
_ME_NON_NEGATIVE = ("vl_patrim_liq", "vl_total", "nr_cotst")


def _finite(v: Any) -> bool:
    try:
        return math.isfinite(float(v))
    except (TypeError, ValueError, OverflowError):
        return False


def reduce_fi_month_end(
    raw_rows: List[Dict[str, Any]], year: int, month: int,
) -> Tuple[List[Dict[str, Any]], int]:
    """Reduce one month of FI daily reports to one row per fund (#1286 step 3).

    Keeps, per CNPJ, the report with the latest DT_COMPTC as filed (quota, net
    assets, total, holders) and sums the month's inflows and redemptions over
    the reports that carry them (NULL when none does). A row is dropped and
    counted when its CNPJ is not 14 digits, its date does not parse, its date
    falls outside (year, month), a number is not finite, or its net assets,
    total or holders are negative. A report whose quota is missing or not above
    zero is not a price (an empty vehicle) and is left out before the reduction,
    as the fund performance method does (fundlib.read_inf_diario_csv), so it
    cannot hide an earlier valid month-end quota. Nothing is filled.

    Returns:
        (records, dropped)
    """
    assert_map_matches(raw_rows, _diario.FIELD_MAP, dataset="fi/inf_diario_month_end",
                       required=("cnpj", "dt_comptc", "vl_quota"))
    first = _date(year, month, 1)
    by_cnpj: Dict[str, Dict[str, Any]] = {}
    dropped = 0
    for row, typed, _ in map_rows(raw_rows, _diario.FIELD_MAP):
        cnpj, day = typed.get("cnpj"), typed.get("dt_comptc")
        raw_cnpj = row.get("CNPJ_FUNDO_CLASSE") or row.get("CNPJ_FUNDO")
        if not cnpj or not validate_cnpj(raw_cnpj) or day is None or (day.year, day.month) != (year, month):
            dropped += 1
            continue
        # A value that does not parse to a finite number (NaN, Infinity) or a
        # negative net asset, total or holder count fails validation: the
        # row is dropped and counted, never stored as the month-end.
        if any(typed.get(c) is not None and not _finite(typed.get(c)) for c in _ME_NUMERIC) or any(
                typed.get(c) is not None and typed.get(c) < 0 for c in _ME_NON_NEGATIVE):
            dropped += 1
            continue
        quota = typed.get("vl_quota")
        if quota is None or quota <= 0:
            continue
        acc = by_cnpj.get(cnpj)
        if acc is None:
            acc = by_cnpj[cnpj] = {
                "cnpj": cnpj, "competencia": first, "dt_comptc_last": None,
                "vl_quota": None, "vl_patrim_liq": None, "vl_total": None, "nr_cotst": None,
                "captc_mes": None, "resg_mes": None, "n_reports": 0,
            }
        acc["n_reports"] += 1
        for src, dst in (("captc_dia", "captc_mes"), ("resg_dia", "resg_mes")):
            v = typed.get(src)
            if v is not None:
                acc[dst] = v if acc[dst] is None else acc[dst] + v
        if acc["dt_comptc_last"] is None or day >= acc["dt_comptc_last"]:
            acc["dt_comptc_last"] = day
            for col in ("vl_quota", "vl_patrim_liq", "vl_total", "nr_cotst"):
                acc[col] = typed.get(col)
    return list(by_cnpj.values()), dropped


def ingest_fi_month_end_hist(conn: Any, raw_rows: List[Dict[str, Any]], year: int, month: int) -> int:
    """Upsert one month of pre-2019 FI month-end rows into cvm_fi_month_end_hist."""
    records, dropped = reduce_fi_month_end(raw_rows, year, month)
    if dropped:
        logger.warning("fi/inf_diario_month_end %d-%02d: dropped %d of %d rows",
                       year, month, dropped, len(raw_rows))
    if not records:
        return 0
    return upsert_rows(conn, "cvm_fi_month_end_hist", records,
                       conflict_columns="cnpj,competencia")


def ingest_fi_cda_bancos(client, archive: bytes, period: _date, receipt: dict, source_url: str) -> int:
    """Match a separately reviewed audit receipt before allowing any replacement."""
    from decimal import Decimal
    from hashlib import sha256
    from io import BytesIO
    from zipfile import ZipFile

    from src.parsers.fi_cda_bancos import PARSER_VERSION, select_member
    from src.store.cda_bancos import Release, store_release

    with ZipFile(BytesIO(archive)) as zf:
        name, data = select_member(zf, period)
    evidence = dict(period=period.isoformat(), archive_sha256=sha256(archive).hexdigest(),
                    member_sha256=sha256(data).hexdigest(), member=name, parser_version=PARSER_VERSION)
    if any(receipt.get(k) != v for k, v in evidence.items()):
        raise ValueError("BLC_5 does not match reviewed month, parser or hashes")
    amount = receipt["reported_brl"]
    release = Release(period, evidence["archive_sha256"], evidence["member_sha256"], name,
                      source_url, receipt["source_rows"], receipt["funds_or_classes"],
                      Decimal(amount) if amount is not None else None, receipt.get("previous_id", 0))
    return store_release(client, release, data)
