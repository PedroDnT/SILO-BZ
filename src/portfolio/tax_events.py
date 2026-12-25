"""Tax per event and per lot: IOF of the Anexo, IR on the gain net of IOF, versioned regimes, gross-up by flow (#1368).

Three parts, all offline and read only from the rule files of ``src/portfolio/rules/tax/``:

* **Event tax of a taxable comparator** (``iof_due``, ``taxable_event``). IOF (Decreto 6.306/2007, art. 32 and Anexo):
  ``daily_rate`` x days held x the amount redeemed, assigned or repriced, limited to the Anexo's percentage of the
  operation's positive income; zero from day 30 on, nothing on a gain of zero or a loss. IR on the gain net of that IOF,
  at the holding-period bracket of ``cdb.yaml`` counted in calendar days from the acquisition (the fiscal term).
* **Regime resolution** (``resolve``). ``any_of`` lists alternative conditions (Lei 15.588/2026: issued OR paid in
  from 2027). An instrument file's ``regimes`` list is versioned by vigência, evento, base,
  alíquota, teto and transição. On the event date and for one lot (acquisition and issue dates, market, fiscal
  profile), the first regime in force whose event and conditions the lot meets applies. A condition the lot cannot
  answer gives ``condicional`` with the missing field, the regime and its version. Every result carries regime,
  version, rules file, article, source and the reason. An IOF regime whose rate is ``{table: iof_30_day_table}``
  (LCI, #1402) gives the Anexo's income limit for the days held instead of one rate, and 0% from day 30.
* **Gross-up by flow** (``equivalent_gross_yield``, ``breakeven_spread``). The exempt title's net yield is the IRR of
  its flows. The taxable comparator is bought at par for the same cash on the same date (the whole cost at entry),
  pays coupons at the gross yield on the outstanding principal and returns principal on the title's amortization
  dates; each coupon pays IR (and IOF inside 30 days) on the date it is paid. The equivalent gross yield is the one
  whose after-tax IRR equals the title's net yield, within ``TOLERANCE``. The year fraction follows the indexer's
  convention (``du252`` with the caller's holidays, or ``dc365``). ``tax.py``'s X / (1 - alíquota) stays an
  approximation and says so.

**Modes.** ``vigente`` (the default) reads only the rule registry. ``pesquisa`` needs an explicit scenarios directory
(``load_scenarios``), never the registry's, marks every result it decides as a hypothesis and copies nothing back:
a scenario is not activated by a date, only by the mode. Nothing here reads the clock.
"""

from __future__ import annotations

import copy
import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

from src.portfolio.tax import GROSS_UP_APPROX_TEXT, RULES_DIR, REQUIRED_SOURCE_KEYS, RuleFile, covers

MODE_VIGENTE = "vigente"
MODE_PESQUISA = "pesquisa"
SCENARIO_SCHEMA = "silo.tax_scenario/0.1"
EVENTS = ("redemption", "assignment", "repricing", "coupon")
TAXES = ("ir", "iof")
CONDITION_KEYS = ("profile", "market", "acquisition_date_from", "acquisition_date_before", "issue_date_from",
                  "issue_date_before", "settlement_date_from", "settlement_date_before", "any_of")
_DATE_FIELD = {"acquisition": "acquisition_date", "issue": "issue_date", "settlement": "settlement_date"}
REGIME_KEYS = ("id", "tax", "version", "valid_from", "valid_to", "events", "conditions", "base", "rate", "cap",
               "transition", "source")
# Gross-up: the solver stops when the comparator's after-tax yield is within this of the title's net yield (a.a.).
TOLERANCE = 1e-9

# #1402: a regime whose ``rate`` is ``{table: iof_30_day_table}`` takes iof.yaml's Anexo for the days held on the event.
IOF_TABLE = "iof_30_day_table"

