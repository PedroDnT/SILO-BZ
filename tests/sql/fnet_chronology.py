"""Run explicitly with python -m pytest -q tests/sql/fnet_chronology.py.

Requires unprivileged PostgreSQL 16 tools. A new private cluster with no TCP,
no inherited DSN and no downloads. Each case gets a clean synthetic database.
"""

import asyncio
import hashlib
import os
import shlex
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date, timedelta
from itertools import count
from pathlib import Path
from threading import Event
from unittest.mock import patch
from urllib.parse import quote

import psycopg2
import pytest

from src.fetchers.fnet_fetcher import parse_documents
from src.pipeline import fnet_diff as fd
from src.store.pg_client import get_pg_client, transaction, upsert_rows

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "src/store"
FUND = "99999990000001"
OTHER = "99999990000002"
START, END = date(2026, 1, 1), date(2026, 1, 31)
PORT = "55489"


def sql(pg, query, *args):
    with pg.cursor() as cur:
        cur.execute(query, args) if args else cur.execute(query)
        if cur.description:
            return [dict(zip((c.name for c in cur.description), r)) for r in cur.fetchall()]
        return []


def install(pg):
    sql(pg, "CREATE ROLE anon; CREATE ROLE authenticated; CREATE ROLE api_gateway; CREATE ROLE silo_api")
    sql(pg, "CREATE SCHEMA api; GRANT USAGE ON SCHEMA api TO anon, authenticated, api_gateway, silo_api")
    for migration in ("42_fnet_document.sql", "46_fnet_document_diff.sql"):
        sql(pg, (STORE / "migrations" / migration).read_text())
    schema = (STORE / "schema.sql").read_text()
    for table in ("cvm_fidc_mensal", "cvm_fidc_tranche"):
        start = schema.index(f"CREATE TABLE IF NOT EXISTS {table} (")
        sql(pg, schema[start : schema.index("\n);", start) + 3])
    contract = (STORE / "analytical/19_api_contract.sql").read_text()
    start = contract.index("CREATE OR REPLACE FUNCTION api.assert_row_cap(")
    sql(pg, contract[start : contract.index("\n$$;", start) + 4])
    for script in ("24_api_fnet.sql", "46_api_fidc_subordination_tracker.sql"):
        sql(pg, (STORE / "analytical" / script).read_text())


@pytest.fixture(scope="module")
def databases():
    bindir = Path(subprocess.check_output(["pg_config", "--bindir"], text=True).strip())
    with tempfile.TemporaryDirectory(prefix="fnet-") as root:
        env = dict(PATH=os.environ["PATH"], HOME=root, LC_ALL="C")
        data = Path(root) / "data"

        def run(command, *args):
            subprocess.run([bindir / command, *args], env=env, check=True, stdout=subprocess.DEVNULL)

        run(
            "initdb",
            "-D",
            data,
            "-U",
            "fixture_owner",
            "--no-locale",
            "-E",
            "UTF8",
            "-A",
            "trust",
            "--auth-host=reject",
            "--no-sync",
        )
        options = f"-c listen_addresses='' -c unix_socket_permissions=0700 -k {shlex.quote(root)} -p {PORT}"
        run("pg_ctl", "-D", data, "-w", "-l", Path(root) / "server.log", "-o", options, "start")
        try:

            def url(db):
                return f"postgresql://fixture_owner@/{db}?host={quote(root, safe='')}&port={PORT}&sslmode=disable"

            # A libpq service or PGHOSTADDR must never redirect the template connection.
            with patch.dict(os.environ, {**env, "POSTGRES_URL": url("template1")}, clear=True):
                pg = get_pg_client()
                try:
                    (info,) = sql(
                        pg,
                        """SELECT current_setting('listen_addresses') AS listen,
                                   current_setting('data_directory') AS dir, inet_server_addr() AS addr""",
                    )
                    assert not info["listen"] and info["addr"] is None and data.samefile(info["dir"])
                    install(pg)
                finally:
                    pg.closeall()

            def fresh():
                for n in count():
                    db = f"filings_{n}"
                    run("createdb", "-h", root, "-p", PORT, "-U", "fixture_owner", db)
                    yield url(db)

            yield fresh()
        finally:
            run("pg_ctl", "-D", data, "-m", "fast", "-w", "stop")


