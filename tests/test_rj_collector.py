"""RJ document-link collector (#845): parsing, the polite client, the site list
and the per-site harvest. Offline: saved HTML fixtures and httpx.MockTransport.
"""

from __future__ import annotations

import asyncio
import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.parse import urlsplit
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx
import pytest

from src.fetchers.rj import client as rj_client
from src.fetchers.rj.client import FetchError, PoliteClient, RobotsDisallowed, SiteUnreachable
from src.fetchers.rj.parse import case_blocks, case_links, classify_tipo, cnj_numbers, parse_case_page
from src.fetchers.rj.sites import ADAPTERS, KNOWN_DEAD, SITES
from src.pipeline import ingest_log, ingest_rj
from src.pipeline.ingest_rj import EmptySiteError, RJIngestor, harvest_site

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "rj"
SEEN = datetime(2026, 10, 12, 12, 0, tzinfo=timezone.utc)

# What each fixture holds (read 2026-10-12): cases on the list page, the case
# page's process number and its document links.
EXPECTED = {
    "marquesadmjudicial.com.br": (50, "00128226620198160185", 78),
    "cataliseaj.com.br": (42, "50035729420208210072", 84),
    "flaviocardosoadv.com.br": (28, "55033580920238090029", 52),
    "recupereadmjudicial.com.br": (3, "50247401420268240023", 17),
    "scalzilliaj.com.br": (83, "50098563820248210021", 55),
    "mpbadmjudicial.com.br": (22, "10050354620228110041", 1),
    "lasproconsultores.com.br": (197, "10004845020238260306", 0),
    "administradorjudicial.adv.br": (25, "50029393220208240062", 117),
    # Batch 1, read 2026-10-12. n2wbrasil lists 6 cases, 1 of them a recuperação judicial; cb2d lists
    # 72, 30 of them recuperação judicial; trustdobrasil's list page holds 4 RJ cases.
    "pmmadv.com.br": (14, "11559062020248260100", 17),
    # Batch 12, read 2026-10-12. zveiter's menu lists 14 cases; the pattern names the 7 recuperação ones that print a CNJ number.
    "mcaa.adv.br": (34, "00036176120188190024", 38),
    "zveiter.com.br": (7, "09477725220258190001", 14),
    "n2wbrasil.com.br": (1, "10001656420258260354", 12),
    "trustdobrasil.com.br": (4, "11155260420148260100", 29),
    "cb2d.com.br": (30, "50038749820228210090", 24),
    "integrarecuperacaojudicial.com.br": (17, "00198130520258172001", 2),
    "valorizeadmjudicial.com.br": (18, "10435294320238110041", 10),
    "jscadministracaojudicial.com.br": (6, "00147714320258272729", 2),
    "recuperasolucoes.com": (8, "00099716220268172810", 5),
    "pbbadvogados.com.br": (104, "00334388120158130251", 1),
    "tpaj.com.br": (11, "50130793820268240023", 1),
    "costapaivasantiago.com.br": (5, "50037171620238130672", 12),
    "administradorajudicial.adv.br": (25, "50233417120258210021", 17),
    "mvbrecuperacoesjudiciais.com.br": (23, "08158040420238190021", 7),
    "fontanaexperts.com.br": (8, "40984543020268260100", 7),
    "scalzilliedias.com.br": (10, "07200514920268020001", 12),
    "atrioconsultores.com.br": (3, "08022340820248180032", 14),
    "actionaj.com.br": (5, "40000604220268260373", 15),
    "fvsadmj.com.br": (3, "10398814220258260114", 2),
    "excelia-aj.com.br": (27, "10124090620178260451", 64),
    "expertisemais.com.br": (31, "10943620220228260100", 67),
    "tapxure.com.br": (9, "10008254320258260359", 8),
    "erikasantiago.adv.br": (10, "50010497720178130027", 4),
    # Batch 6, read 2026-10-12.
    "k2consultoria.com": (27, "00214130320198190001", 11),
    "bbsadvogados.com.br": (57, "00015183120238160185", 29),
    "madgav.com.br": (2, "10026767720268130672", 15),
    "rroadvogados.adv.br": (1, "09649089620248190001", 29),
    "fraj.com.br": (85, "10081715320188260565", 9),
    "rlg-aj.com.br": (13, "50114607620258210028", 18),
    "clesciogalvao.adv.br": (2, "50020627320188130384", 7),
    "fatorfiscal.com.br": (3, "00011573120188080017", 35),
    # Batch 7, read 2026-10-12. gomesdemattos lists 10 cases, 3 of them recuperação judicial;
    # cleversonneves lists 12 recuperações judiciais (its falências are pop-ups).
    "cleversonneves.com.br": (12, "00011018320188190019", 13),
    "vtladm.com.br": (8, "00049849520248160153", 8),
    "ecconsultoria.com.br": (2, "10004707320248260260", 3),
    "gomesdemattos.com.br": (3, "30147645820258190001", 36),
    "costatellesadjud.com.br": (6, "10075371820248260510", 2),
    # Batch 8, read 2026-10-12. Diligence lists 47 cards, 26 of them recuperação judicial (one is the
    # site's template); LRF lists 78, 51 of them recuperação judicial or extrajudicial; stenius reads
    # only the /rj-<name>/ posts of its first page.
    "julianamorais.com.br": (25, "00909041720168130342", 12),
    "stenius.com.br": (8, "57759089220258090014", 3),
    "diligence.adm.br": (26, "01089231520258172001", 19),
    "lrflideres.com.br": (51, "00007422920178173090", 76),
    "inova-aj.com.br": (16, "00122399620218190001", 110),
    # Batch 9, read 2026-10-12. ajudd lists 38 cards, 23 of them recuperação judicial by slug.
    "ajudd.com.br": (23, "10677914920268130024", 13),
    "chaves-soletti.adv.br": (2, "70056261320198220005", 77),
    "curyconsultores.com.br": (32, "08707760820258120001", 6),
    "faccioadministracoes.com.br": (5, "00369971720168260100", 9),
    "fattoonline.com.br": (9, "00015738320248160140", 73),
    # Batch 10, read 2026-10-12.
    "calc.com.br": (12, "00223780920188160030", 11),
    "ricardobiancardi.com.br": (7, "50486715820248080024", 34),
    "adjud.com.br": (3, "00383283920138260100", 5),
    # Batch 11, read 2026-10-12. cabezon lists 4 recuperações on its home page (more load by AJAX).
    "wfsp.com.br": (145, "00141171420128260248", 4),
    "ajcabezon.com.br": (4, "40015071620268260260", 1),
    "safirajud.com.br": (11, "10097931720248110003", 4),
    "innovareadministradora.com.br": (47, "50942334920248240023", 3),
    "guerreiroadmjudicial.com.br": (24, "50455104920258210022", 12),
    # Inline batch A, read 2026-10-13: (blocks in the fixture, first block's number, its documents).
    # Fixtures cut to their first blocks; ajruiz and gatekeeper keep one falência block,
    # which the XPath must not select. Gatekeeper's 8th block prints a malformed number.
    "ajruiz.com.br": (12, "10223659020218110041", 7),
    "vonsaltiel.com.br": (12, "50009038920208210065", 0),
    "gatekeeperaj.com.br": (8, "10013944520258260100", 34),
    "vwadvogados.com.br": (6, "57220341820248090051", 36),
    "arzadministradorajudicial.com.br": (8, "10009937920248260359", 47),
    "carapetcovaj.com.br": (6, "08104026820258190021", 6),
    # Inline batch B, read 2026-10-13: (blocks on the list page, the first block's number, its documents).
    # atlaspartnersaj lists 3 cases, 1 of them recuperação judicial; salgadorocha lists 6, 5 of them
    # falências; swotglobal lists 3 without their type (falências and recuperações together).
    "atlaspartnersaj.com.br": (1, "10010394920258260354", 28),
    "salgadorocha.com.br": (1, "50389210320228080024", 3),
    "flyrec.com.br": (2, "10023989320238260260", 1),
    "swotglobal.com": (3, "10030030520248260260", 2),
}