S_RESOLVED = "resolvido"
S_CONDITIONAL = "condicional"
S_NO_REGIME = "sem_regime"
FIELD_TEXT = {"acquisition_date": "data de aquisição", "issue_date": "data de emissão",
              "settlement_date": "data de integralização", "market": "mercado", "profile": "perfil fiscal"}


# ---------------------------------------------------------------------------
# Event tax of a taxable comparator.
# ---------------------------------------------------------------------------


def _iof_table(rules: dict[str, RuleFile]) -> tuple[RuleFile, dict]:
    iof = rules["iof"]
    return iof, iof.data["rules"]["iof_30_day_table"]


def iof_due(rules: dict[str, RuleFile], days: int, amount: float, gain: float) -> dict[str, Any]:
    """IOF of art. 32 on one redemption, assignment or repricing ``days`` after the acquisition.

    ``amount`` is the value redeemed, assigned or repriced; ``gain`` the operation's income. Both limits are returned;
    ``binding`` says which one decided. A day count the Anexo does not list (below 1) is not computed."""
    iof, t = _iof_table(rules)
    anexo = {int(r["day"]): int(r["income_limit_pct"]) for r in t["anexo"]}
    out: dict[str, Any] = {"days": days, "daily_rate_pct": float(t["daily_rate"]) * 100, "anexo_pct": None,
                           "amount_limit": None, "income_limit": None, "iof": None, "binding": None,
                           "status": S_RESOLVED, "reason": None,
                           "article": iof.article(t["source"]), "rule_source": iof.source(t["anexo_source"])}
    if days < 1:
        out.update(status=S_CONDITIONAL, reason=f"prazo de {days} dia(s): fora do Anexo, que começa no dia 1")
        return out
    if days >= int(t["window_days"]):
        out.update(anexo_pct=0, iof=0.0, binding="prazo", reason=f"{days} dias: a partir do dia 30 o limite é 0%")
        return out
    pct = anexo[days]
    out["anexo_pct"] = pct
    if gain <= 0:
        out.update(iof=0.0, binding="sem_ganho", reason="sem rendimento positivo: o limite do rendimento é zero")
        return out
    amount_limit = float(t["daily_rate"]) * days * amount
    income_limit = pct / 100 * gain
    out.update(amount_limit=amount_limit, income_limit=income_limit)
    if amount_limit < income_limit:
        out.update(iof=amount_limit, binding="valor", reason=f"{days} dia(s) x 1% ao dia sobre o valor")
    else:
        out.update(iof=income_limit, binding="rendimento", reason=f"{pct}% do rendimento (Anexo, dia {days})")
    return out


def ir_rate(rules: dict[str, RuleFile], days: int, instrument: str = "cdb") -> tuple[float, dict]:
    """The holding-period bracket of ``instrument``'s primary event for ``days`` calendar days held."""
    ev = rules[instrument].primary()
    for row in ev["rate"]["rows"]:
        if row["max"] is None or days <= int(row["max"]):
            return float(row["rate"]), row
    raise ValueError(f"{instrument}: no bracket for {days} days")


def taxable_event(rules: dict[str, RuleFile], acquisition: dt.date, event_date: dt.date, amount: float, cost: float,
                  instrument: str = "cdb") -> dict[str, Any]:
    """IOF then IR on one redemption of a taxable comparator: IR base = gain - IOF, never below zero."""
    days = (event_date - acquisition).days
    gain = amount - cost
    iof = iof_due(rules, days, amount, gain)
    rf = rules[instrument]
    ev = rf.primary()
    rate, row = ir_rate(rules, days, instrument)
    out: dict[str, Any] = {"days": days, "amount": amount, "cost": cost, "gain": gain, "iof": iof,
                           "ir": {"rate_pct": rate * 100, "bracket": {"min": row["min"], "max": row["max"]},
                                  "base": None, "ir": None, "term": "dias corridos desde a aquisição",
                                  "article": rf.article(ev["source"]), "rule_source": rf.source(ev["source"])},
                           "net": None, "status": iof["status"], "reason": iof["reason"]}
    if iof["iof"] is None:
        return out
    base = max(gain - iof["iof"], 0.0)
    out["ir"].update(base=base, ir=rate * base)
    out["net"] = amount - iof["iof"] - rate * base
    return out


