"""CVM VLMO insider positions and trades (#1457, F3).

Offline: the fixtures in tests/fixtures/cia_vlmo follow the 2025 archive
(vlmo_cia_aberta_2025.zip, header checked 2026-12-17), stored as UTF-8. They
are parsed by the fetcher's own CSV reader and the pipeline's own parse path.
No network, no database: the writes go to an in-memory store that applies
the same key semantics as ON CONFLICT DO UPDATE and ordinal pruning.

Rows copied from the source: Banco do Brasil 2025-02 v1, COPEL GeT 2025-04 v1
and v2, AXIA 2025-01 v1 (the priced trade) and the two negative Equatorial
Goiás balances. Test-only rows, not source data: the repeated COPEL v2 key
with another protocol, the repeated Banco do Brasil trade, the AXIA v2 filing
and movement (a made-up CPF-shaped number in free text), the bad check digit
00.000.000/0001-92, the dates 2025-02-30 / 2025-02-31 and the quantity 1.234,5.
"""

from __future__ import annotations

import contextlib
import copy
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.fetchers.cvm_fetcher import CVMFetcher
from src.parsers.field_maps import cia_vlmo_filing as filing_fm
from src.parsers.field_maps import cia_vlmo_movement as movement_fm
from src.pipeline import ingest_vlmo

FIXTURES = Path(__file__).parent / "fixtures" / "cia_vlmo"
BB = "00000000000191"
COPEL = "04370282000170"
AXIA = "00001180000126"
EQTL = "01543032000104"


def _rows(name: str):
    fetcher = CVMFetcher.__new__(CVMFetcher)
    fetcher.separator = ";"
    return fetcher._parse_csv((FIXTURES / name).read_text(encoding="utf-8"))


def _filings():
    return _rows("vlmo_cia_aberta_2025.csv")


def _movements():
    return _rows("vlmo_cia_aberta_con_2025.csv")


class _Store:
    """Rows by conflict key, written the way the database would write them."""

    def __init__(self):
        self.tables: dict[str, dict[tuple, dict]] = {}
        self.calls: list[tuple] = []

    def upsert(self, conn, table, records, conflict_columns):
        keys = conflict_columns.split(",")
        self.calls.append(("upsert", table, conflict_columns))
        t = self.tables.setdefault(table, {})
        for r in records:
            t[tuple(r[k] for k in keys)] = dict(r)
        return len(records)

    def execute(self, statement):
        assert statement in (
            "LOCK TABLE cvm_vlmo_filing IN SHARE ROW EXCLUSIVE MODE",
            "LOCK TABLE cvm_vlmo_movement IN SHARE ROW EXCLUSIVE MODE",
        )
        self.calls.append(("lock", statement.split()[2]))

    def prune(self, cur, lengths):
        assert cur is self
        t = self.tables.get("cvm_vlmo_movement", {})
        before = len(t)
        for key in list(t):
            if key[:3] in lengths and key[3] > lengths[key[:3]]:
                del t[key]
        return before - len(t)

    @contextlib.contextmanager
    def transaction(self, conn):
        """BEGIN ... COMMIT on one cursor: any error restores the tables as they were."""
        snapshot = copy.deepcopy(self.tables)
        self.calls.append(("begin",))
        try:
            yield self
        except BaseException:
            self.tables = snapshot
            self.calls.append(("rollback",))
            raise
        self.calls.append(("commit",))

    def execute_upsert(self, cur, table, records, conflict_columns):
        assert cur is self, "the upsert must run on the transaction's cursor"
        return self.upsert(None, table, records, conflict_columns)

    def stored_filings(self, cur, years):
        assert cur is self
        t = self.tables.get("cvm_vlmo_movement", {})
        return sorted({k[:3] for k in t if k[1].year in years})

    def stored_movements(self, cur, keys):
        assert cur is self
        return [tuple(r[c] for c in ingest_vlmo._MOVEMENT_COLUMNS)
                for k, r in self.tables["cvm_vlmo_movement"].items() if k[:3] in keys]

    def refresh_current(self, cur, records):
        assert cur is self, "the is_current refresh must run on the transaction's cursor"
        """What _REFRESH_CURRENT_SQL does, over the stored filings."""
        t = self.tables.get("cvm_vlmo_filing", {})
        pairs = {(r["cnpj"], r["data_referencia"]) for r in records}
        newest: dict[tuple, int] = {}
        for row in t.values():
            pair = (row["cnpj"], row["data_referencia"])
            if pair in pairs:
                newest[pair] = max(row["versao"], newest.get(pair, 0))
        flipped = 0
        for row in t.values():
            pair = (row["cnpj"], row["data_referencia"])
            if pair in newest and row["is_current"] != (row["versao"] == newest[pair]):
                row["is_current"] = row["versao"] == newest[pair]
                flipped += 1
        return flipped