def _fixture(domain: str, kind: str) -> str:
    return (FIX / f"{domain}__{kind}.html").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
def test_cnj_numbers_printed_and_bare():
    text = "Processo nº 0012822-66.2019.8.16.0185 e incidente 1001190-70.2020.8.26.0069"
    assert cnj_numbers(text) == ["00128226620198160185", "10011907020208260069"]
    assert cnj_numbers("Processo: 50942334920248240023") == ["50942334920248240023"]
    # Twenty digits with no "processo" label are not a process number.
    assert cnj_numbers("arquivo_50942334920248240023.pdf") == []


@pytest.mark.parametrize("title,section,tipo", [
    ("Petição Inicial", "", "peticao_inicial"),
    ("1. Pet. Inicial", "", "peticao_inicial"),
    ("Plano de Recuperação Judicial", "", "plano"),
    ("Aditivo ao Plano de Recuperação Judicial", "", "aditivo_plano"),
    ("Relatório Mensal de Atividades - Agosto/2024", "", "rma"),
    ("Agosto/2024", "Relatórios Mensais", "rma"),
    ("Quadro Geral de Credores", "", "qgc"),
    ("Ata da Assembleia Geral de Credores", "", "ata_agc"),
    ("Edital de Convocação da Assembleia Geral de Credores", "", "edital_agc"),
    ("Edital do art. 52, §1º e art. 7, §1º da Lei 11.101/2005", "", "relacao_credores_devedor"),
    ("Edital do art. 7º, §2º - Relação de Credores do Administrador Judicial", "", "relacao_credores_aj"),
    ("Relação de Credores", "", "relacao_credores_devedor"),
    ("Decisão que deferiu o processamento da Recuperação Judicial", "", "decisao_deferimento"),
    ("2.- Decisão Deferimento RJ", "", "decisao_deferimento"),
    ("3.- PRJ", "", "plano"),
    ("Relatório de cumprimento do PRJ", "", "outros"),
    ("Sentença de concessão da recuperação judicial", "", "sentenca_concessao"),
    ("Balanço Patrimonial 2023", "", "demonstracoes_contabeis"),
    ("Decisão deferimento RJ", "", "decisao_deferimento"),
    ("Decisão de deferimento da Recuperação Judicial e nomeação da Administradora Judicial", "", "decisao_deferimento"),
    ("Pedido de Recuperação Judicial", "", "peticao_inicial"),
    ("Edital 5003717-16.2023.8.13.0672-Relacao Credores", "", "relacao_credores_devedor"),
    ("1° Edital de Credores", "", "relacao_credores_devedor"),
    ("2° Edital de Credores Retificado", "", "relacao_credores_aj"),
    ("Decisão Deferimento RJ AFA Plásticos", "", "decisao_deferimento"),
    ("Intimação: DESPACHO/DECISÃO", "Defiro o processamento da recuperação judicial.", "decisao_deferimento"),
    ("Intimação: DESPACHO/DECISÃO", "Indefiro o pedido de tutela.", "outros"),
    ("Despacho que determinou perícia prévia", "", "constatacao_previa"),  # art. 51-A
    ("Decisão de deferimento da recuperação judicial - 20.02.2024", "", "decisao_deferimento"),
    ("Deferimento do pedido de Recuperação Judicial", "", "decisao_deferimento"),
    ("Decisão de Processamento da RJ", "", "decisao_deferimento"),
    ("Homologação do Plano de Recuperação Judicial, conforme art. 58 da Lei 11.101/05", "", "sentenca_concessao"),
    ("Lista de Credores AJ - Comercial Mabruk Ltda.", "", "relacao_credores_aj"),
    ("Decisão de deferimento da prorrogação do stay period da recuperação judicial", "", "outros"),
    ("1. Relatorio inicial de atividades", "", "rma"),
    ("3. Edital art. 7, par. segundo", "", "relacao_credores_aj"),
    ("1. Edital art. 52, par. primeiro", "", "relacao_credores_devedor"),
    ("Decisão - Deferimento da Recuperação Judicial e Nomeação FEX", "", "decisao_deferimento"),
    ("Decisão - Deferimento de Tutela Cautelar", "", "outros"),
    ("Decisão de deferimento de Recuperação Judicial: 08.09.2022;", "", "decisao_deferimento"),
    ("DECISAO - DEFERIMENTO RJ", "", "decisao_deferimento"),
    ("CARLOS PERES DECISAO DEF PROC RJ E NOMEACAO TAPXURE", "", "decisao_deferimento"),
    ("Decisão homologatória concedendo a recuperação judicial", "", "sentenca_concessao"),
    ("Relatório Inicial da Administradora Judicial;", "", "outros"),
    ("05 – Despacho de Processamento da Recuperação Judicial – Agile Equipamentos Odontologicos Ltda.", "", "decisao_deferimento"),
    ("Decisão Processamento da Recuperação Judicial e Termo de Compromisso Administradores Judiciais.", "", "decisao_deferimento"),
    ("Relatório Inicial das Atividades", "", "rma"),
    ("EDITAL EM CUMPRIMENTO AO DISPOSTO NO § 2º DO ARTIGO 7º", "", "relacao_credores_aj"),
    ("PDF — Decisão Deferindo Recuperação", "", "decisao_deferimento"),
    ("Decisão Deferindo a Antecipação da Tutela Recursal", "", "outros"),
    ("3. Decisão determinando Emenda à Inicial mov. 21.1", "", "outros"),
    ("03. Decisão. Processamento da RJ", "", "decisao_deferimento"),
    ("Deferimento da Recuperação", "", "decisao_deferimento"),
    ("Nomeação Administrador Judicial", "", "nomeacao_aj"),
    # Inline batch A titles.
    ("2º Modificativo do PRJ – Ajustado", "", "aditivo_plano"),
    ("Aditamento ao PRJ - Homologado", "", "aditivo_plano"),
    ("Decisão de Homologação do PRJ", "", "sentenca_concessao"),
    ("26 - Sentença Homologatória do plano e concessão da RJ", "", "sentenca_concessao"),
    ("3ª RMAs junho e julho de 2025", "", "rma"),
    ("Relatório sobre o PRJ (fls. 267/287)", "", "outros"),
    ("Decisão - Homologação do PRJ", "", "sentenca_concessao"),
    # Titles that fell to "outros" before 2026-10-13.
    ("RELATÓRIO DE DIVERGÊNCIA E HABILITAÇÃO", "", "relacao_credores_aj"),
    ("Relatório da Fase Administrativa", "", "relacao_credores_aj"),
    ("1 - Relatório de Verificação de Créditos", "", "relacao_credores_aj"),
    ("Parecer Habilitações e Divergências de Crédito", "", "relacao_credores_aj"),
    ("2. DEFERIMENTO", "", "decisao_deferimento"),
    ("4. DECISÃO DE PROCESSAMENTO", "", "decisao_deferimento"),
    ("Decisão que deferiu o pedido de Recuperação Judicial", "", "decisao_deferimento"),
    ("EDITAL DE PROCESSAMENTO DA RECUPERAÇÃO JUDICIAL", "", "relacao_credores_devedor"),
    # The four types of migration 78.
    ("Termo de Compromisso", "", "termo_compromisso"),
    ("3. Termo de Compromisso do Administrador Judicial - fl. 412", "", "termo_compromisso"),
    ("Laudo de Constatação Prévia", "", "constatacao_previa"),
    ("Decisão que determinou a realização de constatação prévia", "", "constatacao_previa"),
    ("Despacho que nomeia para constatação prévia", "", "constatacao_previa"),
    ("Decisão de nomeação do Administrador Judicial", "", "nomeacao_aj"),
    ("Sentença de Encerramento da Recuperação Judicial", "", "sentenca_encerramento"),
    ("Decisão de encerramento da RJ", "", "sentenca_encerramento"),
    ("Edital de encerramento da recuperação judicial", "", "sentenca_encerramento"),
    ("Relatório de encerramento da RJ", "", "outros"),
    ("Decisão de encerramento da fase administrativa de verificação dos créditos", "", "outros"),
    ("Decisão saneadora - indeferimento do pedido de encerramento da recuperação judicial", "", "outros"),
    ("Indeferimento do pedido de tutela", "", "outros"),
])
def test_classify_tipo(title, section, tipo):
    assert classify_tipo(title, section) == tipo


