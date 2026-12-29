"""Share buyback programmes, rehearsal only (#1526)."""

import asyncio
import csv
import json
import os
import zipfile
from argparse import Namespace
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from scripts.audit_cia_recompra import audit
from src.fetchers import conditional
from src.fetchers.cvm_config import DatasetConfig
from src.parsers.cia_recompra import MEMBERS, evidence, member_name, read
from src.parsers.mapping import FieldMapMismatch
from src.pipeline import run_backfill
from src.pipeline.buyback_snapshot import DOC_TYPE, check_receipt, local_target, plan, release_health, snapshot_due

ROOT = Path(__file__).parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "cia_recompra"
MIGRATION = ROOT / "src/store/migrations/124_cia_recompra.sql"
URL = "postgresql://postgres@127.0.0.1:5432/silo_buyback_test"
CYRELA, IGUATEMI, CSN = "73178600000118", "60543816000193", "08902291000115"


def published() -> dict[str, bytes]:
    return {kind: (FIXTURES / member_name(kind)).read_bytes() for kind in MEMBERS}


def pack(members: dict[str, bytes], **extra) -> bytes:
    # A fixed member date, so the same members always give the same ZIP bytes.
    out = BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, payload in ({member_name(kind): members[kind] for kind in members} | extra).items():
            archive.writestr(zipfile.ZipInfo(name), payload)
    return out.getvalue()


def parse(members):
    with zipfile.ZipFile(BytesIO(pack(members))) as archive:
        return read(archive)


def swap(members, kind, old: str, new: str, count=-1) -> dict[str, bytes]:
    """An edited copy. Never presented as published evidence."""
    old, new = old.encode("latin-1"), new.encode("latin-1")
    assert old in members[kind]
    return members | {kind: members[kind].replace(old, new, count)}


def without(members, prefix: str, kinds=tuple(MEMBERS)) -> dict[str, bytes]:
    out = dict(members)
    for kind in kinds:
        out[kind] = b"".join(line for line in members[kind].splitlines(keepends=True)
                             if not line.startswith(prefix.encode("latin-1")))
    assert out != members
    return out


def resized(members, common: int) -> dict[str, bytes]:
    """The Cyrela programme of June 2026 with another authorised common quantity."""
    members = swap(members, "programa", ";9680000;4800000", f";{common};4800000")
    return swap(members, "quantidade", ";273767156;9680000", f";273767156;{common}")


# ---- Source contract


def test_published_rows_parse_whole_and_the_totals_agree():
    parsed = parse(published())
    assert not parsed.rejects and len(parsed.programmes) == 9
    programme = parsed.programmes[1961]
    assert [len(programme.rows[k]) for k in MEMBERS] == [1, 2, 3]
    assert programme.head["cnpj"] == IGUATEMI and programme.head["data_final_prazo"] == date(2027, 12, 9)
    assert [row["quantidade_operacao"] for row in programme.rows["quantidade"]] == [2451905, 4903810]
    # A quotation mark is text. A blank total has no quantity line, it is not zero.
    assert '"OPÇÃO DE COMPRA DE AÇÕES"' in programme.head["motivo"]
    assert parsed.programmes[2005].head["quantidade_acoes_ordinarias"] is None
    assert parsed.programmes[2005].rows["quantidade"] == []


def test_the_source_has_one_url_and_no_year():
    urls = {DatasetConfig.CIA_ABERTA_DATASETS[doc_type]["url_pattern"] for doc_type, _ in MEMBERS.values()}
    assert len(urls) == 1 and "{year}" not in urls.pop()


def test_each_member_is_selected_by_its_exact_name():
    good = published()
    with zipfile.ZipFile(BytesIO(pack(good, **{"other.csv": b"not read"}))) as archive:
        assert len(read(archive).programmes) == 9
    for kind in MEMBERS:
        with zipfile.ZipFile(BytesIO(pack({k: v for k, v in good.items() if k != kind}))) as archive:
            with pytest.raises(ValueError, match=member_name(kind)):
                read(archive)