class Filings:
    def __init__(self, pg):
        self.pg = pg
        self.downloads = []
        self.xml = {}
        self.engine = self.writer()

    def writer(self):
        with patch.object(fd, "get_pg_client", return_value=self.pg):
            return fd.FnetDiffIngestor(fetcher=self)

    @asynccontextmanager
    async def client(self):
        yield None

    async def download(self, http, fid):
        self.downloads.append(fid)
        return self.xml[fid], "text/xml", "synthetic.xml"

    def sql(self, query, *args):
        return sql(self.pg, query, *args)

    def put(self, table, row, key):
        upsert_rows(self.pg, table, [row], conflict_columns=key)

    def add(self, fid, version, at, *, fund=FUND, value=None, ref="12/2025", modality="RE", **kw):
        raw = dict(
            id=fid,
            versao=version,
            dataEntrega=at,
            dataReferencia=ref,
            tipoDocumento=fd.TIPO_DOCUMENTO,
            categoriaDocumento="synthetic",
            descricaoFundo="Identical display name",
            modalidade=modality,
        )
        (row,), dropped = parse_documents([{**raw, **kw}])
        assert not dropped
        seen = row["delivered_at"].isoformat() + "-03"
        self.put("fnet_document", {**row, "fetched_at": seen}, "fnet_id")
        for k, v in [("tipoFundo", "2"), ("cnpjFundo", fund)]:
            if v:
                self.put(
                    "fnet_document_filter",
                    dict(fnet_id=fid, filter_name=k, filter_value=v, fetched_at=seen),
                    "fnet_id,filter_name,filter_value",
                )
        self.xml[fid] = (
            f"<DOC_ARQ><CAB_INFORM><NR_CNPJ_FUNDO>{fund}</NR_CNPJ_FUNDO>"
            f"<DT_COMPT>12/2025</DT_COMPT></CAB_INFORM><LISTA_INFORM><OUTRAS_INFORM>"
            f"<VL_COTAS>{value if value is not None else fid}</VL_COTAS>"
            "</OUTRAS_INFORM></LISTA_INFORM></DOC_ARQ>"
        ).encode()

    def pair(self, **kw):
        self.add(11, 1, "21/01/2026 08:00", modality="AP")
        self.add(12, 2, "23/01/2026 09:00", **kw)

    def queue(self):
        return {r["fnet_id"]: r for r in self.engine.queue(START, END)}

    def event(self):
        (row,) = self.sql("SELECT * FROM api.fund_restatements(%s,%s,%s) WHERE fnet_id=12", FUND, START, END)
        return row

    def fields(self):
        return self.sql("SELECT * FROM api.fund_restatement_diff(p_fnet_id=>12)")

    def compare(self):
        return asyncio.run(self.engine.compare(None, self.queue()[12]))

    def run(self):
        return asyncio.run(self.engine.run(START, END))


