"""Whole-member FI daily revisions. All writes require the guarded loopback fixture."""

import asyncio
import os
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from unittest.mock import AsyncMock
from zipfile import BadZipFile, ZipFile

import pytest

from src.fetchers import conditional
from src.fetchers.cvm_fetcher import CVMFetcher
from src.parsers.fi_diario import daily_rows, read_member
from src.pipeline.bank_month import local_target
from src.pipeline.cvm_pipeline import CVMIngestor, CVMSliceError
from src.store import fi_diario, pg_client
from src.store.fi_diario import CompleteRevision, daily_as_of, lock_month, read_predecessor

MONTH = date(2025, 6, 1)
NAME = "inf_diario_fi_202506.csv"
URL = "https://example.invalid/inf_diario_fi_202506.zip"
HOLDER, OTHER, ETF = "12345678000190", "98765432000110", "11222333000144"
HEADER = ("TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;ID_SUBCLASSE;DT_COMPTC;VL_TOTAL;"
          "VL_QUOTA;VL_PATRIM_LIQ;CAPTC_DIA;RESG_DIA;NR_COTST")
STAMP = datetime(2025, 7, 2, tzinfo=timezone.utc)


def line(sub="", day=30, nav="100", *, fund=HOLDER, kind="CLASSES - FIF", quota="2", flow="1"):
    return f"{kind};{fund};{sub};2025-06-{day:02d};100;{quota};{nav};{flow};0.5;2"


def archive(*lines, name=NAME, header=HEADER, extra=False):
    stream = BytesIO()
    with ZipFile(stream, "w") as z:
        z.writestr(name, ("\r\n".join((header, *lines)) + "\r\n").encode("latin-1"))
        if extra:
            z.writestr("unexpected.csv", header)
    return stream.getvalue()


def review(data, previous, *keys, rows=1, funds=1):
    return CompleteRevision(MONTH, previous, sha256(data).hexdigest(), rows, funds, frozenset(keys))


def parse(data, period=MONTH):
    return list(daily_rows(read_member(data, period)))


def test_exact_numeric_and_two_source_layouts():
    row, = parse(archive(line("NA", nav="-105000000000.98", quota="134567.123456789012")))
    assert row["vl_quota"] == Decimal("134567.123456789012")
    assert row["vl_patrim_liq"] == Decimal("-105000000000.98")
    assert row["id_subclasse"] == "NA"  # nonempty identifiers are never null sentinels
    assert row["raw"] == {}
    header = HEADER.replace("_CLASSE", "").replace("ID_SUBCLASSE;", "")
    data = archive("FI;12.345.678/0001-90;2021-04-30;0;0;;5,21;0;0",
                   header=header, name="inf_diario_fi_202104.csv")
    old, = parse(data, date(2021, 4, 1))
    assert old["id_subclasse"] == "" and old["cnpj"] == HOLDER
    assert old["captc_dia"] == Decimal("5.21") and old["vl_patrim_liq"] is None


@pytest.mark.parametrize("data", [
    b"broken", archive(), archive(line(), extra=True), archive(line(), name="other_202506.csv"),
    archive(line(), header=HEADER.replace("ID_SUBCLASSE", "CNPJ_FUNDO_CLASSE")),
    archive(line(), header=HEADER.replace("VL_TOTAL", "MISSING")),
    archive(line().replace(";;", ";"), header=HEADER.replace("ID_SUBCLASSE;", "")),
    archive(line(), header=HEADER.replace("TP_FUNDO_CLASSE", "TP_FUNDO")),
    archive(line()[:-2]), archive(line() + ";"), archive(line() + ".2"),
    archive(line(fund="broken" + HOLDER)), archive(line(fund="00000000000000")),
    archive(line(day=31)), archive(line().replace("2025-06", "2025-07")),
    archive(line(kind="")), archive(line("X\x00")), archive(line("X\nY")),
    archive(line(nav="NaN")), archive(line(flow="inf")), archive(line(quota="1e2")),
    archive(line(nav="undefined")), archive(line(nav="1.234")), archive(line(nav="9"*27)),
    archive(line(quota="0.0000000000001")), archive(line()[:-1] + "2147483648"),
])
def test_a_bad_cell_or_missing_member_cannot_authorize_retirements(data):
    with pytest.raises((BadZipFile, ValueError)):
        parse(data)