@pytest.fixture
def store(monkeypatch):
    s = _Store()
    monkeypatch.setattr(ingest_vlmo, "transaction", s.transaction)
    monkeypatch.setattr(ingest_vlmo, "execute_upsert", s.execute_upsert)
    monkeypatch.setattr(ingest_vlmo, "_prune_movements", s.prune)
    monkeypatch.setattr(ingest_vlmo, "refresh_vlmo_current", s.refresh_current)
    monkeypatch.setattr(ingest_vlmo, "stored_vlmo_filings", s.stored_filings)
    monkeypatch.setattr(ingest_vlmo, "_stored_movements", s.stored_movements)
    return s


# ---------------------------------------------------------------------------
# AC1: natural keys and the source row ordinal
# ---------------------------------------------------------------------------

def test_field_maps_match_the_live_headers():
    for rows, fm in ((_filings(), filing_fm), (_movements(), movement_fm)):
        header = list(rows[0].keys())
        # Every source column is mapped: nothing falls through unseen.
        assert sorted(c for cands, _t in fm.FIELD_MAP.values() for c in cands) == sorted(header)


def test_filings_parse_with_natural_keys():
    records, _drops = ingest_vlmo.parse_vlmo_filings(_filings())
    by_key = {(r["cnpj"], r["data_referencia"], r["versao"]): r for r in records}
    assert set(by_key) == {
        (BB, date(2025, 2, 1), 1),
        (COPEL, date(2025, 4, 1), 1),
        (COPEL, date(2025, 4, 1), 2),
        (AXIA, date(2025, 1, 1), 1),
        (AXIA, date(2025, 1, 1), 2),
    }
    bb = by_key[(BB, date(2025, 2, 1), 1)]
    assert bb["cd_cvm"] == "1023"
    assert bb["data_entrega"] == date(2025, 3, 10)
    assert bb["protocolo_entrega"] == "001023IPE010220250104572603-94"
    assert bb["motivo_reapresentacao"] is None


def test_movements_carry_the_source_ordinal_within_their_filing():
    records, _drops = ingest_vlmo.parse_vlmo_movements(_movements())
    ordinals: dict[tuple, list[int]] = {}
    for r in records:
        ordinals.setdefault((r["cnpj"], r["data_referencia"], r["versao"]), []).append(r["ordinal"])
    # Row 6 of the BB filing (a bad date) is dropped, and row 7 keeps its place.
    assert ordinals[(BB, date(2025, 2, 1), 1)] == [1, 2, 3, 4, 5, 7]
    assert ordinals[(COPEL, date(2025, 4, 1), 1)] == [1]
    assert ordinals[(COPEL, date(2025, 4, 1), 2)] == [1, 2]
    assert ordinals[(EQTL, date(2025, 1, 1), 1)] == [1, 3]
    keys = [tuple(r[c] for c in movement_fm.CONFLICT) for r in records]
    assert len(keys) == len(set(keys))


def test_exact_repeats_are_two_rows():
    records, _drops = ingest_vlmo.parse_vlmo_movements(_movements())
    bb_sales = [r for r in records if r["cnpj"] == BB and r["tipo_movimentacao"] == "Venda à vista"]
    assert [r["ordinal"] for r in bb_sales] == [4, 5]
    assert bb_sales[0]["quantidade"] == bb_sales[1]["quantidade"] == Decimal("723")


def test_values_are_stored_as_filed():
    records, _drops = ingest_vlmo.parse_vlmo_movements(_movements())
    axia = next(r for r in records if r["cnpj"] == AXIA and r["versao"] == 1)
    assert axia["data_movimentacao"] == date(2025, 1, 17)
    assert axia["quantidade"] == Decimal("500")
    assert axia["preco_unitario"] == Decimal("38.8400000000")
    assert axia["volume"] == Decimal("19420.0000000000")
    assert axia["intermediario"] == "Monte Bravo Corretora"
    eqtl = [r for r in records if r["cnpj"] == EQTL]
    # Negative balances are filed that way; never sign-flipped or dropped.
    assert [r["quantidade"] for r in eqtl] == [Decimal("-150000"), Decimal("-39526")]
    # A balance row has no movement date, price or volume: NULL, not zero.
    assert eqtl[0]["data_movimentacao"] is None
    assert eqtl[0]["preco_unitario"] is None and eqtl[0]["volume"] is None


# ---------------------------------------------------------------------------
# AC2: idempotent, and the newest versao is the current one
# ---------------------------------------------------------------------------

def test_newer_versao_marks_the_older_one_not_current():
    records, _drops = ingest_vlmo.parse_vlmo_filings(_filings())
    current = {(r["cnpj"], r["versao"]): r["is_current"] for r in records}
    assert current[(COPEL, 1)] is False
    assert current[(COPEL, 2)] is True
    assert current[(AXIA, 1)] is False
    assert current[(AXIA, 2)] is True
    assert current[(BB, 1)] is True