@pytest.fixture
def f(databases, monkeypatch):
    for key in tuple(os.environ):
        if key.startswith("PG"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("POSTGRES_URL", next(databases))
    monkeypatch.setenv("CVM_DB_POOL_SIZE", "5")
    pg = get_pg_client()
    try:
        yield Filings(pg)
    finally:
        pg.closeall()


@pytest.mark.parametrize(
    "printed,version,expected",
    [
        ("29/01/2026 13:57", 1, 11),  # later delivery with a larger ID
        ("23/01/2026 09:01", 1, 11),  # day lag would be zero
        ("23/01/2026 09:00", 1, None),  # simultaneous
        ("23/01/2026 09:00:30", 2, None),  # cannot skip a possible v2
        ("23/01/2026", 1, None),  # a date is not a midnight instant
        ("23/01/2026 00:00", 1, 13),
        ("22/01/2026", 1, 13),
        ("21/01/2026 08:00", 1, None),  # two earlier candidates tied
        ("21/01/2026 08:00:30", 1, None),  # different starts, overlapping intervals
        ("21/01/2026 07:00", 2, 13),  # higher version before recency
        ("21/01/2026 07:00", 1, 11),
    ],
)
def test_order_is_by_evidence_and_preserves_all_editions(f, printed, version, expected):
    f.add(13, version, printed)
    f.add(12, 3, "23/01/2026 09:00", modality="RC")
    f.add(11, 1, "21/01/2026 08:00", modality="AP")
    cand, event = f.queue()[12], f.event()
    assert cand["prev_fnet_id"] == event["previous_fnet_id"] == expected
    if expected is None:
        assert cand["reason"] == "ambiguous_delivery"
        f.run()
        assert 12 not in f.downloads
        assert not f.sql("SELECT 1 FROM fnet_document_pair WHERE fnet_id=12")
    else:
        assert cand["version_gap"] == 2 - (version if expected == 13 else 1)
        assert f.compare() == "compared"
        assert [r["previous_fnet_id"] for r in f.fields()] == [expected]
    docs = f.sql("SELECT * FROM api.fund_documents(%s,%s,%s)", FUND, START, END)
    assert {(r["fnet_id"], r["versao"]) for r in docs} == {(11, 1), (12, 3), (13, version)}
    assert event["modalidade"] == "RC"


@pytest.mark.parametrize(
    "option",
    [
        dict(fund=OTHER),
        dict(ref="2025-12"),
        dict(especieDocumento="other"),
        dict(categoriaDocumento=None),
        dict(tipoDocumento="different"),
        dict(fund=None),
    ],
)
def test_exact_group_only(f, option):
    f.pair()
    f.add(13, 1, "22/01/2026 10:01", **option)
    assert f.event()["previous_fnet_id"] == f.queue()[12]["prev_fnet_id"] == 11


@pytest.mark.parametrize("reverse", [False, True])
def test_editions_and_shared_bodies_are_independent_of_write_order(f, reverse):
    # Two v2 deliveries. The later one has the smaller ID and wins for v3.
    filings = [(91, 1, "08:00"), (42, 2, "08:02"), (22, 2, "08:03"), (10, 3, "08:05")]
    for fid, version, at in reversed(filings) if reverse else filings:
        f.add(fid, version, f"23/01/2026 {at}", modality="AP" if version == 1 else "RE")
    pending = f.queue()
    for fid in sorted(pending, reverse=reverse):
        assert asyncio.run(f.engine.compare(None, pending[fid])) == "compared"
    rows = f.sql("SELECT * FROM api.fund_restatement_diff(%s,%s,%s) ORDER BY fnet_id", FUND, START, END)
    assert [(r["fnet_id"], r["previous_fnet_id"], r["old_value"], r["new_value"]) for r in rows] == [
        (10, 22, "22", "10"),
        (22, 91, "91", "22"),
        (42, 91, "91", "42"),
    ]
    assert sorted(f.downloads) == [10, 22, 42, 91]
    assert f.run() == 0 and not f.queue()


@pytest.mark.parametrize("where", [11, 12])
def test_multi_link_suppresses_comparison_without_erasing_versions_or_old_evidence(f, where):
    f.pair()
    assert f.compare() == "compared"
    f.put(
        "fnet_document_filter",
        dict(fnet_id=where, filter_name="cnpjFundo", filter_value=OTHER),
        "fnet_id,filter_name,filter_value",
    )
    assert f.queue()[12]["reason"] == "ambiguous_link"
    assert f.run() == 0 and len(f.downloads) == 2
    events = f.sql("SELECT * FROM api.fund_restatements(NULL,%s,%s)", START, END)
    assert len(events) == (2 if where == 12 else 1)
    assert all(not r["previous_fnet_id"] and not r["diff_status"] for r in events)
    assert not f.fields() and len(f.sql("SELECT * FROM fnet_document_diff")) == 1
    f.sql("UPDATE fnet_document_body SET fetched_at='2026-01-23 09:05-03'")
    f.sql("UPDATE fnet_document_pair SET compared_at='2026-01-23 09:10-03'")
    f.sql("UPDATE fnet_document_filter SET fetched_at='2026-01-24 12:00-03' WHERE filter_value=%s", OTHER)
    for cutoff, confirmed in [("2026-01-24 11:59:59-03", True), ("2026-01-24 12:00-03", False)]:
        for row in tracker(f, cutoff):
            assert row["restatement_count"] == 1 and row["has_fnet_diff"] is confirmed


def test_missing_precision_waits_and_identical_reupload(f):
    f.pair(value=11)
    assert f.compare() == "compared" and f.event()["n_fields_changed"] == 0
    assert not f.fields()
    f.sql("UPDATE fnet_document SET raw=NULL WHERE fnet_id=11")
    assert f.queue()[12]["reason"] == "unknown_precision"
    assert f.event()["diff_status"] is None and f.run() == 0
    f.add(15, 2, "21/01/2026", fund=None)
    f.add(16, 2, "21/01/2026", ref=" ")
    f.add(17, 2, "20/01/2026", fund=OTHER)
    f.run()
    assert {r["status"] for r in f.sql("SELECT status FROM fnet_document_pair WHERE fnet_id>12")} == set(
        fd.WAITING
    )
    assert sorted(f.downloads) == [11, 12]


def test_preserve_editions_across_corrections_identical_reuploads_errors_and_ties(f):
    f.add(11, 1, "21/01/2026 08:00", modality="AP", status="IC", value=100)
    f.add(12, 2, "22/01/2026 14:00", status="IC", value=115)
    f.add(13, 3, "24/01/2026 10:00", status="IC", value=115)
    f.add(14, 4, "25/01/2026 16:00", modality="RC", status="CC")
    f.xml[14] = b"<DOC_ARQ>"
    f.add(15, 5, "25/01/2026 16:00", status="AC")
    assert f.run() > 0 and f.run() == 0 and 15 not in f.downloads
    docs = f.sql("SELECT * FROM api.fund_documents(%s,%s,%s) ORDER BY versao", FUND, START, END)
    assert [(d["fnet_id"], d["versao"], d["status"]) for d in docs] == [
        (11, 1, "IC"),
        (12, 2, "IC"),
        (13, 3, "IC"),
        (14, 4, "CC"),
        (15, 5, "AC"),
    ]
    events = f.sql("SELECT * FROM api.fund_restatements(%s,%s,%s) ORDER BY versao", FUND, START, END)
    assert [(r["previous_fnet_id"], r["diff_status"], r["n_fields_changed"]) for r in events] == [
        (11, "compared", 1),
        (12, "compared", 0),
        (13, "parse_error", None),
        (None, None, None),
    ]
    fields = f.sql("SELECT * FROM api.fund_restatement_diff(%s,%s,%s)", FUND, START, END)
    assert [(x["fnet_id"], x["old_value"], x["new_value"]) for x in fields] == [(12, "100", "115")]
    assert all(r["restatement_count"] == 4 and r["has_fnet_diff"] for r in tracker(f))


@pytest.mark.parametrize("rule", ["group_key_v1", "group_key_v2"])
def test_corrected_register_reference_invalidates_an_old_rejection_with_the_same_ids(f, rule):
    f.add(11, 1, "21/01/2026 08:00", ref="11/2025")
    f.add(12, 2, "23/01/2026 09:00", ref="11/2025")
    assert f.compare() == "declared_mismatch"
    f.sql("UPDATE fnet_document_pair SET pair_rule=%s", rule)
    assert f.event()["diff_status"] == "declared_mismatch" and not f.queue()
    f.pair()  # The register now agrees with the references in the original XML.
    assert f.event()["diff_status"] is None and not f.fields()
    assert f.queue()[12]["held_legacy"] == (rule == "group_key_v1")
    if rule == "group_key_v1":
        assert f.run() == 0 and len(f.downloads) == 2
        assert f.sql("SELECT status FROM fnet_document_pair") == [{"status": "declared_mismatch"}]
    else:
        assert f.run() > 0 and f.event()["diff_status"] == "compared"
        assert f.event()["n_fields_changed"] == len(f.fields()) == 1


@pytest.mark.parametrize(
    "earlier,current,expected",
    [
        (b"%PDF", b"<DOC_ARQ>", "body_not_xml"),
        (b"<DOC_ARQ>", b"<UNKNOWN/>", "parse_error"),
        (b"<UNKNOWN/>", b"<DOC_ARQ/>", "unsupported_root"),
    ],
)
def test_rejection_precedence_agrees_with_the_writer_on_either_side(f, earlier, current, expected):
    f.pair()
    f.xml[11], f.xml[12] = earlier, current
    assert f.compare() == f.event()["diff_status"] == expected
    assert not f.fields() and not f.queue()
    f.sql("UPDATE fnet_document_pair SET status='declared_mismatch'")
    assert f.event()["diff_status"] is None and 12 in f.queue()


def test_retry_checks_body_hash_instead_of_reusing_a_previous_run(f):
    f.pair()
    assert f.run() > 0
    original = f.sql("SELECT * FROM fnet_document_body WHERE fnet_id=12")
    f.add(13, 1, "22/01/2026 17:00")
    f.xml[12] = f.xml[12].replace(b">12<", b">99<")
    assert f.run() > 0
    assert f.event()["diff_status"] == "body_hash_mismatch"
    assert f.downloads.count(12) == 2 and not f.fields()
    assert f.sql("SELECT * FROM fnet_document_body WHERE fnet_id=12") == original
    assert not f.queue()


def test_unchanged_wait_preserves_rule_and_clock_then_rechecks_the_link(f):
    f.add(12, 2, "23/01/2026 09:00", fund=None)
    assert f.run() == 1
    f.sql("UPDATE fnet_document_pair SET pair_rule='group_key_v1', compared_at='2025-12-30'")
    original = f.sql("SELECT * FROM fnet_document_pair")
    assert f.run() == 0
    assert f.sql("SELECT * FROM fnet_document_pair") == original
    f.add(12, 2, "23/01/2026 09:00")
    assert f.run() == 1 and f.event()["diff_status"] == "no_predecessor"
    (row,) = f.sql("SELECT * FROM fnet_document_pair")
    assert row["compared_at"] > original[0]["compared_at"] and row["pair_rule"] == fd.PAIR_RULE
    assert f.run() == 0 and not f.downloads


def test_stale_legacy_receipt_never_triggers_automatic_replay(f):
    f.pair()
    assert f.compare() == "compared"
    f.sql("UPDATE fnet_document_pair SET pair_rule='group_key_v1'")
    original = f.sql("SELECT * FROM fnet_document_pair")
    assert len(f.fields()) == 1 and not f.queue()
    f.add(13, 1, "22/01/2026 17:00")
    assert f.queue()[12]["held_legacy"]
    assert f.event()["previous_fnet_id"] == 13 and f.event()["diff_status"] is None
    assert not f.fields() and f.run() == 0 and len(f.downloads) == 2
    assert f.sql("SELECT * FROM fnet_document_pair") == original


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE fnet_document_pair SET pair_rule='unknown'",
        "UPDATE fnet_document_pair SET diff_version=2",
        "UPDATE fnet_document_diff SET diff_version=2",
        "UPDATE fnet_document_pair SET cnpj='99999990000002'",
        "UPDATE fnet_document_pair SET n_changed=0, n_added=1",
        "UPDATE fnet_document_diff SET field_path=' '",
        "UPDATE fnet_document_body SET declared_cnpj='99999990000002' WHERE fnet_id=11",
        "UPDATE fnet_document_pair SET status='parse_error',n_changed=NULL,n_added=NULL,n_removed=NULL",
    ],
)
def test_stale_receipt_or_leaf_never_proves_change(f, damage):
    f.pair()
    assert f.compare() == "compared"
    f.sql(damage)
    assert 12 in f.queue() and not f.fields()
    assert f.event()["diff_status"] is None and f.event()["n_fields_changed"] is None
    assert tracker(f)[0]["has_fnet_diff"] is False