async def test_no_cached_predecessor_and_http_validator(monkeypatch, tmp_path):
    fetcher = CVMFetcher()
    data = archive(line())
    cached = AsyncMock(return_value=b"obsolete")
    monkeypatch.setattr(fetcher, "_load_cache", cached)
    monkeypatch.setattr(fetcher, "_cache_paths", lambda url: (tmp_path / "zip", tmp_path / "meta"))

    async def fresh(url, *_):
        fetcher._note_seen(url, conditional.Validator(last_modified="Wed, 02 Jul 2025 00:00:00 GMT"))
        return data

    monkeypatch.setattr(fetcher, "_download_uncached", fresh)
    body, url, modified = await fetcher.daily_archive(2025, 6)
    assert body == data and modified == STAMP and url.endswith("/inf_diario_fi_202506.zip")
    cached.assert_not_awaited()
    assert conditional.current.get() is None


def query(client, statement, params=()):
    with client.cursor() as cur:
        cur.execute(statement, params)
        return cur.fetchall() if cur.description else None


def current(client):
    return query(client, """
        SELECT cnpj, dt_comptc, id_subclasse, vl_patrim_liq, fetched_at, id, raw
        FROM cvm_fi_diario WHERE dt_comptc >= '2025-06-01' AND dt_comptc < '2025-07-01'
        ORDER BY 1,2,3
    """)


def editions(client):
    return query(client, """
        SELECT id, observed_at, previous_id, archive_sha256, removed_rows
        FROM cvm_fi_diario_revision WHERE period=%s ORDER BY id
    """, (MONTH,))


def attempts(client):
    return query(client, """
        SELECT status, rows_upserted, rows_deleted FROM cvm_ingest_log
        WHERE entity='fi' AND doc_type='inf_diario' AND period_year=2025 AND period_month=6
        ORDER BY id
    """)


@pytest.fixture
def db(monkeypatch):
    url = os.getenv("SILO_TEST_BLC5_DATABASE_URL")
    if not url:
        pytest.skip("requires disposable local BLC_5 PostgreSQL with analytics")
    local_target(url)
    monkeypatch.setenv("POSTGRES_URL", url)
    monkeypatch.setenv("CVM_UPSERT_CHUNK_SIZE", "1")
    client = pg_client.get_pg_client()
    # Only claim an empty test slice. Do not truncate a prepopulated database.
    assert current(client) == editions(client) == attempts(client) == []
    try:
        yield client
    finally:
        with pg_client.transaction(client) as cur:
            cur.execute("DELETE FROM cvm_fi_diario_history WHERE period=%s", (MONTH,))
            cur.execute("DELETE FROM cvm_fi_diario_revision WHERE period=%s", (MONTH,))
            cur.execute("DELETE FROM cvm_fi_diario WHERE dt_comptc >= '2025-06-01' AND dt_comptc < '2025-07-01'")
            cur.execute("""DELETE FROM cvm_ingest_log WHERE entity='fi' AND doc_type='inf_diario'
                           AND period_year=2025 AND period_month=6""")
            cur.execute("REFRESH MATERIALIZED VIEW public.fact_fund_monthly")
        client.closeall()


async def load(client, data, plan=None, modified=None):
    service = AsyncMock()
    if isinstance(data, Exception):
        service.daily_archive.side_effect = data
    else:
        service.daily_archive.return_value = (data, URL, modified)
    return await CVMIngestor(client=client, service=service).ingest_fi_diario(2025, 6, review=plan)


def values(rows):
    return [(r["id_subclasse"], r["dt_comptc"].day, r["vl_patrim_liq"]) for r in rows]


async def test_daily_revision_history_and_replay(db):
    a = archive(line("", 12, "80"), line("A", 30, "110"), line("", 12, "90", fund=OTHER))
    b = archive(line("B", 12, "22"), line("A", 30, "110.01"), line("", 12, "90", fund=OTHER))
    assert await load(db, a, review(a, 0, rows=3, funds=2), STAMP) == 3
    one, = editions(db)
    initial = current(db)
    assert await load(db, a, review(a, 0, rows=3, funds=2), STAMP) == 3
    assert editions(db) == [one] and current(db) == initial
    assert await load(db, b, review(b, one[0], (HOLDER, date(2025, 6, 12), ""), rows=3, funds=2),
                      STAMP + timedelta(days=1)) == 3
    _, two = editions(db)
    assert two[2:] == (one[0], sha256(b).hexdigest(), 1)
    assert await load(db, a, review(a, two[0], (HOLDER, date(2025, 6, 12), "B"), rows=3, funds=2),
                      STAMP + timedelta(days=2)) == 3
    _, _, three = editions(db)
    assert three[2:] == (two[0], one[3], 1)
    assert one[1] < two[1] < three[1]
    assert current(db)[-1] == initial[-1]
    assert daily_as_of(db, HOLDER, MONTH, one[1] - timedelta(microseconds=1)) == []
    original = [("", 12, 80), ("A", 30, 110)]
    assert values(daily_as_of(db, HOLDER, MONTH, one[1])) == original
    assert values(daily_as_of(db, HOLDER, MONTH, two[1])) == [
        ("B", 12, 22), ("A", 30, Decimal("110.01"))]
    assert values(daily_as_of(db, HOLDER, MONTH, three[1])) == original
    assert query(db, "SELECT removed, count(*) FROM cvm_fi_diario_history WHERE period=%s GROUP BY removed ORDER BY 1",
                 (MONTH,)) == [(False, 2), (True, 2)]
    assert attempts(db) == [("ok", 3, 0), ("ok", 3, 0), ("ok", 3, 1), ("ok", 3, 1)]
    with pytest.raises(ValueError, match="offset-aware"):
        daily_as_of(db, HOLDER, MONTH, datetime(2025, 6, 30))