@pytest.mark.parametrize("site", ADAPTERS, ids=lambda s: s.domain)
def test_fixture_pages_parse(site):
    n_cases, numero, n_docs = EXPECTED[site.domain]
    if site.inline_blocks_xpath:  # inline: n_cases blocks on the list page; numero and n_docs of the first
        blocks = case_blocks(_fixture(site.domain, "list"), site.inline_blocks_xpath)
        assert len(blocks) == n_cases
        cp = parse_case_page(blocks[0], site.list_urls[0], site.doc_pattern, site.debtor_xpath,
                             site.debtor_from_title, site.doc_title_xpath)
        assert cp.numero_processo == numero
        assert len(cp.documents) == n_docs and all(d.titulo for d in cp.documents)
        return
    links = case_links(_fixture(site.domain, "list"), site.list_urls[0], site.case_pattern, site.case_text, site.case_section, site.case_scope,
                       card=site.case_card, anchors_xpath=site.case_anchors_xpath)
    assert len(links) == n_cases
    hosts = {urlsplit(link).hostname for link in links}
    assert all(h == site.domain or h.endswith("." + site.domain) for h in hosts), hosts
    cp = parse_case_page(_fixture(site.domain, "case"), links[0], site.doc_pattern, site.debtor_xpath,
                         site.debtor_from_title, site.doc_title_xpath)
    assert cp.numero_processo == numero
    assert cp.devedor_nome
    assert len(cp.documents) == n_docs
    assert len({d.url for d in cp.documents}) == n_docs  # one row per link
    assert all(d.titulo for d in cp.documents)


def test_actionaj_second_list_page_adds_five_more_cases():
    site = next(s for s in SITES if s.domain == "actionaj.com.br")
    first = case_links(_fixture(site.domain, "list"), site.list_urls[0], site.case_pattern)
    second = case_links(_fixture(site.domain, "list2"), site.list_urls[1], site.case_pattern)
    assert len(second) == 5 and not set(first) & set(second)


def test_faccio_inactive_list_adds_three_more_cases():
    site = next(s for s in SITES if s.domain == "faccioadministracoes.com.br")
    first = case_links(_fixture(site.domain, "list"), site.list_urls[0], site.case_pattern)
    second = case_links(_fixture(site.domain, "list2"), site.list_urls[1], site.case_pattern)
    assert len(second) == 3 and not set(first) & set(second)


def test_download_button_takes_the_title_printed_beside_it():
    site = next(s for s in SITES if s.domain == "scalzilliedias.com.br")
    cp = parse_case_page(_fixture(site.domain, "case"), "https://scalzilliedias.com.br/processo/x/", site.doc_pattern)
    assert "Petição inicial" in {d.titulo for d in cp.documents}
    assert not any(d.titulo == "Download" for d in cp.documents)


def test_doubleone_title_comes_from_the_download_name():
    site = next(s for s in SITES if s.domain == "marquesadmjudicial.com.br")
    cp = parse_case_page(_fixture(site.domain, "case"), "https://marquesadmjudicial.com.br/processo/x__1",
                         site.doc_pattern)
    first = cp.documents[0]
    assert first.titulo == "Petição Inicial" and classify_tipo(first.titulo, first.section) == "peticao_inicial"