def test_repeated_filing_key_keeps_every_protocol():
    records, drops = ingest_vlmo.parse_vlmo_filings(_filings())
    copel2 = next(r for r in records if r["cnpj"] == COPEL and r["versao"] == 2)
    assert copel2["protocolos_entrega"] == [
        "024740IPE010420250226680070-14", "024740IPE010420250226680070-15",
    ]
    # The last row of the key is the one kept, as the upsert would keep it.
    assert copel2["protocolo_entrega"] == "024740IPE010420250226680070-15"
    assert drops["repeated_key_collapsed"] == 1


def test_reingesting_the_same_file_is_idempotent(store):
    ingest_vlmo.ingest_vlmo_filing(object(), _filings())
    ingest_vlmo.ingest_vlmo_movement(object(), _movements())
    first = {t: dict(rows) for t, rows in store.tables.items()}
    ingest_vlmo.ingest_vlmo_filing(object(), _filings())
    ingest_vlmo.ingest_vlmo_movement(object(), _movements())
    assert store.tables == first
    assert len(store.tables["cvm_vlmo_filing"]) == 5
    assert len(store.tables["cvm_vlmo_movement"]) == 13


def test_a_later_version_turns_the_stored_current_one_off(store):
    ingest_vlmo.ingest_vlmo_filing(object(), _filings())
    v3 = dict(next(r for r in _filings() if r["CNPJ_Companhia"] == "04.370.282/0001-70"
                   and r["Versao"] == "2"))
    v3.update(Versao="3", Protocolo_Entrega="024740IPE010420250326680070-99")
    ingest_vlmo.ingest_vlmo_filing(object(), _filings() + [v3])
    t = store.tables["cvm_vlmo_filing"]
    assert [t[(COPEL, date(2025, 4, 1), v)]["is_current"] for v in (1, 2, 3)] == [False, False, True]


def test_a_stored_version_the_file_no_longer_holds_stays_the_only_current(store):
    v3 = dict(next(r for r in _filings() if r["CNPJ_Companhia"] == "04.370.282/0001-70"
                   and r["Versao"] == "2"))
    v3.update(Versao="3", Protocolo_Entrega="024740IPE010420250326680070-99")
    ingest_vlmo.ingest_vlmo_filing(object(), _filings() + [v3])
    # A later read without v3: the file alone would mark v2 current.
    ingest_vlmo.ingest_vlmo_filing(object(), _filings())
    t = store.tables["cvm_vlmo_filing"]
    flags = [t[(COPEL, date(2025, 4, 1), v)]["is_current"] for v in (1, 2, 3)]
    assert flags == [False, False, True]


def test_refresh_sql_settles_current_from_the_stored_versions():
    sql = " ".join(ingest_vlmo._REFRESH_CURRENT_SQL.split())
    assert "max(s.versao) AS newest FROM cvm_vlmo_filing AS s" in sql
    assert "SET is_current = (f.versao = m.newest)" in sql
    assert "unnest(%s::text[], %s::date[])" in sql

    class _Cur:
        rowcount = 2

        def execute(self, sql, params):
            self.params = params

    cur = _Cur()
    records, _ = ingest_vlmo.parse_vlmo_filings(_filings())
    assert ingest_vlmo.refresh_vlmo_current(cur, records) == 2
    cnpjs, dates = cur.params
    assert sorted(zip(cnpjs, dates)) == sorted({(r["cnpj"], r["data_referencia"]) for r in records})


def test_versao_spelled_differently_is_one_filing():
    rows = _movements()
    copel_v2 = [i for i, r in enumerate(rows)
                if r["CNPJ_Companhia"] == "04.370.282/0001-70" and r["Versao"] == "2"]
    rows[copel_v2[1]] = dict(rows[copel_v2[1]], Versao="02", CNPJ_Companhia="04370282000170")
    records, _drops = ingest_vlmo.parse_vlmo_movements(rows)
    ordinals = [r["ordinal"] for r in records if r["cnpj"] == COPEL and r["versao"] == 2]
    assert ordinals == [1, 2]


def test_a_shrunk_filing_keeps_no_stale_ordinal(store):
    ingest_vlmo.ingest_vlmo_movement(object(), _movements())
    shorter = [r for r in _movements()
               if not (r["CNPJ_Companhia"] == "04.370.282/0001-70" and r["Versao"] == "2"
                       and r["Tipo_Movimentacao"] == "Outras Entradas")]
    stats = {"rows_deleted": 0}
    ingest_vlmo.ingest_vlmo_movement(object(), shorter, stats)
    assert stats["rows_deleted"] == 1
    t = store.tables["cvm_vlmo_movement"]
    assert (COPEL, date(2025, 4, 1), 2, 1) in t
    assert (COPEL, date(2025, 4, 1), 2, 2) not in t
    # Other filings are untouched.
    assert (BB, date(2025, 2, 1), 1, 7) in t
    assert store.calls[-4:] == [
        ("begin",),
        ("lock", "cvm_vlmo_movement"),
        ("upsert", "cvm_vlmo_movement", "cnpj,data_referencia,versao,ordinal"),
        ("commit",),
    ]