async def test_adoption_preserves_unversioned_rows_and_prior_period(db):
    query(db, """INSERT INTO cvm_fi_diario (cnpj, dt_comptc, vl_patrim_liq, raw)
                 VALUES (%s, '2025-06-30', 123.45, '{"source":"old"}')""", (HOLDER,))
    original, = current(db)
    may, = query(db, """INSERT INTO cvm_fi_diario (cnpj, dt_comptc, vl_patrim_liq, raw)
                         VALUES (%s, '2025-05-30', 150, '{}') RETURNING id""", (HOLDER,))
    try:
        b = archive(line("A"))
        with pytest.raises(CVMSliceError, match="review missing"):
            await load(db, b)
        assert current(db) == [original]
        await load(db, b, review(b, 0, (HOLDER, date(2025, 6, 30), "")))
        assert query(db, """
            SELECT (prior->>'id')::bigint, prior->'raw', (prior->>'vl_patrim_liq')::numeric,
                   (prior->>'fetched_at')::timestamptz FROM cvm_fi_diario_history WHERE period=%s
        """, (MONTH,)) == [(original[5], original[6], original[3], original[4])]
        assert query(db, "SELECT vl_patrim_liq FROM cvm_fi_diario WHERE dt_comptc='2025-05-30' AND id=%s", may) == [(150,)]
        assert daily_as_of(db, HOLDER, MONTH, original[4]) == []
    finally:
        query(db, "DELETE FROM cvm_fi_diario WHERE dt_comptc='2025-05-30' AND id=%s", may)


async def test_closed_baseline_and_measurement_coverage(db):
    a = archive(line(day=12), line(day=30))
    with pytest.raises(CVMSliceError, match="reviewed baseline"):
        await load(db, archive(line()))
    assert current(db) == editions(db) == []
    await load(db, a, review(a, 0, rows=2), STAMP)
    first, = editions(db)
    initial = current(db)
    missing = archive(line(day=12, nav=""), line(day=30, nav=""))
    with pytest.raises(CVMSliceError, match="measurements"):
        await load(db, missing, modified=STAMP + timedelta(days=1))
    with pytest.raises(CVMSliceError, match="measurement column"):
        await load(db, missing, review(missing, first[0], rows=2), STAMP + timedelta(days=1))
    assert current(db) == initial and editions(db) == [first]
    # A genuine correction to one nullable NAV is possible with exact review.
    b = archive(line(day=12), line(day=30, nav="", flow="1.25"))
    await load(db, b, review(b, first[0], rows=2), STAMP + timedelta(days=1))
    assert current(db)[-1][3] is None
    assert query(db, "SELECT captc_dia FROM cvm_fi_diario WHERE dt_comptc='2025-06-30'") == [(Decimal("1.25"),)]


