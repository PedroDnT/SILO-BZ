"""FII tenant sectors and rental contracts, rehearsal only (#1525)."""

import asyncio
import json
import os
import zipfile
from argparse import Namespace
from contextlib import nullcontext
from datetime import date
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts.audit_fii_locacao import audit
from src.parsers.fii_locacao import MEMBERS, evidence, member_name, read
from src.parsers.mapping import FieldMapMismatch
from src.pipeline import run_backfill
from src.pipeline.lease_year import DOC_TYPE, check_receipt, local_target, plan, release_health, revision_years

FIXTURES = Path(__file__).parent / "fixtures" / "fii_locacao"
MIGRATION = Path(__file__).parents[1] / "src/store/migrations/123_fii_locacao.sql"
URL = "postgresql://postgres@127.0.0.1:5432/silo_fii_test"
MALL, OFFICE = "00332266000131", "04141645000103"
Q1, Q2 = date(2025, 3, 31), date(2025, 6, 30)


def published(year=2025) -> dict[str, bytes]:
    return {kind: (FIXTURES / member_name(kind, year)).read_bytes() for kind in MEMBERS}


def pack(members: dict[str, bytes], year=2025, **extra) -> bytes:
    out = BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for kind, payload in members.items():
            archive.writestr(member_name(kind, year), payload)
        for name, payload in extra.items():
            archive.writestr(name, payload)
    return out.getvalue()


def parse(members, year=2025):
    with zipfile.ZipFile(BytesIO(pack(members, year))) as archive:
        return read(archive, year)


def swap(members, kind, old: str, new: str, count=-1) -> dict[str, bytes]:
    """An edited copy. Never presented as published evidence."""
    old, new = old.encode("latin-1"), new.encode("latin-1")
    assert old in members[kind]
    return members | {kind: members[kind].replace(old, new, count)}


def version(members, prefix: str, to: int) -> dict[str, bytes]:
    for kind in MEMBERS:
        members = swap(members, kind, f"{prefix};1;", f"{prefix};{to};")
    return members


def without(members, kind, prefix: str) -> dict[str, bytes]:
    lines = members[kind].splitlines(keepends=True)
    kept = [line for line in lines if not line.startswith(prefix.encode())]
    assert len(kept) < len(lines)
    return members | {kind: b"".join(kept)}


# ---- FII-01: exactly two members, any structural fault stops the load


def test_published_rows_are_kept_with_their_multiplicity():
    parsed = parse(published())
    assert not parsed.rejects
    office = parsed.filings[OFFICE, Q1]
    assert (office.versao, len(office.rows["inquilino"]), len(office.rows["contrato"])) == (1, 17, 2)
    # Two identical published lines are two reported lines.
    hashes = [row["row_hash"] for row in parsed.filings["06175262000173", Q1].rows["inquilino"]]
    assert (len(hashes), len(set(hashes))) == (8, 5)
    assert office.rows["inquilino"][1]["pr_receitas_fii"] == Decimal("0.029912")


def test_member_is_exact_for_the_archive_year_and_other_members_are_not_read():
    good = published()
    with zipfile.ZipFile(BytesIO(pack(good, **{"inf_trimestral_fii_imovel_2025.csv": b"not a CSV"}))) as z:
        assert len(read(z, 2025).filings) == 5
        with pytest.raises(ValueError, match="_2024.csv"):
            read(z, 2024)
    for kind in MEMBERS:
        with zipfile.ZipFile(BytesIO(pack({k: v for k, v in good.items() if k != kind}))) as z:
            with pytest.raises(ValueError, match=member_name(kind, 2025)):
                read(z, 2025)
    with zipfile.ZipFile(BytesIO(pack(good, **{"x/" + member_name("contrato", 2025): b""}))) as z:
        with pytest.raises(ValueError):
            read(z, 2025)
    with pytest.raises(ValueError, match="2019"):
        read(None, 2018)