# ---------------------------------------------------------------------------
# AC3: invalid CNPJ or date rows are dropped and counted, never coerced
# ---------------------------------------------------------------------------

def test_invalid_filing_rows_are_dropped_and_counted():
    records, drops = ingest_vlmo.parse_vlmo_filings(_filings())
    assert drops["invalid_cnpj"] == 1
    assert drops["invalid_data_referencia"] == 1
    assert all(r["cnpj"] != "00000000000192" for r in records)
    assert all(r["data_referencia"] != date(2025, 3, 2) for r in records)
    assert len(records) == 5


def test_invalid_movement_rows_are_dropped_and_counted():
    rows = _movements()
    records, drops = ingest_vlmo.parse_vlmo_movements(rows)
    assert drops["invalid_cnpj"] == 1
    assert drops["invalid_data_movimentacao"] == 1
    assert drops["invalid_quantidade"] == 1
    assert len(records) == len(rows) - 3


def test_bad_versao_is_dropped_not_guessed():
    rows = _filings()[:1]
    rows[0] = dict(rows[0], Versao="1.5")
    records, drops = ingest_vlmo.parse_vlmo_filings(rows)
    assert records == [] and drops["invalid_versao"] == 1


def test_header_drift_raises():
    rows = [{k if k != "CNPJ_Companhia" else "CNPJ_CIA": v for k, v in r.items()} for r in _filings()]
    with pytest.raises(Exception):
        ingest_vlmo.parse_vlmo_filings(rows)


# ---------------------------------------------------------------------------
# Free text is stored as published, a CPF included (owner decision, #1474)
# ---------------------------------------------------------------------------

def test_free_text_with_a_cpf_is_stored_as_published():
    filings, fdrops = ingest_vlmo.parse_vlmo_filings(_filings())
    axia2 = next(r for r in filings if r["cnpj"] == AXIA and r["versao"] == 2)
    assert axia2["motivo_reapresentacao"] == "Correção do registro 123.456.789-09"
    assert "motivo_reapresentacao_withheld_cpf" not in fdrops
    moves, mdrops = ingest_vlmo.parse_vlmo_movements(_movements())
    axia_move = next(r for r in moves if r["cnpj"] == AXIA and r["versao"] == 2)
    assert axia_move["descricao_movimentacao"] == "Transferência 123.456.789-09"
    assert axia_move["quantidade"] == Decimal("100")
    assert "descricao_movimentacao_withheld_cpf" not in mdrops
    # A plain description is kept as filed.
    copel = next(r for r in moves if r["cnpj"] == COPEL and r["ordinal"] == 2)
    assert copel["descricao_movimentacao"] == "Aumento de capital"


def test_no_personal_column_in_maps_or_ddl():
    cols = list(filing_fm.FIELD_MAP) + list(movement_fm.FIELD_MAP)
    ddl = Path("src/store/migrations/109_cvm_vlmo.sql").read_text(encoding="utf-8")
    for word in ("cpf", "nascimento", "birth"):
        assert not any(word in c for c in cols)
        assert not re.search(rf"^\s+\w*{word}\w*\s", ddl, re.I | re.M)


# ---------------------------------------------------------------------------
# Configuration, schema and wiring
# ---------------------------------------------------------------------------

def test_both_members_are_configured():
    from src.fetchers.cvm_config import dataset_config

    filing = dataset_config.get_dataset_config("cia_aberta", "vlmo")
    con = dataset_config.get_dataset_config("cia_aberta", "vlmo_con")
    assert filing["url_pattern"] == con["url_pattern"]
    assert "/CIA_ABERTA/DOC/VLMO/DADOS/vlmo_cia_aberta_{year}.zip" in filing["url_pattern"]
    assert filing["csv_name_pattern"] == "vlmo_cia_aberta_{year}.csv"
    assert con["csv_name_pattern"] == "vlmo_cia_aberta_con_{year}.csv"


def test_member_selection_is_exact():
    fetcher = CVMFetcher.__new__(CVMFetcher)
    names = ["vlmo_cia_aberta_2025.csv", "vlmo_cia_aberta_con_2025.csv"]
    assert fetcher._select_zip_member(names, "vlmo_cia_aberta_2025.csv") == names[0]
    assert fetcher._select_zip_member(names, "vlmo_cia_aberta_con_2025.csv") == names[1]


def test_migration_and_schema_agree():
    mig = Path("src/store/migrations/109_cvm_vlmo.sql").read_text(encoding="utf-8")
    schema = Path("src/store/schema.sql").read_text(encoding="utf-8")
    for sql in (mig, schema):
        assert "CREATE TABLE IF NOT EXISTS cvm_vlmo_filing" in sql
        assert "CREATE TABLE IF NOT EXISTS cvm_vlmo_movement" in sql
        assert "CONSTRAINT uq_cvm_vlmo_filing UNIQUE (cnpj, data_referencia, versao)" in sql
        assert "CONSTRAINT uq_cvm_vlmo_movement UNIQUE (cnpj, data_referencia, versao, ordinal)" in sql
        assert "REVOKE ALL ON cvm_vlmo_filing, cvm_vlmo_movement FROM PUBLIC" in sql
        # pg_client writes a Python list as JSON, so the protocol list is JSONB.
        assert "protocolos_entrega    JSONB," in sql
    assert "GRANT " not in mig
    assert mig.lstrip().startswith("--") and "BEGIN;" in mig and mig.rstrip().endswith("COMMIT;")