async def test_day_fund_review_and_partial_member_refusals(db):
    a = archive(line("", 12), line("A", 30), line("", 30, fund=OTHER))
    await load(db, a, review(a, 0, rows=3, funds=2), STAMP)
    first, = editions(db)
    initial = current(db)
    later = STAMP + timedelta(days=1)
    key = (HOLDER, date(2025, 6, 12), "")
    no_day = archive(line("A", 30), line("", 30, fund=OTHER))
    no_fund = archive(line("", 12), line("A", 30))
    for body, approved in [
        (no_day, review(no_day, first[0], key, rows=2, funds=2)),
        (no_fund, review(no_fund, first[0], (OTHER, date(2025, 6, 30), ""), rows=2)),
    ]:
        with pytest.raises(CVMSliceError, match="missing fund, reporting day"):
            await load(db, body, approved, later)
    b = archive(line("B", 12), line("A", 30), line("", 30, fund=OTHER))
    approved = review(b, first[0], key, rows=3, funds=2)
    for bad in (None, replace(approved, archive_sha256="0"*64), replace(approved, previous_id=0),
                replace(approved, period=MONTH.replace(month=5)), replace(approved, fund_count=3),
                replace(approved, source_rows=4), replace(approved, removed_keys=frozenset()),
                replace(approved, removed_keys=frozenset({(HOLDER, key[1], "B")}))):
        with pytest.raises(CVMSliceError, match="review"):
            await load(db, b, bad, later)
    # The last record fails after two successful one-row COPY batches.
    with pytest.raises(CVMSliceError, match="record 3"):
        await load(db, archive(line("B", 12), line("A", 30), line(fund=OTHER, nav="bad")), modified=later)
    assert current(db) == initial and editions(db) == [first]
    assert all(a == ("error", 0, None) for a in attempts(db)[1:])
    await load(db, b, approved, later)
    await load(db, b, approved, later)
    assert attempts(db)[-2:] == [("ok", 3, 1), ("ok", 3, 0)]
    with pytest.raises(CVMSliceError, match="reviewed edition"):
        await load(db, b, replace(approved, removed_keys=frozenset()), later)
    assert len(editions(db)) == 2


async def test_replay_advances_only_validator_and_rejects_older_editions(db):
    a = archive(line())
    b = archive(line(nav="100.01"))
    await load(db, a, review(a, 0), STAMP)
    first, = editions(db)
    initial = current(db)
    newest = STAMP + timedelta(days=3)
    for modified in (newest, STAMP, None):
        await load(db, a, modified=modified)
    assert query(db, """SELECT source_last_modified, validated_through
                        FROM cvm_fi_diario_revision WHERE period=%s""", (MONTH,)) == [(STAMP, newest)]
    for old in (None, STAMP + timedelta(days=1), newest):
        with pytest.raises(CVMSliceError, match="stale Last-Modified"):
            await load(db, b, review(b, first[0]), old)
    assert editions(db) == [first] and current(db) == initial
    await load(db, b, modified=newest + timedelta(seconds=1))
    assert current(db)[0][3] == Decimal("100.01")


async def test_304_unpublished_and_unordered_editions_never_retire(db):
    a = archive(line())
    await load(db, a, review(a, 0))
    before = current(db)
    for error in (conditional.SourceUnchanged(URL, conditional.Validator(etag='"same"')),
                  ValueError("Data not found at " + URL)):
        assert await load(db, error) == 0
    assert attempts(db)[1:] == [("skipped", 0, None)] * 2
    with pytest.raises(CVMSliceError, match="incomparable"):
        await load(db, archive(line(nav="50")), modified=STAMP)
    assert current(db) == before and len(editions(db)) == 1


@pytest.mark.parametrize("preferred_first", [True, False])
async def test_dual_labels_span_copy_chunks_and_preserve_real_subclasses(db, preferred_first):
    labels = [line(nav="925", kind="CLASSES - FIF"), line(nav="36", kind="FI")]
    if not preferred_first:
        labels.reverse()
    a = archive(labels[0], line("B", nav="99"), labels[1])
    assert await load(db, a, review(a, 0, rows=3), STAMP) == 2
    assert [(r[2], r[3]) for r in current(db)] == [("", 925), ("B", 99)]
    assert query(db, "SELECT source_rows, current_rows FROM cvm_fi_diario_revision WHERE period=%s",
                 (MONTH,)) == [(3, 2)]
    for strict in ([line(kind="FI"), line(kind="NO CLASSE")], [line(), line(nav="99")],
                   [line(kind="FI"), line(kind="FI", nav="99")], [*labels, line()]):
        with pytest.raises(CVMSliceError, match="ambiguous"):
            await load(db, archive(*strict), modified=STAMP + timedelta(days=1))
    assert len(editions(db)) == 1


