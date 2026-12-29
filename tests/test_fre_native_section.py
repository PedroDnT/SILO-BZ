"""Synthetic submissions. No real filings or holder identifiers."""
from datetime import date
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest

from src.fetchers.cvm_fetcher import CVMFetcher
from src.fetchers.fre_native import fetch_submission
from src.parsers import fre_native as native
from src.pipeline import fre_recovery
from src.pipeline.cvm_pipeline import CVMIngestor
from src.pipeline.ingest_log import PartialIngestError
from tests.test_cia_fre_governance import _ingest, store  # noqa: F401

CNPJ = "11222333000144"
REF = date(2026, 12, 31)
TODAY = date(2026, 12, 28)
OLD = (CNPJ, 101, 1, REF)
NEW = (CNPJ, 204, 2, REF)
DOC = "fre_titular_valor_mobiliario"
INDEX = "CNPJ_CIA;DT_REFER;VERSAO;ID_DOC;CD_CVM;DT_RECEB\n"
FIRST = f"{CNPJ};{REF};1;101;123456;2026-06-01\n"
LATEST = f"{CNPJ};{REF};2;204;123456;2026-12-20\n"
MEMBER = "CNPJ_Companhia;Data_Referencia;Versao;ID_Documento\n"
ROW = f"{CNPJ};{REF};2;204\n"


def pack(files):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as z:
        for filename, data in files.items():
            z.writestr(filename, data)
    return buffer.getvalue()


def archive(index=FIRST + LATEST, sibling=ROW):
    return pack({"fre_cia_aberta_2026.csv": INDEX + index,
                 "fre_cia_aberta_capital_social_2026.csv": MEMBER + sibling})


def test_unique_newer_edition_requires_publication_and_a_second_member():
    assert native.successors(archive(), [OLD], TODAY) == {
        NEW: ("123456", date(2026, 12, 20))
    }


@pytest.mark.parametrize("index,sibling", [
    (FIRST + LATEST, ""), (FIRST, ROW), (LATEST, ROW),
    (FIRST + LATEST * 2, ROW), (FIRST + LATEST + LATEST.replace("204", "205"), ROW),
    (FIRST + LATEST + LATEST.replace("204", "0204").replace(CNPJ, "00000000000191"), ROW),
    (FIRST + LATEST.replace("12-20", "12-29"), ROW),
    (FIRST + LATEST.replace("12-20", "04-30"), ROW),
    (FIRST + LATEST.replace(CNPJ, "00000000000191"), ROW),
    (FIRST + LATEST.replace("123456", "654321"), ROW),
    (FIRST + LATEST.replace("12-31", "11-30"), ROW),
    (FIRST + LATEST, ROW.replace("204", "205")), (FIRST + LATEST, ROW.strip() + ";bad\n"),
])
def test_index_alone_cannot_clear_a_gap(index, sibling):
    with pytest.raises(ValueError):
        native.successors(archive(index, sibling), [OLD], TODAY)


COUNTS = """<ValoresMobiliarios><ValorMobiliario>2</ValorMobiliario>
<NumeroTitularesPessoaFisica>2.960</NumeroTitularesPessoaFisica>
<NumeroTitularesPessoaJuridica>69</NumeroTitularesPessoaJuridica>
<NumeroTitularesInvestidorInstitucional>0</NumeroTitularesInvestidorInstitucional></ValoresMobiliarios>"""
SECTION = f"<NumTitularesValoresMobiliarios>{COUNTS}</NumTitularesValoresMobiliarios>"
POSITION = "<PosicaoAcionaria><NumeroIdentificadorAcionista>1</NumeroIdentificadorAcionista><DetalhamentoAcoes><QtdAcoesOrdinaria>10</QtdAcoesOrdinaria><QtdAcoesPreferenciais>4</QtdAcoesPreferenciais></DetalhamentoAcoes></PosicaoAcionaria>"