# ---------------------------------------------------------------------------
# Regimes.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Lot:
    """One acquisition of a position. ``None`` is "not informed", never a default."""

    acquisition_date: dt.date | None = None
    issue_date: dt.date | None = None
    market: str | None = None  # "primario" | "secundario"
    # The title's integralização (first payment by an investor), not this holder's purchase: a lot bought on the
    # secondary market keeps the title's date (#1371).
    settlement_date: dt.date | None = None
    profile: str | None = None  # "pf"


def check_regimes(name: str, regimes: list[dict], source_ids: set[str]) -> None:
    for r in regimes:
        missing = [k for k in REGIME_KEYS if k not in r]
        if missing:
            raise ValueError(f"{name}: regime {r.get('id')!r} lacks {missing}")
        if r["tax"] not in TAXES:
            raise ValueError(f"{name}: regime {r['id']!r} tax {r['tax']!r}")
        bad = [e for e in r["events"] if e not in EVENTS]
        if bad:
            raise ValueError(f"{name}: regime {r['id']!r} unknown event(s) {bad}")
        cond = r["conditions"] or {}
        unknown = [k for k in cond if k not in CONDITION_KEYS]
        unknown += [k for sub in cond.get("any_of", []) for k in sub if k not in CONDITION_KEYS or k == "any_of"]
        if unknown:
            raise ValueError(f"{name}: regime {r['id']!r} unknown condition(s) {unknown}")
        srcs = {r["source"]} | ({(r["transition"] or {}).get("source")} - {None})
        if srcs - source_ids:
            raise ValueError(f"{name}: regime {r['id']!r} cites undefined source(s) {sorted(srcs - source_ids)}")
        if isinstance(r["rate"], dict):
            # #1402: the only table a regime may name is iof.yaml's Anexo, and the days held need an acquisition date
            if r["tax"] != "iof" or r["rate"] != {"table": IOF_TABLE}:
                raise ValueError(f"{name}: regime {r['id']!r} rate {r['rate']!r}: only {{table: {IOF_TABLE}}} for IOF")
            if "acquisition_date_from" not in (r["conditions"] or {}):
                raise ValueError(f"{name}: regime {r['id']!r} reads the Anexo but has no acquisition_date_from")
        elif not isinstance(r["rate"], (int, float)) or isinstance(r["rate"], bool):
            raise ValueError(f"{name}: regime {r['id']!r} rate {r['rate']!r}")


@dataclass(frozen=True)
class Scenario:
    """A research scenario: hypothetical regimes for one instrument, outside the rule registry."""

    scenario_id: str
    instrument: str
    label: str
    file: str
    data: dict = field(repr=False)

    def source(self, sid: str) -> dict[str, Any]:
        for s in self.data["sources"]:
            if s["id"] == sid:
                return {"rules_file": self.file, "source_id": sid, "act": s["act"], "article": s["article"],
                        "url": s["url"], "quote": s["quote"]}
        raise KeyError(f"{self.scenario_id}: unknown source id {sid!r}")


def load_scenarios(scenarios_dir: Path) -> list[Scenario]:
    """Every ``*.yaml`` research scenario of an explicit directory, which may not be the rule registry."""
    d = Path(scenarios_dir).resolve()
    if d == RULES_DIR.resolve() or RULES_DIR.resolve() in d.parents:
        raise ValueError("research scenarios cannot live in the rule registry (src/portfolio/rules/tax)")
    out = []
    for path in sorted(d.glob("*.yaml")):
        data = yaml.safe_load(path.read_bytes())
        if data.get("schema") != SCENARIO_SCHEMA or data.get("hypothetical") is not True:
            raise ValueError(f"{path.name}: a scenario needs schema {SCENARIO_SCHEMA!r} and hypothetical: true")
        ids = set()
        for s in data.get("sources") or []:
            gaps = [k for k in REQUIRED_SOURCE_KEYS if not s.get(k)]
            if gaps:
                raise ValueError(f"{path.name}: source {s.get('id')!r} lacks {gaps}")
            ids.add(s["id"])
        check_regimes(path.name, data.get("regimes") or [], ids)
        out.append(Scenario(data["scenario_id"], data["instrument"], data["label"], str(path), data))
    return out