async def test_retire_only_superseded_days_preserving_flows_quota_and_etf(db):
    may = query(db, """INSERT INTO cvm_fi_diario
        (cnpj, dt_comptc, id_subclasse, vl_patrim_liq, vl_quota, raw)
        VALUES (%s,'2025-05-30','',900,11,'{}'),(%s,'2025-05-30','B',10,4,'{}') RETURNING id""",
                (HOLDER, HOLDER))
    query(db, "INSERT INTO cvm_etf_registry (ticker, cnpj) VALUES ('FI_REV_TEST', %s)", (ETF,))
    try:
        common = [line("", 12, "900", quota="11", flow="8.60"),
                  line("", 30, "10", quota="12", flow="1.20"),
                  line("B", 27, "101", quota="5", flow="2.30"),
                  line("B", 30, "", quota="6", flow="0.80"),
                  line("", 12, "99", fund=ETF), line("", 30, "-10", fund=OTHER)]
        a = archive(*common)
        b = archive(*common[1:])
        await load(db, a, review(a, 0, rows=6, funds=3), STAMP)
        plan = review(b, read_predecessor(db, MONTH).id, (HOLDER, date(2025, 6, 12), ""), rows=5, funds=3)
        await load(db, b, plan, STAMP + timedelta(days=1))
        query(db, "REFRESH MATERIALIZED VIEW public.fact_fund_monthly")
        assert query(db, """
            SELECT period, vl_patrim_liq, vl_quota, quota_subclass_id, captc_mes, resg_mes, nr_cotst
            FROM public.fact_fund_monthly WHERE entity_type='fi' AND cnpj=%s
            AND period BETWEEN '2025-05-01' AND '2025-06-01' ORDER BY period
        """, (HOLDER,)) == [
            (date(2025, 5, 1), 910, 4, "B", None, None, None),
            (MONTH, 111, 5, "B", Decimal("4.30"), Decimal("1.50"), 4),
        ]
        assert query(db, """SELECT cnpj, vl_patrim_liq FROM public.fact_fund_monthly
                            WHERE period=%s AND entity_type='fi' AND cnpj IN (%s, %s)""",
                     (MONTH, ETF, OTHER)) == [(OTHER, -10)]
        assert query(db, "SELECT count(*) FROM public.cvm_fi_diario WHERE cnpj=%s AND dt_comptc='2025-06-12'",
                     (ETF,)) == [(1,)]
    finally:
        query(db, "DELETE FROM cvm_etf_registry WHERE ticker='FI_REV_TEST'")
        query(db, "DELETE FROM cvm_fi_diario WHERE dt_comptc='2025-05-30' AND id=ANY(%s)",
              ([v for v, in may],))


async def test_rebuild_never_splices_a_prior_blank_quota_into_a_newly_selected_class(db):
    # The obsolete blank and named key tie on NAV. The blank wins the old
    # tiebreak, but retiring it must not invent a price for B before it exists.
    may = query(db, """INSERT INTO cvm_fi_diario
        (cnpj, dt_comptc, id_subclasse, vl_patrim_liq, vl_quota, raw)
        VALUES (%s, '2025-05-30', '', 90, 11, '{}')
        ON CONFLICT ON CONSTRAINT uq_fi_diario DO NOTHING RETURNING id""", (HOLDER,))
    assert len(may) == 1

    def earlier_fact():
        query(db, "REFRESH MATERIALIZED VIEW public.fact_fund_monthly")
        return query(db, """
            SELECT vl_patrim_liq, vl_quota, quota_subclass_id FROM public.fact_fund_monthly
            WHERE entity_type='fi' AND cnpj=%s AND period='2025-05-01'
        """, (HOLDER,))

    try:
        shared = [line("B", quota="12"), line(fund=OTHER)]
        a, b = archive(line(quota="12"), *shared), archive(*shared)
        await load(db, a, review(a, 0, rows=3, funds=2), STAMP)
        assert earlier_fact() == [(90, 11, "")]
        plan = review(b, read_predecessor(db, MONTH).id, (HOLDER, date(2025, 6, 30), ""), rows=2, funds=2)
        await load(db, b, plan, STAMP + timedelta(days=1))
        assert earlier_fact() == [(90, None, "B")]
        assert query(db, """SELECT id, vl_patrim_liq, vl_quota FROM public.cvm_fi_diario
                            WHERE cnpj=%s AND dt_comptc='2025-05-30'""",
                     (HOLDER,)) == [(may[0][0], 90, 11)]
    finally:
        query(db, "DELETE FROM cvm_fi_diario WHERE dt_comptc='2025-05-30' AND id=%s", may[0])