def test_wired_into_daily_and_backfill():
    from src.pipeline.cvm_pipeline import _ALL_TABLES

    assert {"cvm_vlmo_filing", "cvm_vlmo_movement"} <= set(_ALL_TABLES)
    src = Path("src/pipeline/cvm_pipeline.py").read_text(encoding="utf-8")
    assert "self._cia_vlmo_tasks(years)" in src, "backfill must schedule VLMO"
    assert "self._cia_vlmo_tasks([year - 1, year])" in src, "daily_update must schedule VLMO"


def test_tasks_start_in_2018():
    from src.pipeline.cvm_pipeline import CVMIngestor

    ingestor = CVMIngestor.__new__(CVMIngestor)
    calls = []
    ingestor.ingest_cia_vlmo = lambda doc_type, year: calls.append((doc_type, year)) or None
    tasks = ingestor._cia_vlmo_tasks([2016, 2017, 2018, 2019])
    assert [(t.table, t.description) for t in tasks] == [
        ("cvm_vlmo_filing", "cia_aberta/vlmo 2018"),
        ("cvm_vlmo_movement", "cia_aberta/vlmo_con 2018"),
        ("cvm_vlmo_filing", "cia_aberta/vlmo 2019"),
        ("cvm_vlmo_movement", "cia_aberta/vlmo_con 2019"),
    ]


# ---------------------------------------------------------------------------
# Round-2 review: one transaction, and no silently stale filing
# ---------------------------------------------------------------------------

def test_filing_upsert_and_refresh_share_one_transaction(store):
    ingest_vlmo.ingest_vlmo_filing(object(), _filings())
    assert store.calls[0] == ("begin",)
    assert store.calls[-1] == ("commit",)


def test_a_failed_refresh_rolls_the_upsert_back(store, monkeypatch):
    ingest_vlmo.ingest_vlmo_filing(object(), _filings())
    before = copy.deepcopy(store.tables)

    def boom(cur, records):
        raise RuntimeError("refresh failed")

    monkeypatch.setattr(ingest_vlmo, "refresh_vlmo_current", boom)
    v3 = dict(next(r for r in _filings() if r["CNPJ_Companhia"] == "04.370.282/0001-70"
                   and r["Versao"] == "2"))
    v3.update(Versao="3")
    with pytest.raises(RuntimeError, match="refresh failed"):
        ingest_vlmo.ingest_vlmo_filing(object(), _filings() + [v3])
    # v3 never landed, and no flag changed: exactly one current version.
    assert store.tables == before
    assert store.calls[-1] == ("rollback",)


def _copel_v2_all_bad(rows):
    return [dict(r, Data_Movimentacao="2025-13-01")
            if r["CNPJ_Companhia"] == "04.370.282/0001-70" and r["Versao"] == "2" else r
            for r in rows]


def test_emptied_filing_is_reported_by_the_parser():
    _records, drops = ingest_vlmo.parse_vlmo_movements(_copel_v2_all_bad(_movements()))
    assert drops.emptied == {(COPEL, date(2025, 4, 1), 2)}
    _records, drops = ingest_vlmo.parse_vlmo_movements(_movements())
    assert drops.emptied == set()


def test_a_stored_filing_with_no_valid_row_fails_the_slice_and_keeps_its_rows(store):
    from src.pipeline.ingest_log import PartialIngestError

    ingest_vlmo.ingest_vlmo_movement(object(), _movements())
    t = store.tables["cvm_vlmo_movement"]
    stored_copel = {k: dict(v) for k, v in t.items() if k[:3] == (COPEL, date(2025, 4, 1), 2)}
    assert len(stored_copel) == 2

    with pytest.raises(PartialIngestError) as exc:
        ingest_vlmo.ingest_vlmo_movement(object(), _copel_v2_all_bad(_movements()))
    assert "04370282000170 2025-04-01 v2" in str(exc.value)
    assert "kept, not deleted" in str(exc.value)
    # The good filings still landed and are counted on the error row.
    assert exc.value.rows == 11
    # Nothing stored was erased: the stale filing is visible as a failure instead.
    t = store.tables["cvm_vlmo_movement"]
    assert {k: v for k, v in t.items() if k[:3] == (COPEL, date(2025, 4, 1), 2)} == stored_copel


def test_a_never_stored_filing_with_no_valid_row_is_only_counted(store):
    n = ingest_vlmo.ingest_vlmo_movement(object(), _copel_v2_all_bad(_movements()))
    assert n == 11
    assert not any(k[:3] == (COPEL, date(2025, 4, 1), 2) for k in store.tables["cvm_vlmo_movement"])