def _date(x: Any) -> dt.date:
    return x if isinstance(x, dt.date) else dt.date.fromisoformat(str(x))


def _conditions(cond: dict | None, lot: Lot) -> tuple[bool | None, list[str], list[str]]:
    """(met: True / False / None when undecidable, missing lot fields, what was checked)."""
    missing, checked, met = [], [], True
    for key, val in (cond or {}).items():
        if key == "any_of":
            # one alternative met is enough, even when another cannot be answered
            subs = [_conditions(sub, lot) for sub in val]
            hit = next((s for s in subs if s[0] is True), None)
            if hit:
                checked += hit[2]
                continue
            for ok, gaps, seen in subs:
                checked += seen
                missing += [g for g in gaps if g not in missing]
            met = met and any(ok is None for ok, _, _ in subs)
            continue
        if key in ("profile", "market"):
            have = getattr(lot, key)
            if have is None:
                missing.append(key)
                continue
            ok = have in val
            checked.append(f"{FIELD_TEXT[key]} {have} {'em' if ok else 'fora de'} {', '.join(val)}")
        else:
            attr = _DATE_FIELD[key.rsplit("_date_", 1)[0]]
            have = getattr(lot, attr)
            if have is None:
                missing.append(attr)
                continue
            lim = _date(val)
            ok = have >= lim if key.endswith("_from") else have < lim
            rel = "a partir de" if key.endswith("_from") else "antes de"
            checked.append(f"{FIELD_TEXT[attr]} {have.isoformat()}, condição {rel} {lim.isoformat()} "
                           f"{'atendida' if ok else 'não atendida'}")
        met = met and ok
    if not met:
        return False, missing, checked
    return (None if missing else True), missing, checked


def _result(regime: dict, owner: RuleFile | Scenario, status: str, event: str, on: dt.date, checked: list[str],
            missing: list[str], hypothesis: bool) -> dict[str, Any]:
    src = owner.source(regime["source"])
    tr = regime.get("transition")
    table = isinstance(regime["rate"], dict)
    out = {
        "tax": regime["tax"], "status": status, "event": event, "event_date": on.isoformat(),
        "regime": regime["id"], "version": regime["version"],
        "valid_from": str(regime["valid_from"]), "valid_to": regime["valid_to"],
        "rules_file": src["rules_file"], "rules_version": owner.data.get("version"),
        "base": regime["base"],
        "rate_pct": float(regime["rate"]) * 100 if status == S_RESOLVED and not table else None,
        "exempt": bool(regime.get("exempt")) if status == S_RESOLVED else None,
        "cap": regime["cap"], "transition": (tr or {}).get("text"),
        "transition_rule_source": owner.source(tr["source"]) if tr and tr.get("source") else None,
        "article": f"{src['act']}, {src['article']}", "rule_source": src,
        "checked": checked, "missing": missing, "hypothesis": hypothesis,
        "scenario": owner.scenario_id if isinstance(owner, Scenario) else None,
    }
    if status == S_RESOLVED:
        what = "isento" if out["exempt"] else ("tabela do Anexo" if table else f"alíquota {out['rate_pct']:g}%")
        out["reason"] = f"{what}: regime {regime['id']} v{regime['version']} em vigor em {on.isoformat()}" + (
            f"; {'; '.join(checked)}" if checked else "")
    else:
        out["reason"] = (f"falta {', '.join(FIELD_TEXT[m] for m in missing)} para decidir o regime {regime['id']} "
                         f"v{regime['version']}"
                         + (f"; {'; '.join(checked)}" if checked else ""))
    if hypothesis:
        out["reason"] = f"hipótese de pesquisa ({out['scenario']}): {out['reason']}"
    return out