def tracker(f, cutoff="infinity", enabled=True):
    for day, tier in [
        ("2025-11-30", "senior"),
        ("2025-12-31", "senior"),
        ("2025-12-31", "mezz"),
        ("2026-01-31", "senior"),
    ]:
        f.put(
            "cvm_fidc_tranche",
            dict(
                cnpj=FUND, period=day, classe_serie=tier, qt_cota=10, vl_cota=4, fetched_at="2026-01-01 00:00-03"
            ),
            "cnpj,period,classe_serie",
        )
    rows = f.sql(
        "SELECT * FROM api.get_fidc_subordination_tracker(ARRAY[%s],NULL,NULL,%s,%s,4)", FUND, cutoff, enabled
    )
    assert [r["period"].isoformat() for r in rows] == ["2025-11-30", "2025-12-31", "2025-12-31", "2026-01-31"]
    for r in (rows[0], rows[-1]):
        assert r["restatement_count"] == (0 if enabled else None)
    return rows[1:3]


@pytest.mark.parametrize(
    "late,events",
    [
        ("fnet_document WHERE fnet_id=12", 0),
        ("fnet_document_filter WHERE fnet_id=12 AND filter_name='cnpjFundo'", 0),
        ("fnet_document_filter WHERE fnet_id=12 AND filter_name='tipoFundo'", 1),
        ("fnet_document WHERE fnet_id=11", 1),
        ("fnet_document_filter WHERE fnet_id=11 AND filter_name='cnpjFundo'", 1),
        ("fnet_document_body WHERE fnet_id=11", 1),
        ("fnet_document_body WHERE fnet_id=12", 1),
        ("fnet_document_pair WHERE fnet_id=12", 1),
    ],
)
def test_each_observation_matters_at_cutoff(f, late, events):
    f.pair()
    assert f.compare() == "compared"
    f.sql("UPDATE fnet_document_body SET fetched_at='2026-01-23 09:05-03'")
    f.sql("UPDATE fnet_document_pair SET compared_at='2026-01-23 09:10-03'")
    table, where = late.split(" WHERE ")
    clock = "compared_at" if table == "fnet_document_pair" else "fetched_at"
    f.sql(f"UPDATE {table} SET {clock}='2026-01-24 12:00-03' WHERE {where}")
    for zone in ("UTC", "America/Sao_Paulo"):
        f.sql("SET TIME ZONE %s", zone)
        for r in tracker(f, "2026-01-24 11:59:59-03"):
            assert (r["restatement_count"], r["has_fnet_diff"]) == (events, False)
        for r in tracker(f, "2026-01-24 12:00-03"):
            assert (r["restatement_count"], r["has_fnet_diff"]) == (1, True)
            assert r["cushion_vs_min_bps"] is None
            assert "min_subordination_pct" in r["missing_source_fields"]
    assert all(r["has_fnet_diff"] is r["restatement_count"] is None for r in tracker(f, enabled=False))