def test_stored_filings_lookup_is_bounded_by_year():
    sql = " ".join(ingest_vlmo._STORED_FILINGS_SQL.split())
    assert sql.startswith("SELECT DISTINCT m.cnpj, m.data_referencia, m.versao FROM cvm_vlmo_movement")
    assert "m.data_referencia >= make_date(%s, 1, 1)" in sql
    assert "m.data_referencia < make_date(%s + 1, 1, 1)" in sql
    assert ingest_vlmo.stored_vlmo_filings(object(), set()) == []
    for f in ("src/store/migrations/109_cvm_vlmo.sql", "src/store/schema.sql"):
        assert "ON cvm_vlmo_movement (data_referencia, cnpj, versao)" in Path(f).read_text(encoding="utf-8")


def test_a_stored_filing_absent_from_the_movement_file_fails_the_slice(store):
    """Codex round 4: the filing is still in the index CSV, but the movement
    file has no row of it at all, so it is not even 'emptied'."""
    from src.pipeline.ingest_log import PartialIngestError

    ingest_vlmo.ingest_vlmo_filing(object(), _filings())
    ingest_vlmo.ingest_vlmo_movement(object(), _movements())
    stored = copy.deepcopy(store.tables["cvm_vlmo_movement"])
    without = [r for r in _movements()
               if not (r["CNPJ_Companhia"] == "04.370.282/0001-70" and r["Versao"] == "2")]
    _records, drops = ingest_vlmo.parse_vlmo_movements(without)
    assert (COPEL, date(2025, 4, 1), 2) not in drops.emptied
    with pytest.raises(PartialIngestError) as exc:
        ingest_vlmo.ingest_vlmo_movement(object(), without)
    msg = str(exc.value)
    assert "04370282000170 2025-04-01 v2" in msg and "1 absent from the file" in msg
    assert exc.value.rows == 11
    # Nothing was deleted: the stale filing is a failure, not a silent ok.
    assert store.tables["cvm_vlmo_movement"] == stored
    # Still listed in the filing CSV: this is the case the review named.
    assert (COPEL, date(2025, 4, 1), 2) in store.tables["cvm_vlmo_filing"]


def test_another_years_stored_filings_are_not_checked(store):
    ingest_vlmo.ingest_vlmo_movement(object(), _movements())
    old = dict(next(iter(store.tables["cvm_vlmo_movement"].values())),
               data_referencia=date(2024, 4, 1))
    store.tables["cvm_vlmo_movement"][(COPEL, date(2024, 4, 1), 1, 1)] = old
    assert ingest_vlmo.ingest_vlmo_movement(object(), _movements()) == 13


# ---------------------------------------------------------------------------
# Round-3 review: a missing or renamed column fails, never reads as NULL
# ---------------------------------------------------------------------------

def _without(rows, column, rename=None):
    out = []
    for r in rows:
        r = dict(r)
        v = r.pop(column)
        if rename:
            r[rename] = v
        out.append(r)
    return out


@pytest.mark.parametrize("fm, rows_fn", [(filing_fm, _filings), (movement_fm, _movements)],
                         ids=["filing", "movement"])
def test_every_mapped_column_is_required(fm, rows_fn):
    from src.parsers.mapping import FieldMapMismatch

    parse = (ingest_vlmo.parse_vlmo_filings if fm is filing_fm
             else ingest_vlmo.parse_vlmo_movements)
    for col, (candidates, _t) in fm.FIELD_MAP.items():
        with pytest.raises(FieldMapMismatch, match=col):
            parse(_without(rows_fn(), candidates[0]))


def test_a_renamed_quantidade_fails_and_stored_rows_stay(store):
    from src.parsers.mapping import FieldMapMismatch

    ingest_vlmo.ingest_vlmo_movement(object(), _movements())
    before = copy.deepcopy(store.tables)
    with pytest.raises(FieldMapMismatch, match="quantidade"):
        ingest_vlmo.ingest_vlmo_movement(object(), _without(_movements(), "Quantidade", "Qtd"))
    assert store.tables == before


def test_a_present_empty_column_stays_null():
    rows = [dict(r, Intermediario="") for r in _movements()]
    records, _drops = ingest_vlmo.parse_vlmo_movements(rows)
    assert records and all(r["intermediario"] is None for r in records)


# ---------------------------------------------------------------------------
# Round-5 review: a placeholder token is invalid, never NULL
# ---------------------------------------------------------------------------

_PLACEHOLDERS = ["-", "N/A", "NA", "NULL", "NÃO INFORMADO", "n/a"]


