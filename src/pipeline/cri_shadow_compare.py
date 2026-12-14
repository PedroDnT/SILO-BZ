"""Replay two zero-cost readers over the same captured CRI register day. Output is review evidence."""

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.parsers.cri_registry_evidence import _valid_isin
from src.parsers.pgfn import exact_cnpj
from src.pipeline.capture_filing_evidence import store_content

VERSION = "cri-shadow-compare/1"
TZ = ZoneInfo("America/Sao_Paulo")
CODE = re.compile(r"(?<!\w)(?:[0-9]{2}[A-L][0-9]{7}|[A-Z]{2}[0-9A-Z]{9}[0-9])(?!\w)")
CETIP = re.compile(r"[0-9]{2}[A-L][0-9]{7}")
MONTH = r"(?:janeiro|fevereiro|março|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)"
DATE = rf"(?:[0-9]{{1,2}}/[0-9]{{1,2}}(?:/[0-9]{{2,4}})?|[0-9]{{1,2}}\s+de\s+{MONTH}(?:\s+de\s+[0-9]{{4}})?)"
# Vocabulary is shared by both readers. A lexical hit expresses neither polarity nor performance.
SIGNALS = {
    "assembly": r"assembleias?|assembléias?|convocaç(?:ão|ões)|deliberaç(?:ão|ões)|AGTs?",
    "waiver": r"waivers?|dispensas?|perd(?:ão|ões)",
    "default": r"inadimpl(?:emento|ência)|inadimplementos?|descumprimentos?|cross[- ]default|atraso(?:s)?",
    "acceleration": r"vencimento\s+antecipado|resgate\s+antecipado",
    "restructuring": r"reestruturaç(?:ão|ões)|repactuaç(?:ão|ões)|renegociaç(?:ão|ões)|prorrogaç(?:ão|ões)|carência",
    "collateral": r"execuç(?:ão|ões)\s+d[ae]\s+garantia|excuss(?:ão|ões)|recomposiç(?:ão|ões)|reforço\s+de\s+garantia",
    "liquidation": r"liquidaç(?:ão|ões)|amortizaç(?:ão|ões)\s+extraordinári[ao]s?",
    "notice": r"fatos?\s+relevantes?|eventos?\s+de\s+avaliação",
}
TERMS = re.compile(r"\b(?:" + "|".join(f"(?P<{k}>{v})" for k, v in SIGNALS.items()) + r")\b", re.IGNORECASE)
QUALIFIERS = re.compile(
    rf"\b(?:(?P<deadline>(?:até(?:\s+o\s+dia)?|prazo\s+de|encerrando-se(?:,\s+portanto,)?\s+em|data[- ]limite\s+de)\s+(?:{DATE}|[0-9]+\s+dias?(?:\s+úteis)?))"
    r"|(?P<condition>desde\s+que|condicionad[oa]s?\s+[aà]|sob\s+(?:a\s+)?condição|mediante))\b", re.IGNORECASE,
)
PUBLIC_FIELDS = ("title", "category", "type", "species")
REGISTRY_FIELDS = (
    "issuer_cnpj", "certificate", "mapping_reference_date", "mapping_record_number",
    "mapping_version", "registry_year", "series", "class",
)


