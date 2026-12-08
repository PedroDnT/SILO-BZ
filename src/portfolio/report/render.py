"""HTML (and PDF) report in Portuguese from the engine JSON and the kept findings.

Every figure on the page is read from the engine JSON here: the tables walk
it directly and the findings' ``{{placeholders}}`` are replaced by
``values.format_value``. Engine strings are HTML-escaped. The page identifies
no client. Templates are plain files in ``templates/`` filled with
``{{name}}`` slots (no template engine dependency).

Each section's HTML is in ``report/sections/<section>.py`` (its ``render``), beside the view projection it reads;
this module holds the page around them (summary, method, unknowns, sources) and ``render_html``.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field, replace
from pathlib import Path

from src.portfolio.report.redator import SECTION_TITLES, Finding
from src.portfolio.report.revisor import Removal
from src.portfolio.report.values import PLACEHOLDER_RE, PLAIN, format_as, format_value  # noqa: F401  (render.format_value)
# Each section's HTML and its helpers live in report/sections/; imported back under the names this module
# always had, so render_html and every caller of render.<name> stay as they were.
from src.portfolio.report.sections._html import (  # noqa: F401
    SECTION_STATUS_LABELS,
    e,
    v,
    _table,
    WINDOW_LABEL,
    _cap,
)
from src.portfolio.report.sections.identification import (  # noqa: F401
    ASSET_LABELS,
    STATUS_LABELS,
    render as _ident_section,
)
from src.portfolio.report.sections.fees import (  # noqa: F401
    _fee_row,
    _beside_html,
    _etf_facts_html,
    _FEE_HEADERS,
    render as _fees_section,
    _fee_comparison_html,
    ETF_PEERS_LABEL,
    ETF_PEERS_IN_STATS,
    _etf_peers_html,
    _fee_coverage_html,
    KNOWN_COST_MIN_COVERAGE_PCT,
    _known_cost_html,
    _fee_pair_html,
    _fee_headline_section,
)
from src.portfolio.report.sections.exposure import (  # noqa: F401
    _bucket_table,
    render as _exposure_section,
    _exposure_detail,
)
from src.portfolio.report.sections.concentration import (  # noqa: F401
    render as _concentration_section,
    _manager_html,
)
from src.portfolio.report.sections.credit import (  # noqa: F401
    RATING_NOT_FILED,
    render as _credit_section,
)
from src.portfolio.report.sections.liquidity import (  # noqa: F401
    TERMS_SOURCE_LABEL,
    PREV_WRAPPER,
    render as _liquidity_section,
)
from src.portfolio.report.sections.risks import (  # noqa: F401
    SEVERITY_CLASS,
    _threshold_text,
    CAVEAT_SEP,
    _risk_explanation,
    render as _risks_section,
)
from src.portfolio.report.sections.restatements import (  # noqa: F401
    render as _restatements_section,
)
from src.portfolio.report.sections.risk_screens import (  # noqa: F401
    render as _risk_section,
)
from src.portfolio.report.sections.movement import (  # noqa: F401
    render as _movement_section,
)
from src.portfolio.report.sections.returns import (  # noqa: F401
    render as _returns_section,
    CREDIT_NA_CODES,
    _contracted_html,
    _contribution_html,
    _returns_summary,
    _fee_drag_html,
)
from src.portfolio.report.sections.equivalents import (  # noqa: F401
    render as _equivalents_section,
)
from src.portfolio.report.sections.tax import (  # noqa: F401
    TAX_STATUS_PLAIN,
    _tax_fee_html,
    _tax_rate_html,
    _tax_brl_html,
    render as _tax_section,
    _pension_html,
    _bracket_years,
    _tax_info_html,
)

TEMPLATES = Path(__file__).parent / "templates"
DEFAULT_SIGNATURE = "Pedro Todescan, pesquisador independente"
SIGNATURE_ENV = "SILO_REPORT_SIGNATURE"
_SLOT_RE = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")

DISCLAIMER_HTML = (
    "<ul>"
    "<li>Este relatório não é recomendação de investimento: não indica comprar, vender ou manter nenhum ativo.</li>"
    "<li>Não há previsão de retorno em nenhuma parte.</li>"
    "<li>Valores estimados aparecem sempre rotulados como estimativa.</li>"
    "<li>Grupo econômico não avaliado.</li>"
    "<li>Reapresentações aparecem como \"revisado, não avaliado\": os limiares de materialidade estão em definição.</li>"
    "</ul>"
)

SOURCE_LABELS = {
    "CVM": "CVM (dados.cvm.gov.br)",
    "BCB": "Banco Central do Brasil (SGS)",
    "B3": "B3",
    "FNET": "B3 Fundos.NET (FNET)",
    "ANBIMA": "ANBIMA",
    "IBGE": "IBGE",
    "ETFSBRASIL": "etfsbrasil.com.br (site de terceiros: taxa, cotistas e PL dos ETFs, não é documento da CVM)",
}


@dataclass
class Narrative:
    status: str  # "complete" | "unknown"
    kept: list[Finding] = field(default_factory=list)
    removed: list[Removal] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    reason: str | None = None
    # Why the narrative is unknown, as a bare identifier (an LLMError class name or
    # "revisor_removed_all"), safe for a response header; ``reason`` may quote the model.
    reason_code: str | None = None
    # The CostMeter's calls (role, model, cost, token counts): numbers and fixed names only.
    calls: list[dict] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    served_by: list[str] = field(default_factory=list)
    cost_usd: float = 0.0
    cost_cap_usd: float = 0.0


def signature(cli_value: str | None = None) -> str:
    return cli_value or os.environ.get(SIGNATURE_ENV) or DEFAULT_SIGNATURE


def fill(template: str, slots: dict[str, str]) -> str:
    """Replace ``{{name}}`` slots in one pass (inserted text is never rescanned)."""
    return _SLOT_RE.sub(lambda m: slots.get(m.group(1), m.group(0)), template)


def substitute(view: dict, text: str) -> str:
    """Finding text to HTML: escape the prose, insert formatted placeholder values."""
    out, pos = [], 0
    for m in PLACEHOLDER_RE.finditer(text):
        out.append(e(text[pos:m.start()]))
        out.append(f'<span class="v">{v(view, m.group(1).strip())}</span>')
        pos = m.end()
    out.append(e(text[pos:]))
    return "".join(out)


NARRATIVE_UNAVAILABLE = ("Texto interpretativo indisponível neste relatório; as tabelas e a seção do que não foi possível "
                         "avaliar seguem completas.")


def _findings_html(view: dict, narrative: Narrative, section: str) -> str:
    if narrative.status != "complete":
        # a fixed text: narrative.reason may quote the provider's error, and it never reaches the page (engine 1.7)
        return f'<p class="indisponivel">{e(NARRATIVE_UNAVAILABLE)}</p>' if section == "resumo" else ""
    items = [f for f in narrative.kept if f.section == section]
    if not items:
        return ""
    parts = []
    for f in items:
        cites = " ".join(e(c) for c in f.citations)  # the provenance ids stay in the markup, not in the text
        parts.append(
            f'<div class="achado" data-fontes="{cites}"><strong>{substitute(view, f.title)}</strong>'
            f'{substitute(view, f.text)}</div>'
        )
    return "\n".join(parts)


def _unknowns_section(engine: dict, narrative: Narrative) -> str:
    """"O que não foi possível avaliar": deterministic, one short line per gap, from the view's ``gaps`` (engine 1.7).

    Fixed texts only (never an engine reason, an error or a request param); the unidentified lines come grouped
    by reason, with the group's value. Written without the LLM.
    """
    items = []
    for i, g in enumerate(engine.get("gaps") or []):
        q = f"gaps[{i}]"
        tail = ""
        if g.get("line_ids"):
            tail += f" Linhas: {e(', '.join(map(str, g['line_ids'])))}."
        if g.get("value_brl") is not None:
            tail += f" Valor: {v(engine, f'{q}.value_brl')}"
            if g.get("weight_pct") is not None:
                tail += f" ({v(engine, f'{q}.weight_pct')} da carteira)"
            tail += "."
        items.append(f"<li><strong>{v(engine, f'{q}.title')}</strong>: {v(engine, f'{q}.text')}.{tail}</li>")
    if "gaps" not in engine:  # a view built before engine 1.7: the section statuses, as fixed labels only
        for name, sec in sorted((engine.get("sections") or {}).items()):
            if isinstance(sec, dict) and sec.get("status") in ("partial", "unknown"):
                items.append(f"<li><strong>{e(name)}</strong>: {e(SECTION_STATUS_LABELS.get(sec['status'], sec['status']))}.</li>")
    if narrative.status != "complete":
        items.append(f"<li><strong>Texto interpretativo</strong>: {e(NARRATIVE_UNAVAILABLE)}</li>")
    return "<ul>" + "".join(items) + "</ul>" if items else "<p>Nenhuma seção ficou sem avaliação.</p>"


def _method_section(view: dict, narrative: Narrative) -> str:
    served = ", ".join(sorted(set(narrative.served_by)))
    model = e(narrative.model or "—") + (f" (respondido por {e(served)} via fallback do provedor)" if served else "")
    lines = [
        "Todo número deste relatório vem do JSON do motor do SILO. O texto foi escrito por um modelo de linguagem (Redator) "
        "que não digita algarismos: cada valor é um marcador ligado a um campo do JSON e é preenchido na montagem do relatório.",
        "Um Revisor independente confere cada frase: marcadores que não existem, algarismos fora de marcador, citações fora da "
        "proveniência e valores extremos sem confirmação removem a frase.",
        "A taxa de administração mostrada é a divulgada pelo fundo, na ordem Extrato CVM, lâmina, cadastro cad_fi; uma taxa 0 informada "
        "é mostrada como tal, \"a conferir\", e um valor acima de 5% a.a. também; nenhum dos dois é usado como custo, somado ou comparado, e nenhum é dado como errado. "
        "Quando a lâmina é mais recente que o Extrato e o Extrato informou 0 ou acima de 5% a.a., a taxa da lâmina é a mostrada e entra na soma, "
        "com a marca \"fontes divergem\" e o valor do Extrato ao lado, fora de qualquer conta. Para ETFs, que não têm taxa no Extrato, na lâmina "
        "nem no cad_fi, a taxa é a informada pelo site etfsbrasil.com.br (fonte de terceiros), com a data, somada à parte; o número de cotistas e o "
        "patrimônio líquido do ETF vêm da mesma coleta do mesmo site, como dado descritivo, nunca somados. A estimativa vem do balancete do "
        "fundo (contas COFI 8.1.7, acumuladas no exercício), fica em campo à parte, rotulada \"estimativa, não divulgada\", e nunca substitui "
        "nem se soma à taxa divulgada. A taxa de performance e os demais termos aparecem como o fundo os informou.",
        "Reapresentações são mostradas como \"revisado, não avaliado\": os limiares de materialidade ainda não foram definidos. Movimento anormal de cota e de patrimônio: não avaliado nesta versão.",
        "Grupo econômico não avaliado: não há fonte pública arquivada da estrutura de grupo, e o SILO não infere grupo por nome.",
        "Sem previsão de retorno e sem recomendação de compra, venda ou manutenção de qualquer ativo.",
        "Classificações por indexador e setor seguem regras versionadas; o que não tem regra aparece como \"sem classificação\".",
        *_v19_method(view),
        *_risk_method(view),
        *_returns_tax_method(view),
        "Os gráficos são desenhados a partir dos mesmos campos das tabelas ao lado, que continuam sendo o registro preciso; "
        "um gráfico sem dado não é desenhado, e a seção do que não foi possível avaliar diz por quê.",
        f"Modelo: {model}. Provedor: {e(narrative.provider or '—')}. Custo do texto: US$ {narrative.cost_usd:.4f} "
        f"(teto de US$ {narrative.cost_cap_usd:.2f} por relatório).",
    ]
    # The Revisor's notes (what it removed and why) stay in the Narrative for the logs and the JSON; the client's
    # PDF does not carry them (engine 1.7).
    return "<ul>" + "".join(f"<li>{x}</li>" for x in lines) + "</ul>"


def _v19_method(view: dict) -> list[str]:
    """Engine 1.9: how direct credit, the managers and the liquidity ladder are read (fixed texts)."""
    out = []
    if view.get("credit"):
        out.append("Crédito direto: CRA e CRI são procurados pelo código exato no registro da CVM; a série é a de vencimento "
                   "igual ao do extrato, senão a única, senão a de menor número, marcada \"vencimento diverge do registro CVM\" "
                   "(a conferir). Debêntures são procuradas pelo código nas carteiras dos fundos (CDA bloco 4); a marcação é a "
                   "média ponderada dos fundos, em outra data, e a diferença para o preço do extrato é informativa, não um "
                   "veredito de preço. Nada é procurado por semelhança de nome, e o emissor fica como impresso no extrato. "
                   "Situação e rating aparecem como arquivados.")
    if view.get("liquidity"):
        out.append("Gestora e liquidez: a gestora e os prazos de resgate são os arquivados no Extrato da CVM ou na lâmina. "
                   "A concentração agrupa pelo identificador da gestora, nunca pelo nome. O prazo de pagamento do resgate é "
                   "lido como arquivado (D+N), sem converter dias úteis e corridos; carência acima de zero é lock-up; um "
                   "prazo não informado é \"fundo sem prazo de resgate informado\", nunca zero.")
    return out


def _returns_tax_method(view: dict) -> list[str]:
    """Engines 1.10 and 1.11: how the returns and the tax are read (the engine's own texts, and the rule files)."""
    out = []
    if view.get("returns"):
        out.append(f"Retorno por posição: {v(view, 'returns.definition')} Sem retorno da carteira inteira, sem média e sem "
                   "ranking. \"% do CDI\" (retorno líquido dividido pelo CDI das mesmas datas) só aparece para fundo cujo índice "
                   "de referência arquivado, no Extrato (índice da taxa de performance) ou na lâmina, é CDI ou DI, por uma lista "
                   "fixa de grafias, e só com CDI do período acima de zero; nas demais linhas, a diferença em pontos percentuais.")
    if view.get("equivalents"):
        out.append(f"Equivalente de mercado: {v(view, 'equivalents.choice_note')} {v(view, 'equivalents.class_note')} "
                   f"O patrimônio líquido e a taxa do ETF são do site etfsbrasil.com.br (fonte de terceiros), com a data.")
    tx = view.get("tax") or {}
    if tx:
        files = "; ".join(
            f"{v(view, f'tax.rules_files[{i}].instrument')} versão {v(view, f'tax.rules_files[{i}].version')}"
            + (" (não verificado em parte)" if f.get("not_verified") else "")
            for i, f in enumerate(tx.get("rules_files") or []))
        out.append(f"Imposto: regras versionadas por tipo de instrumento, transcritas de {v(view, 'tax.rules_note')}"
                   + (f" ({files})" if files else "") + ". O valor em R$ só aparece quando o motor o calculou, rotulado "
                   "estimativa; sem data de aplicação no extrato fica a faixa de alíquotas. Nenhum total de imposto da carteira.")
    return out


def _risk_method(view: dict) -> list[str]:
    rk = view.get("risks") or {}
    if not rk:
        return []
    th = []
    for i, r in enumerate(rk.get("rows") or []):
        if r.get("thresholds"):
            th.append(f"{v(view, f'risks.rows[{i}].risk')}: "
                      + _threshold_text(r["thresholds"]).replace("<br>", ", "))
    return [f"Principais riscos: {v(view, 'risks.severity_rule')}. Limites: {'; '.join(th)}. {v(view, 'risks.note')}"]


def _sources(view: dict) -> str:
    dates: dict[str, str] = {}
    for k, d in (view.get("data_dates") or {}).items():
        if d:
            dates[str(k).upper()] = str(d)
    for p in view.get("provenance") or []:
        src = str(p.get("source") or "").upper()
        if src and p.get("data_date") and src not in dates:
            dates[src] = str(p["data_date"])
    used = {str(p.get("source") or "").upper() for p in view.get("provenance") or []} | set(dates)
    used.discard("")
    items = []
    for src in sorted(used):
        key = next((k for k in (view.get("data_dates") or {}) if str(k).upper() == src), None)
        when = v(view, f"data_dates.{key}") if key else e(format_as(dates.get(src), PLAIN)) if dates.get(src) else "data não informada"
        items.append(f"<li>{e(SOURCE_LABELS.get(src, src))}: dados até {when}</li>")
    endpoints = sorted({str(p.get("endpoint")) for p in view.get("provenance") or [] if p.get("endpoint")})
    tail = f'<p class=nota data-consultas="{e(" ".join(endpoints))}">Cada número vem de uma consulta registrada ao SILO; o registro fica com o rastro da execução.</p>' if endpoints else ""
    return "<ul>" + "".join(items) + "</ul>" + tail


def _client_fit_section(view: dict) -> str:
    fit = view.get("client_fit") or {}
    declared = fit.get("declared") or {}
    out = ["<p>" + e(fit.get("note", "Restrições do cliente não informadas.")) + "</p>"]
    labels = {"profile": "Perfil declarado", "horizon_date": "Horizonte", "liquidity_date": "Data da necessidade", "liquidity_brl": "Necessidade em R$"}
    out += [f"<p>{e(labels[k])}: {v(view, 'client_fit.declared.' + k)}</p>" for k, val in declared.items() if k in labels]
    out.append("<p>" + e(fit.get("profile_assessment", "Perfil não avaliado.")) + "</p>")
    for key, label in (("horizon", "Horizonte"), ("liquidity", "Liquidez")):
        item = fit.get(key) or {}
        out.append(f"<p><strong>{label}</strong>: {e(str(item.get('status', 'nao_avaliado')).replace('_', ' ').replace('nao ', 'não '))}. {e(item.get('note'))}</p>")
        if key == "horizon" and item.get("status") != "nao_avaliado":
            out.append("<p>Crédito além do horizonte: " + e(", ".join("L" + str(n) for n in item.get("line_nos_after_horizon", [])) or "nenhum identificado") +
                       "; sem vencimento: " + e(", ".join("L" + str(n) for n in item.get("line_nos_without_maturity", [])) or "nenhum identificado") + ".</p>")
        else:
            for name, lab in (("cash_brl", "Caixa"), ("required_brl", "Necessidade"), ("unproven_brl", "Parcela não comprovada em caixa")):
                if name in item:
                    out.append(f"<p>{lab}: {v(view, 'client_fit.liquidity.' + name)}</p>")
    return "".join(out)


FIELDS_NOT_AVAILABLE = "número de campos não disponível"


def _restated_by_fund(view: dict) -> list[str]:
    """One "Informe reapresentado" point per fund (keyed by statement line, not by name, which the view may lack), with
    each restated competência in the engine's order and its number of changed fields. A missing count says so, never
    "—" or zero. The count of documents is a count of the engine's rows, not a figure the engine left out."""
    groups: dict[str, list[int]] = {}
    items = (view.get("restatements") or {}).get("items") or []
    for i, it in enumerate(items):
        groups.setdefault(str(it.get("line_id") or it.get("cnpj") or i), []).append(i)
    out = []
    for idx in groups.values():
        parts = []
        for i in idx:
            q = f"restatements.items[{i}]"
            n = items[i].get("n_fields_changed")
            count = (FIELDS_NOT_AVAILABLE if n is None else
                     f"{v(view, q + '.n_fields_changed')} {'campo' if n == 1 else 'campos'}")
            parts.append(f"{v(view, q + '.competencia')}: {count}")
        q0 = f"restatements.items[{idx[0]}]"
        what = "o informe" if len(idx) == 1 else f"{len(idx)} informes"
        assessments = []
        for i in idx:
            a = v(view, f"restatements.items[{i}].assessment")
            if a not in assessments:
                assessments.append(a)
        out.append(f"<li><strong>Informe reapresentado.</strong> {v(view, q0 + '.fund_name')} reapresentou {what} "
                   f"({'; '.join(parts)}); {'; '.join(assessments)}.</li>")
    return out


def _points_to_check(view: dict) -> list[str]:
    """Page 1, "Pontos a conferir com o cliente": facts the engine already flags, in fixed wording with placeholders
    (the Redator types nothing here), at most four, each naming a fund or issuer and never an action. FGC issuers above
    the limit, restated fund reports, and funds that left their class's range at the strong level. Never "atenção"
    rows of the risk table, which stay in that table (owner's rule)."""
    kinds: list[list[str]] = [[], [], []]
    fgc = (view.get("concentration") or {}).get("fgc") or {}
    for i, it in enumerate(fgc.get("issuers") or []):
        if it.get("above_limit"):
            q = f"concentration.fgc.issuers[{i}]"
            kinds[0].append(f"<li><strong>Emissor acima do limite do FGC.</strong> {v(view, q + '.issuer')} soma "
                       f"{v(view, q + '.eligible_value_brl')} em CDB, LCI e LCA, {v(view, q + '.excess_brl')} acima de "
                       f"{v(view, 'concentration.fgc.limit_brl')}; a conferir: o limite é por CPF e instituição.</li>")
    kinds[1] = _restated_by_fund(view)
    for i, it in enumerate((view.get("movement") or {}).get("strong") or []):
        q = f"movement.strong[{i}]"
        kinds[2].append(f"<li><strong>Cota fora da faixa da classe.</strong> {v(view, q + '.fund_name')}, em "
                   f"{v(view, q + '.month')}: retorno {v(view, q + '.own_value_pct')} contra a média da classe "
                   f"{v(view, q + '.class_mean_pct')} ({v(view, q + '.class_as_filed')}).</li>")
    # one of each kind first, then the rest, so a long list of one kind does not push the others off the page
    out: list[str] = []
    for rank in range(max(map(len, kinds))):
        out += [k[rank] for k in kinds if len(k) > rank]
    return out[:4]


PAGE_ONE_ATTENTION_LINES = 5  # #765: page 1 stays one page; the rest of the rows are in "O que pede atenção"
# A risk row a fixed page-1 point already states (FGC above the limit, a restated report, strong movement) is not
# repeated; the movement row's level is the table-only one (Revisor rule 5), so it never reaches page 1.
_ROWS_COVERED_BY_POINTS = {"fgc_acima_limite": 0, "reapresentacoes": 1}


def _attention_lines(view: dict, point_kinds: set[int] | None = None) -> list[str]:
    """Page 1, item 3 (#765): one line per risk row evaluated at atenção, then at moderado, in table order within each,
    with its value, subject and level word; fixed text, every figure a path. The row's explanation and limits stay in
    the table. ``point_kinds``: the kinds of fixed point already on the page (see ``_ROWS_COVERED_BY_POINTS``)."""
    out = []
    rows = list(enumerate((view.get("risks") or {}).get("rows") or []))
    rows = [x for sev in ("atencao", "moderado") for x in rows if x[1].get("severity") == sev]
    for i, r in rows:
        if r.get("status") != "avaliado" or r.get("id") == "movimento_anormal" or r.get("text_allowed") is False:
            continue
        if _ROWS_COVERED_BY_POINTS.get(r.get("id"), -1) in (point_kinds or set()):
            continue
        q = f"risks.rows[{i}]"
        unit = r.get("unit")
        value = v(view, f"{q}.value_{unit}") if r.get(f"value_{unit}") is not None else ""
        subject = f" · {v(view, f'{q}.subject')}" if r.get("subject") else ""
        out.append(f'<li><strong>{v(view, f"{q}.risk")}</strong>: {value}{subject} · '
                   f'<span class="sev {SEVERITY_CLASS.get(r.get("severity"), "")}"></span>{v(view, f"{q}.severity_label")}</li>')
    return out


def _not_assessed_sentence(view: dict) -> str:
    """Page 1, item 4 (#765): one sentence, each unidentified group with its own share of the portfolio (the gap's
    ``weight_pct``, never summed here) and the share whose return was evaluated."""
    parts = []
    for i, g in enumerate(view.get("gaps") or []):
        if g.get("weight_pct") is not None:
            parts.append(f"{v(view, f'gaps[{i}].text')} ({v(view, f'gaps[{i}].weight_pct')} da carteira)")
    ret = view.get("returns") or {}
    cov = next((i for i, c in enumerate(ret.get("coverage") or []) if c.get("id") == "12m"), None)
    if cov is not None and ret.get("n_not_evaluated"):
        parts.append(f"retorno de {v(view, 'returns.n_not_evaluated')} de {v(view, 'returns.n_lines')} posições "
                     f"(avaliado só para {v(view, f'returns.coverage[{cov}].coverage_portfolio_value_pct')} da carteira)")
    if not parts:
        return "Nenhuma posição ficou de fora das telas principais. Dados ausentes não são zero."
    return " · ".join(parts) + ". Dados ausentes não são zero."


def _resumo(engine: dict, narrative: Narrative, toc: list[tuple[str, str]]) -> str:
    """Page 1 in the reader's order (#765, report-structure-for-cio.md): (1) what it costs, with the share of the
    portfolio that cost covers; (2) how much of the CDI it delivered, with the coverage; (3) what needs attention, one
    line each; (4) what was not assessed, one sentence with the share of the value. Everything else is in the body or
    the annex. Fixed text only: the Redator types nothing on this page. Every figure is the engine's, through ``v``."""
    out = ['<section class="brief" id="resumo"><h2>Resumo para a reunião</h2>']
    constraints = ("restrições do cliente não informadas" if not ((engine.get("client_fit") or {}).get("declared"))
                   else "restrições do cliente declaradas na seção própria")
    out.append(f"<p>Carteira de {v(engine, 'portfolio.total_brl')} · {v(engine, 'portfolio.n_lines')} posições · "
               f"{v(engine, 'portfolio.n_identified')} identificadas · {constraints}</p>")
    # (1) Quanto custa
    fees = (engine.get("fees") or {}).get("summary") or {}
    if (fees.get("adm_disclosed_fixed_per_year_brl") is not None
            or fees.get("adm_disclosed_range_low_per_year_brl") is not None):
        out.append(f"<h3>Quanto custa</h3>{_fee_pair_html(engine)}<p class=cit>Só a taxa de administração divulgada; "
                   "fora dela: taxa de ETF do site, spread do crédito direto e taxa de performance. Não é o custo total. "
                   '<a href="#s-quanto-a-carteira-paga-em-taxas">Detalhe</a>.</p>')
    else:
        out.append("<h3>Quanto custa</h3><p>Não avaliado: nenhuma taxa de administração divulgada, fixa ou em faixa, para mostrar.</p>")
    # (2) Quanto do CDI entrega
    ret = engine.get("returns") or {}
    cov = next((i for i, c in enumerate(ret.get("coverage") or []) if c.get("id") == "12m"), None)
    if cov is not None:
        out.append(f"<h3>Retorno contra o CDI</h3><p>Retorno de 12 meses avaliado para "
                   f"{v(engine, f'returns.coverage[{cov}].n_evaluated')} de {v(engine, 'returns.n_lines')} posições, "
                   f"{v(engine, f'returns.coverage[{cov}].coverage_portfolio_value_pct')} da carteira. "
                   '<a href="#s-retorno-passado-contra-o-cdi">Resultado por posição</a>.</p>')
    # (3) O que exige ação: fixed points first (FGC, restatement, strong movement), then the risk rows
    points = _points_to_check(engine)
    kinds = {k for k, word in enumerate(("limite do FGC", "Informe reapresentado")) if any(word in x for x in points)}
    pts = points + _attention_lines(engine, kinds)
    out.append("<h3>O que pede atenção</h3>")
    if pts:
        more = len(pts) - PAGE_ONE_ATTENTION_LINES
        out.append("<ul>" + "".join(pts[:PAGE_ONE_ATTENTION_LINES]) + "</ul>")
        if more > 0:
            out.append(f'<p class=cit>Mais {more} na seção <a href="#s-o-que-pede-atencao">O que pede atenção</a>.</p>')
    else:
        out.append("<p>Nenhuma linha da tabela de riscos ficou em atenção ou moderado, e nenhum ponto fixo a conferir.</p>")
    # (4) O que não foi avaliado
    out.append("<h3>Não avaliado</h3><p>" + _not_assessed_sentence(engine)
               + ' <a href="#s-o-que-nao-foi-possivel-avaliar">Detalhes</a>.</p>')
    out.append('<h3>Nesta análise</h3><p class="toc">' + " · ".join(f'<a href="#{sid}">{e(t)}</a>' for sid, t in toc) + "</p>")
    out.append('<p class="cit">Não é recomendação de investimento. <a href="#aviso">Aviso ao final do relatório.</a></p></section>')
    return "".join(out)


_SVG_RE = re.compile(r"(<svg\b.*?</svg>)", re.DOTALL)
_LINE_ID_RE = re.compile(r"\bL(\d+)\b")


def _line_names(view: dict) -> dict[str, str]:
    """``L<n>`` to the instrument as printed in the statement, escaped; a name that two lines share keeps its
    statement order so the reader can tell them apart."""
    lines = [(str(ln.get("line_id")), str(ln.get("instrument") or "")) for ln in view.get("lines") or [] if ln.get("line_id")]
    count: dict[str, int] = {}
    for _lid, name in lines:
        count[name] = count.get(name, 0) + 1
    return {lid: e(name if count[name] == 1 else f"{name} (linha {lid[1:]} do extrato)") for lid, name in lines if name}


def _readable_lines(html_text: str, view: dict) -> str:
    """The engine's line ids (``L5``) are codes: in the reader's text each is the instrument's name, as the statement
    prints it. A name already printed beside its code is not doubled, and charts (SVG) keep their own labels."""
    names = _line_names(view)
    if not names:
        return html_text

    def swap(chunk: str) -> str:
        for lid, name in sorted(names.items(), key=lambda kv: -len(kv[0])):
            chunk = chunk.replace(f"{lid} {name}", name)
        return _LINE_ID_RE.sub(lambda m: names.get(f"L{m.group(1)}", m.group(0)), chunk)

    return "".join(part if _SVG_RE.fullmatch(part) else swap(part) for part in _SVG_RE.split(html_text))


def render_html(engine: dict, narrative: Narrative, assinatura: str | None = None) -> str:
    template = (TEMPLATES / "report.html").read_text(encoding="utf-8")
    css = (TEMPLATES / "report.css").read_text(encoding="utf-8")

    toc: list[tuple[str, str]] = []

    def section(title: str, body: str, listed: bool = True) -> str:
        sid = "s-" + re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFD", title.lower()).encode("ascii", "ignore").decode()).strip("-")
        if listed:
            toc.append((sid, title))
        return f'<section id="{sid}"><h2>{e(title)}</h2>\n{body}\n</section>'

    def f(key: str) -> str:
        return _findings_html(engine, narrative, key)

    # Report restructure, stage 3: the answers in the order a CIO asks (what needs attention, what it costs, what it
    # holds, what it returned, what tax applies, what was re-filed, what could not be assessed); the line-by-line
    # evidence, the full tables and the method go to the annex.
    corpo = [
        *([section("O que pede atenção", _risks_section(engine, compact=True) + f("riscos"))] if engine.get("risks") else []),
        *([section("Achados", f("achados"))]
          if narrative.status == "complete" and any(x.section == "achados" for x in narrative.kept) else []),
        *([section("Quanto a carteira paga em taxas", _fee_headline_section(engine) + f("taxas"))]
          if (engine.get("fees") or {}).get("summary") else []),
        section("O que a carteira tem", _exposure_section(engine, "body") + f("exposicao")),
        *([section("Concentração e liquidez", (_concentration_section(engine) if engine.get("concentration") else "")
                   + (_liquidity_section(engine) if engine.get("liquidity") else ""))]
          if engine.get("concentration") or engine.get("liquidity") else []),
        *([section("Retorno passado contra o CDI", _returns_summary(engine) + _contribution_html(engine, ("12m",)) + f("retornos"))]
          if engine.get("returns") else []),
        *([section("Taxa e imposto por posição", _tax_section(engine) + f("impostos"))] if engine.get("tax") else []),
        section("Informes reapresentados e movimento incomum",
                _restatements_section(engine) + f("reapresentacoes") + _risk_section(engine) + f("sinais_de_risco")),
        section("O que não foi possível avaliar", _unknowns_section(engine, narrative)),
    ]
    annex = [
        # #765: the Redator's summary findings left page 1, which is fixed text only
        *([section("Resumo escrito pelo redator", f("resumo"), listed=False)]
          if narrative.status == "complete" and any(x.section == "resumo" for x in narrative.kept) else []),
        section("Como cada posição foi identificada", _ident_section(engine) + f("identificacao"), listed=False),
        *([section("Crédito direto no registro da CVM", _credit_section(engine), listed=False)]
          if (engine.get("credit") or {}).get("lines") else []),
        section("Detalhe da exposição", _exposure_section(engine, "detail"), listed=False),
        section("Taxa por fundo", _fees_section(engine), listed=False),
        *([section("Todos os riscos e seus limites", _risks_section(engine), listed=False)] if engine.get("risks") else []),
        *([section("Retorno por posição em detalhe", _returns_section(engine, contribution="6m"), listed=False)]
          if engine.get("returns") else []),
        *([section("ETF comparável (não é recomendação)", _equivalents_section(engine) + f("equivalentes"), listed=False)]
          if engine.get("equivalents") else []),
        section("Metodologia e limitações", _method_section(engine, narrative), listed=False),
    ]
    toc.append(("apendice", "Anexo: evidência linha a linha e metodologia"))
    meta = (f"Data de referência da carteira: {v(engine, 'valuation_date')} · "
            f"Diagnóstico gerado em {v(engine, 'generated_at')}")
    aviso = ""
    if engine.get("illustrative"):
        aviso = ('<p class="aviso">Exemplo com dados ilustrativos: este relatório foi montado a partir de um JSON de teste '
                 "e não é o diagnóstico de uma carteira real.</p>")
    return fill(template, {
        "titulo": "SILO · Diagnóstico de carteira",
        "css": css,
        "meta": meta,
        "aviso": aviso,
        "corpo": _readable_lines(
            _resumo(engine, narrative, toc) + (section("Restrições declaradas do cliente", _client_fit_section(engine)) if engine.get("client_fit") else "")
            + "\n".join(corpo)
            + '<details id="apendice"><summary>Anexo: evidência linha a linha e metodologia</summary>' + "\n".join(annex) + "</details>", engine),
        "fontes": _sources(engine),
        "assinatura": e(signature(assinatura)),
        "aviso_legal": DISCLAIMER_HTML,
    })


# Backwards-compatible re-export; the WeasyPrint adapter lives in ``pdf.py``.
from src.portfolio.report.pdf import html_to_pdf  # noqa: E402, F401