@pytest.mark.parametrize("token", _PLACEHOLDERS)
@pytest.mark.parametrize("column, reason", [
    ("Data_Movimentacao", "invalid_data_movimentacao"),
    ("Quantidade", "invalid_quantidade"),
    ("Preco_Unitario", "invalid_preco_unitario"),
    ("Volume", "invalid_volume"),
])
def test_a_movement_placeholder_is_dropped_and_counted(column, reason, token):
    rows = _movements()
    base_records, base_drops = ingest_vlmo.parse_vlmo_movements(rows)
    rows[0] = dict(rows[0], **{column: token})
    records, drops = ingest_vlmo.parse_vlmo_movements(rows)
    # One more drop than the fixture's own bad rows, under the column's reason.
    assert drops[reason] == base_drops[reason] + 1
    assert len(records) == len(base_records) - 1
    assert all(r["ordinal"] != 1 or r["cnpj"] != BB for r in records)


@pytest.mark.parametrize("token", _PLACEHOLDERS)
def test_a_filing_placeholder_delivery_date_is_dropped_and_counted(token):
    rows = _filings()
    rows[0] = dict(rows[0], Data_Entrega=token)
    records, drops = ingest_vlmo.parse_vlmo_filings(rows)
    assert drops["invalid_data_entrega"] == 1
    assert (BB, date(2025, 2, 1), 1) not in {(r["cnpj"], r["data_referencia"], r["versao"]) for r in records}


def test_empty_or_blank_cells_stay_null():
    rows = _movements()
    _base, base_drops = ingest_vlmo.parse_vlmo_movements(rows)
    rows[0] = dict(rows[0], Data_Movimentacao="", Preco_Unitario="  ", Volume="")
    records, drops = ingest_vlmo.parse_vlmo_movements(rows)
    first = next(r for r in records if r["cnpj"] == BB and r["ordinal"] == 1)
    assert first["data_movimentacao"] is None and first["preco_unitario"] is None
    assert first["volume"] is None
    assert drops == base_drops
    frows = _filings()
    frows[0] = dict(frows[0], Data_Entrega="")
    frecords, fdrops = ingest_vlmo.parse_vlmo_filings(frows)
    assert next(r for r in frecords if r["cnpj"] == BB)["data_entrega"] is None
    assert "invalid_data_entrega" not in fdrops


# ---------------------------------------------------------------------------
# Round-6 review: the slice year, not the rows, bounds the file
# ---------------------------------------------------------------------------

def test_the_right_year_ingests(store):
    assert ingest_vlmo.ingest_vlmo_filing(object(), _filings(), 2025) == 5
    assert ingest_vlmo.ingest_vlmo_movement(object(), _movements(), None, 2025) == 13


def test_a_wrong_year_file_raises_before_any_write(store):
    ingest_vlmo.ingest_vlmo_filing(object(), _filings(), 2025)
    ingest_vlmo.ingest_vlmo_movement(object(), _movements(), None, 2025)
    before = copy.deepcopy(store.tables)
    calls = len(store.calls)
    with pytest.raises(ingest_vlmo.WrongYearError, match="cia/vlmo 2024"):
        ingest_vlmo.ingest_vlmo_filing(object(), _filings(), 2024)
    with pytest.raises(ingest_vlmo.WrongYearError, match="cia/vlmo_con 2024"):
        ingest_vlmo.ingest_vlmo_movement(object(), _movements(), None, 2024)
    assert store.tables == before
    assert len(store.calls) == calls


def test_one_stray_month_of_another_year_refuses_the_file(store):
    rows = _movements()
    rows[0] = dict(rows[0], Data_Referencia="2024-12-01")
    with pytest.raises(ingest_vlmo.WrongYearError, match=r"\[2024\]"):
        ingest_vlmo.ingest_vlmo_movement(object(), rows, None, 2025)
    assert store.tables == {}
    frows = _filings()
    frows[0] = dict(frows[0], Data_Referencia="2026-01-01")
    with pytest.raises(ingest_vlmo.WrongYearError, match=r"\[2026\]"):
        ingest_vlmo.ingest_vlmo_filing(object(), frows, 2025)


def test_stale_check_reads_the_slice_year_only(store, monkeypatch):
    seen = []

    def stored(conn, years):
        seen.append(set(years))
        return []

    monkeypatch.setattr(ingest_vlmo, "stored_vlmo_filings", stored)
    ingest_vlmo.ingest_vlmo_movement(object(), _movements(), None, 2025)
    assert seen == [{2025}]


def test_the_pipeline_passes_the_slice_year():
    src = Path("src/pipeline/cvm_pipeline.py").read_text(encoding="utf-8")
    assert "self._store(ingest_vlmo_filing, self._supabase, raw_rows, year)" in src
    assert "self._store(ingest_vlmo_movement, self._supabase, raw_rows, stats, year)" in src