@pytest.mark.parametrize("baseline", ["empty", "unversioned", "reviewed_removal"])
async def test_first_adoption_rejects_legacy_writes_during_download(db, baseline):
    from contextlib import closing

    data = archive(line())
    approved = review(data, 0) if baseline == "empty" else None
    if baseline != "empty":
        query(db, """INSERT INTO cvm_fi_diario (cnpj, dt_comptc, vl_patrim_liq, raw)
                     VALUES (%s, '2025-06-30', 100, '{}')""", (HOLDER,))
    if baseline == "reviewed_removal":
        query(db, """INSERT INTO cvm_fi_diario (cnpj, dt_comptc, id_subclasse, vl_patrim_liq, raw)
                     VALUES (%s, '2025-06-30', 'X', 99, '{}')""", (HOLDER,))
        approved = review(data, 0, (HOLDER, date(2025, 6, 30), "X"))

    async def download(*args):
        with closing(pg_client.connect(os.environ["SILO_TEST_BLC5_DATABASE_URL"])) as other:
            with other, other.cursor() as cur:
                cur.execute("""INSERT INTO cvm_fi_diario (cnpj, dt_comptc, vl_patrim_liq, raw)
                               VALUES (%s, '2025-06-30', 999, '{}')
                               ON CONFLICT ON CONSTRAINT uq_fi_diario DO UPDATE
                               SET vl_patrim_liq=EXCLUDED.vl_patrim_liq""", (HOLDER,))
        return data, URL, STAMP

    service = AsyncMock()
    service.daily_archive.side_effect = download
    with pytest.raises(CVMSliceError, match="projection differs"):
        await CVMIngestor(client=db, service=service).ingest_fi_diario(2025, 6, review=approved)
    assert [r[3] for r in current(db)] == ([999, 99] if baseline == "reviewed_removal" else [999])
    assert editions(db) == []
    assert query(db, "SELECT count(*) FROM cvm_fi_diario_history WHERE period=%s", (MONTH,)) == [(0,)]
    assert attempts(db) == [("error", 0, None)]


async def test_predecessor_is_read_before_download_and_lock_is_month_scoped(db):
    a, b = archive(line(nav="99")), archive(line(nav="101"))
    paused, go = asyncio.Event(), asyncio.Event()
    service = AsyncMock()

    async def slow(*args):
        paused.set()
        await go.wait()
        return a, URL, STAMP + timedelta(days=1)

    service.daily_archive.side_effect = slow
    old = asyncio.create_task(CVMIngestor(client=db, service=service).ingest_fi_diario(2025, 6, review=review(a, 0)))
    await asyncio.wait_for(paused.wait(), timeout=5)
    try:
        with pg_client.transaction(db) as cur:
            lock_month(cur, MONTH.replace(month=5))
            await load(db, b, review(b, 0), STAMP)
    finally:
        go.set()
    with pytest.raises(CVMSliceError, match="stale predecessor"):
        await old
    with pg_client.transaction(db) as cur:
        lock_month(cur, MONTH)
        with pytest.raises(CVMSliceError, match="month is busy"):
            await load(db, a, modified=STAMP + timedelta(days=2))
    assert current(db)[0][3] == 101 and len(editions(db)) == 1


@pytest.mark.parametrize("failure", ["publish", "receipt_and_history", "audit"])
async def test_every_failure_rolls_back_the_entire_edition(db, monkeypatch, failure):
    from src.pipeline import ingest_log

    a, b = archive(line()), archive(line("B"))
    await load(db, a, review(a, 0), STAMP)
    previous, = editions(db)
    initial = current(db)
    owner, name = {"publish": (fi_diario, "_publish"), "receipt_and_history": (fi_diario, "_save_history"),
                   "audit": (ingest_log, "finish")}[failure]
    write = getattr(owner, name)

    def crash(*args, **kwargs):
        write(*args, **kwargs)
        raise RuntimeError("after mutation")

    monkeypatch.setattr(owner, name, crash)
    plan = review(b, previous[0], (HOLDER, date(2025, 6, 30), ""))
    with pytest.raises(CVMSliceError, match="after mutation"):
        await load(db, b, plan, STAMP + timedelta(days=1))
    assert current(db) == initial and editions(db) == [previous]
    assert query(db, "SELECT count(*) FROM cvm_fi_diario_history WHERE period=%s", (MONTH,)) == [(0,)]
    assert attempts(db) == [("ok", 1, 0), ("error", 0, None)]


def test_member_with_no_measurements_cannot_clear_complete_rows():
    with pytest.raises(ValueError, match="missing all measurements"):
        parse(archive(f"FI;{HOLDER};;2025-06-12;;;;;;"))


async def test_equal_copies_and_fapi_dual_label_are_unambiguous(db):
    exact = line(day=12, kind="FI")
    data = archive(exact, line(kind="CLASSE FIF/FAPI", nav="88"), exact, line(kind="FAPI", nav="77"))
    assert await load(db, data, review(data, 0, rows=4)) == 2
    assert [row[3] for row in current(db)] == [100, 88]


async def test_projection_integrity_checks_more_than_row_count(db):
    a = archive(line())
    b = archive(line(nav="120"))
    await load(db, a, review(a, 0), STAMP)
    query(db, "UPDATE cvm_fi_diario SET vl_patrim_liq=98 WHERE cnpj=%s AND dt_comptc='2025-06-30'", (HOLDER,))
    for data in (a, b):
        with pytest.raises(CVMSliceError, match="projection differs"):
            await load(db, data, modified=STAMP + timedelta(days=1))
    assert current(db)[0][3] == 98 and len(editions(db)) == 1
    assert attempts(db)[1:] == [("error", 0, None)] * 2