@pytest.mark.parametrize(
    "description", ["Missing body", "Mezzanine only 15%", "Amendment with unknown effective date"]
)
def test_a_regulation_title_is_never_a_dated_minimum(f, description):
    f.pair(value=11)
    assert f.compare() == "compared"
    f.add(15, 2, "22/01/2026 11:00", tipoDocumento="Regulamento", assunto=description)
    assert not f.sql("SELECT 1 FROM fnet_document_body WHERE fnet_id=15")
    for r in tracker(f):
        assert r["subordinated_plus_mezz_ratio_pct"] == 50
        assert r["subordination_ratio_pct"] is None
        assert r["restatement_count"] == 2 and r["has_fnet_diff"] is False
        assert r["cushion_vs_min_bps"] is None and "min_subordination_pct" in r["missing_source_fields"]


def test_dashboard_retains_event_and_refuses_stale_comparison(f):
    f.pair()
    f.compare()
    today = f.sql("SELECT current_date AS day")[0]["day"]
    folder = ROOT / "dashboard/sources/supabase"

    def source(name):
        return f.sql((folder / f"filings_{name}.sql").read_text())

    for fid, age, v in [(11, 4, 1), (12, 2, 2)]:
        f.add(fid, v, (today - timedelta(days=age)).strftime("%d/%m/%Y 09:00"))
    assert source("restatements_latest")[0]["fields_changed"] == 1
    assert source("fidc_diff")[0]["previous_fnet_id"] == 11
    f.add(14, 1, (today - timedelta(days=3)).strftime("%d/%m/%Y 09:00"))
    (latest,) = source("restatements_latest")
    assert latest["fnet_id"] == 12 and latest["previous_fnet_id"] == 14
    assert latest["diff_status"] is latest["fields_changed"] is None
    assert source("fidc_diff")[0]["fnet_id"] is None  # empty source sentinel
    (grouped,) = source("restatements_by_type")
    assert (grouped["restatements"], grouped["diffed"]) == (1, 0)