@pytest.mark.parametrize("edit", [
    lambda b: b.replace(b"Setor_Atuacao", b"Setor"),
    lambda b: b.replace(b"Percentual_Receitas_FII", b"Percentual_Receitas_FII;Novo", 1),
    lambda b: b.replace(b"Setor_Atuacao", b"Nome_Imovel"),
    lambda b: b.replace(b";0.199506", b"", 1),
    lambda b: b.rstrip(b"\r\n"),
    lambda b: b[:len(b) // 2],
    lambda b: b.splitlines(keepends=True)[0],
    lambda b: b"",
], ids=["renamed", "added", "duplicate", "width", "no-line-end", "truncated", "header-only", "empty"])
def test_malformed_member_raises(edit):
    good = published()
    with pytest.raises((ValueError, FieldMapMismatch)):
        parse(good | {"inquilino": edit(good["inquilino"])})


@pytest.mark.parametrize("value", ["00.332.266/0001-32", "00.332.266/0001-3", "332266000131", "X00332266000131", ""])
def test_malformed_fund_is_counted_before_any_digit_is_stripped(value):
    parsed = parse(swap(published(), "contrato", "00.332.266/0001-31;2025-03-31", f"{value};2025-03-31"))
    assert parsed.unattributed == 1
    assert [r.reason for r in parsed.rejects] == ["invalid_fund_identifier"]
    # The report names the reason and never the malformed text.
    assert value == "" or value not in json.dumps(evidence(parsed, "0" * 64))


@pytest.mark.parametrize("old,new,reason", [
    ("2025-03-31;1;Via", "2025-03-31;;Via", "missing_or_malformed_version"),
    ("2025-03-31;1;Via", "2025-03-31;1.5;Via", "missing_or_malformed_version"),
    (";0.199506", ";0,199506", "malformed_percentage"),
    (";0.199506", ";NaN", "malformed_percentage"),
])
def test_one_bad_row_holds_back_the_whole_filing(old, new, reason):
    parsed = parse(swap(published(), "inquilino", old, new, 1))
    assert (MALL, Q1) not in parsed.filings and (MALL, Q2) in parsed.filings
    assert not parsed.unattributed
    # Both members of that filing are held, with the cause on the row that has it.
    assert {r.kind for r in parsed.rejects} == set(MEMBERS) and len(parsed.rejects) == 3
    assert {r.reason for r in parsed.rejects} == {reason, "held_with_filing"}


def test_members_that_disagree_on_the_version_are_held():
    parsed = parse(swap(published(), "contrato", "2025-03-31;1;Via", "2025-03-31;2;Via"))
    assert {r.reason for r in parsed.rejects} == {"conflicting_versions"}
    assert (MALL, Q1) not in parsed.filings


def test_reference_year_comes_from_the_row_not_from_the_file_name():
    parsed = parse(swap(published(), "contrato", "00.332.266/0001-31;2025-03-31", "00.332.266/0001-31;2024-12-31"))
    # The filing that lost this row is unknown, so the row belongs to none.
    assert [(r.reason, r.data_referencia) for r in parsed.rejects] == [("reference_outside_archive_year", None)]
    assert parsed.unattributed == 1


def test_fund_to_class_header_change_is_not_a_revision():
    old = parse(published(2019), 2019).filings[MALL, date(2019, 3, 31)]
    renamed = {k: v.replace(b"CNPJ_Fundo;", b"CNPJ_Fundo_Classe;") for k, v in published(2019).items()}
    assert parse(renamed, 2019).filings[MALL, date(2019, 3, 31)].content_sha256 == old.content_sha256


def test_scientific_notation_and_blank_percentage():
    members = swap(published(), "inquilino", ";0.199506", ";5E-05")
    members = swap(members, "inquilino", ";0.780266", ";")
    rows = parse(members).filings[MALL, Q1].rows["inquilino"]
    assert [row["pr_receitas_fii"] for row in rows] == [Decimal("0.00005"), None]


# ---- FII-06: selector, isolation, late revisions


def test_receipt_reports_aggregates_per_reference_date(tmp_path):
    path = tmp_path / "2025.zip"
    path.write_bytes(pack(published()))
    receipt = audit(path, 2025)
    assert receipt["archive_sha256"] == sha256(path.read_bytes()).hexdigest()
    assert receipt["members"]["inquilino"]["rows_by_reference_date"] == {"2025-03-31": 27, "2025-06-30": 6}
    assert "Via Parque" not in json.dumps(receipt)
    assert check_receipt(receipt, 2025) is receipt
    for bad in ({}, None, receipt | {"archive_year": 2024}, receipt | {"unattributed_rows": 1},
                receipt | {"parser_version": 0}, receipt | {"previous_id": -1}, receipt | {"archive_sha256": "x"}):
        with pytest.raises(ValueError, match="reviewed"):
            check_receipt(bad, 2025)


def args(**changes):
    return Namespace(**({"entity": "fii", "doc_type": DOC_TYPE, "cvm_only": True, "start_year": 2025,
                         "end_year": 2025, "months": None, "fii_receipt": None, "fii_archive": None} | changes))


@pytest.mark.parametrize("change", [
    {"entity": "fi"}, {"cvm_only": False}, {"end_year": 2026}, {"start_year": 2018, "end_year": 2018},
    {"months": "2025-03"}, {"include_b3": True}, {"blc5_receipt": "{}"}, {"fii_receipt": None},
])
def test_selector_accepts_one_reviewed_year_only(monkeypatch, tmp_path, change):
    path = tmp_path / "2025.zip"
    path.write_bytes(pack(published()))
    receipt = json.dumps(audit(path, 2025))
    for key in ("PGHOSTADDR", "PGSERVICE"):
        monkeypatch.delenv(key, raising=False)
    assert plan(args(fii_receipt=receipt), URL)[0] == 2025
    constructor = Mock()
    monkeypatch.setattr(run_backfill, "CVMIngestor", constructor)
    monkeypatch.setenv("POSTGRES_URL", URL)
    with pytest.raises(SystemExit):
        asyncio.run(run_backfill.main(args(**({"fii_receipt": receipt} | change))))
    constructor.assert_not_called()


@pytest.mark.parametrize("target", [
    "postgresql://postgres@db.example.com/silo_fii_test", "postgresql://postgres@127.0.0.1/postgres",
    "postgresql://postgres@127.0.0.1/silo_blc5_test", URL + "?host=db.example.com",
])
def test_only_the_disposable_database_is_a_target(monkeypatch, target):
    for key in ("PGHOSTADDR", "PGSERVICE"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValueError, match="FII rental"):
        local_target(target)


def test_pooled_connection_is_checked_before_audit_and_storage(monkeypatch):
    from src.pipeline.cvm_pipeline import CVMIngestor
    from src.store.fii_locacao import store_release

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
        asyncio.run(ingestor.ingest_fii_locacao(2025, {}, b""))
    ingestor._audited.assert_not_called()
    with pytest.raises(ValueError, match="loopback"):
        store_release(client, SimpleNamespace(year=2025), "", "")
    cur.execute.assert_not_called()


def test_archive_must_match_the_reviewed_receipt(tmp_path, monkeypatch):
    from src.pipeline.ingest_fii import ingest_fii_locacao

    store = Mock()
    monkeypatch.setattr("src.store.fii_locacao.store_release", store)
    data = pack(published())
    (tmp_path / "a.zip").write_bytes(data)
    receipt = audit(tmp_path / "a.zip", 2025)
    other = pack(version(published(), "00.332.266/0001-31;2025-06-30", 2))
    with pytest.raises(ValueError, match="reviewed receipt"):
        ingest_fii_locacao(None, other, 2025, receipt, "url")
    store.assert_not_called()


def test_default_backfill_and_daily_run_never_reach_the_rehearsal():
    root = Path(__file__).parents[1]
    assert DOC_TYPE not in (root / "src/pipeline/run_daily.py").read_text()
    for workflow in (root / ".github/workflows").glob("*.yml"):
        assert DOC_TYPE not in workflow.read_text(), workflow.name
    from src.pipeline.cvm_pipeline import CVMIngestor

    client = Mock()
    for unasked in ({"doc_type_filter": DOC_TYPE}, {"doc_type_filter": DOC_TYPE, "entity_filter": "fi"},
                    {"entity_filter": "fii", "fii_receipt": {}}):
        with pytest.raises(ValueError, match="FII rental"):
            asyncio.run(CVMIngestor(client=client).backfill(2025, 2025, **unasked))
    client.cursor.assert_not_called()


def test_revision_probe_covers_years_the_source_still_rewrites():
    # The March rule only keeps last year open until March. An amendment to a
    # 2023 filing that arrives in December 2026 is still inside this window.
    assert revision_years(date(2026, 12, 29)) == [2026, 2025, 2024, 2023, 2022]
    assert revision_years(date(2027, 1, 2)) == [2027, 2026, 2025, 2024, 2023]
    assert revision_years(date(2020, 6, 1)) == [2020, 2019]


def test_migration_is_in_the_schema_snapshot_and_grants_nothing():
    text = MIGRATION.read_text()
    assert text.strip() in MIGRATION.parents[1].joinpath("schema.sql").read_text()
    assert "GRANT " not in text and "cvm_fii_imovel" not in text
    assert text.count("CREATE TABLE IF NOT EXISTS") == 6


# ---- Disposable PostgreSQL: storage and readers


@pytest.fixture
def db():
    from src.store.pg_client import _PgClient

    url = os.getenv("SILO_TEST_FII_DATABASE_URL")
    if not url:
        pytest.skip("requires disposable local SILO_TEST_FII_DATABASE_URL with migration 123 and the analytical files")
    local_target(url)
    client = _PgClient(url)
    try:
        execute(client, "TRUNCATE cvm_fii_locacao_release, cvm_fii_imovel CASCADE")
        yield client
        execute(client, "TRUNCATE cvm_fii_locacao_release, cvm_fii_imovel CASCADE")
    finally:
        client.closeall()


def execute(db, sql, params=()):
    with db.cursor() as cur, cur.connection:
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else None


def one(db, sql, params=()):
    return execute(db, sql, params)[0]


def load(db, members, previous_id=0, year=2025) -> int:
    """Through the reviewed-receipt path. Returns the current release id."""
    from src.pipeline.ingest_fii import ingest_fii_locacao

    data = pack(members, year)
    receipt = evidence(parse(members, year), sha256(data).hexdigest()) | {"previous_id": previous_id}
    ingest_fii_locacao(db, data, year, receipt, "https://example.com/archive.zip")
    return one(db, "SELECT max(id) FROM cvm_fii_locacao_release WHERE archive_year = %s", (year,))[0]


def summary(db, cnpj=MALL, as_of=None):
    with db.cursor() as cur:
        cur.execute("SELECT * FROM fii_rental_summary(%s, NULL, NULL, %s)", (cnpj, as_of))
        names = [c.name for c in cur.description]
        return {row[0]: dict(zip(names, row)) for row in cur.fetchall()}


def counts(db):
    return one(db, """SELECT (SELECT count(*) FROM cvm_fii_locacao_release), (SELECT count(*) FROM cvm_fii_locacao_filing),
                             (SELECT count(*) FROM cvm_fii_inquilino_setor), (SELECT count(*) FROM cvm_fii_contrato_locacao)""")


LINKS = ("tenant_rows_unique", "tenant_rows_ambiguous", "tenant_rows_unmatched", "tenant_share_unique",
         "contract_rows_unique", "contract_rows_ambiguous", "contract_rows_unmatched")
MALL_Q2 = "00.332.266/0001-31;2025-06-30"


def test_replay_correction_withdrawal_and_return(db):
    """FII-04: v1, identical replay, v2 without its contract, then v1 again."""
    v1 = published()
    first = load(db, v1)
    assert counts(db) == (1, 5, 33, 12)
    assert load(db, v1) == first and counts(db) == (1, 5, 33, 12)
    before = one(db, "SELECT clock_timestamp()")[0]
    v2 = without(version(v1, MALL_Q2, 2), "contrato", MALL_Q2)
    second = load(db, v2, first)
    # Only the changed filing is written again.
    assert counts(db) == (2, 6, 35, 12)
    assert (summary(db)[Q2]["version"], summary(db)[Q2]["contract_rows"]) == (2, 0)
    assert summary(db)[Q1]["contract_rows"] == 1
    # The cutoff before the revision still sees the first version.
    assert (summary(db, as_of=before)[Q2]["version"], summary(db, as_of=before)[Q2]["contract_rows"]) == (1, 1)
    # A -> B -> A is a third state, not the first one with a new date.
    third = load(db, v1, second)
    assert third > second > first and counts(db) == (3, 7, 37, 13)
    observed = [s[Q2]["first_observed_at"] for s in (summary(db, as_of=before), summary(db))]
    assert observed[0] < before < observed[1]
    assert summary(db, as_of="2020-01-01") == {}
    assert release_health(db, 2025) == {
        "status": "ok", "release_id": third, "first_observed_at": observed[1], "filings": 5, "held_filings": 0,
        "rows": {"inquilino": 33, "contrato": 12}, "first_reference_date": Q1}
    assert release_health(db, 2024) == {"status": "unloaded"}


def test_incomplete_release_never_displaces_the_accepted_version(db):
    v1 = published()
    first = load(db, v1)
    kept = counts(db), summary(db)
    refused = [
        ("lost rows", without(v1, "contrato", MALL_Q2)),
        ("lost rows", without(v1, "inquilino", f"{MALL_Q2};1;Via Parque Shopping;Serv")),
        ("misses 1 previously", without(without(v1, "contrato", MALL_Q2), "inquilino", MALL_Q2)),
        # A revision with one misdated row is not a complete revision.
        ("without a usable fund", swap(version(v1, MALL_Q2, 2), "inquilino", f"{MALL_Q2};2;Via Parque Shopping;Serv",
                                       "00.332.266/0001-31;2024-06-30;2;Via Parque Shopping;Serv")),
        ("without a usable fund", swap(v1, "contrato", "00.332.266/0001-31;2025-03-31", "123;2025-03-31")),
    ]
    for message, members in refused:
        with pytest.raises(ValueError, match=message):
            load(db, members, first)
        assert (counts(db), summary(db)) == kept
    # A v2 with no version on one row is recorded as held. v1 stays current.
    late = swap(version(v1, MALL_Q2, 2), "inquilino", f"{MALL_Q2};2;", f"{MALL_Q2};;", 1)
    second = load(db, late, first)
    assert summary(db)[Q2]["version"] == 1
    assert execute(db, """SELECT kind, reason, count(*)::int FROM cvm_fii_locacao_reject WHERE release_id = %s
                          GROUP BY 1, 2 ORDER BY 1, 2""", (second,)) == [
        ("contrato", "held_with_filing", 1), ("inquilino", "held_with_filing", 1),
        ("inquilino", "missing_or_malformed_version", 1)]
    assert release_health(db, 2025)["held_filings"] == 1
    # The complete v2 that arrives later is accepted.
    load(db, version(v1, MALL_Q2, 2), second)
    assert summary(db)[Q2]["version"] == 2


def test_differences_that_cancel_out_between_filings_are_found(db):
    v1 = published()
    load(db, v1)
    # One filing loses a tenant line and another gains one. The member total is the same.
    execute(db, """DELETE FROM cvm_fii_inquilino_setor WHERE cnpj = %s AND data_referencia = %s
                   AND setor_atuacao = 'Serviço'""", (MALL, Q1))
    execute(db, """INSERT INTO cvm_fii_inquilino_setor (filing_id, cnpj, data_referencia, versao, source_record, row_hash)
                   SELECT id, cnpj, data_referencia, versao, 9999, repeat('0', 64) FROM cvm_fii_locacao_filing
                   WHERE cnpj = %s""", (OFFICE,))
    assert counts(db) == (1, 5, 33, 12)
    with pytest.raises(ValueError, match="cvm_fii_inquilino_setor"):
        release_health(db, 2025)
    with pytest.raises(ValueError, match="cvm_fii_inquilino_setor"):
        load(db, v1)


def test_stale_predecessor_and_failure_before_commit_roll_back(db, monkeypatch):
    import src.store.fii_locacao as store

    v1 = published()
    v2 = version(v1, MALL_Q2, 2)
    first = load(db, v1)
    with pytest.raises(ValueError, match="stale predecessor"):
        load(db, v2)
    reconcile = store._reconcile
    monkeypatch.setattr(store, "_reconcile", Mock(side_effect=RuntimeError("lost connection")))
    with pytest.raises(RuntimeError):
        load(db, v2, first)
    assert counts(db) == (1, 5, 33, 12) and summary(db)[Q2]["version"] == 1
    monkeypatch.setattr(store, "_reconcile", reconcile)
    load(db, v2, first)
    assert summary(db)[Q2]["version"] == 2


def test_two_loaders_cannot_both_follow_the_same_release(db):
    from threading import Barrier, Thread

    v1 = published()
    first = load(db, v1)
    start, errors = Barrier(2), []

    def race(to):
        start.wait()
        try:
            load(db, version(v1, MALL_Q2, to), first)
        except ValueError as exc:
            errors.append(str(exc))

    threads = [Thread(target=race, args=(to,)) for to in (2, 3)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert len(errors) == 1 and "stale predecessor" in errors[0]
    assert counts(db)[0] == 2


def test_year_rollover_keeps_archives_independent(db):
    load(db, published())
    load(db, published(2019), year=2019)
    assert list(summary(db)) == [date(2019, 3, 31), Q1, Q2]
    assert release_health(db, 2019)["filings"] == 1 and release_health(db, 2025)["filings"] == 5
    # A fourth quarter has its own reference date in the same archive.
    q4 = date(2025, 12, 31)
    members = {
        kind: payload + b"".join(line.replace(b"2025-06-30", b"2025-12-31")
                                 for line in payload.splitlines(keepends=True) if b"2025-06-30" in line)
        for kind, payload in published().items()
    }
    load(db, members, one(db, "SELECT max(id) FROM cvm_fii_locacao_release WHERE archive_year = 2025")[0])
    assert q4 in summary(db) and summary(db)[q4]["first_observed_at"].date() != q4


def register(db):
    """The fixture's property register, through the existing loader."""
    from src.pipeline.ingest_fii import ingest_fii_imovel

    text = (FIXTURES / "inf_trimestral_fii_imovel_2025.csv").read_text("latin-1")
    lines = [line.split(";") for line in text.splitlines()]
    ingest_fii_imovel(db, [dict(zip(lines[0], cells, strict=True)) for cells in lines[1:]], 2025)


def test_two_sectors_and_three_contracts_do_not_multiply(db):
    """FII-03."""
    line = f"{MALL_Q2};1;Via Parque Shopping;"
    members = published()
    members["contrato"] += "".join(f"{line}{text}\r\n" for text in ("Contrato B", "Não se aplica")).encode("latin-1")
    load(db, members)
    register(db)
    row = summary(db)[Q2]
    assert (row["tenant_rows"], row["sectors"], row["contract_rows"], row["contract_rows_with_text"]) == (2, 2, 3, 2)
    assert (row["tenant_rows_unique"], row["contract_rows_unique"]) == (2, 3)
    assert row["weight_status"] == "reported" and row["reported_fund_revenue_share"] == Decimal("0.981196")
    assert row["unreported_share"] == Decimal("0.018804")
    assert (row["top_sector"], row["top_sector_share"]) == ("Comércio", Decimal("0.716064"))


def test_same_name_units_stay_ambiguous_and_keep_their_reason(db):
    """FII-02, FII-07: 16 units share one name and address. None is joined."""
    load(db, published())
    register(db)
    row = summary(db, OFFICE)[Q1]
    assert (row["tenant_rows_unique"], row["tenant_rows_ambiguous"], row["tenant_rows_unmatched"]) == (1, 16, 0)
    assert (row["contract_rows_unique"], row["contract_rows_unmatched"]) == (0, 2)
    links = execute(db, """SELECT member, link_status, link_reason, filed_rows::int, vacancy
                           FROM fii_rental_properties(%s, NULL, NULL)""", (OFFICE,))
    assert ("tenants", "ambiguous", "name_repeats_in_register", 16, None) in links
    assert ("tenants", "unique", None, 1, Decimal("0")) in links
    assert sum(link[1:3] == ("unmatched", "name_not_in_register") for link in links) == 2
    # The register has no observation history, so a cutoff links nothing.
    cutoff = one(db, "SELECT clock_timestamp()")[0]
    assert {row[name] for name in LINKS} == {0, 1, 2, 16, Decimal("0")}
    assert {summary(db, OFFICE, cutoff)[Q1][name] for name in LINKS} == {None}
    assert {r[0] for r in execute(db, "SELECT link_reason FROM fii_rental_properties(%s, NULL, NULL, %s)",
                                  (OFFICE, cutoff))} == {"register_has_no_observation_history"}


def test_without_a_register_for_the_version_the_links_are_unknown(db):
    """No register to compare with is not a measured zero."""
    load(db, published())
    register(db)
    known = summary(db)[Q1]
    assert (known["tenant_rows_unique"], known["tenant_share_unique"]) == (2, Decimal("0.979772"))
    execute(db, "DELETE FROM cvm_fii_imovel WHERE cnpj = %s AND data_referencia = %s", (MALL, Q1))
    rows = summary(db)
    assert {rows[Q1][name] for name in LINKS} == {None} and rows[Q2]["tenant_rows_unique"] == 2
    # The filing's own measures do not depend on the register.
    assert {k: v for k, v in rows[Q1].items() if k not in LINKS} == {k: v for k, v in known.items() if k not in LINKS}
    assert set(execute(db, "SELECT link_status, link_reason FROM fii_rental_properties(%s, %s, %s)", (MALL, Q1, Q1))) == {
        ("unresolved", "register_version_absent")}


def test_a_property_with_a_missing_share_has_no_partial_total(db):
    load(db, swap(published(), "inquilino", ";0.199506", ";"))
    assert execute(db, """SELECT filed_rows::int, reported_fund_revenue_share FROM fii_rental_properties(%s, %s, %s)
                          WHERE member = 'tenants'""", (MALL, Q1, Q1)) == [(2, None)]


def test_content_hash_is_not_a_property_identity(db):
    """The register needs a content hash to keep same-name units (302 collisions, 2020 to 2026)."""
    load(db, published())
    register(db)
    assert one(db, """SELECT count(*), count(DISTINCT row_hash), count(DISTINCT (nome_imovel, endereco))
                      FROM cvm_fii_imovel WHERE cnpj = %s AND data_referencia = %s""", (OFFICE, Q1)) == (17, 17, 2)
    # Identical tenant lines share a hash. They are still separate source lines.
    assert one(db, """SELECT count(*), count(DISTINCT row_hash) FROM cvm_fii_inquilino_setor
                      WHERE cnpj = '06175262000173'""") == (8, 5)


@pytest.mark.parametrize("edits,status,total", [
    ([], "reported", "0.979772"),
    ([(";0.199506", ";"), ], "missing", "0.780266"),
    ([(";0.199506", ";0"), (";0.780266", ";0")], "all_zero", "0"),
    ([(";0.199506", ";0.5")], "inconsistent", "1.280266"),
    ([(";0.199506", ";-0.1")], "inconsistent", "0.680266"),
    ([(";0.199506", ";0.219735")], "reported", "1.000001"),
])
def test_shares_are_never_forced_to_one_hundred_percent(db, edits, status, total):
    """FII-05."""
    members = published()
    for old, new in edits:
        members = swap(members, "inquilino", old, new)
    load(db, members)
    row = summary(db)[Q1]
    assert (row["weight_status"], row["reported_fund_revenue_share"]) == (status, Decimal(total))
    if status == "reported":
        assert row["unreported_share"] == max(1 - Decimal(total), 0)
        assert row["top_sector_share"] == Decimal("0.780266")
    else:
        assert (row["unreported_share"], row["top_sector"], row["top_sector_share"]) == (None, None, None)


def test_published_total_above_one_is_flagged_and_template_labels_are_not_sectors(db):
    members = swap(published(), "inquilino", "Via Parque Shopping;Serviço;0.203625", "Via Parque Shopping;Setor1;0.203625")
    load(db, members)
    assert summary(db, "09006914000134")[Q2]["weight_status"] == "inconsistent"
    assert summary(db, "09006914000134")[Q2]["contract_rows_with_text"] == 0
    assert summary(db, "06175262000173")[Q1]["weight_status"] == "all_zero"
    row = summary(db)[Q1]
    assert (row["sectors"], row["tenant_rows_without_sector"]) == (1, 1)
    assert row["share_without_sector"] == Decimal("0.199506")


@pytest.mark.parametrize("text,blank", [
    ("Setor1", True), ("SETORN", True), ("Setor 12", True), ("-", True), ("", True), (None, True), ("N/A", True),
    ("n.a.", True), ("Não se aplica.", True), ("Sem informações apresentadas", True), ("0", True),
    ("Setor1: Tecnologia", False), ("TI", False), ("Vago", False), ("Tecnologia da Informação", False),
])
def test_template_text(db, text, blank):
    assert one(db, "SELECT fii_rental_is_blank(%s)", (text,)) == (blank,)


def test_readers_refuse_a_long_page_and_every_client_role(db):
    line = f"{MALL_Q2};1;Unidade %d;Setor %d - loja;0;0\r\n"
    members = published()
    members["inquilino"] += "".join(line % (i, i) for i in range(1001)).encode("latin-1")
    load(db, members)
    import psycopg2

    for reader in ("properties", "sectors"):
        with pytest.raises(psycopg2.Error) as exc:
            execute(db, f"SELECT * FROM fii_rental_{reader}(%s, NULL, NULL)", (MALL,))
        assert exc.value.pgcode == "22023"
    # One row per filing. A large filing does not refuse the summary.
    assert summary(db)[Q2]["tenant_rows"] == 1003
    leaks = execute(db, """
        SELECT r.rolname, o.name FROM pg_roles r CROSS JOIN (
            SELECT c.oid::regclass::text AS name, c.oid, 't' AS kind FROM pg_class c
            WHERE c.relname ~ '^cvm_fii_(locacao_|inquilino_setor$|contrato_locacao$)' AND c.relkind = 'r'
            UNION ALL SELECT p.oid::regprocedure::text, p.oid, 'f' FROM pg_proc p WHERE p.proname LIKE 'fii\\_rental\\_%%'
        ) o WHERE r.rolname IN ('anon', 'authenticated', 'silo_api', 'api_gateway')
          AND CASE o.kind WHEN 't' THEN has_table_privilege(r.oid, o.oid, 'SELECT')
                          ELSE has_function_privilege(r.oid, o.oid, 'EXECUTE') END""")
    assert leaks == []
    assert one(db, """SELECT count(*) FROM pg_class WHERE relrowsecurity
                      AND relname ~ '^cvm_fii_(locacao_|inquilino_setor$|contrato_locacao$)' AND relkind = 'r'""") == (6,)


def test_isolated_cli_writes_one_audit_row_and_no_other_table(db, tmp_path, monkeypatch):
    path = tmp_path / "2025.zip"
    path.write_bytes(pack(published(), **{"inf_trimestral_fii_imovel_2025.csv": b"not a CSV"}))
    register(db)
    url = os.environ["SILO_TEST_FII_DATABASE_URL"]
    monkeypatch.setenv("POSTGRES_URL", url)
    start, = one(db, "SELECT coalesce(max(id), 0) FROM cvm_ingest_log")
    others = """SELECT (SELECT count(*) FROM cvm_fii_imovel), (SELECT count(*) FROM cvm_fii_periodic),
                       (SELECT count(*) FROM cvm_fii_mensal), (SELECT md5(string_agg(t::text, ',' ORDER BY id))
                        FROM cvm_fii_imovel t)"""
    before = one(db, others)
    try:
        asyncio.run(run_backfill.main(args(fii_receipt=json.dumps(audit(path, 2025)), fii_archive=str(path))))
        assert execute(db, "SELECT entity, doc_type, period_year, status, rows_upserted FROM cvm_ingest_log WHERE id > %s",
                       (start,)) == [("fii", DOC_TYPE, 2025, "ok", 45)]
        assert one(db, others) == before and counts(db) == (1, 5, 33, 12)
    finally:
        execute(db, "DELETE FROM cvm_ingest_log WHERE id > %s AND doc_type = %s", (start, DOC_TYPE))