def _table_result(rules: dict[str, RuleFile], regime: dict, owner: RuleFile | Scenario, event: str, on: dt.date,
                  lot: Lot, checked: list[str], hypothesis: bool) -> dict[str, Any]:
    """#1402: a regime that reads iof.yaml's Anexo. Inside 30 days the result is the daily rate and the Anexo's limit
    of the income for the days held (no single rate); from day 30 the Anexo's limit is 0%, so the rate is zero. A day
    count the Anexo does not list (below 1) is not decided."""
    iof, t = _iof_table(rules)
    days = (on - lot.acquisition_date).days
    anexo = {int(r["day"]): int(r["income_limit_pct"]) for r in t["anexo"]}
    out = _result(regime, owner, S_RESOLVED, event, on, checked, [], hypothesis)
    out.update(days_held=days, daily_rate_pct=float(t["daily_rate"]) * 100, income_limit_pct=None,
               anexo_article=iof.article(t["anexo_source"]), anexo_rule_source=iof.source(t["anexo_source"]))
    tail = f"regime {regime['id']} v{regime['version']} em vigor em {on.isoformat()}" + (
        f"; {'; '.join(checked)}" if checked else "")
    if days < 1:
        out.update(status=S_CONDITIONAL, exempt=None,
                   reason=f"prazo de {days} dia(s): fora do Anexo, que começa no dia 1; {tail}")
    elif days >= int(t["window_days"]):
        out.update(rate_pct=0.0, income_limit_pct=0,
                   reason=f"alíquota 0%: {days} dias, a partir do dia 30 o limite do Anexo é 0%; {tail}")
    else:
        pct = anexo[days]
        out.update(income_limit_pct=pct,
                   reason=f"{out['daily_rate_pct']:g}% ao dia sobre o valor, limitado a {pct}% do rendimento "
                          f"(Anexo, dia {days}): {tail}")
    if hypothesis:
        out["reason"] = f"hipótese de pesquisa ({out['scenario']}): {out['reason']}"
    return out


def resolve(rules: dict[str, RuleFile], instrument: str, tax: str, lot: Lot, on: dt.date, event: str = "redemption",
            mode: str = MODE_VIGENTE, scenarios: Iterable[Scenario] | None = None) -> dict[str, Any]:
    """The regime of ``tax`` for one lot of ``instrument`` on the event date.

    ``vigente`` ignores ``scenarios``; ``pesquisa`` requires them and tries them before the registry. The rule dicts are
    never written to."""
    if mode not in (MODE_VIGENTE, MODE_PESQUISA):
        raise ValueError(f"mode {mode!r}")
    if event not in EVENTS:
        raise ValueError(f"event {event!r}")
    if mode == MODE_PESQUISA and scenarios is None:
        raise ValueError("pesquisa needs an explicit list of scenarios (load_scenarios)")
    rf = rules[instrument]
    pool: list[tuple[dict, RuleFile | Scenario, bool]] = []
    if mode == MODE_PESQUISA:
        for sc in scenarios or []:
            if sc.instrument == instrument:
                pool += [(copy.deepcopy(r), sc, True) for r in sc.data.get("regimes") or [] if r["tax"] == tax]
    pool += [(copy.deepcopy(r), rf, False) for r in rf.data.get("regimes") or [] if r["tax"] == tax]
    not_met: list[str] = []
    for regime, owner, hyp in pool:
        if not covers(regime["valid_from"], regime["valid_to"], on) or event not in regime["events"]:
            continue
        met, missing, checked = _conditions(regime.get("conditions"), lot)
        if met is True and isinstance(regime["rate"], dict):
            return _table_result(rules, regime, owner, event, on, lot, checked, hyp)
        if met is True:
            return _result(regime, owner, S_RESOLVED, event, on, checked, missing, hyp)
        if met is None:
            return _result(regime, owner, S_CONDITIONAL, event, on, checked, missing, hyp)
        not_met.append(f"{regime['id']} v{regime['version']}: " + "; ".join(checked))
    return {"tax": tax, "status": S_NO_REGIME, "event": event, "event_date": on.isoformat(), "regime": None,
            "version": None, "rules_file": rf.file, "rules_version": rf.data.get("version"), "rate_pct": None,
            "exempt": None, "article": None, "rule_source": None, "hypothesis": False, "scenario": None,
            "checked": not_met, "missing": [],
            "reason": "nenhum regime registrado se aplica ao lote" + (f" ({' | '.join(not_met)})" if not_met else "")}