@pytest.mark.parametrize("cell", ["Quantidade", "Preco_Unitario", "Volume", "Data_Movimentacao"])
def test_a_partial_movement_read_preserves_the_entire_stored_version(store, cell):
    rows = [r for r in _movements() if r["CNPJ_Companhia"] == "04.370.282/0001-70"]
    ingest_vlmo.ingest_vlmo_movement(object(), rows, year=2025)
    before = copy.deepcopy(store.tables["cvm_vlmo_movement"])
    v2 = [r for r in rows if r["Versao"] == "2"]
    # Another version remains good. Both an update and a deletion in v2 are unsafe.
    rows[0] = dict(rows[0], Quantidade="123")
    v2[0]["Quantidade"] = "222"
    v2[1][cell] = "bad"
    stats = {}
    with pytest.raises(ingest_vlmo.PartialIngestError, match="partial") as exc:
        ingest_vlmo.ingest_vlmo_movement(object(), rows, stats, year=2025)
    assert exc.value.rows == 1 and stats["rows_deleted"] == 0
    after = store.tables["cvm_vlmo_movement"]
    assert after[(COPEL, date(2025, 4, 1), 1, 1)]["quantidade"] == 123
    assert {k: r for k, r in after.items() if k[2] == 2} == {
        k: r for k, r in before.items() if k[2] == 2
    }


def test_changed_value_with_the_same_partial_ordinals_is_held(store):
    rows = [r for r in _movements() if r["CNPJ_Companhia"] == "04.370.282/0001-70" and r["Versao"] == "2"]
    rows[1]["Quantidade"] = "bad"
    assert ingest_vlmo.ingest_vlmo_movement(object(), rows, year=2025) == 1
    assert ingest_vlmo.ingest_vlmo_movement(object(), rows, year=2025) == 1
    before = copy.deepcopy(store.tables)
    rows[0]["Quantidade"] = "321"
    with pytest.raises(ingest_vlmo.PartialIngestError) as exc:
        ingest_vlmo.ingest_vlmo_movement(object(), rows, year=2025)
    assert exc.value.rows == 0 and store.tables == before
    rows[1]["Quantidade"] = "456"
    assert ingest_vlmo.ingest_vlmo_movement(object(), rows, year=2025) == 2


def test_movement_write_failure_rolls_back_pruning_and_stats(store, monkeypatch):
    rows = [r for r in _movements() if r["CNPJ_Companhia"] == "04.370.282/0001-70" and r["Versao"] == "2"]
    ingest_vlmo.ingest_vlmo_movement(object(), rows, year=2025)
    before = copy.deepcopy(store.tables)
    stats = {"rows_deleted": 3}

    def fail(*args):
        assert len(store.tables["cvm_vlmo_movement"]) == 1
        raise RuntimeError("write failed")

    monkeypatch.setattr(ingest_vlmo, "execute_upsert", fail)
    with pytest.raises(RuntimeError, match="write failed"):
        ingest_vlmo.ingest_vlmo_movement(object(), rows[:1], stats, year=2025)
    assert store.tables == before
    assert store.calls[-1] == ("rollback",)
    assert stats["rows_deleted"] == 3


@pytest.mark.parametrize("bad_key", [
    {"CNPJ_Companhia": "00.000.000/0001-92"},
    {"Data_Referencia": "2025-02-30"},
    {"Versao": "1.5"},
    {"CNPJ_Companhia": "", "Data_Referencia": "", "Versao": ""},
])
def test_rejected_movement_key_cannot_renumber_or_prune_a_stored_filing(store, bad_key):
    rows = [r for r in _movements() if r["CNPJ_Companhia"] == "04.370.282/0001-70" and r["Versao"] == "2"]
    assert ingest_vlmo.ingest_vlmo_movement(object(), rows, year=2025) == 2
    before = copy.deepcopy(store.tables)
    # If the first row loses its key, the second can appear to be ordinal 1.
    damaged = [dict(rows[0], **bad_key), rows[1]]
    stats = {}
    with pytest.raises(ingest_vlmo.PartialIngestError) as exc:
        ingest_vlmo.ingest_vlmo_movement(object(), damaged, stats, year=2025)
    assert exc.value.rows == 0 and stats["rows_deleted"] == 0
    assert store.tables == before
    assert ingest_vlmo.ingest_vlmo_movement(object(), rows, year=2025) == 2
    assert store.tables == before


def test_rejected_version_protects_all_possible_versions_but_allows_unrelated_shrink(store):
    v2 = [r for r in _movements() if r["CNPJ_Companhia"] == "04.370.282/0001-70" and r["Versao"] == "2"]
    v1 = [dict(r, Versao="1") for r in v2]
    other = [dict(r, Data_Referencia="2025-05-01") for r in v2]
    assert ingest_vlmo.ingest_vlmo_movement(object(), v1 + v2 + other, year=2025) == 6
    before = copy.deepcopy(store.tables["cvm_vlmo_movement"])
    # The damaged row might belong to either April version, never to May.
    reread = [dict(v2[0], Versao="bad"), v1[1], v2[1], other[0]]
    stats = {}
    with pytest.raises(ingest_vlmo.PartialIngestError) as exc:
        ingest_vlmo.ingest_vlmo_movement(object(), reread, stats, year=2025)
    assert exc.value.rows == 1 and stats["rows_deleted"] == 1
    del before[(COPEL, date(2025, 5, 1), 2, 2)]
    assert store.tables["cvm_vlmo_movement"] == before