def test_arquivo_para_download_takes_the_case_paragraph_as_title():
    site = next(s for s in ADAPTERS if s.domain == "flyrec.com.br")
    block = case_blocks(_fixture(site.domain, "list"), site.inline_blocks_xpath)[0]
    cp = parse_case_page(block, site.list_urls[0], site.doc_pattern, site.debtor_xpath,
                         site.debtor_from_title, site.doc_title_xpath)
    (doc,) = cp.documents
    assert "Relação de Credores Elaborada pela Administradora Judicial" in doc.titulo
    assert classify_tipo(doc.titulo, doc.section) == "relacao_credores_aj"


def test_every_site_is_html_and_allowed_by_the_inventory():
    with open(ROOT / "src/fetchers/rj/aj_sites.csv", encoding="utf-8", newline="") as fh:
        inventory = {r["domain"]: r for r in csv.DictReader(fh)}
    domains = [s.domain for s in ADAPTERS]
    assert len(domains) == len(set(domains))
    for s in ADAPTERS:
        row = inventory[s.domain]
        assert row["structure"] == "html", s.domain
        assert row["robots_ok"] != "no", s.domain
        assert s.source == f"aj_site:{s.domain}"


# ---------------------------------------------------------------------------
# The polite client
# ---------------------------------------------------------------------------
def _client(routes, sleeps=None):
    def handler(request: httpx.Request) -> httpx.Response:
        assert "SILO-BZ" in request.headers["user-agent"]
        return routes(request)
    clock = iter(range(0, 10_000))
    return PoliteClient(transport=httpx.MockTransport(handler),
                        sleep=(sleeps.append if sleeps is not None else lambda s: None),
                        clock=lambda: float(next(clock)) * 0.25)


def test_robots_disallow_is_never_fetched():
    seen = []

    def routes(req):
        seen.append(req.url.path)
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /privado\n")
        return httpx.Response(200, text="ok")

    c = _client(routes)
    with pytest.raises(RobotsDisallowed):
        c.get("https://aj.example/privado/caso")
    assert c.get("https://aj.example/processos").text == "ok"
    assert "/privado/caso" not in seen