def test_dashboard_scans_past_stale_top_ten_before_limiting(f):
    f.add(11, 1, "01/01/2026 09:00")
    for fid in range(12, 33):
        f.add(fid, 2, f"23/01/2026 10:{fid:02d}")
    f.run()
    f.sql("UPDATE fnet_document_pair SET n_changed=2 WHERE fnet_id>22")
    query = (ROOT / "dashboard/sources/supabase/filings_fidc_diff.sql").read_text()
    assert [r["fnet_id"] for r in f.sql(query)] == list(range(22, 12, -1))


def test_fault_rolls_back_new_body_receipt_and_fields_then_retry_replaces_both_stale_pairs(f):
    f.pair()
    f.compare()
    f.sql(
        """INSERT INTO fnet_document_pair (fnet_id,prev_fnet_id,cnpj,pair_rule,status,diff_version)
             VALUES (12,99,%s,'group_key_v2','parse_error',1)
             ON CONFLICT (fnet_id,prev_fnet_id) DO NOTHING""",
        FUND,
    )
    f.add(13, 1, "22/01/2026 16:00")
    f.sql("""CREATE SEQUENCE once;
        CREATE FUNCTION interrupt() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN IF nextval('once') = 1 THEN RAISE EXCEPTION 'interrupted'; END IF; RETURN NEW; END; $$;
        CREATE TRIGGER stop_once BEFORE INSERT ON fnet_document_pair FOR EACH ROW EXECUTE FUNCTION interrupt()""")
    with pytest.raises(fd.FnetDiffIncomplete, match="interrupted"):
        f.run()
    assert {r["prev_fnet_id"] for r in f.sql("SELECT * FROM fnet_document_pair")} == {11, 99}
    assert [r["prev_fnet_id"] for r in f.sql("SELECT * FROM fnet_document_diff")] == [11]
    assert not f.sql("SELECT 1 FROM fnet_document_body WHERE fnet_id=13")
    assert not f.fields() and f.engine._stored == 0
    f.run()
    assert [r["prev_fnet_id"] for r in f.sql("SELECT * FROM fnet_document_pair")] == [13]
    assert [r["previous_fnet_id"] for r in f.fields()] == [13]
    assert not f.queue() and f.run() == 0


