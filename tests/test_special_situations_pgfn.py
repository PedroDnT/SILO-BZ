"""Offline checks for exact fiscal scopes and certificate party versions."""

from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from src.fetchers.pgfn import archive_url
from src.parsers.credit_entities import party_edges
from src.parsers.pgfn import parse_archive, watchlist_roots
from src.pipeline import ingest_log, ingest_pgfn

HEADER = (
    "CPF_CNPJ;TIPO_PESSOA;TIPO_DEVEDOR;NUMERO_INSCRICAO;"
    "TIPO_SITUACAO_INSCRICAO;DATA_INSCRICAO;VALOR_CONSOLIDADO\n"
)
CORPORATE = "14.739.378/0001-16;Pessoa jurídica;Principal;"
ROOT = "14739378"
OTHER_ROOT = "17960852"


def archive(tmp_path, rows, *, missing=None):
    path = tmp_path / "pgfn.zip"
    with ZipFile(path, "w") as file:
        for shard in range(1, 7):
            if shard == missing:
                continue
            content = HEADER + (rows if shard == 1 else "")
            file.writestr(f"arquivo_lai_FGTS_{shard}_202609.csv", content.encode("latin-1"))
    return path


def parse(path):
    return parse_archive(
        path, {ROOT, OTHER_ROOT}, system="fgts", year=2026, quarter=3,
        url="https://dadosabertos.pgfn.gov.br/2026_trimestre_03/Dados_abertos_FGTS.zip", sha256="a" * 64,
    )


def test_complete_scope_keeps_exact_irregular_principals(tmp_path):
    path = archive(
        tmp_path,
        CORPORATE + "FGONE;Em cobrança;21/07/2026;362401.22\n"
        + CORPORATE + "FGTWO;Garantia;22/07/2026;1000.25\n",
    )
    rows, stats = parse(path)
    principal, zero = rows
    assert principal["cnpj_root"] == ROOT
    assert principal["reference_month"] == date(2026, 9, 1)
    assert principal["amount_brl"] == Decimal("362401.22")
    assert principal["inscription_count"] == 1
    assert principal["raw"]["inscriptions"][0]["raw"]["NUMERO_INSCRICAO"] == "FGONE"
    assert zero["cnpj_root"] == OTHER_ROOT and zero["amount_brl"] == 0
    assert stats["source_rows"] == 2


def test_missing_geography_blocks_even_in_scope_zeros(tmp_path):
    path = archive(tmp_path, CORPORATE + "FGONE;Em cobrança;21/07/2026;362401.22\n", missing=6)
    with pytest.raises(ValueError, match="missing geography shards"):
        parse(path)


def test_invalid_or_conflicting_scoped_records_withhold_root(tmp_path):
    path = archive(
        tmp_path,
        CORPORATE + "FGONE;Em cobrança;21/07/2026;362401.22\n"
        + CORPORATE + "FGONE;Em cobrança;21/07/2026;362402.22\n"
        + CORPORATE + "FGTWO;Em cobrança;31/02/2026;1000.25\n",
    )
    rows, stats = parse(path)
    assert [row["cnpj_root"] for row in rows] == [OTHER_ROOT]
    assert stats["conflicting_scoped"] == stats["incomplete_roots"] == stats["invalid_scoped"] == 1


@pytest.mark.parametrize("identity", ["14.739.378/0001-1", "1473937800011"])
def test_truncated_identity_withholds_its_watched_root(tmp_path, identity):
    path = archive(tmp_path, f"{identity};Pessoa jurídica;Principal;FGONE;Em cobrança;21/07/2026;10\n")
    rows, stats = parse(path)
    assert [row["cnpj_root"] for row in rows] == [OTHER_ROOT]
    assert stats["incomplete_roots"] == stats["invalid_scoped"] == 1