@pytest.mark.parametrize("kind", MEMBERS)
@pytest.mark.parametrize("edit", [
    lambda b: b.replace(b"ID_Programa", b"ID"),
    lambda b: b.replace(b"ID_Programa", b"Novo;ID_Programa", 1),
    lambda b: b.rstrip(b"\r\n"),
    lambda b: b[:len(b) // 2],
    lambda b: b.splitlines(keepends=True)[0],
    lambda b: b"",
], ids=["renamed", "added", "no-line-end", "truncated", "header-only", "empty"])
def test_malformed_member_raises(kind, edit):
    good = published()
    with pytest.raises((ValueError, FieldMapMismatch)):
        parse(good | {kind: edit(good[kind])})


@pytest.mark.parametrize("kind,old,new,reason", [
    ("programa", "73.178.600/0001-18;CYRELA BRAZIL REALTY S.A.EMPREEND E PART;2026-06-05",
     "73.178.600/0001-19;CYRELA BRAZIL REALTY S.A.EMPREEND E PART;2026-06-05", "invalid_company_identifier"),
    ("programa", "73.178.600/0001-18;CYRELA BRAZIL REALTY S.A.EMPREEND E PART;2026-06-05",
     "73178600118;CYRELA BRAZIL REALTY S.A.EMPREEND E PART;2026-06-05", "invalid_company_identifier"),
    ("programa", ";2026-06-05;", ";05/06/2026;", "invalid_decision_date"),
    ("programa", ";2027-12-08;", ";2027-13-08;", "invalid_deadline"),
    ("programa", ";9680000;", ";9.680.000;", "malformed_quantity"),
    ("quantidade", ";9680000", ";-9680000", "malformed_quantity"),
    ("quantidade", ";9680000", ";", "missing_authorised_quantity"),
    ("quantidade", "1956;ORDINÁRIAS", "1956;UNITS", "unknown_share_type"),
])
def test_one_bad_row_holds_back_the_whole_programme(kind, old, new, reason):
    parsed = parse(swap(published(), kind, old, new, 1))
    assert set(parsed.programmes) == {71, 1902, 1941, 1961, 1979, 1994, 1998, 2005}
    assert {r.id_programa for r in parsed.rejects} == {1956} and not parsed.unattributed
    assert sorted(r.reason for r in parsed.rejects) == sorted([reason] + ["held_with_programme"] * 7)
    assert "73178600118" not in json.dumps(evidence(parsed, "0" * 64))


def test_programme_total_must_equal_the_quantity_lines_per_share_type():
    # Moved between types, the sum over the programme is unchanged.
    moved = swap(published(), "programa", ";9680000;4800000", ";9680001;4799999")
    parsed = parse(moved)
    assert {r.reason for r in parsed.rejects} == {"totals_disagree"} and 1956 not in parsed.programmes


@pytest.mark.parametrize("members,reason", [
    (lambda m: without(m, "1956;", ("programa",)), "programme_line_absent"),
    (lambda m: swap(m, "intermediario", "1956;02.332", "9999;02.332"), "programme_line_absent"),
    (lambda m: swap(m, "intermediario", "1956;02.332", "1956.0;02.332"), "invalid_programme_identifier"),
    (lambda m: swap(m, "quantidade", "1956;ORD", ";ORD"), "invalid_programme_identifier"),
    (lambda m: swap(m, "programa", "1998;73.178", "1956;73.178"), "duplicate_programme_identifier"),
])
def test_a_row_without_one_true_programme_is_attributed_to_none(members, reason):
    parsed = parse(members(published()))
    assert parsed.unattributed and reason in {r.reason for r in parsed.rejects if r.id_programa is None}


def test_unusable_broker_identifier_keeps_the_line_and_no_personal_data():
    parsed = parse(swap(published(), "intermediario", "1956;02.332.886/0001-04;XP INVESTIMENTOS CCTVM S.A.",
                        "1956;111.444.777-35;NOME DE PESSOA"))
    rows = parsed.programmes[1956].rows["intermediario"]
    assert len(rows) == 5 and [(r["cnpj_intermediario"], r["intermediario"]) for r in rows][0] == (None, None)
    assert "PESSOA" not in repr(rows) and "111.444" not in repr(rows)
    assert evidence(parsed, "0" * 64)["unresolved_intermediaries"] == 1


# ---- Selector, isolation, planner


def receipt_for(members, **extra) -> dict:
    data = pack(members)
    return evidence(parse(members), sha256(data).hexdigest()) | extra


def args(**changes):
    return Namespace(**({"entity": "cia_aberta", "doc_type": DOC_TYPE, "cvm_only": True, "start_year": 2019,
                         "end_year": None, "months": None, "buyback_receipt": None, "buyback_archive": None} | changes))


def test_receipt_is_the_reviewed_audit_of_one_file(tmp_path):
    (tmp_path / "a.zip").write_bytes(pack(published()))
    receipt = audit(tmp_path / "a.zip")
    assert receipt == receipt_for(published()) and check_receipt(receipt) is receipt
    assert (receipt["programmes"], receipt["programmes_without_quantity"],
            receipt["programmes_without_intermediary"]) == (9, 1, 2)
    assert "CYRELA" not in json.dumps(receipt)
    for bad in ({}, None, receipt | {"unattributed_rows": 1}, receipt | {"parser_version": 0},
                receipt | {"previous_id": -1}, receipt | {"archive_sha256": "x"},
                receipt | {"reviewed_losses": ["1956"]}, receipt | {"reviewed_losses": 1956}):
        with pytest.raises(ValueError, match="reviewed"):
            check_receipt(bad)


@pytest.mark.parametrize("change", [
    {"entity": "fii"}, {"entity": None}, {"cvm_only": False}, {"end_year": 2026}, {"start_year": 2026},
    {"months": "2026-12"}, {"cia_fre_only": True}, {"include_b3": True}, {"fii_receipt": "{}"},
    {"buyback_receipt": None},
])
def test_selector_accepts_one_reviewed_snapshot_only(monkeypatch, change):
    for key in ("PGHOSTADDR", "PGSERVICE"):
        monkeypatch.delenv(key, raising=False)
    receipt = json.dumps(receipt_for(published()))
    assert plan(args(buyback_receipt=receipt), URL)["programmes"] == 9
    constructor = Mock()
    monkeypatch.setattr(run_backfill, "CVMIngestor", constructor)
    monkeypatch.setenv("POSTGRES_URL", URL)
    with pytest.raises(SystemExit):
        asyncio.run(run_backfill.main(args(**({"buyback_receipt": receipt} | change))))
    constructor.assert_not_called()


@pytest.mark.parametrize("target", [
    "postgresql://postgres@db.example.com/silo_buyback_test", "postgresql://postgres@127.0.0.1/postgres",
    "postgresql://postgres@127.0.0.1/silo_fii_test", URL + "?host=db.example.com",
])
def test_only_the_disposable_database_is_a_target(monkeypatch, target):
    for key in ("PGHOSTADDR", "PGSERVICE"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValueError, match="Share buybacks"):
        local_target(target)


def test_pooled_connection_is_checked_before_audit_and_storage(monkeypatch):
    from src.pipeline.cvm_pipeline import CVMIngestor
    from src.store.cia_recompra import store_release

    for key in ("PGHOSTADDR", "PGSERVICE"):
        monkeypatch.delenv(key, raising=False)
    cur = Mock()
    cur.connection = nullcontext()
    cur.connection.info = SimpleNamespace(dsn_parameters={"host": "127.0.0.1", "dbname": "other"})
    client = Mock(url=URL)
    client.cursor.return_value = nullcontext(cur)
    ingestor = CVMIngestor(client=client)
    ingestor._audited = Mock()
    with pytest.raises(ValueError, match="loopback"):
        asyncio.run(ingestor.ingest_cia_recompra({}, b""))
    ingestor._audited.assert_not_called()
    with pytest.raises(ValueError, match="loopback"):
        store_release(client, None, "", "")
    cur.execute.assert_not_called()


def test_archive_must_match_the_reviewed_receipt(monkeypatch):
    from src.pipeline import ingest_recompra

    store = Mock()
    monkeypatch.setattr(ingest_recompra, "store_release", store)
    with pytest.raises(ValueError, match="reviewed receipt"):
        ingest_recompra.ingest_cia_recompra(None, pack(resized(published(), 1)), receipt_for(published()), "url")
    store.assert_not_called()


def test_daily_run_and_default_backfill_never_reach_the_rehearsal():
    assert "recompra" not in (ROOT / "src/pipeline/run_daily.py").read_text()
    for workflow in (ROOT / ".github/workflows").glob("*.yml"):
        text = workflow.read_text()
        if workflow.name == "test.yml":  # it runs this file against its own Postgres (#1586), and nothing else
            for own_path in ("tests/test_cia_recompra", "tests/fixtures/cia_recompra/"):
                text = text.replace(own_path, "")
        assert "recompra" not in text, workflow.name
    from src.pipeline.cvm_pipeline import CVMIngestor

    client = Mock()
    for unasked in ({"doc_type_filter": DOC_TYPE}, {"doc_type_filter": DOC_TYPE, "entity_filter": "fii"},
                    {"doc_type_filter": DOC_TYPE, "entity_filter": "cia_aberta"},
                    {"entity_filter": "cia_aberta", "buyback_receipt": {}}):
        with pytest.raises(ValueError, match="Share buyback"):
            asyncio.run(CVMIngestor(client=client).backfill(2026, 2026, **unasked))
    client.cursor.assert_not_called()


def test_one_request_per_brasilia_day():
    # 01:30 UTC on 30 December is still 29 December in Brasília.
    now = datetime(2026, 12, 30, 1, 30, tzinfo=timezone.utc)
    assert snapshot_due(None, now)
    assert not snapshot_due(datetime(2026, 12, 29, 8, 0, tzinfo=timezone.utc), now)
    assert snapshot_due(datetime(2026, 12, 29, 2, 0, tzinfo=timezone.utc), now)


def test_migration_is_in_the_schema_snapshot_and_grants_nothing():
    text = MIGRATION.read_text()
    assert text.strip() in MIGRATION.parents[1].joinpath("schema.sql").read_text()
    assert "GRANT " not in text and text.count("CREATE TABLE IF NOT EXISTS") == 7


# ---- Disposable PostgreSQL: storage and readers


@pytest.fixture
def db():
    from src.store.pg_client import _PgClient

    url = os.getenv("SILO_TEST_BUYBACK_DATABASE_URL")
    if not url:
        pytest.skip("requires disposable local SILO_TEST_BUYBACK_DATABASE_URL with migration 124 and the analytical files")
    local_target(url)
    client = _PgClient(url)
    try:
        execute(client, "TRUNCATE cvm_cia_recompra_release, cia_ticker CASCADE")
        yield client
        execute(client, "TRUNCATE cvm_cia_recompra_release, cia_ticker CASCADE")
    finally:
        client.closeall()


def execute(db, sql, params=()):
    with db.cursor() as cur, cur.connection:
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else None


def one(db, sql, params=()):
    return execute(db, sql, params)[0]


def load(db, members, previous_id=0, losses=()) -> int:
    """Through the reviewed-receipt path. Returns the current release id."""
    from src.pipeline.ingest_recompra import ingest_cia_recompra

    receipt = receipt_for(members, previous_id=previous_id, reviewed_losses=list(losses))
    ingest_cia_recompra(db, pack(members), receipt, "https://example.com/file.zip")
    return one(db, "SELECT max(id) FROM cvm_cia_recompra_release")[0]


def rows(db, reader, cnpj=CYRELA, as_of=None):
    with db.cursor() as cur:
        cur.execute(f"SELECT * FROM cia_recompra_{reader}(%s, %s)", (cnpj, as_of))
        names = [c.name for c in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]


def programmes(db, cnpj=CYRELA, as_of=None):
    return {row["programme_id"]: row for row in rows(db, "programmes", cnpj, as_of)}


def counts(db):
    return one(db, """SELECT (SELECT count(*) FROM cvm_cia_recompra_release), (SELECT count(*) FROM cvm_cia_recompra_programa),
        (SELECT count(*) FROM cvm_cia_recompra_quantidade), (SELECT count(*) FROM cvm_cia_recompra_intermediario)""")


def now(db):
    return one(db, "SELECT clock_timestamp()")[0]


def test_replay_amendment_and_reversal_keep_three_states(db):
    a = published()
    before_any = now(db)
    first = load(db, a)
    assert counts(db) == (1, 9, 13, 31)
    assert load(db, a) == first and counts(db) == (1, 9, 13, 31)
    before = now(db)
    second = load(db, resized(a, 12000000), first)
    # Only the changed programme is written again, with its full child sets.
    assert counts(db) == (2, 10, 15, 36)
    middle = now(db)
    third = load(db, a, second)
    assert third > second > first and counts(db) == (3, 11, 17, 41)
    size = [programmes(db, as_of=t)[1956]["authorised_common"] for t in (before, middle, None)]
    assert size == [9680000, 12000000, 9680000]
    # Nothing is visible before the first observation, whatever the decision date.
    assert programmes(db, as_of=before_any) == {} and rows(db, "changes", as_of=before_any) == []
    changes = [r for r in rows(db, "changes") if r["programme_id"] == 1956]
    assert [(r["event"], r["changed"], r["authorised_change"]) for r in changes] == [
        ("first_observed", None, None), ("revised", ["authorised_quantity"], 2320000),
        ("revised", ["authorised_quantity"], -2320000)]
    assert len([r for r in rows(db, "changes", as_of=middle) if r["programme_id"] == 1956]) == 2
    health = release_health(db)
    assert (health["status"], health["release_id"], health["programmes"]) == ("ok", third, 9)
    assert health["rows"] == {"programa": 9, "quantidade": 13, "intermediario": 31}


def test_rebuilt_zip_with_the_same_members_is_an_observation_without_new_versions(db):
    from src.pipeline.ingest_recompra import ingest_cia_recompra

    a = published()
    first = load(db, a)
    rebuilt = pack(a, **{"other.csv": b"not read"})
    receipt = evidence(parse(a), sha256(rebuilt).hexdigest()) | {"previous_id": first}
    for _ in range(2):
        ingest_cia_recompra(db, rebuilt, receipt, "https://example.com/file.zip")
        assert counts(db) == (2, 9, 13, 31)
    assert release_health(db)["receipt"]["archive_sha256"] == receipt["archive_sha256"]


def test_extension_early_status_and_broker_change_are_named(db):
    a = published()
    first = load(db, a)
    b = swap(a, "programa", ";2026-06-05;2027-12-08;Em Andamento;", ";2026-06-05;2028-06-05;Encerrado;")
    b = swap(b, "intermediario", "1956;02.819.125/0001-73;UBS BB Corretora de Câmbio, Títulos e Valores Mobiliários S.A.",
             "1956;74.014.747/0001-35;AGORA CTVM S.A.")
    load(db, b, first)
    last = rows(db, "changes")[-1]
    assert (last["event"], last["changed"]) == ("revised", ["deadline", "status", "intermediaries"])
    assert (last["deadline_before"], last["deadline_after"]) == (date(2027, 12, 8), date(2028, 6, 5))
    assert (last["status_before"], last["status_after"], last["authorised_change"]) == ("Em Andamento", "Encerrado", 0)
    # The status is as filed. It never turns into an execution or a cancellation.
    row = programmes(db)[1956]
    assert (row["status_as_filed"], row["execution_status"]) == ("Encerrado", "not_published_by_source")


def test_quantity_moved_between_classes_is_a_change_with_no_net_size(db):
    a = published()
    first = load(db, a)
    b = swap(swap(a, "quantidade", ";6044;604", ";6044;605"), "quantidade", ";60436;6044", ";60436;6043")
    load(db, b, first)
    last = rows(db, "changes", "87043832000173")[-1]
    assert (last["changed"], last["authorised_change"]) == (["authorised_quantity"], 0)


def test_absence_needs_review_and_is_never_a_cancellation(db):
    a = published()
    first = load(db, a)
    kept = counts(db), programmes(db)
    gone = without(a, "1956;")
    # A partial file and a real removal look the same. Nothing is accepted unseen.
    for losses in ((), (1998,), (1956, 1998)):
        with pytest.raises(ValueError, match=r"reviewed_losses: \[1956\]"):
            load(db, gone, first, losses)
    assert (counts(db), programmes(db)) == kept
    before = now(db)
    second = load(db, gone, first, (1956,))
    row = programmes(db)[1956]
    assert (row["source_state"], row["status_as_filed"], row["authorised_common"]) == ("not_listed", "Em Andamento", 9680000)
    assert (row["days_to_expiry"], row["deadline_status"]) == (None, "not_listed")
    assert programmes(db, as_of=before)[1956]["source_state"] == "listed"
    assert release_health(db)["absent_programmes"] == 1
    # Still absent in a later file: reviewed once, recorded in each release.
    third = load(db, swap(gone, "programa", ";24152061;", ";24152062;") | {
        "quantidade": swap(gone, "quantidade", ";24152061", ";24152062")["quantidade"]}, second)
    assert programmes(db)[1956]["source_state"] == "not_listed"
    load(db, a, third)
    assert programmes(db)[1956]["source_state"] == "listed"
    assert [r["event"] for r in rows(db, "changes") if r["programme_id"] == 1956] == [
        "first_observed", "not_listed", "listed_again"]


def test_lost_broker_lines_need_review(db):
    a = published()
    first = load(db, a)
    cut = without(a, "1998;", ("intermediario",))
    with pytest.raises(ValueError, match=r"\[1998\]"):
        load(db, cut, first)
    assert programmes(db)[1998]["intermediaries"] == 5
    load(db, cut, first, (1998,))
    row = programmes(db)[1998]
    assert (row["intermediaries"], row["intermediary_status"]) == (None, "not_reported")


def test_incomplete_file_never_displaces_the_accepted_state(db):
    a = published()
    first = load(db, a)
    kept = counts(db), programmes(db)
    orphan = swap(resized(a, 12000000), "intermediario", "1956;02.332", "9999;02.332")
    for broken in (orphan, swap(a, "quantidade", "1956;ORD", "X;ORD")):
        with pytest.raises(ValueError, match="without one programme"):
            load(db, broken, first)
        assert (counts(db), programmes(db)) == kept
    # One doubtful amendment is held. Its last accepted state stays, and says so.
    held = swap(resized(a, 12000000), "programa", ";2027-12-08;", ";08/12/2027;")
    second = load(db, held, first)
    row = programmes(db)[1956]
    assert (row["authorised_common"], row["source_state"], row["deadline_status"], row["days_to_expiry"]) == (
        9680000, "latest_held_back", "latest_held_back", None)
    assert programmes(db)[1998]["source_state"] == "listed"
    assert release_health(db)["held_programmes"] == 1
    load(db, resized(a, 12000000), second)
    assert (programmes(db)[1956]["authorised_common"], programmes(db)[1956]["source_state"]) == (12000000, "listed")


def test_differences_that_cancel_out_between_programmes_are_found(db):
    a = published()
    load(db, a)
    execute(db, "DELETE FROM cvm_cia_recompra_intermediario WHERE id_programa = 1998 AND cnpj_intermediario = '02332886000104'")
    execute(db, """INSERT INTO cvm_cia_recompra_intermediario (version_id, id_programa, source_record, row_hash)
                   SELECT id, id_programa, 9999, repeat('0', 64) FROM cvm_cia_recompra_programa WHERE id_programa = 1956""")
    assert counts(db) == (1, 9, 13, 31)
    with pytest.raises(ValueError, match="cvm_cia_recompra_intermediario"):
        release_health(db)
    with pytest.raises(ValueError, match="cvm_cia_recompra_intermediario"):
        load(db, a)


def test_stored_quantities_must_equal_the_programme_total_per_type(db):
    load(db, published())
    # Two lines move one share between types. Row counts and the grand total stay.
    execute(db, """UPDATE cvm_cia_recompra_quantidade SET quantidade_operacao = quantidade_operacao
                   + CASE tipo_acao WHEN 'ORDINÁRIAS' THEN 1 ELSE -1 END WHERE id_programa = 1956""")
    with pytest.raises(ValueError, match="authorised totals"):
        release_health(db)


def test_stale_predecessor_and_failure_before_commit_roll_back(db, monkeypatch):
    import src.store.cia_recompra as store

    a, b = published(), resized(published(), 12000000)
    first = load(db, a)
    with pytest.raises(ValueError, match="stale predecessor"):
        load(db, b)
    reconcile = store._reconcile
    monkeypatch.setattr(store, "_reconcile", Mock(side_effect=RuntimeError("lost connection")))
    with pytest.raises(RuntimeError):
        load(db, b, first)
    assert counts(db) == (1, 9, 13, 31) and programmes(db)[1956]["authorised_common"] == 9680000
    monkeypatch.setattr(store, "_reconcile", reconcile)
    load(db, b, first)
    assert programmes(db)[1956]["authorised_common"] == 12000000


def test_two_loaders_cannot_both_follow_the_same_release(db):
    from threading import Barrier, Thread

    first = load(db, published())
    start, errors = Barrier(2), []

    def race(size):
        start.wait()
        try:
            load(db, resized(published(), size), first)
        except ValueError as exc:
            errors.append(str(exc))

    threads = [Thread(target=race, args=(size,)) for size in (1, 2)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert len(errors) == 1 and "stale predecessor" in errors[0]
    assert counts(db)[0] == 2


def test_two_share_types_and_three_brokers_do_not_multiply(db):
    load(db, published())
    row = programmes(db, IGUATEMI)[1961]
    assert (row["quantity_rows"], row["intermediaries"]) == (2, 3)
    assert (row["authorised_common"], row["authorised_preferred"], row["authorised_shares"]) == (2451905, 4903810, 7355715)
    # The same broker twice is two filed lines and one broker.
    twice = published()
    twice["intermediario"] += "1961;60.701.190/0001-04;ITAU UNIBANCO S.A.\r\n".encode("latin-1")
    load(db, twice, one(db, "SELECT max(id) FROM cvm_cia_recompra_release")[0])
    assert programmes(db, IGUATEMI)[1961]["intermediaries"] == 3
    assert programmes(db, IGUATEMI)[1961]["authorised_shares"] == 7355715


def test_two_open_programmes_of_one_company_stay_apart(db):
    load(db, published())
    assert {k: v["authorised_common"] for k, v in programmes(db).items()} == {1956: 9680000, 1998: 24152061}


@pytest.mark.parametrize("as_of", [False, True])
def test_unknown_values_are_null_with_a_reason(db, as_of):
    load(db, published())
    cutoff = now(db) if as_of else None
    row = programmes(db, "08343492000120", cutoff)[2005]
    assert (row["authorised_shares"], row["authorised_status"], row["quantity_rows"]) == (None, "not_reported", 0)
    row = programmes(db, "24030025000104", cutoff)[71]
    assert (row["intermediaries"], row["intermediary_status"], row["operation"]) == (None, "not_reported", None)
    assert (row["days_to_expiry"], row["deadline_status"]) == (None, "passed")
    line, = rows(db, "quantities", "24030025000104", cutoff)
    assert (line["shares_outstanding_as_filed"], line["relative_size_status"]) == (None, "denominator_not_reported")
    assert programmes(db, "94813102000170", cutoff)[1979]["deadline_status"] == "implausible"
    assert programmes(db, "81243735000148", cutoff)[1994]["deadline_status"] == "before_decision"
    assert programmes(db, CSN, cutoff)[1902]["operation"] == "Venda"
    assert {r["relative_size_status"] for r in rows(db, "quantities", as_of=cutoff)} == {"denominator_not_dated"}


def test_unresolved_broker_gives_no_count(db):
    load(db, swap(published(), "intermediario", "1961;02.332.886/0001-04", "1961;111.444.777-35"))
    row = programmes(db, IGUATEMI)[1961]
    assert (row["intermediaries"], row["intermediary_status"]) == (None, "unresolved_identifier")


def test_days_to_expiry_follows_the_cutoff(db):
    today = now(db).astimezone(timezone(timedelta(hours=-3))).date()
    deadline = today + timedelta(days=30)
    load(db, swap(published(), "programa", ";2026-06-05;2027-12-08;", f";2026-06-05;{deadline};"))
    # The day may turn during the test.
    assert programmes(db)[1956]["days_to_expiry"] in (29, 30)
    noon = datetime.combine(deadline, datetime.min.time(), timezone.utc) + timedelta(hours=15)
    assert programmes(db, as_of=noon)[1956]["days_to_expiry"] == 0
    row = programmes(db, as_of=noon + timedelta(days=1))[1956]
    assert (row["days_to_expiry"], row["deadline_status"]) == (None, "passed")


def test_programme_that_changes_company_is_read_from_its_last_state(db):
    a = published()
    first = load(db, a)
    before = now(db)
    load(db, swap(a, "programa", "73.178.600/0001-18;CYRELA BRAZIL REALTY S.A.EMPREEND E PART;2026-06-05",
                  "60.543.816/0001-93;IGUATEMI S.A.;2026-06-05"), first)
    assert set(programmes(db)) == {1998} and set(programmes(db, IGUATEMI)) == {1956, 1961}
    assert set(programmes(db, as_of=before)) == {1956, 1998}


def registration_form(db):
    """The fixture's 2026 registration form, through the existing loader."""
    from src.pipeline.ingest_cia import ingest_cia_ticker

    text = (FIXTURES / "fca_cia_aberta_valor_mobiliario_2026.csv").read_text("latin-1")
    ingest_cia_ticker(db, list(csv.DictReader(text.splitlines(), delimiter=";")))


def tickers(db, cnpj=CYRELA, as_of=None):
    return {(r["programme_id"], r["share_type"], r["share_class"]): (r["ticker"], r["ticker_status"])
            for r in rows(db, "quantities", cnpj, as_of)}


def test_ticker_is_the_one_listed_on_the_decision_date(db):
    # CYRE4 started trading on 2 January 2026. Move one decision to the day before.
    load(db, swap(published(), "programa", ";2026-06-05;", ";2026-01-01;"))
    registration_form(db)
    found = tickers(db)
    assert found[1998, "PREFERENCIAIS", None] == ("CYRE4", "listed_on_decision_date")
    assert found[1956, "PREFERENCIAIS", None] == (None, "no_code_in_force_on_decision_date")
    assert found[1956, "ORDINÁRIAS", None] == ("CYRE3", "listed_on_decision_date")
    # Filed code 25585 is not a ticker. The 2025 decision has no form in this map.
    assert tickers(db, CSN) == {(1902, "ORDINÁRIAS", None): (None, "no_registration_form_by_decision_date")}
    execute(db, "UPDATE cia_ticker SET data_refer = '2025-01-01' WHERE cnpj_cia = %s", (CSN,))
    assert tickers(db, CSN) == {(1902, "ORDINÁRIAS", None): (None, "no_code_in_force_on_decision_date")}
    # An unlisted class keeps its own line and gets no code.
    assert {v for v in tickers(db, "87043832000173").values()} == {(None, "no_code_in_force_on_decision_date")}
    # The map has no observation history, so a cutoff gives no ticker.
    assert {v for v in tickers(db, as_of=now(db)).values()} == {(None, "ticker_map_has_no_observation_history")}


def test_ended_listing_and_two_codes_give_no_ticker(db):
    load(db, published())
    registration_form(db)
    execute(db, "UPDATE cia_ticker SET dt_fim_neg = '2026-11-11' WHERE codneg = 'CYRE3'")
    found = tickers(db)
    assert found[1998, "ORDINÁRIAS", None] == (None, "no_code_in_force_on_decision_date")
    assert found[1956, "ORDINÁRIAS", None] == ("CYRE3", "listed_on_decision_date")
    execute(db, """INSERT INTO cia_ticker (cnpj_cia, data_refer, versao, valor_mobiliario, codneg, mercado, dt_inicio_neg)
                   VALUES (%s, '2026-01-01', 1, 'Ações Ordinárias', 'CYRX3', 'Bolsa', '2005-01-01')""", (CYRELA,))
    assert tickers(db)[1956, "ORDINÁRIAS", None] == (None, "several_codes")


def test_readers_refuse_a_long_page_and_every_client_role(db):
    import psycopg2

    members = published()
    for i in range(3000, 4001):
        members["programa"] += (f"{i};73.178.600/0001-18;CYRELA;2020-01-01;2021-01-01;Encerrado;Compra;;;1;\r\n").encode()
        members["quantidade"] += f"{i};ORDINÁRIAS;;1;1\r\n".encode("latin-1")
    load(db, members)
    for reader in ("programmes", "quantities", "changes"):
        with pytest.raises(psycopg2.Error) as exc:
            rows(db, reader)
        assert exc.value.pgcode == "22023"
    leaks = execute(db, """
        SELECT r.rolname, o.name FROM pg_roles r CROSS JOIN (
            SELECT c.oid::regclass::text AS name, c.oid, 't' AS kind FROM pg_class c
            WHERE c.relname LIKE 'cvm\\_cia\\_recompra\\_%%' AND c.relkind = 'r'
            UNION ALL SELECT p.oid::regprocedure::text, p.oid, 'f' FROM pg_proc p WHERE p.proname LIKE 'cia\\_recompra\\_%%'
        ) o WHERE r.rolname IN ('anon', 'authenticated', 'silo_api', 'api_gateway')
          AND CASE o.kind WHEN 't' THEN has_table_privilege(r.oid, o.oid, 'SELECT')
                          ELSE has_function_privilege(r.oid, o.oid, 'EXECUTE') END""")
    assert leaks == []
    assert one(db, """SELECT count(*) FROM pg_class WHERE relrowsecurity
                      AND relname LIKE 'cvm\\_cia\\_recompra\\_%%' AND relkind = 'r'""") == (7,)


@pytest.fixture
def audit_log(db):
    start, = one(db, "SELECT coalesce(max(id), 0) FROM cvm_ingest_log")
    clean = "DELETE FROM cvm_source_validator WHERE doc_type = %s"
    execute(db, clean, (DOC_TYPE,))
    yield lambda: execute(db, """SELECT entity, doc_type, period_year, status, rows_upserted FROM cvm_ingest_log
                                 WHERE id > %s ORDER BY id""", (start,))
    execute(db, "DELETE FROM cvm_ingest_log WHERE id > %s AND doc_type = %s", (start, DOC_TYPE))
    execute(db, clean, (DOC_TYPE,))


def test_isolated_cli_writes_one_audit_row_and_reads_no_other_dataset(db, audit_log, tmp_path, monkeypatch):
    from src.pipeline.cvm_pipeline import CVMIngestor

    monkeypatch.setenv("POSTGRES_URL", os.environ["SILO_TEST_BUYBACK_DATABASE_URL"])
    # FRE, DFP, ITR, FCA, IPE and VLMO all read through one of these.
    for reader in ("_fetch_all_pages", "ingest_cia", "_isolated"):
        if hasattr(CVMIngestor, reader):
            monkeypatch.setattr(CVMIngestor, reader, Mock(side_effect=AssertionError(reader)))
    monkeypatch.setattr("src.fetchers.cvm_fetcher.CVMFetcher._download_uncached", Mock(side_effect=AssertionError("network")))
    path = tmp_path / "a.zip"
    path.write_bytes(pack(published()))
    asyncio.run(run_backfill.main(args(buyback_receipt=json.dumps(audit(path)), buyback_archive=str(path))))
    assert audit_log() == [("cia_aberta", DOC_TYPE, None, "ok", 53)] and counts(db) == (1, 9, 13, 31)
    # The source was not asked, so a local file is no check of its freshness.
    assert release_health(db)["last_checked_at"] is None


class _Response:
    def __init__(self, status, body=b"", etag='"v1"'):
        self.status, self.headers, self._body = status, {"ETag": etag}, body

    async def read(self):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def server(monkeypatch):
    """The header of each request, and the answers still to give."""
    from src.fetchers.cvm_fetcher import CVMFetcher

    requests, answers = [], []

    def get(url, headers=None):
        requests.append(headers)
        answer = answers.pop(0)
        return answer(headers) if callable(answer) else answer

    monkeypatch.setattr(CVMFetcher, "_build_session", AsyncMock(return_value=SimpleNamespace(get=get, close=AsyncMock())))
    # A cached copy is no check of the source.
    monkeypatch.setattr(CVMFetcher, "_load_cache", AsyncMock(side_effect=AssertionError("cache")))
    monkeypatch.setattr(CVMFetcher, "_save_cache", AsyncMock())
    CVMFetcher.reset_circuit()
    return requests, answers


@pytest.mark.parametrize("untracked", ["switched-off", "no-etag"])
def test_304_for_an_older_file_never_confirms_a_newer_release(db, audit_log, server, monkeypatch, untracked):
    from src.pipeline.cvm_pipeline import CVMIngestor, CVMSliceError

    a, b = published(), resized(published(), 12000000)
    requests, answers = server

    def run(receipt):
        return asyncio.run(CVMIngestor(client=db).backfill(
            entity_filter="cia_aberta", doc_type_filter=DOC_TYPE, buyback_receipt=receipt))

    answers.append(_Response(200, pack(a)))
    run(receipt_for(a))
    # B loads, and nothing records which file the server sent.
    newer = _Response(200, pack(b), etag='"v2"' if untracked == "switched-off" else "")
    with monkeypatch.context() as m:
        if untracked == "switched-off":
            m.setenv("CVM_CONDITIONAL_DOWNLOAD", "0")
        answers.append(newer)
        run(receipt_for(b, previous_id=release_health(db)["release_id"]))
    # The server goes back to A. Its 304 to the tag of A must not confirm B.
    answers.append(lambda headers: _Response(304) if headers else _Response(200, pack(a)))
    with pytest.raises(CVMSliceError, match="reviewed receipt"):
        run(receipt_for(b))
    assert requests[-1] is None and programmes(db)[1956]["authorised_common"] == 12000000


def test_conditional_mode_does_not_leak_to_the_next_dataset(db, audit_log, server):
    from src.pipeline.cvm_pipeline import CVMIngestor

    ingestor = CVMIngestor(client=db)
    server[1].append(_Response(200, pack(published())))
    asyncio.run(ingestor.ingest_cia_recompra(receipt_for(published())))
    assert ingestor._open_sources("cia_aberta", "fre_empregado_pcd", 2026, None) is None


def test_unchanged_run_is_one_header_request_and_writes_no_source_row(db, audit_log, server):
    from src.pipeline.cvm_pipeline import CVMIngestor

    a, b = published(), resized(published(), 12000000)
    requests, answers = server

    def run(receipt, answer=None, archive=None):
        if answer:
            answers.append(answer)
        return asyncio.run(CVMIngestor(client=db).backfill(
            entity_filter="cia_aberta", doc_type_filter=DOC_TYPE, buyback_receipt=receipt, buyback_archive=archive))

    run(receipt_for(a), _Response(200, pack(a)))
    checked = release_health(db)["last_checked_at"]
    run(receipt_for(a), _Response(304))
    assert requests == [None, {"If-None-Match": '"v1"'}]
    assert [row[3:] for row in audit_log()] == [("ok", 53), ("skipped", 0)]
    assert counts(db) == (1, 9, 13, 31)
    # An unchanged answer is a check of its own. No other dataset refreshes it.
    assert release_health(db)["last_checked_at"] > checked
    # An earlier 304 on the same ingestor says nothing about a later failed request.
    ingestor = CVMIngestor(client=db)
    selection = dict(entity_filter="cia_aberta", doc_type_filter=DOC_TYPE, buyback_receipt=receipt_for(a))
    answers.append(_Response(304))
    asyncio.run(ingestor.backfill(**selection))
    answers.append(_Response(404))
    with pytest.raises(ValueError, match="no confirmed release"):
        asyncio.run(ingestor.backfill(**selection))
    # A 304 brings no bytes, so any altered hash or count in the receipt is refused.
    good = receipt_for(a)
    altered = [receipt_for(b), good | {"archive_sha256": "0" * 64}, good | {"programmes": 8},
               good | {"status_as_filed": {}},
               good | {"members": good["members"] | {"quantidade": good["members"]["quantidade"] | {"source_rows": 14}}}]
    for bad in altered:
        with pytest.raises(ValueError, match="no confirmed release"):
            run(bad, _Response(304))
    # A local file replaces what the server sent, so the next run downloads in full.
    first = release_health(db)["release_id"]
    run(receipt_for(b, previous_id=first), archive=pack(b))
    second = release_health(db)["release_id"]
    run(receipt_for(a, previous_id=second), _Response(200, pack(a)))
    assert requests[-1] is None and counts(db)[0] == 3
    # A failed request keeps the accepted state and is an error, not a skip.
    from src.pipeline.cvm_pipeline import CVMSliceError
    with pytest.raises(CVMSliceError):
        run(receipt_for(a), _Response(500))
    assert counts(db)[0] == 3 and audit_log()[-1][3] == "error"
    assert conditional.is_conditional_slice("cia_aberta", DOC_TYPE)


def test_numbers_stay_exact(db):
    # Above 2^53, where a float loses the last share.
    big = 9007199254740993
    load(db, resized(published(), big))
    assert programmes(db)[1956]["authorised_common"] == Decimal(big)