async def test_trigger_cannot_silently_change_the_published_nav(db, monkeypatch):
    publish = fi_diario._publish

    def drift(cur, *args):
        cur.execute("""
            CREATE FUNCTION pg_temp.nav_drift() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN NEW.vl_patrim_liq := NEW.vl_patrim_liq+1; RETURN NEW; END $$;
            CREATE TRIGGER nav_drift BEFORE INSERT OR UPDATE ON public.cvm_fi_diario_2025
            FOR EACH ROW EXECUTE FUNCTION pg_temp.nav_drift()
        """)
        return publish(cur, *args)

    monkeypatch.setattr(fi_diario, "_publish", drift)
    a = archive(line())
    with pytest.raises(CVMSliceError, match="final projection differs"):
        await load(db, a, review(a, 0))
    assert current(db) == editions(db) == []


async def test_partial_rls_visibility_is_not_a_complete_month(db, monkeypatch):
    lock = fi_diario._lock_projection
    query(db, """INSERT INTO cvm_fi_diario (cnpj,dt_comptc,id_subclasse,vl_patrim_liq,raw)
                 VALUES (%s,'2025-06-30','hidden',13,'{}')""", (HOLDER,))

    def hidden(cur, period):
        lock(cur, period)
        cur.execute("""
            CREATE ROLE fi_daily_partial_reader NOLOGIN;
            GRANT USAGE ON SCHEMA public TO fi_daily_partial_reader;
            GRANT SELECT ON public.cvm_fi_diario, pg_temp.fi_daily_stage TO fi_daily_partial_reader;
            ALTER TABLE public.cvm_fi_diario ENABLE ROW LEVEL SECURITY;
            CREATE POLICY incomplete_month ON public.cvm_fi_diario FOR SELECT TO fi_daily_partial_reader
                USING (id_subclasse <> 'hidden');
            SET LOCAL ROLE fi_daily_partial_reader
        """)

    monkeypatch.setattr(fi_diario, "_lock_projection", hidden)
    data = archive(line())
    with pytest.raises(CVMSliceError, match="row-level security"):
        await load(db, data, review(data, 0))
    assert len(current(db)) == 1 and editions(db) == []


async def test_writes_through_parent_and_leaf_are_excluded_during_publication(db, monkeypatch):
    from psycopg2.errors import LockNotAvailable

    publish = fi_diario._publish

    def contested(cur, *args):
        for table in ("cvm_fi_diario", "cvm_fi_diario_2025"):
            with pytest.raises(LockNotAvailable), pg_client.transaction(db) as other:
                other.execute("SET LOCAL lock_timeout = '100ms'")
                other.execute(f"""INSERT INTO public.{table} (cnpj,dt_comptc,raw)
                                   VALUES (%s,'2025-06-15','{{}}')""", (OTHER,))
        return publish(cur, *args)

    monkeypatch.setattr(fi_diario, "_publish", contested)
    a = archive(line())
    assert await load(db, a, review(a, 0)) == 1
    assert len(current(db)) == 1


@pytest.mark.parametrize("fail", [True, False])
async def test_cancellation_drains_a_started_publisher_and_finishes_audit(db, monkeypatch, fail):
    from threading import Event

    entered, release = Event(), Event()
    publish = fi_diario._publish

    def blocked(*args):
        entered.set()
        assert release.wait(10)
        publish(*args)
        if fail:
            raise RuntimeError("failed after cancellation")

    monkeypatch.setattr(fi_diario, "_publish", blocked)
    a = archive(line())
    task = asyncio.create_task(load(db, a, review(a, 0)))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert attempts(db) == ([("error", 0, None)] if fail else [("ok", 1, 0)])
    assert len(current(db)) == len(editions(db)) == int(not fail)