def resolve_lot(rules: dict[str, RuleFile], instrument: str, lot: Lot, on: dt.date, event: str = "redemption",
                mode: str = MODE_VIGENTE, scenarios: Iterable[Scenario] | None = None) -> dict[str, Any]:
    """IR and IOF of one lot on one event."""
    scen = list(scenarios) if scenarios is not None else None
    return {"mode": mode, "instrument": instrument, "event": event, "event_date": on.isoformat(),
            "hypothesis": mode == MODE_PESQUISA,
            "results": [resolve(rules, instrument, t, lot, on, event, mode, scen) for t in TAXES]}


# ---------------------------------------------------------------------------
# Gross-up by flow.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Convention:
    """Year fraction of the indexer: ``du252`` (business days / 252, holidays given by the caller) or ``dc365``."""

    basis: str
    holidays: frozenset = frozenset()

    def __post_init__(self):
        if self.basis not in ("du252", "dc365"):
            raise ValueError(f"basis {self.basis!r}")

    def years(self, d0: dt.date, d1: dt.date) -> float:
        if self.basis == "dc365":
            return (d1 - d0).days / 365
        n, d = 0, d0
        while d < d1:
            d += dt.timedelta(days=1)
            if d.weekday() < 5 and d not in self.holidays:
                n += 1
        return n / 252


@dataclass(frozen=True)
class Flow:
    """One payment of the exempt title: its amount and the part of the notional it returns."""

    date: dt.date
    amount: float
    principal: float = 0.0


def _solve(f, lo: float, hi: float, tol: float = 1e-14) -> float:
    flo = f(lo)
    if flo * f(hi) > 0:
        raise ValueError("no root in the bracket")
    for _ in range(300):
        mid = (lo + hi) / 2
        fm = f(mid)
        if abs(hi - lo) < tol or fm == 0:
            return mid
        if (fm < 0) == (flo < 0):
            lo, flo = mid, fm
        else:
            hi = mid
    return (lo + hi) / 2


def irr(entry: dt.date, price: float, cash: list[tuple[dt.date, float]], conv: Convention) -> float:
    """Annual rate r with price = sum(cf / (1 + r) ** years(entry, date))."""
    ts = [(conv.years(entry, d), cf) for d, cf in cash]
    return _solve(lambda r: sum(cf / (1 + r) ** t for t, cf in ts) - price, -0.99, 10.0)


def comparator_flows(entry: dt.date, price: float, flows: list[Flow], notional: float, gross: float,
                     conv: Convention) -> list[dict]:
    """The taxable comparator bought at par for ``price`` on ``entry``: coupon = outstanding x ((1 + y) ** t - 1) on
    each flow date, principal returned in the title's proportions."""
    out, outstanding, prev = [], price, entry
    for f in flows:
        coupon = outstanding * ((1 + gross) ** conv.years(prev, f.date) - 1)
        amort = price * f.principal / notional
        out.append({"date": f.date, "coupon": coupon, "amortization": amort})
        outstanding -= amort
        prev = f.date
    return out


