"""Freeze and replay the 24-filing FNET benchmark. Run with python -m scripts.benchmark_filing_corpus."""

import argparse
import asyncio
import hashlib
import json
import os
import re
import unicodedata
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from src.fetchers.fnet_fetcher import DEFAULT_BASE_URL, FnetFetcher, parse_documents
from src.pipeline.capture_filing_evidence import capture, store_content

SEED = "silo-filing-reader-holdout-v1"
DAYS = [date(2026, 11, 23) + timedelta(days=d) for d in range(5)]
DEVELOPMENT_DAY = date(2026, 10, 23)
PER_TYPE = 12
EXCLUDED_FAMILIES = ("SUNO", "RIZA", "MANATI", "RIO BRAVO")
SCHEME = re.compile(r"^(.+?)\s+CRI\s+EMISSAO:\s*([^ ]+)\s+SERIE:", re.IGNORECASE)


def to_json(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode()


def frozen_file(root, name, value):
    path = store_content(root, to_json(value), ".json")
    alias = root / name
    try:
        os.link(path, alias)
    except FileExistsError:
        if alias.read_bytes() != path.read_bytes():
            raise ValueError(f"Existing freeze differs: {alias}. Choose a fresh directory for a new freeze.")
    return path


def normalized(label):
    return " ".join("".join(c for c in unicodedata.normalize("NFKD", label.upper())
                            if not unicodedata.combining(c)).split())


def rank(value):
    return hashlib.sha256(f"{SEED}|{value}".encode()).hexdigest()


def choose(candidates):
    """Keep one register entry per report label or certificate issuer/issuance across all versions."""
    groups = defaultdict(list)
    for item in candidates:
        groups[item["group"]].append(item)
    representatives = [min(items, key=lambda i: rank(i["id"])) for items in groups.values()]
    by_family = defaultdict(list)
    for item in sorted(representatives, key=lambda i: rank(i["id"])):
        by_family[item["issuer_label"] or item["group"]].append(item)
    selected = []
    for depth in range(PER_TYPE):
        for family in sorted(by_family, key=rank):
            if depth < len(by_family[family]):
                selected.append(by_family[family][depth])
                if len(selected) == PER_TYPE:
                    return selected
    raise ValueError(f"Only {len(selected)} eligible groups, need {PER_TYPE}")


async def get_rows(fetcher, day, kind, root):
    options = {"tipo_fundo": 5, "certificados": True} if kind == "assembly" else {"tipo_fundo": 1}
    if kind == "development":
        options = {}
    raw = await fetcher.search(day=day, **options)
    observed = datetime.now(UTC).isoformat()
    receipt = store_content(root / "registers", to_json({
        "day": day.isoformat(), "options": options, "observed_at": observed,
        "source": f"{DEFAULT_BASE_URL}/pesquisarGerenciadorDocumentosDados", "rows": raw,
    }), ".json")
    rows, rejected = parse_documents(raw)
    if rejected or any(r["delivered_at"].date() != day for r in rows):
        raise ValueError(f"Incomplete register {day}/{kind}; see {receipt}")
    return rows, {"path": str(receipt.relative_to(root)), "sha256": receipt.stem,
                  "observed_at": observed, "count": len(raw)}


async def freeze_selection(root, fetcher):
    development, receipt = await get_rows(fetcher, DEVELOPMENT_DAY, "development", root)
    exclusions = {normalized(d["fund_name"]) for d in development
                  if d["tipo_documento"] == "Relatório Gerencial" and d["fund_name"]}
    receipts = [receipt]
    results = {}
    eligible_groups = {}
    for kind in ("report", "assembly"):
        candidates = []
        for day in DAYS:
            rows, receipt = await get_rows(fetcher, day, kind, root)
            receipts.append(receipt)
            for row in rows:
                label = normalized(row["fund_name"] or "")
                if not label:
                    continue
                issuer = None
                if kind == "report":
                    if row["tipo_documento"] != "Relatório Gerencial" or label in exclusions:
                        continue
                    if any(re.search(rf"\b{family}\b", label) for family in EXCLUDED_FAMILIES):
                        continue
                    group = label
                else:
                    if row["categoria"] != "Assembleia":
                        continue
                    parts = SCHEME.match(label)
                    if not parts:
                        continue
                    issuer, issuance = parts.groups()
                    if issuer == "OPEA":
                        continue
                    group = f"{issuer} CRI EMISSAO:{issuance}"
                candidates.append({
                    "id": row["fnet_id"], "type": kind, "group": group, "issuer_label": issuer,
                    "register_receipt": receipt["path"], "register_observed_at": receipt["observed_at"],
                })
        results[kind] = choose(candidates)
        eligible_groups[kind] = {"filings": len(candidates), "groups": len({r["group"] for r in candidates})}
    selection = {
        "seed": SEED, "cutoff": DEVELOPMENT_DAY.isoformat(), "delivery_days": [d.isoformat() for d in DAYS],
        "rules": [
            "Use the complete public daily FII and CRI certificate registers, with raw receipts.",
            "Select exact Relatório Gerencial or categoria Assembleia, without a body or outcome filter.",
            "Exclude development-day report labels, named development fund families and the OPEA certificate prefix.",
            "Group reports by normalized fund label, assemblies by explicit issuer and emission across series and versions.",
            "Choose one seed-ranked document per group, then sample round-robin across certificate issuer labels.",
            "Keep all selected ids including failures or scans; never replace a document after reading the body.",
            "Sampling groups are labels for splitting only. FNET does not attest gestora CNPJs in this search.",
        ],
        "eligible": eligible_groups, "receipts": receipts,
        "selected": results["report"] + results["assembly"],
    }
    frozen_file(root, "selection.json", selection)
    return selection


def frozen_register(root, selection):
    snapshots = {}
    register = {}
    for record in selection["selected"]:
        receipt = root / record["register_receipt"]
        if receipt not in snapshots:
            data = receipt.read_bytes()
            if hashlib.sha256(data).hexdigest() != receipt.stem:
                raise ValueError(f"Register digest mismatch: {receipt}")
            rows, rejected = parse_documents(json.loads(data)["rows"])
            if rejected:
                raise ValueError("Frozen register rows failed validation")
            snapshots[receipt] = {r["fnet_id"]: r for r in rows}
        row = snapshots[receipt][record["id"]]
        register[record["id"]] = {
            "raw": row["raw"], "status": row["status"], "versao": row["versao"], "tipo_documento": row["tipo_documento"],
            "delivered_at": row["delivered_at"].replace(tzinfo=ZoneInfo("America/Sao_Paulo")).isoformat(),
            "fetched_at": record["register_observed_at"], "cnpj_filters": [],
        }
    return register


async def run(root):
    root = root.resolve()
    fetcher = FnetFetcher(base_url=DEFAULT_BASE_URL)
    existing = root / "selection.json"
    if existing.exists():
        data = existing.read_bytes()
        stored = root / (hashlib.sha256(data).hexdigest() + ".json")
        if not stored.is_file() or stored.read_bytes() != data:
            raise ValueError("Frozen selection hash verification failed")
        selection = json.loads(data)
    else:
        selection = await freeze_selection(root, fetcher)
    members = {s["id"]: s for s in selection["selected"]}
    register = frozen_register(root, selection)
    cap, complete = await capture(list(members), root / "source", register, fetcher)
    if not complete:
        raise RuntimeError(f"Selected batch has capture failures, no replacements allowed. {cap}")
    records = []
    for doc in json.loads(cap.read_bytes())["documents"]:
        selection_row = members[doc["fnet_id"]]
        records.append({
            "id": doc["fnet_id"], "path": str(cap.parent / doc["pdf_path"]), "source_url": doc["source_url"],
            "delivered_at": doc["delivered_at"], "sha256": doc["sha256"], "type": selection_row["type"],
            "group": selection_row["group"],
        })
    path = frozen_file(root, "holdout.json", records)
    print(path)
    print(f"Capture manifest: {cap}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(run(args.output))


if __name__ == "__main__":
    main()