async def test_cancel_before_write_records_no_success(db):
    fetching = asyncio.Event()
    service = AsyncMock()

    async def wait_for_archive(*args):
        fetching.set()
        await asyncio.Event().wait()

    service.daily_archive.side_effect = wait_for_archive
    task = asyncio.create_task(CVMIngestor(client=db, service=service).ingest_fi_diario(2025, 6))
    await asyncio.wait_for(fetching.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert attempts(db) == [("error", 0, None)]
    assert current(db) == editions(db) == []


async def test_shared_shrink_check_runs_before_commit(db, monkeypatch):
    monkeypatch.setattr(CVMIngestor, "_previous_ok_rows", lambda *args: 100)
    a = archive(line())
    with pytest.raises(CVMSliceError, match="likely truncated"):
        await load(db, a, review(a, 0))
    assert attempts(db) == [("error", 0, None)] and current(db) == editions(db) == []


async def test_missing_start_still_leaves_one_audit_per_attempt(db, monkeypatch):
    def fail_start(*args, **kwargs):
        raise RuntimeError("start unavailable")

    monkeypatch.setattr("src.pipeline.cvm_pipeline._start_row", fail_start)
    with pytest.raises(CVMSliceError, match="empty member"):
        await load(db, archive())
    a = archive(line())
    await load(db, a, review(a, 0), STAMP)
    assert attempts(db) == [("error", 0, None), ("ok", 1, 0)]
    assert len(current(db)) == len(editions(db)) == 1


async def test_lost_commit_acknowledgement_keeps_the_committed_audit(db, monkeypatch):
    from contextlib import contextmanager

    from psycopg2 import OperationalError

    a, b = archive(line()), archive(line("X"))
    await load(db, a, review(a, 0), STAMP)
    plan = review(b, read_predecessor(db, MONTH).id, (HOLDER, date(2025, 6, 30), ""))

    @contextmanager
    def lose_reply(client):
        with pg_client.transaction(client) as cur:
            yield cur
        raise OperationalError("lost COMMIT reply")

    monkeypatch.setattr(fi_diario, "transaction", lose_reply)
    with pytest.raises(CVMSliceError, match="lost COMMIT reply"):
        await load(db, b, plan, STAMP + timedelta(days=1))
    assert len(editions(db)) == 2 and current(db)[0][2] == "X"
    assert attempts(db) == [("ok", 1, 0), ("ok", 1, 1)]


async def test_future_validator_cannot_poison_replay_or_initial_receipt(db):
    a = archive(line())
    future = datetime.now(timezone.utc) + timedelta(days=1)
    with pytest.raises(CVMSliceError, match="future Last-Modified"):
        await load(db, a, review(a, 0), future)
    await load(db, a, review(a, 0), STAMP)
    with pytest.raises(CVMSliceError, match="future Last-Modified"):
        await load(db, a, modified=future)
    await load(db, archive(line(nav="20")), modified=STAMP + timedelta(days=1))
    assert [x[0] for x in attempts(db)] == ["error", "ok", "error", "ok"]
    assert current(db)[0][3] == 20


async def test_current_receipt_cannot_be_changed_while_staging(db, monkeypatch):
    from psycopg2.errors import LockNotAvailable

    a = archive(line())
    await load(db, a, review(a, 0), STAMP)
    stage = fi_diario._stage

    def another_writer(*args):
        with pytest.raises(LockNotAvailable), pg_client.transaction(db) as other:
            other.execute("SET LOCAL lock_timeout = '100ms'")
            other.execute("UPDATE cvm_fi_diario_revision SET validated_through=%s WHERE period=%s",
                          (STAMP + timedelta(days=3), MONTH))
        return stage(*args)

    monkeypatch.setattr(fi_diario, "_stage", another_writer)
    await load(db, archive(line(nav="100.01")), modified=STAMP + timedelta(days=1))
    assert query(db, "SELECT validated_through FROM cvm_fi_diario_revision WHERE period=%s ORDER BY id",
                 (MONTH,)) == [(STAMP,), (STAMP + timedelta(days=1),)]


async def test_rewritten_history_cannot_commit_even_if_row_counts_match(db, monkeypatch):
    a = archive(line())
    await load(db, a, review(a, 0), STAMP)
    original = current(db)
    save = fi_diario._save_history

    def corrupt_prior(cur, *args):
        cur.execute("""
            CREATE FUNCTION pg_temp.rewrite_prior() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN NEW.prior := jsonb_set(NEW.prior, '{vl_patrim_liq}', '12'); RETURN NEW; END $$;
            CREATE TRIGGER rewrite_prior BEFORE INSERT ON public.cvm_fi_diario_history
            FOR EACH ROW EXECUTE FUNCTION pg_temp.rewrite_prior()
        """)
        return save(cur, *args)

    monkeypatch.setattr(fi_diario, "_save_history", corrupt_prior)
    with pytest.raises(CVMSliceError, match="history differs"):
        await load(db, archive(line(nav="101")), modified=STAMP + timedelta(days=1))
    assert current(db) == original and len(editions(db)) == 1


def test_open_and_future_periods_cannot_authorize_retirements(db):
    today, = query(db, "SELECT date_trunc('month', clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date")
    with db.cursor() as cur:
        for month, reason in ((today[0], "open month"), (today[0].replace(year=today[0].year+1), "future month")):
            with pytest.raises(ValueError, match=reason):
                fi_diario._check_coverage(cur, month, cold=False, removed=1, lost_value=False, reviewed=True)