def xml(section=SECTION, positions=POSITION):
    return f"""<XmlFormularioReferencia>
<DadosEmpresa><CnpjEmpresa>{CNPJ}</CnpjEmpresa><CodigoCvm>123456</CodigoCvm></DadosEmpresa>
<Documento><VersaoDocumento>2</VersaoDocumento></Documento>
<DadosFRE><DataReferencia>31/12/2026</DataReferencia><Formulario>
<ControleGrupoEconomico>{positions}</ControleGrupoEconomico>
<CapitalSocialValoresMobiliarios>{section}</CapitalSocialValoresMobiliarios>
</Formulario></DadosFRE></XmlFormularioReferencia>"""


def parse(text, kind=DOC, filename="123456FRE31-12-2026v2.xml"):
    return native.extract_section(pack({filename: text}), kind, NEW, "123456")


def test_holder_counts_come_from_the_filing_in_order_without_a_guessed_security_label():
    rows, digest = parse(xml(SECTION.replace(COUNTS, COUNTS * 2)))
    assert len(digest) == 64 and len(rows) == 2 and rows[0] == rows[1]
    assert rows[0]["ValorMobiliario"] == "2"
    assert rows[0]["NumeroTitularesPessoaFisica"] == "2.960"
    assert rows[0]["NumeroTitularesInvestidorInstitucional"] == "0"


@pytest.mark.parametrize("text", [
    xml().replace(CNPJ, "00000000000191"), xml().replace("123456", "123455"),
    xml().replace("31/12", "30/12"), xml().replace(">2</Versao", ">3</Versao"),
    xml(""), xml(SECTION * 2), xml().replace("2.960", "2.96"),
    xml().replace("69", "N/A"), xml().replace("NumeroTitularesPessoaFisica", "Renamed"),
    xml().replace(COUNTS, COUNTS + "<ValoresMobiliarios/>"),
    '<!DOCTYPE x>' + xml(), "<bad/>",
])
def test_damaged_ambiguous_wrong_or_missing_sections_do_not_become_success(text):
    with pytest.raises(ValueError):
        parse(text)


def test_identity_in_the_filename_also_has_to_match():
    with pytest.raises(ValueError):
        parse(xml(), filename="123456FRE31-12-2026v3.xml")


def test_class_breakdown_can_disappear_only_under_an_explicit_position_section():
    kind = "fre_posicao_acionaria_classe_acao"
    assert parse(xml(), kind)[0] == []
    for bad in ("", "<PosicaoAcionaria/>", POSITION.replace("DetalhamentoAcoes", "Renamed"),
                POSITION.replace("</PosicaoAcionaria>", "<DetalhamentoPorClassesAcoes/></PosicaoAcionaria>")):
        with pytest.raises(ValueError):
            parse(xml(positions=bad), kind)


@pytest.mark.parametrize("field", ["QtdAcoesOrdinaria", "QtdAcoesPreferenciais"])
@pytest.mark.parametrize("bad", ["", " ", "n/a", "4.5", "-2", "2<x/>"])
def test_class_withdrawal_requires_each_position_to_have_valid_share_counts(field, bad):
    kind = "fre_posicao_acionaria_classe_acao"
    amount = "10" if field == "QtdAcoesOrdinaria" else "4"
    element = f"<{field}>{amount}</{field}>"
    broken = POSITION.replace(element, f"<{field}>{bad}</{field}>")
    with pytest.raises(ValueError):
        parse(xml(positions=POSITION + broken), kind)


def test_class_withdrawal_accepts_zero_but_rejects_duplicate_quantities_and_blank_ids():
    kind = "fre_posicao_acionaria_classe_acao"
    assert parse(xml(positions=POSITION.replace(">4<", ">0<")), kind)[0] == []
    duplicate = "<QtdAcoesOrdinaria>10</QtdAcoesOrdinaria>"
    for bad in (POSITION.replace(duplicate, duplicate * 2), POSITION.replace(">1<", ">  <")):
        with pytest.raises(ValueError):
            parse(xml(positions=bad), kind)