def test_non_200_raises_and_missing_robots_allows():
    def routes(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(503)

    with pytest.raises(FetchError) as e:
        _client(routes).get("https://aj.example/processos")
    assert e.value.status == 503


def test_one_request_per_second_per_host():
    sleeps: list = []
    c = _client(lambda req: httpx.Response(200, text="x"), sleeps)
    c.get("https://aj.example/a")
    c.get("https://aj.example/b")
    assert sleeps and all(s <= rj_client.MIN_INTERVAL_S for s in sleeps)


def test_status_falls_back_to_get_when_head_is_refused():
    def routes(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(405 if req.method == "HEAD" else 200)

    assert _client(routes).status("https://aj.example/doc.pdf") == 200


# ---------------------------------------------------------------------------
# Harvest and the watchdog
# ---------------------------------------------------------------------------
class _FixtureClient:
    """Serves the list fixture, the case fixture for the first two cases, and fails the rest."""

    def __init__(self, site, fail_after=2):
        self.site, self.fail_after, self.cases = site, fail_after, 0

    def get(self, url):
        if url in self.site.list_urls:
            return rj_client.Page(url, 200, _fixture(self.site.domain, "list"))
        self.cases += 1
        if self.cases > self.fail_after:
            raise FetchError(url, 500)
        return rj_client.Page(url, 200, _fixture(self.site.domain, "case"))

    def status(self, url):
        return 200

    def close(self):
        pass


def test_harvest_counts_failed_case_pages_and_keeps_the_rest():
    site = next(s for s in SITES if s.domain == "recupereadmjudicial.com.br")
    h = harvest_site(site, _FixtureClient(site), SEEN)
    assert h.case_pages == 2 and len(h.failed_pages) == 1
    assert {c["numero_processo"] for c in h.cases} == {"50247401420268240023"}
    assert all(c["source"] == "aj_site:recupereadmjudicial.com.br" for c in h.cases)
    assert all(d["found_on"].startswith("https://recupereadmjudicial.com.br/") for d in h.documents)
    assert all("first_seen_at" not in r for r in h.cases + h.documents)  # set once by the DEFAULT


_INLINE_PAGE = """<html><head><base href="https://aj.example/files/"></head><body>
<div class="caso"><h3>EMPRESA A LTDA</h3><p>Processo 5024740-14.2026.8.24.0023</p>
  <a href="plano-a.pdf">Plano de Recuperação Judicial</a><a href="rma-a.pdf">RMA março</a></div>
<div class="caso"><h3>EMPRESA B LTDA</h3><p>Processo 1000832-35.2025.8.24.0359</p>
  <a href="qgc-b.pdf">Quadro Geral de Credores</a></div>
<div class="caso"><h3>Sem número</h3><a href="x.pdf">Edital</a></div>
<a href="/contato">Contato</a></body></html>"""


def test_inline_site_reads_each_block_as_a_case():
    from src.fetchers.rj.sites import Site

    site = Site(domain="aj.example", aj_name="AJ Exemplo", list_urls=("https://aj.example/processos",),
                case_pattern="", doc_pattern=r"\.pdf$", platform="test",
                inline_blocks_xpath="//div[@class='caso']")

    class Inline:
        def get(self, url):
            assert url == "https://aj.example/processos", "an inline site reads no case page"
            return rj_client.Page(url, 200, _INLINE_PAGE)

    h = harvest_site(site, Inline(), SEEN)
    assert h.case_pages == 3 and h.without_number == ["https://aj.example/processos"]
    assert {c["numero_processo"] for c in h.cases} == {"50247401420268240023", "10008323520258240359"}
    assert all(c["aj_case_url"] == "https://aj.example/processos" for c in h.cases)
    by_case = {}
    for d in h.documents:
        by_case.setdefault(d["numero_processo"], set()).add((d["url"], d["tipo"]))
    assert by_case["50247401420268240023"] == {("https://aj.example/files/plano-a.pdf", "plano"),
                                                ("https://aj.example/files/rma-a.pdf", "rma")}
    assert by_case["10008323520258240359"] == {("https://aj.example/files/qgc-b.pdf", "qgc")}


def test_atlas_inline_articles_keep_judicial_recovery_and_its_documents():
    site = next(s for s in SITES if s.domain == "atlaspartnersaj.com.br")
    page = """
    <article class="ap-proc">
      <h2><button><span class="ap-proc__nat">Recuperação Judicial</span>
        <span class="ap-proc__name">Devedor Exemplo</span></button></h2>
      <dl><dt>Processo</dt><dd>5024740-14.2026.8.24.0023</dd></dl>
      <div><a href="/wp-content/uploads/plano.pdf">Plano de Recuperação Judicial</a></div>
    </article>
    <article class="ap-proc">
      <h2><button><span class="ap-proc__nat">Falência</span>
        <span class="ap-proc__name">Outra Empresa</span></button></h2>
      <dl><dt>Processo</dt><dd>1000832-35.2025.8.24.0359</dd></dl>
      <div><a href="/wp-content/uploads/edital.pdf">Edital</a></div>
    </article>
    """

    class Inline:
        def get(self, url):
            assert url == site.list_urls[0]
            return rj_client.Page(url, 200, page)

    harvest = harvest_site(site, Inline(), SEEN)
    assert harvest.case_pages == 1
    assert [(case["numero_processo"], case["devedor_nome"]) for case in harvest.cases] == [
        ("50247401420268240023", "Devedor Exemplo")
    ]
    assert [(doc["url"], doc["tipo"]) for doc in harvest.documents] == [
        ("https://atlaspartnersaj.com.br/wp-content/uploads/plano.pdf", "plano")
    ]


def test_a_list_page_failure_raises():
    site = SITES[0]

    class Down(_FixtureClient):
        def get(self, url):
            raise FetchError(url, 502)

    with pytest.raises(FetchError):
        harvest_site(site, Down(site), SEEN)


class _Ingestor(RJIngestor):
    def __init__(self, stored, client, last_ok=None):
        self._pg, self._head_budget, self._stored, self._client = object(), 10, stored, client
        self._client_factory = lambda: client
        self._last_ok_at = last_ok

    def _stored_cases(self, source):
        return self._stored

    def _last_ok(self, source, as_of):
        return self._last_ok_at

    def _unchecked_documents(self, source, limit):
        return []


def test_watchdog_fails_a_site_that_lost_its_cases():
    site = next(s for s in SITES if s.domain == "recupereadmjudicial.com.br")

    class NoCases(_FixtureClient):
        def get(self, url):
            return rj_client.Page(url, 200, "<html><body>Em manutenção</body></html>")

    with patch.object(ingest_rj, "upsert_rows", side_effect=AssertionError("must not write")):
        with pytest.raises(EmptySiteError):
            _Ingestor(stored=3, client=NoCases(site))._collect_sync(site, SEEN)


def test_failed_case_pages_end_the_site_as_error_with_its_rows():
    site = next(s for s in SITES if s.domain == "recupereadmjudicial.com.br")
    written = {}

    def fake_upsert(pg, table, rows, conflict_columns=None):
        written[table] = rows
        return len(rows)

    with patch.object(ingest_rj, "upsert_rows", side_effect=fake_upsert):
        out = _Ingestor(stored=0, client=_FixtureClient(site))._collect_sync(site, SEEN)
    assert out.status == "error" and "failed=1" in out.error
    assert out.rows == len(written["rj_case"]) + len(written["rj_document"]) > 0


def test_robots_follows_rfc_9309_on_errors():
    def routes_for(code):
        def routes(req):
            if req.url.path == "/robots.txt":
                return httpx.Response(code)
            return httpx.Response(200, text="ok")
        return routes

    assert _client(routes_for(403)).get("https://s3.example/doc.pdf").text == "ok"
    with pytest.raises(SiteUnreachable) as e:
        _client(routes_for(503)).get("https://aj.example/processos")
    assert e.value.reason == "robots.txt HTTP 503"


# ---------------------------------------------------------------------------
# A site that is down is skipped, not an error (#1376)
# ---------------------------------------------------------------------------
_DOWN_SITE_URL = "https://aj.example/processos"


def _down_site():
    from src.fetchers.rj.sites import Site

    return Site(domain="aj.example", aj_name="AJ Exemplo", list_urls=(_DOWN_SITE_URL,),
                case_pattern=r"/caso/", doc_pattern=r"\.pdf$", platform="test")


def _refused(req):
    raise httpx.ConnectError("[Errno 111] Connection refused", request=req)


def _timed_out(req):
    raise httpx.ReadTimeout("timed out", request=req)


def _robots_500(req):
    return httpx.Response(500)


def _list_page_times_out(req):
    if req.url.path == "/robots.txt":
        return httpx.Response(404)
    raise httpx.ReadTimeout("timed out", request=req)


def _list_page_502(req):
    return httpx.Response(404) if req.url.path == "/robots.txt" else httpx.Response(502)


def _collect_one(routes, last_ok):
    """Run collect() on one site served by ``routes``; returns (audit rows, raised exception or None)."""
    logged = []

    def fake_finish(client, run_id, entity, doc_type, *, status, rows, error, **_):
        logged.append((status, rows, error))

    ing = _Ingestor(stored=5, client=_client(routes), last_ok=last_ok)
    raised = None
    with patch.object(ingest_log, "start", lambda *a, **k: None), \
            patch.object(ingest_log, "finish", fake_finish), \
            patch.object(ingest_rj, "upsert_rows", side_effect=AssertionError("must not write")):
        try:
            asyncio.run(ing.collect([_down_site()]))
        except RuntimeError as e:
            raised = e
    return logged, raised


@pytest.mark.parametrize("routes, reason", [
    (_robots_500, "site unreachable: robots.txt HTTP 500"),
    (_refused, "site unreachable: robots.txt (ConnectError: [Errno 111] Connection refused)"),
    (_timed_out, "site unreachable: robots.txt (ReadTimeout: timed out)"),
    (_list_page_502, f"site unreachable: {_DOWN_SITE_URL}: HTTP 502"),
    (_list_page_times_out, f"site unreachable: {_DOWN_SITE_URL}: HTTP None (ReadTimeout: timed out)"),
])
def test_a_site_that_is_down_is_skipped_and_the_run_does_not_fail(routes, reason):
    logged, raised = _collect_one(routes, last_ok=datetime.now(timezone.utc) - timedelta(days=1))
    assert raised is None
    assert logged == [("skipped", 0, reason)]


def test_an_unreachable_robots_txt_gets_no_other_request():
    seen = []

    def routes(req):
        seen.append(req.url.path)
        return httpx.Response(500)

    c = _client(routes)
    for url in (_DOWN_SITE_URL, "https://aj.example/caso/1"):
        with pytest.raises(SiteUnreachable):
            c.get(url)
    assert c.status("https://aj.example/doc.pdf") is None
    assert seen == ["/robots.txt"]  # asked once, and the answer is kept


def test_a_robots_txt_that_bars_the_list_page_is_still_an_error():
    def routes(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /processos\n")
        raise AssertionError(f"a disallowed page must not be fetched: {req.url}")

    logged, raised = _collect_one(routes, last_ok=datetime.now(timezone.utc) - timedelta(days=1))
    assert raised is not None and "1 of 1 RJ sites failed" in str(raised)
    assert [(status, rows) for status, rows, _ in logged] == [("error", 0)]
    assert logged[0][2].startswith("RobotsDisallowed:")
    assert ingest_rj.unreachable_reason(RobotsDisallowed(_DOWN_SITE_URL)) is None


def test_a_list_page_redirect_loop_is_still_an_error():
    def routes(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(302, headers={"location": _DOWN_SITE_URL})

    logged, raised = _collect_one(routes, last_ok=datetime.now(timezone.utc) - timedelta(days=1))
    assert raised is not None
    assert [status for status, _, _ in logged] == ["error"]
    assert "TooManyRedirects" in logged[0][2]


@pytest.mark.parametrize("cause, down", [
    (httpx.ConnectError("refused"), True),
    (httpx.ReadTimeout("timed out"), True),
    (httpx.RemoteProtocolError("dropped"), True),
    (httpx.UnsupportedProtocol("ftp://aj.example/processos"), False),
    (httpx.TooManyRedirects("loop"), False),
    (httpx.ProxyError("proxy"), False),
])
def test_only_a_site_that_gives_no_answer_counts_as_down(cause, down):
    err = FetchError(_DOWN_SITE_URL, None, f"({type(cause).__name__}: {cause})")
    err.__cause__ = cause
    assert err.unanswered is down
    assert (ingest_rj.unreachable_reason(err) is not None) is down


def test_a_4xx_list_page_is_still_an_error():
    def routes(req):
        return httpx.Response(404) if req.url.path == "/robots.txt" else httpx.Response(410)

    logged, raised = _collect_one(routes, last_ok=datetime.now(timezone.utc) - timedelta(days=1))
    assert raised is not None
    assert [status for status, _, _ in logged] == ["error"]
    assert logged[0][2].startswith("FetchError:") and "HTTP 410" in logged[0][2]


@pytest.mark.parametrize("last_ok", [
    datetime.now(timezone.utc) - timedelta(days=ingest_rj.UNREACHABLE_GRACE_DAYS, hours=1),
    None,
])
def test_a_site_down_past_the_grace_period_is_an_error(last_ok):
    logged, raised = _collect_one(_robots_500, last_ok=last_ok)
    assert raised is not None and "1 of 1 RJ sites failed" in str(raised)
    assert [status for status, _, _ in logged] == ["error"]
    assert logged[0][2].startswith("SiteDownTooLongError:")
    assert "robots.txt HTTP 500" in logged[0][2]


def test_a_site_down_inside_the_grace_period_is_skipped():
    last_ok = datetime.now(timezone.utc) - timedelta(days=ingest_rj.UNREACHABLE_GRACE_DAYS - 1)
    logged, raised = _collect_one(_robots_500, last_ok=last_ok)
    assert raised is None and [status for status, _, _ in logged] == ["skipped"]


# ---------------------------------------------------------------------------
# Batch 1 parsing rules (#845)
# ---------------------------------------------------------------------------
def test_relative_links_follow_base_href_and_drop_the_fragment():
    page = ('<html><head><base href="https://www.aj.example/"></head><body>'
            '<a href="processos/rj/alfa#topo">Alfa</a><a href="/menu">Menu</a></body></html>')
    assert case_links(page, "http://aj.example/processos/rj", r"/processos/rj/[^/]+$") == [
        "https://www.aj.example/processos/rj/alfa"]


def test_download_links_take_their_title_from_the_text_before_them():
    page = ('<p>:: Plano - <a href="/f/plano.pdf"><b>DOWNLOAD AQUI</b></a><br>'
            ':: Edital - <a href="/f/edital.pdf">Baixar</a></p>')
    cp = parse_case_page(page, "https://aj.example/c", r"/f/")
    assert [d.titulo for d in cp.documents] == ["Plano", "Edital"]


def test_a_utf8_page_with_a_legacy_encoded_file_name_keeps_the_bytes():
    resp = httpx.Response(200, content=b'<a href="a-art-52-\xe2\xa71o.pdf">Edital \xc3\xa7</a>')
    assert rj_client.decode_body(resp) == '<a href="a-art-52-%E2%A71o.pdf">Edital ç</a>'
    trust = next(s for s in SITES if s.domain == "trustdobrasil.com.br")
    cp = parse_case_page(_fixture(trust.domain, "case"), "https://www.trustdobrasil.com.br/x", trust.doc_pattern)
    assert any("%E2%A71o" in d.url for d in cp.documents)
    assert not any("�" in d.url for d in cp.documents)


def test_mixed_lists_keep_only_the_case_type_the_site_names():
    cb2d = next(s for s in SITES if s.domain == "cb2d.com.br")
    page = _fixture(cb2d.domain, "list")
    assert len(case_links(page, cb2d.list_urls[0], cb2d.case_pattern)) == 72
    assert len(case_links(page, cb2d.list_urls[0], cb2d.case_pattern, cb2d.case_text)) == 30
def test_icon_only_links_are_titled_from_the_file_name_and_rows_can_be_links():
    # FVS: the case list rows carry the URL in onclick; the document anchors hold only an icon.
    site = next(s for s in SITES if s.domain == "fvsadmj.com.br")
    cp = parse_case_page(_fixture(site.domain, "case"), site.list_urls[0], site.doc_pattern)
    assert [d.titulo for d in cp.documents] == ["Deferimento recuperacao CHAMA", "LISTA DE CREDORES"]


# ---------------------------------------------------------------------------
# Batch 7 parse options (synthetic pages; the real ones are the fixtures above)
# ---------------------------------------------------------------------------
def test_case_links_reads_clickable_containers_and_scopes_and_sections():
    page = (
        '<html><body><h2>Recuperação Judicial</h2>'
        '<div data-ha-element-link=\'{"url":"https://aj.example/caso/a/"}\'>A</div>'
        '<div class="jet" data-url="https://aj.example/caso/b/">B</div>'
        '<h2>Falência</h2><div data-url="https://aj.example/caso/c/">C</div>'
        '<ul><li class="item"><a href="https://aj.example/caso/d/">D</a></li></ul>'
        '<p><a href="https://aj.example/caso/e/">E</a></p></body></html>')
    base, pat = "https://aj.example/casos/", r"/caso/[a-z]/$"
    assert case_links(page, base, pat) == [
        "https://aj.example/caso/d/", "https://aj.example/caso/e/",
        "https://aj.example/caso/a/", "https://aj.example/caso/b/", "https://aj.example/caso/c/"]
    assert case_links(page, base, pat, section_pattern=r"^recuperacao judicial$") == [
        "https://aj.example/caso/a/", "https://aj.example/caso/b/"]
    assert case_links(page, base, pat, scope_xpath='//li[@class="item"]') == ["https://aj.example/caso/d/"]


def test_title_of_a_textless_first_link_yields_to_a_later_link_with_text():
    page = ('<html><body><p>Processo 1000470-73.2024.8.26.0260</p><p>Documentos:</p>'
            '<p><a href="https://aj.example/download/x/"></a></p>'
            '<h3><a href="https://aj.example/download/x/">Edital art. 52</a></h3></body></html>')
    cp = parse_case_page(page, "https://aj.example/c/", r"/download/")
    assert [d.titulo for d in cp.documents] == ["Edital art. 52"]


def test_doc_title_xpath_names_a_download_button():
    page = ('<html><body><p>Processo 1000470-73.2024.8.26.0260</p>'
            '<div class="f">Petição Inicial</div><div><a href="https://aj.example/u/a.pdf">Download</a></div></body></html>')
    xp = 'preceding::div[@class="f"][normalize-space()][1]'
    assert parse_case_page(page, "https://aj.example/c/", r"\.pdf$", doc_title_xpath=xp).documents[0].titulo == "Petição Inicial"


def test_adjud_reads_only_recuperacao_cards():
    site = next(s for s in SITES if s.domain == "adjud.com.br")
    page = _fixture(site.domain, "list")
    every = case_links(page, site.list_urls[0], site.case_pattern)
    kept = case_links(page, site.list_urls[0], site.case_pattern, site.case_text,
                      anchors_xpath=site.case_anchors_xpath)
    assert len(kept) == 3 and len(every) > 20 and set(kept) <= set(every)


def test_title_debtor_accepts_an_en_dash_separator():
    site = next(s for s in SITES if s.domain == "adjud.com.br")
    cp = parse_case_page(_fixture(site.domain, "case"), "https://adjud.com.br/devedoras/interteck/",
                         site.doc_pattern, debtor_from_title=True)
    assert cp.devedor_nome == "Interteck"


# ---------------------------------------------------------------------------
# Inline batch A parse rules (#845)
# ---------------------------------------------------------------------------
def test_a_numbered_link_with_an_action_label_is_titled_by_its_own_text():
    # VW Advogados: <a><span>1 - </span>Petição Inicial<i>Visualizar</i></a>.
    page = ('<html><body><p>Autos nº. 5722034-18.2024.8.09.0051</p><ul>'
            '<li><a href="https://aj.example/u/a.pdf"><span>1 - </span> Petição Inicial <i> Visualizar</i></a></li>'
            '<li><a href="https://aj.example/u/b.pdf"><span>Plano</span><span>2 MB</span></a></li></ul></body></html>')
    cp = parse_case_page(page, "https://aj.example/c/", r"\.pdf$")
    assert [d.titulo for d in cp.documents] == ["Petição Inicial", "Plano"]
    site = next(s for s in SITES if s.domain == "vwadvogados.com.br")
    block = case_blocks(_fixture(site.domain, "list"), site.inline_blocks_xpath)[0]
    first = parse_case_page(block, site.list_urls[0], site.doc_pattern).documents[0]
    assert first.titulo == "Petição Inicial" and classify_tipo(first.titulo, first.section) == "peticao_inicial"


def test_a_year_sub_heading_keeps_the_section_heading_above_it():
    # Gatekeeper: RMAs titled by month under "2023", "2024" sub-headings of "Relatórios Mensais".
    page = ('<html><body><p>Processo nº 1001394-45.2025.8.26.0100</p>'
            '<h4>Documentos</h4><p><a href="https://aj.example/u/pi.pdf">Petição Inicial</a></p>'
            '<h4>RELATÓRIOS MENSAIS DE ATIVIDADES</h4><h4>2023</h4>'
            '<p><a href="https://aj.example/u/1.pdf">Janeiro /</a></p><h4>2024</h4>'
            '<p><a href="https://aj.example/u/2.pdf">Fevereiro</a></p></body></html>')
    docs = parse_case_page(page, "https://aj.example/c/", r"\.pdf$").documents
    assert [d.section for d in docs] == [
        "Documentos", "RELATÓRIOS MENSAIS DE ATIVIDADES 2023", "RELATÓRIOS MENSAIS DE ATIVIDADES 2024"]
    assert [classify_tipo(d.titulo, d.section) for d in docs] == ["peticao_inicial", "rma", "rma"]


def test_inline_batch_a_selects_only_recuperacao_blocks():
    # The fixtures keep one falência block (ajruiz, gatekeeper) or whole falência
    # sections (arz, carapetcov) that the XPath must leave out.
    for domain, falida in (("ajruiz.com.br", "10011093920228260009"),
                           ("gatekeeperaj.com.br", "10161301020218260003"),
                           ("arzadministradorajudicial.com.br", "11254003220228260100"),
                           ("carapetcovaj.com.br", "00433997220038190001")):
        site = next(s for s in SITES if s.domain == domain)
        page = _fixture(domain, "list")
        assert falida in cnj_numbers(page)
        numbers = {n for b in case_blocks(page, site.inline_blocks_xpath) for n in cnj_numbers(b)}
        assert falida not in numbers, domain


# ---------------------------------------------------------------------------
# Known-dead sites and dropped connections (#943, #1334)
# ---------------------------------------------------------------------------
def test_known_dead_sites_are_inventoried_and_not_collected():
    with open(ROOT / "src/fetchers/rj/aj_sites.csv", encoding="utf-8", newline="") as fh:
        inventory = {r["domain"] for r in csv.DictReader(fh)}
    assert KNOWN_DEAD and set(KNOWN_DEAD) <= inventory
    assert not set(KNOWN_DEAD) & {s.domain for s in SITES}
    assert all(reason for reason in KNOWN_DEAD.values())


@pytest.mark.parametrize("domain", ["flyrec.com.br", "ecconsultoria.com.br", "fatorfiscal.com.br"])
def test_a_suspended_site_keeps_its_adapter_but_is_not_collected(domain):
    assert "#1404" in KNOWN_DEAD[domain]
    assert domain in {s.domain for s in ADAPTERS}
    assert domain not in {s.domain for s in SITES}
    assert {s.domain for s in ADAPTERS} - {s.domain for s in SITES} <= set(KNOWN_DEAD)


def test_a_known_dead_site_logs_skipped_with_its_reason_and_is_not_a_failure():
    logged = []
    domain = "ativosajce.com.br"
    reason = KNOWN_DEAD[domain]
    assert "#1334" in reason and "access screen" in reason

    def fake_finish(client, run_id, entity, doc_type, *, status, rows, error, **_):
        logged.append((entity, doc_type, status, rows, error))

    class NoRequests:
        def get(self, url):
            raise AssertionError(f"a known-dead site must get no request: {url}")

    ing = _Ingestor(stored=5, client=NoRequests())
    with patch.object(ingest_log, "start", lambda *a, **k: None), \
            patch.object(ingest_log, "finish", fake_finish), \
            patch.object(ingest_rj, "upsert_rows", side_effect=AssertionError("must not write")):
        out = asyncio.run(ing.collect([], {domain: reason}))
    assert out == {domain: 0}
    assert logged == [("rj", "aj_site:ativosajce.com.br", "skipped", 0, reason)]


@pytest.mark.parametrize("domain", KNOWN_DEAD)
def test_main_logs_a_known_dead_site_named_with_site_instead_of_rejecting_it(domain):
    seen = {}

    class Fake:
        async def collect(self, sites, dead, *, seen_at):
            seen["sites"], seen["dead"] = list(sites), dict(dead)
            return {}

    with patch.object(ingest_rj, "RJIngestor", Fake):
        assert ingest_rj.main(["--site", domain]) == 0
    assert seen == {"sites": [], "dead": {domain: KNOWN_DEAD[domain]}}


def _flaky_client(drops: int, status: int = 200):
    calls = {"page": 0}

    def routes(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        calls["page"] += 1
        if calls["page"] <= drops:
            raise httpx.RemoteProtocolError(
                "peer closed connection without sending complete message body", request=req)
        return httpx.Response(status, text="caso")
    return _client(routes), calls


def test_a_dropped_connection_is_retried_once():
    c, calls = _flaky_client(drops=1)
    assert c.get("https://aj.example/processo/1").text == "caso"
    assert calls["page"] == 2


def test_a_second_dropped_connection_raises():
    c, calls = _flaky_client(drops=2)
    with pytest.raises(FetchError) as e:
        c.get("https://aj.example/processo/1")
    assert e.value.status is None and "RemoteProtocolError" in str(e.value)
    assert calls["page"] == 2


def test_an_http_error_status_is_not_retried():
    c, calls = _flaky_client(drops=0, status=403)
    with pytest.raises(FetchError) as e:
        c.get("https://aj.example/processo/1")
    assert e.value.status == 403 and calls["page"] == 1


# HTTP 503 is retried once (#955)

def _busy_client(answers, sleeps=None):
    """A client whose page answers come from ``answers`` in order, on a frozen clock.

    Each answer is a status, a (status, Retry-After) pair, or "drop". The clock
    never moves, so every wait sleeps its full interval and ``sleeps`` shows it.
    """
    answers, calls = list(answers), {"page": 0}

    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        calls["page"] += 1
        a = answers.pop(0)
        if a == "drop":
            raise httpx.RemoteProtocolError("peer closed connection", request=req)
        status, retry_after = a if isinstance(a, tuple) else (a, None)
        headers = {"Retry-After": retry_after} if retry_after is not None else {}
        return httpx.Response(status, text="caso", headers=headers)

    c = PoliteClient(transport=httpx.MockTransport(handler),
                     sleep=(sleeps.append if sleeps is not None else lambda s: None),
                     clock=lambda: 0.0)
    return c, calls


def test_a_503_is_retried_once():
    c, calls = _busy_client([503, 200])
    assert c.get("https://aj.example/processo/1").text == "caso"
    assert calls["page"] == 2


def test_a_second_503_raises_with_its_status():
    c, calls = _busy_client([503, 503])
    with pytest.raises(FetchError) as e:
        c.get("https://aj.example/processo/1")
    assert e.value.status == 503 and calls["page"] == 2


@pytest.mark.parametrize("retry_after,waited", [
    ("5", 5.0),
    ("999", 30.0),
    ("0", rj_client.MIN_INTERVAL_S),
    ("Wed, 21 Oct 2026 07:28:00 GMT", rj_client.MIN_INTERVAL_S),
    ("-3", rj_client.MIN_INTERVAL_S),
    ("soon", rj_client.MIN_INTERVAL_S),
])
def test_the_503_retry_waits_retry_after_seconds_capped(retry_after, waited):
    sleeps: list = []
    c, calls = _busy_client([(503, retry_after), 200], sleeps)
    c.get("https://aj.example/processo/1")
    # robots.txt comes first, so the first page GET waits the per-host interval;
    # the retry then waits what the 503 asked for.
    assert sleeps == [rj_client.MIN_INTERVAL_S, waited]
    assert rj_client.RETRY_AFTER_CAP_S == 30.0


@pytest.mark.parametrize("status", [403, 404, 500])
def test_other_error_statuses_are_not_retried(status):
    c, calls = _busy_client([status, 200])
    with pytest.raises(FetchError) as e:
        c.get("https://aj.example/processo/1")
    assert e.value.status == status and calls["page"] == 1


def test_a_drop_then_a_503_stops_after_two_attempts():
    c, calls = _busy_client(["drop", 503, 200])
    with pytest.raises(FetchError) as e:
        c.get("https://aj.example/processo/1")
    assert e.value.status == 503 and calls["page"] == 2


def test_a_503_then_a_drop_stops_after_two_attempts():
    c, calls = _busy_client([503, "drop", 200])
    with pytest.raises(FetchError) as e:
        c.get("https://aj.example/processo/1")
    assert e.value.status is None and calls["page"] == 2


def test_last_ok_reads_the_newest_ok_row_of_the_site():
    calls = []

    class Cur:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params):
            calls.append((sql, params))

        def fetchone(self):
            return (SEEN,)

    class Pg:
        def cursor(self):
            return Cur()

    ing = RJIngestor(pg=Pg())
    assert ing._last_ok("aj_site:aj.example", SEEN) == SEEN
    sql, params = calls[0]
    assert "cvm_ingest_log" in sql and "status = 'ok'" in sql and "max(finished_at)" in sql
    assert "finished_at <= %s" in sql
    assert params == ("rj", "aj_site:aj.example", SEEN)