@pytest.mark.parametrize("race", ["wait", "same", "shared"])
def test_concurrent_publish_rechecks_after_lock_wait(f, race, monkeypatch):
    """Hold writer A after publishing its fields, before inserting the receipt."""
    f.pair(fund=None if race == "wait" else FUND)
    pending = f.queue()[12]
    if race == "wait":
        assert pending["reason"] == "unpairable_no_link"
        f.add(12, 2, "23/01/2026 09:00")
    if race == "shared":
        f.add(13, 2, "24/01/2026 09:00")
    first = f.queue()[12]
    other = Filings(f.pg)
    other.xml = dict(f.xml)
    if race == "shared":
        pending = f.queue()[13]
        other.xml[11] = f.xml[11].replace(b">11<", b">999<")

    entered, release = Event(), Event()
    write = fd.execute_upsert

    def pause(cur, table, rows, conflict):
        if table == fd.PAIR_TABLE and rows[0]["fnet_id"] == 12 and not entered.is_set():
            entered.set()
            assert release.wait(10)
        return write(cur, table, rows, conflict)

    monkeypatch.setattr(fd, "execute_upsert", pause)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(asyncio.run, f.engine.compare(None, first))
        assert entered.wait(10)
        try:
            assert not f.sql("SELECT 1 FROM fnet_document_diff")
            assert not f.sql("SELECT 1 FROM fnet_document_body")
            if race == "wait":
                b = pool.submit(other.engine._wait, [pending])
            else:
                b = pool.submit(asyncio.run, other.engine.compare(None, pending))
            deadline = time.monotonic() + 5
            while not f.sql("""SELECT 1 FROM pg_stat_activity WHERE datname=current_database()
                               AND wait_event_type='Lock' AND query LIKE 'SELECT fnet_id FROM public.fnet_document%'"""):
                assert time.monotonic() < deadline and not b.done()
                time.sleep(0.01)
        finally:
            release.set()
        assert a.result(timeout=10) == "compared"
        assert b.result(timeout=10) == {"wait": None, "same": "superseded", "shared": "body_hash_mismatch"}[race]

    assert [r["previous_fnet_id"] for r in f.fields()] == [11]
    assert f.event()["diff_status"] == "compared"
    if race == "shared":
        assert (
            f.sql("SELECT sha256 FROM fnet_document_body WHERE fnet_id=11")[0]["sha256"]
            == hashlib.sha256(f.xml[11]).hexdigest()
        )
        assert f.sql("SELECT status FROM fnet_document_pair WHERE fnet_id=13")[0]["status"] == "body_hash_mismatch"
        assert not f.sql("SELECT * FROM api.fund_restatement_diff(p_fnet_id=>13)")
    else:
        assert other.engine._stored == 0