def comparator_after_tax(rules: dict[str, RuleFile], entry: dt.date, cflows: list[dict]) -> list[tuple[dt.date, float]]:
    """Each comparator payment after its IOF and IR (the coupon is the gain; principal returns cost at par)."""
    out = []
    for c in cflows:
        amount = c["coupon"] + c["amortization"]
        ev = taxable_event(rules, entry, c["date"], amount, c["amortization"])
        if ev["net"] is None:
            raise ValueError(f"{c['date']}: {ev['reason']}")
        out.append((c["date"], ev["net"]))
    return out


def comparator_net_yield(rules: dict[str, RuleFile], entry: dt.date, price: float, flows: list[Flow], notional: float,
                         gross: float, conv: Convention) -> float:
    cf = comparator_after_tax(rules, entry, comparator_flows(entry, price, flows, notional, gross, conv))
    return irr(entry, price, cf, conv)


def _check_flows(flows: list[Flow], notional: float, entry: dt.date) -> None:
    if not flows or any(f.date <= entry for f in flows):
        raise ValueError("flows must be after the entry date")
    if sorted(f.date for f in flows) != [f.date for f in flows]:
        raise ValueError("flows must be in date order")
    if abs(sum(f.principal for f in flows) - notional) > 1e-9 * max(notional, 1):
        raise ValueError("the flows' principal must add up to the notional")


def equivalent_gross_yield(rules: dict[str, RuleFile], entry: dt.date, price: float, flows: list[Flow],
                           notional: float, conv: Convention) -> dict[str, Any]:
    """Net yield of the exempt title and the taxable comparator's equivalent gross yield, by flow."""
    _check_flows(flows, notional, entry)
    net = irr(entry, price, [(f.date, f.amount) for f in flows], conv)
    gross = _solve(lambda y: comparator_net_yield(rules, entry, price, flows, notional, y, conv) - net, net, 10.0)
    check = comparator_net_yield(rules, entry, price, flows, notional, gross, conv)
    if abs(check - net) > TOLERANCE:
        raise ValueError(f"gross-up did not converge: {check} vs {net}")
    cdb = rules["cdb"]
    ev = cdb.primary()
    return {"method": "fluxo", "approximation": False, "replaces": GROSS_UP_APPROX_TEXT, "net_yield": net, "gross_equivalent_yield": gross,
            "comparator_net_yield": check, "tolerance": TOLERANCE, "convention": conv.basis,
            "tax_term": "dias corridos da data de entrada até cada fluxo",
            "cost": "custo inteiro na entrada; o principal devolvido ao par não tem ganho",
            "n_flows": len(flows), "article": cdb.article(ev["source"]), "rule_source": cdb.source(ev["source"])}


def breakeven_spread(equivalent: dict[str, Any], index_rate: float, form: str, title_spread: float | None = None,
                     conv_days: int = 252) -> dict[str, Any]:
    """The comparator's spread over a flat projected index that gives the equivalent gross yield.

    ``indice_mais``: (1 + y) = (1 + index) x (1 + spread). ``pct_indice``: (1 + y) ** (1/252) - 1 =
    pct x ((1 + index) ** (1/252) - 1)."""
    y = equivalent["gross_equivalent_yield"]
    if form == "indice_mais":
        s = (1 + y) / (1 + index_rate) - 1
    elif form == "pct_indice":
        s = ((1 + y) ** (1 / conv_days) - 1) / ((1 + index_rate) ** (1 / conv_days) - 1)
    else:
        raise ValueError(f"form {form!r}")
    return {"form": form, "index_rate": index_rate, "breakeven_spread": s, "title_spread": title_spread,
            "gross_equivalent_yield": y, "net_yield": equivalent["net_yield"]}


def yield_from_spread(index_rate: float, spread: float, form: str, conv_days: int = 252) -> float:
    if form == "indice_mais":
        return (1 + index_rate) * (1 + spread) - 1
    if form == "pct_indice":
        return (1 + spread * ((1 + index_rate) ** (1 / conv_days) - 1)) ** conv_days - 1
    raise ValueError(f"form {form!r}")