def instant(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError(f"timezone missing: {value!r}")
    return parsed


def digest(data):
    return hashlib.sha256(data).hexdigest()


def positions_by_code(watchlist):
    funds = {(f["fund_cnpj"], f["fnet_id"]): f for f in watchlist["funds"]}
    index, aliases = {}, defaultdict(set)
    for row in watchlist["positions"]:
        code, fund_key = row["cetip"], (row["fund_cnpj"], row["fnet_id"])
        if not CETIP.fullmatch(code) or exact_cnpj(fund_key[0]) != fund_key[0]:
            raise ValueError("invalid frozen holding key")
        fund = funds[fund_key]
        instant(fund["delivered_at"])
        owner = {key: fund[key] for key in ("fund_cnpj", "fnet_id", "source_url", "reference_date", "delivered_at", "pdf_sha256")}
        owner.update({key: row[key] for key in ("page", "line", "nav_pct")})
        if "source_line_sha256" in row:
            owner["source_line_sha256"] = row["source_line_sha256"]
        identity = index.setdefault(code, {"cetip": code, "isin": None, "owners": [], "mapping_status": row["mapping_status"]})
        # The freeze may record an unresolved CETIP. Its direct PDF mentions stay eligible.
        if row["isin"] is not None:
            if row["mapping_status"] != "matched" or not _valid_isin(row["isin"]) or not row["certificate"] or not exact_cnpj(row["issuer_cnpj"]):
                raise ValueError("ISIN alias lacks a validated register identity")
            if identity["isin"] and identity["isin"] != row["isin"]:
                raise ValueError("conflicting ISINs for one frozen CETIP")
            identity.update({k: row.get(k) for k in ("isin", *REGISTRY_FIELDS)})
            aliases[row["isin"]].add(code)
        identity["owners"].append(owner)
        aliases[code].add(code)
    # Multiple CETIPs for one series label cannot establish which traded position is involved.
    return index, {alias: next(iter(codes)) for alias, codes in aliases.items() if len(codes) == 1}


def citation(text, match, *, page=None, field=None):
    start, end = match.span()
    left, right = max(0, start - 130), min(len(text), end + 210)
    return {"page": page, "field": field, "start": start, "end": end, "term": match[0],
            "quote": text[left:right], "quote_start": left, "quote_end": right}


def extract(doc, aliases):
    pdf, registered = defaultdict(list), defaultdict(list)
    events, qualifiers = [], []
    pages = doc["pages"]
    if not isinstance(pages, list) or not all(isinstance(p, str) for p in pages):
        raise ValueError("capture must provide original native page strings")
    for number, page in enumerate(pages, 1):
        for match in CODE.finditer(page):
            code = aliases.get(match[0])
            if code:
                pdf[code].append({"route": "pdf_exact", "value": match[0], **citation(page, match, page=number)})
        for match in TERMS.finditer(page):
            events.append({"family": match.lastgroup, **citation(page, match, page=number)})
        for match in QUALIFIERS.finditer(page):
            qualifiers.append({"family": match.lastgroup, **citation(page, match, page=number)})
    for field in PUBLIC_FIELDS:
        value = doc.get(field)
        if value:
            for match in TERMS.finditer(value):
                events.append({"family": match.lastgroup, **citation(value, match, field=field)})
    if doc["identifier_evidence"] and len(set(doc["certificate_ids"])) != 1:
        raise ValueError("FNET certificate label must identify one distinct ISIN")
    for proof in doc["identifier_evidence"]:
        alias = proof["value"]
        if alias not in aliases:
            continue
        raw, start, end = proof["raw_value"], proof["start"], proof["end"]
        if (proof["field"] != "descricaoFundo" or raw != doc["metadata"].get("descricaoFundo")
                or type(start) is not int or type(end) is not int
                or not (0 <= start < end <= len(raw)) or raw[start:end] != alias
                or CODE.fullmatch(raw, start, end) is None
                or (end < len(raw) and (raw[end].isalnum() or raw[end] == "_"))):
            raise ValueError("FNET certificate evidence does not reproduce the register field")
        if proof["scheme"] == "ISIN" and alias in doc["certificate_ids"] and _valid_isin(alias):
            registered[aliases[alias]].append({"route": "fnet_certificate_isin", **proof})
    return pdf, registered, events, qualifiers


def compare_document(doc, index, aliases, membership, *, day, starts, ends, compared, historical):
    fid, published = doc["id"], doc["published_at"]
    if type(fid) is not int or fid <= 0 or doc["source_url"] != f"https://fnet.bmfbovespa.com.br/fnet/publico/exibirDocumento?id={fid}":
        raise ValueError("invalid FNET source locator")
    observed = instant(doc["observed_at"])
    pub = instant(published) if published else None
    if pub and (pub.astimezone(TZ).date() != day or pub > observed):
        raise ValueError("publication timestamp outside declared day or after capture")
    if observed > compared:
        raise ValueError("paired comparison cannot precede source capture")
    if doc["sha256"] is not None and not re.fullmatch(r"[0-9a-f]{64}", doc["sha256"]):
        raise ValueError("invalid PDF hash")
    readable = any(p.strip() for p in doc["pages"])
    if readable and (doc["status"] != "ok" or doc["sha256"] is None):
        raise ValueError("native text lacks a successful original capture")
    pdf, register, events, qualifiers = extract(doc, aliases)
    # Freeze this supplemental free lookup before adding scoped certificate queries.
    label_codes = set(register)
    for link in membership:
        if link["version"] != doc["version"] or not pub or instant(link["delivered_at"]) != pub:
            # An instrument may be registered for a different version under the same document id.
            continue
        if link["isin"] in aliases:
            register[aliases[link["isin"]]].append({"route": "exact_catalog_membership", **link})
    result = {key: doc.get(key) for key in ("id", "sha256", "source_url", "published_at", "observed_at", "status", *PUBLIC_FIELDS)}
    result.update(version=doc.get("version"), text_receipt_sha256=doc.get("text_receipt_sha256"),
                  eligible_for_trial=bool(not historical and pub and starts <= pub < ends),
                  native_readable=readable, blank_pages=sum(not p.strip() for p in doc["pages"]),
                  sampled_neither=False, arms={})
    for arm in ("baseline", "silo"):
        sources = set(pdf) if arm == "baseline" else set(pdf) | set(register)
        candidates = []
        for code in sorted(sources) if events else ():
            identity = index[code]
            as_of = pub.astimezone(TZ).date() if pub else None
            disclosed = [o for o in identity["owners"] if pub and instant(o["delivered_at"]) <= pub
                         and date.fromisoformat(o["reference_date"]) <= as_of]
            candidate = {"cetip": code, "isin": identity["isin"], "status": "candidate_for_review",
                         "owners": disclosed, "identifier_evidence": pdf.get(code, []) + (register.get(code, []) if arm == "silo" else []),
                         "event_evidence": events}
            if arm == "silo":
                candidate.update(registry_identity={k: identity.get(k) for k in ("mapping_status", *REGISTRY_FIELDS)},
                                 qualifier_evidence=qualifiers)
            candidates.append(candidate)
        result["arms"][arm] = {"candidates": candidates, "detected_at": compared.isoformat() if candidates else None,
                              "detected_after_trial": compared >= ends if candidates else None}
    result["comparison"] = {
        (True, True): "both", (True, False): "baseline_only", (False, True): "silo_only", (False, False): "neither",
    }[tuple(bool(result["arms"][name]["candidates"]) for name in ("baseline", "silo"))]
    direct = {c["cetip"] for c in result["arms"]["baseline"]["candidates"]}
    linked = {c["cetip"] for c in result["arms"]["silo"]["candidates"]}
    free = direct | (label_codes if events else set())
    extra = linked - direct
    result["public_label_control"] = {
        "candidate_cetips": sorted(free),
        "silo_extra_also_in_free_label": sorted(extra & free),
        "silo_extra_requiring_scoped_membership": sorted(extra - free),
    }
    return result


def membership_by_filing(receipt, day, compared):
    by_filing = defaultdict(list)
    if receipt is None:
        return by_filing
    if receipt["format"] != "cri-shadow-membership/1" or receipt["day"] != day.isoformat():
        raise ValueError("membership receipt day or format mismatch")
    if instant(receipt["observed_at"]) > compared:
        raise ValueError("membership receipt observed after detection")
    selected = set(receipt["selected_ids"])
    for link in receipt["links"]:
        fid, observed = link["fnet_id"], instant(link["observed_at"])
        control = receipt["controls"][link["method"]]
        if not control["passed"]:
            raise ValueError("catalog membership negative control failed")
        clocks = (instant(link["register_observed_at"]), instant(link["catalog_observed_at"]),
                  instant(receipt["docket_observed_at"]), instant(control["observed_at"]), instant(receipt["catalog_frozen_at"]))
        if (fid not in selected or not _valid_isin(link["isin"]) or observed != max(clocks)
                or observed > compared or not re.fullmatch(r"[0-9a-f]{64}", link["register_receipt_sha256"])):
            raise ValueError("unqualified catalog membership link")
        by_filing[fid].append(link)
    return by_filing


def compare(watchlist, observations, day, *, compared, watchlist_sha, observations_sha, sample_per_stratum=2, historical=False, membership=None):
    if sample_per_stratum < 1:
        raise ValueError("audit at least one filing per nonempty neither stratum")
    starts, ends = instant(watchlist["starts_at"]), instant(watchlist["ends_at"])
    if starts >= ends or compared.utcoffset() is None:
        raise ValueError("invalid trial or comparison clock")
    catalog = membership_by_filing(membership, day, compared)
    index, aliases = positions_by_code(watchlist)
    seen, rows = set(), []
    for doc in observations:
        key = doc["id"], doc["sha256"]
        if key in seen:
            raise ValueError(f"duplicate observed filing version {key}")
        seen.add(key)
        rows.append(compare_document(doc, index, aliases, catalog[doc["id"]], day=day, starts=starts, ends=ends, compared=compared, historical=historical))
    if membership is not None and set(membership["selected_ids"]) != {r["id"] for r in rows}:
        raise ValueError("membership and comparison do not have the same eligible docket")
    groups = defaultdict(list)
    for row in rows:
        stratum = "unreadable" if not row["native_readable"] else "mixed" if row["blank_pages"] else "readable"
        row["audit_stratum"] = stratum
        if row["comparison"] == "neither":
            seed = f"{VERSION}|{watchlist_sha}|{day.isoformat()}|{row['id']}|{row['sha256']}"
            groups[(row["eligible_for_trial"], stratum)].append((digest(seed.encode()), row))
    for group in groups.values():
        for _, row in sorted(group, key=lambda entry: entry[0])[:sample_per_stratum]:
            row["sampled_neither"] = True
    supplemental = {
        "unit": "filing_version_and_watchlist_cetip", "documents": len(rows),
        "documents_with_candidates": sum(bool(r["public_label_control"]["candidate_cetips"]) for r in rows),
        "candidates": sum(len(r["public_label_control"]["candidate_cetips"]) for r in rows),
        "silo_extra_also_in_free_label": sum(len(r["public_label_control"]["silo_extra_also_in_free_label"]) for r in rows),
        "silo_extra_requiring_scoped_membership": sum(len(r["public_label_control"]["silo_extra_requiring_scoped_membership"]) for r in rows),
    }
    return {"schema_version": 1, "methods_version": VERSION, "public_label_control": supplemental, "trial_id": watchlist["trial_id"],
            "trial_starts_at": starts.isoformat(), "trial_ends_at": ends.isoformat(),
            "day": day.isoformat(), "compared_at": compared.isoformat(), "historical": historical,
            "comparison_outside_trial": not starts <= compared < ends,
            "watchlist_sha256": watchlist_sha, "observations_sha256": observations_sha,
            "sample_per_stratum": sample_per_stratum, "counts": dict(Counter(r["comparison"] for r in rows)),
            "rows": rows}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--watchlist", type=Path, required=True)
    ap.add_argument("--observations", type=Path, required=True)
    ap.add_argument("--day", type=date.fromisoformat, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--sample-per-stratum", type=int, default=2)
    ap.add_argument("--membership", "--catalog-links", type=Path, help="Immutable certificate membership receipt for this source day.")
    ap.add_argument("--docket", type=Path, help="Collector day receipt, used to authenticate shared population and catch-up state.")
    ap.add_argument("--historical", action="store_true", help="Exclude every resulting row from prospective scoring.")
    args = ap.parse_args()
    watchlist, observations = args.watchlist.read_bytes(), args.observations.read_bytes()

    def receipt(path):
        data = path.read_bytes()
        if path.name != f"{digest(data)}.json":
            raise ValueError(f"content-addressed receipt mismatch: {path}")
        return json.loads(data)

    membership = receipt(args.membership) if args.membership else None
    docket = receipt(args.docket) if args.docket else None
    if docket:
        if (docket["day"] != args.day.isoformat() or digest(observations) != docket["observations_sha256"]):
            raise ValueError("paired inputs differ from collection receipt")
        if membership:
            register = receipt(args.docket.parent / docket["register_path"])
            raw = json.dumps(register["rows"], sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            if digest(raw.encode()) != membership["docket_rows_sha256"]:
                raise ValueError("membership belongs to a different source docket")
    readings = [json.loads(line) for line in observations.splitlines() if line.strip()]
    result = compare(json.loads(watchlist), readings, args.day, compared=datetime.now(UTC),
                     historical=args.historical, membership=membership, watchlist_sha=digest(watchlist), observations_sha=digest(observations),
                     sample_per_stratum=args.sample_per_stratum)
    # The receipt records when both candidate lists first exist, independent of arm execution order.
    result["evaluation_started_at"] = result["compared_at"]
    finished = datetime.now(UTC)
    result["compared_at"] = finished.isoformat()
    cutoff = instant(result["trial_ends_at"])
    result["comparison_outside_trial"] = not instant(result["trial_starts_at"]) <= finished < cutoff
    for row in result["rows"]:
        for arm in row["arms"].values():
            if arm["candidates"]:
                arm["detected_at"] = result["compared_at"]
                arm["detected_after_trial"] = finished >= cutoff
    result.update(membership_sha256=args.membership.stem if args.membership else None,
                  membership_complete=membership["complete"] if membership else None,
                  docket_sha256=args.docket.stem if args.docket else None,
                  day_docket_complete=docket["day_docket_complete"] if docket else None)
    data = json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True).encode()
    print(store_content(args.output, data, ".json"))


if __name__ == "__main__":
    main()