def test_register_changes_during_download_cancel_publication(f, monkeypatch):
    f.pair()
    download = f.download

    async def interleave(http, fid):
        if fid == 11:
            f.add(13, 1, "22/01/2026 17:00")
        return await download(http, fid)

    monkeypatch.setattr(f, "download", interleave)
    assert f.compare() == "superseded"
    assert not f.sql("SELECT * FROM fnet_document_body")
    assert not f.sql("SELECT * FROM fnet_document_pair")
    assert f.queue()[12]["prev_fnet_id"] == 13


def test_oversized_event_window_refuses_before_any_pair_lookup(f):
    f.sql("""INSERT INTO fnet_document(fnet_id,delivered_at,versao)
             SELECT k, '2026-01-23 08:00', 2 FROM generate_series(1,1001) k""")
    # In this disposable database any attempt to evaluate a filing's
    # delivery interval would fail with P0001 instead of the cap's 22023.
    f.sql("""CREATE OR REPLACE FUNCTION public.fnet_delivery_end(p_at timestamp, p_printed text)
             RETURNS timestamp LANGUAGE plpgsql AS $$
             BEGIN RAISE EXCEPTION 'pair lookup before cap'; END $$""")
    with pytest.raises(psycopg2.errors.InvalidParameterValue, match="fund_restatements"):
        f.sql("SELECT * FROM api.fund_restatements(NULL,%s,%s)", START, END)


def test_roles_and_refusal_boundaries(f):
    f.pair()
    f.compare()
    for role in ("anon", "authenticated", "api_gateway", "silo_api"):
        assert not f.sql(
            """SELECT 1 FROM pg_proc WHERE proname IN ('fnet_delivery_end','fnet_revision')
                            AND has_function_privilege(%s, oid, 'EXECUTE')""",
            role,
        )
        if role in ("anon", "authenticated"):
            # The fixture grants schema USAGE so each refusal tests EXECUTE.
            for query, params in (
                ("SELECT * FROM api.fund_restatements(%s,%s,%s)", (FUND, START, END)),
                ("SELECT * FROM api.fund_restatement_diff(p_fnet_id=>12)", ()),
                ("SELECT * FROM api.get_fidc_subordination_tracker(ARRAY[%s])", (FUND,)),
            ):
                with pytest.raises(psycopg2.errors.InsufficientPrivilege), transaction(f.pg) as cur:
                    cur.execute("SET LOCAL ROLE " + role)
                    cur.execute(query, params)
            continue
        with transaction(f.pg) as cur:
            cur.execute("SET LOCAL ROLE " + role)
            cur.execute("SELECT * FROM api.fund_restatements(%s,%s,%s)", (FUND, START, END))
            assert len(cur.description) == 15 and cur.fetchone()[-1] == "compared"
            cur.execute("SELECT * FROM api.fund_restatement_diff(p_fnet_id=>12)")
            assert len(cur.description) == 24 and cur.fetchone()[:3] == (12, 11, FUND)
            cur.execute("SELECT * FROM api.get_fidc_subordination_tracker(ARRAY[%s])", (FUND,))
            assert len(cur.description) == 22

    for i in (1000, 1001):
        f.sql(
            """INSERT INTO fnet_document(fnet_id,delivered_at,versao)
                 SELECT k+100, '2026-02-01 08:00', 2 FROM generate_series(1,%s) k
                 ON CONFLICT (fnet_id) DO NOTHING""",
            i,
        )
        f.sql(
            """INSERT INTO fnet_document_diff(fnet_id,prev_fnet_id,field_path,block,leaf,change_kind,match_basis,diff_version)
                 SELECT 12,11,'Z/'||k,'Z','Z','changed','path',1 FROM generate_series(2,%s) k
                 ON CONFLICT (fnet_id,prev_fnet_id,field_path) DO NOTHING""",
            i,
        )
        f.sql("UPDATE fnet_document_pair SET n_changed=%s WHERE fnet_id=12", i)
        listing = "SELECT * FROM api.fund_restatements(NULL,'2026-02-01','2026-02-01')"
        if i == 1000:
            assert len(f.sql(listing)) == len(f.fields()) == 1000
        else:
            with pytest.raises(psycopg2.errors.InvalidParameterValue):
                f.sql(listing)
            with pytest.raises(psycopg2.errors.InvalidParameterValue):
                f.fields()
            with pytest.raises(psycopg2.errors.InvalidParameterValue):
                f.sql("SELECT * FROM api.get_fidc_subordination_tracker(ARRAY[%s],p_limit=>1001)", FUND)