def test_unidentifiable_corporate_principal_withholds_scope(tmp_path):
    path = archive(tmp_path, "14.739.;Pessoa jurídica;Principal;FGONE;Em cobrança;21/07/2026;10\n")
    rows, stats = parse(path)
    assert rows == []
    assert stats["invalid_scoped"] == 1
    assert stats["incomplete_roots"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(("identity", "withheld", "complete"), [
    ("14.739.", [ROOT, OTHER_ROOT], []),
    ("14.739.378/0001-1", [ROOT], [OTHER_ROOT]),
])
async def test_archive_rescan_only_withholds_incomplete_scoped_roots(tmp_path, monkeypatch, identity, withheld, complete):
    path = archive(tmp_path, f"{identity};Pessoa jurídica;Principal;FGONE;Em cobrança;21/07/2026;10\n")
    url = "https://example.invalid/reissue.zip"
    digest = "b" * 64
    client, cursor = Mock(), Mock()
    write_log = Mock()
    write_scoped = Mock(side_effect=lambda _cur, _table, rows, _key: len(rows))

    @contextmanager
    def download(*_args):
        yield path, url, digest

    @contextmanager
    def transaction(store):
        assert store is client
        yield cursor

    monkeypatch.setattr(ingest_pgfn, "download_archive", download)
    monkeypatch.setattr(ingest_pgfn, "transaction", transaction)
    monkeypatch.setattr(ingest_pgfn, "execute_upsert", write_scoped)
    monkeypatch.setattr(ingest_log, "upsert_rows", write_log)

    with pytest.raises(ingest_log.PartialIngestError, match=f"{len(withheld)} scoped roots withheld"):
        await ingest_pgfn.ingest(client, 2026, 3, "fgts", {ROOT, OTHER_ROOT})

    write_scoped.assert_any_call(cursor, "pgfn_archive_editions", [{
        "system": "fgts", "release_year": 2026, "release_quarter": 3, "archive_sha256": digest,
        "source_url": url, "source_rows": 1,
    }], "system,release_year,release_quarter,archive_sha256")
    assert cursor.execute.call_args.args[1] == ("fgts", 2026, 3, digest, withheld)
    observations = write_scoped.call_args.args[2]
    assert [observation["cnpj_root"] for observation in observations] == complete
    assert all(observation["is_complete"] for observation in observations)
    assert write_log.call_args.args[2][0]["rows_upserted"] == len(complete)


def test_current_listing_resolves_exact_sida_filename():
    html = '<a href="Dados_abertos_Sistema_SIDA.zip">data</a>'
    assert archive_url(2026, 3, "sida", html).endswith("/Dados_abertos_Sistema_SIDA.zip")
    with pytest.raises(ValueError, match="expected one published ZIP"):
        archive_url(2026, 3, "sida", '<a href="https://example.org/SIDA.zip">data</a>')


def test_root_validation_preserves_known_leading_zero():
    assert watchlist_roots(["00000000", "14.739.378/0001-16"]) == {"00000000", ROOT}
    with pytest.raises(ValueError, match="invalid CNPJ"):
        watchlist_roots(["1473937"])


def test_cvm_role_and_version_are_filed_and_exact():
    first = {
        "CNPJ_Emissora": "60746948000112",
        "CNPJ": "14739378000116",
        "Codigo_Identificacao_Certificado": "BRHBSCCRI452",
        "Data_Referencia": "2026-09-01",
        "Versao": "1",
        "Tipo": "Devedor",
    }
    source = [
        first,
        {**first, "Versao": "2", "CNPJ": "17960852000123", "Tipo": "Cedente"},
        {**first, "Versao": "2", "CNPJ": "0"},
        {**first, "Versao": "3", "Data_Referencia": "2026-10-01"},
    ]
    edges, invalid = party_edges(
        source, instrument_type="cri", source_url="https://dados.cvm.gov.br/example.zip",
        source_member="example.csv", as_of=date(2026, 9, 30),
    )
    assert invalid == 1
    assert [(edge["cnpj_root"], edge["edge_type"], edge["source_version"]) for edge in edges] == [
        (OTHER_ROOT, "underlying_cedente", 2),
    ]