def test_foreign_market_section_requires_the_security_and_its_market():
    section = """<NegociacaoMercadoEstrangeiro><ValoresMobiliarios>
        <ValorMobiliario>ADR</ValorMobiliario><IdentificacaoValorMobiliario>TEST</IdentificacaoValorMobiliario>
        <Pais>66</Pais><MercadoValorMobiliario>OTC</MercadoValorMobiliario>
        <Percentual>0,70</Percentual></ValoresMobiliarios></NegociacaoMercadoEstrangeiro>"""
    kind = "fre_mercado_estrangeiro"
    assert parse(xml(section), kind)[0][0]["Pais"] == "66"
    for bad in (xml(""), xml(section.replace("OTC", "")), xml(section.replace("0,70", "-"))):
        with pytest.raises(ValueError):
            parse(bad, kind)


@pytest.mark.asyncio
@pytest.mark.parametrize("status,body", [(302, b""), (404, b"missing"), (200, b"<html>error</html>")])
async def test_fetch_requires_a_zip_and_refuses_redirects(status, body):
    def respond(request):
        assert request.url.host == "www.rad.cvm.gov.br"
        assert request.url.params["NumeroSequencialDocumento"] == "204"
        return httpx.Response(status, content=body, headers={"Location": "https://invalid.test"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(ValueError):
            await fetch_submission(client, 204)


def _archive_with_member(current):
    csv = ";".join(current) + "\n" + ";".join(current.values()) + "\n"
    return pack({"fre_cia_aberta_2026.csv": INDEX + FIRST + LATEST,
                 "fre_cia_aberta_capital_social_2026.csv": MEMBER + ROW,
                 "fre_cia_aberta_titular_valor_mobiliario_2026.csv": csv})


@pytest.mark.asyncio
async def test_missing_whole_edition_requires_a_successful_native_write(store, monkeypatch):
    previous = dict(CNPJ_Companhia=CNPJ, Data_Referencia=str(REF), Versao="1", ID_Documento="101",
                    Nome_Companhia="TEST", Valor_Mobiliario="Test", Quantidade_Pessoa_Fisica="0",
                    Quantidade_Pessoa_Juridica="1", Quantidade_Investidor="2")
    _ingest(DOC, [previous], year=2026)
    current = dict(previous, CNPJ_Companhia="33444555000166", ID_Documento="300")
    archive_bytes = _archive_with_member(current)
    native_body = pack({"123456FRE31-12-2026v2.xml": xml()})
    calls = []

    class Local(CVMFetcher):
        async def _download(self, url):
            assert url.endswith("/fre_cia_aberta_2026.zip")
            return archive_bytes

    async def fetch(client, doc):
        calls.append(doc)
        return native_body

    async def audit(entity, doc_type, year, month, work, *, stats):
        return await work()

    runner = CVMIngestor(service=Local(), client=store)
    runner._audited = audit
    monkeypatch.setattr(fre_recovery, "fetch_submission", fetch)
    monkeypatch.setattr(fre_recovery, "transaction", store.transaction)
    monkeypatch.setattr(fre_recovery, "execute_upsert", lambda *args: 0)
    with pytest.raises(PartialIngestError, match="incomplete FRE native") as exc:
        await runner.ingest_cia_fre_governance(DOC, 2026)
    assert exc.value.rows == 1 and store.calls[-1] == ("rollback",)
    assert len(store.rows(DOC, CNPJ)) == 1
    monkeypatch.setattr(fre_recovery, "execute_upsert", store.execute_upsert)
    for _ in range(2):
        assert await runner.ingest_cia_fre_governance(DOC, 2026) == (2, 2)
        assert len(store.rows(DOC, CNPJ)) == 1
        only, = store.tables[fre_recovery.TABLE].values()
        assert only["id_documento"] == 204 and only["versao"] == 2
        assert only["section_rows"][0]["NumeroTitularesPessoaFisica"] == "2.960"
    assert calls == [204, 204, 204]

    # An invalid replacement row is never a whole-document absence.
    archive_bytes = _archive_with_member(dict(current, Quantidade_Pessoa_Fisica="-"))
    with pytest.raises(PartialIngestError, match="none valid"):
        await runner.ingest_cia_fre_governance(DOC, 2026)
    assert calls == [204, 204, 204]
