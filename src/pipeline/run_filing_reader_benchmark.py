"""Freeze matched filing-reader inputs, then calibrate and run the metered comparison.

This runner accepts only source manifests. Outcomes and reference labels are scored separately.
"""

import argparse
import base64
import hashlib
import json
import math
import re
import subprocess
import tempfile
import time
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

import httpx

from scripts.benchmark_filing_corpus import frozen_file
from src.pipeline import benchmark_model_readers as readers
from src.pipeline import filing_benchmark_budget as budget
from src.pipeline.capture_filing_evidence import store_content
from src.pipeline.filing_benchmark_score import OUTCOMES, check_corpus

ARMS = ("astra_text", "astra_vision", "langextract", "decisions")
SEED = "silo-filing-reader-matched-v1"
REPORT_TERMS = re.compile(r"carteira|portfolio|alocacao|%\s*(?:do\s*)?pl|cetip|\bisin\b|assembleia|waiver|inadimplemento|vencimento antecipado")
NUMBERED = re.compile(r"^\s*(\((?:[ivxlcdm]{1,6}|[a-z]|\d{1,3})\)|(?:[ivxlcdm]{1,6}|[a-z]|\d{1,3}(?:\.\d{1,3})*)[.)])\s+\S", re.IGNORECASE)
SOURCE_FIELDS = {"id", "path", "type", "source_url", "delivered_at", "group", "sha256"}
NAV = re.compile(r"\s*(-?\d+(?:[,.]\d+)?)\s*%?\s*")


def folding(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))


def hashed(value):
    return hashlib.sha256(value.encode()).hexdigest()


def rank(group):
    return hashed(f"{SEED}|{group}")


def selected(manifest, per_type, document_type=None):
    corpus = check_corpus(manifest)
    rows = list(corpus.values())
    if any(set(r) - SOURCE_FIELDS or r["type"] not in {"report", "assembly"} for r in rows):
        raise ValueError("expected a source-only corpus with report/assembly type")
    selected_rows = []
    if document_type not in {None, "assembly", "report"}:
        raise ValueError("unsupported document stratum")
    for kind in ((document_type,) if document_type else ("assembly", "report")):
        group = sorted((r for r in rows if r["type"] == kind), key=lambda r: rank(str(r["id"])))
        if len(group) < per_type or (document_type and not group):
            raise ValueError(f"insufficient {kind} documents for matched subset")
        selected_rows.extend(group[:per_type] if per_type else group)
    return selected_rows


def native(path):
    r = subprocess.run(["pdftotext", "-layout", str(path), "-"], check=True, capture_output=True, timeout=90)
    chunks = r.stdout.decode("utf-8").split("\f")
    if len(chunks) < 2 or chunks[-1].strip():
        raise ValueError("incomplete physical page boundaries from pdftotext")
    return dict(enumerate(chunks[:-1], 1))


def report_route(pages, fid, semantic_pages=()):
    relevant = {n for n, text in pages.items() if REPORT_TERMS.search(folding(text))}
    relevant.update(semantic_pages)
    context = {k for n in relevant for k in (n - 1, n, n + 1) if k in pages}
    skipped = sorted(set(pages) - context, key=lambda n: rank(f"{fid}/{n}"))
    audit = skipped[:math.ceil(len(skipped) / 10)]
    return sorted(context), sorted(audit)


def motions(pages):
    """Literal numbered agenda or resolution candidates with page-preserving continuations."""
    sections = {"agenda": [], "resolution": []}
    section = None
    current = None
    for n, page in sorted(pages.items()):
        for line in page.splitlines(keepends=True):
            norm = folding(line)
            if re.search(r"^\s*(?:\d+[.)]?\s*)?(?:ordem do dia|pauta)\b", norm):
                section, current = "agenda", None
                continue
            elif re.search(r"^\s*(?:\d+[.)]?\s*)?(?:deliberacoes|decisoes|resolucoes)\b", norm):
                section, current = "resolution", None
                continue
            elif re.search(r"^\s*(?:\d+[.)]?\s*)?(?:encerramento|assinaturas)\b", norm):
                section, current = None, None
                continue
            if section and NUMBERED.match(line):
                current = {}
                sections[section].append(current)
            if current is not None:
                current[n] = current.get(n, "") + line
    found = sections["agenda"] or sections["resolution"]
    result = []
    for i, anchor in enumerate(found, 1):
        spans = [{"page": n, "quote": text.rstrip()} for n, text in anchor.items() if text.strip()]
        if spans:
            result.append({"motion_id": f"item-{i}", "fields": {"motion": spans}})
    return result


def image_pages(path, page_ids, directory):
    if not page_ids or len(page_ids) > 100:
        raise ValueError("vision comparator requires 1..100 full physical pages")
    images = {}
    total = 0
    for n in page_ids:
        target = directory / str(n)
        subprocess.run(
            ["pdftoppm", "-f", str(n), "-l", str(n), "-scale-to", "1536", "-jpeg", "-singlefile", str(path), str(target)],
            check=True, capture_output=True, timeout=60,
        )
        data = target.with_suffix(".jpg").read_bytes()
        total += len(data)
        if not data or total > 24 * 1024 * 1024:
            raise ValueError("could not represent every original page within vision input limits")
        images[n] = "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
    return images


def prose_pages(snapshot, doc, native_pages):
    """Verify a source-pinned OCR layer; leave the native page map untouched."""
    effective = dict(native_pages)
    provenance = {}
    if snapshot is None:
        return effective, provenance
    items = snapshot["documents"].get(doc["sha256"])
    if not isinstance(items, dict):
        raise TypeError("prose OCR snapshot missing selected PDF")
    for label, item in items.items():
        if not re.fullmatch(r"[1-9][0-9]*", label):
            raise ValueError("invalid prose OCR physical page")
        n = int(label)
        if n not in native_pages or native_pages[n].strip():
            raise ValueError("prose OCR can only supplement a blank native physical page")
        if item.get("pdf_sha256") != doc["sha256"] or type(item.get("page")) is not int or item["page"] != n:
            raise ValueError("prose OCR identity disagrees with source PDF or page")
        text = item.get("text")
        if not isinstance(text, str) or item.get("text_sha256") != hashed(text):
            raise ValueError("prose OCR text digest mismatch")
        if item.get("status") not in {"text", "no_words"} or (item["status"] == "text") != bool(text.strip()):
            raise ValueError("invalid prose OCR page status")
        info = {"status": item["status"], "pdf_sha256": item["pdf_sha256"], "page": n,
                "native_text_sha256": hashed(native_pages[n]), "text_sha256": item["text_sha256"]}
        for kind in ("image", "tsv"):
            relative = item.get(f"{kind}_path")
            if not isinstance(relative, str):
                raise TypeError("missing OCR artifact path")
            artifact = (snapshot["root"] / relative).resolve()
            if Path(relative).is_absolute() or not artifact.is_relative_to(snapshot["root"]):
                raise ValueError("prose OCR artifact path escapes snapshot directory")
            with artifact.open("rb") as stream:
                checksum = hashlib.file_digest(stream, "sha256").hexdigest()
            if item.get(f"{kind}_sha256") != checksum:
                raise ValueError("prose OCR artifact digest mismatch")
            info[f"{kind}_sha256"] = checksum
            info[f"{kind}_path"] = relative
        provenance[n] = info
        if item["status"] == "text":
            effective[n] = text
    return effective, provenance


def route(row, semantic=None, prose=None):
    pages = native(row["path"])
    effective, provenance = prose_pages(prose, row, pages)
    extra = []
    if row["type"] == "report" and semantic is not None:
        extra = semantic["documents"].get(row["sha256"])
        if not isinstance(extra, list) or any(type(n) is not int or n not in pages for n in extra):
            raise ValueError("semantic snapshot missing report or invalid physical pages")
        if len(set(extra)) != len(extra):
            raise ValueError("duplicate semantic page")

    relevant, audit = report_route(effective, row["id"], extra) if row["type"] == "report" else (list(pages), [])
    supplied = {n: effective[n] for n in sorted(relevant + audit)}
    anchors = motions(supplied)
    meta = {
        "total_pages": len(pages), "semantic_pages": sorted(extra), "section_pages": relevant, "skipped_audit_pages": audit,
        "provided_text_pages": sorted(supplied), "blank_pages": [n for n in pages if not pages[n].strip()],
        "text_bytes": sum(len(t.encode()) for t in supplied.values()), "motion_count": len(anchors),
        "page_hashes": {n: hashed(t) for n, t in pages.items()},
        "prose_ocr_pages": provenance, "prose_ocr_snapshot_sha256": prose["sha256"] if prose else None,
    }
    return pages, supplied, anchors, meta


def field(item, key):
    found = item["fields"].get(key, [])
    return found[0] if found else {}


def mark_ocr_citations(result, meta):
    reviewed = set()
    for kind in ("holdings", "resolutions"):
        for item in result[kind]:
            for citations in item["fields"].values():
                for cite in citations:
                    n = cite["page"]
                    evidence = meta["prose_ocr_pages"].get(n)
                    if evidence and evidence["status"] == "text":
                        cite.update(
                            reader_grounding=cite.get("grounding"), grounding="ocr_unverified",
                            page_text_origin="portuguese_ocr", ocr_snapshot_sha256=meta["prose_ocr_snapshot_sha256"],
                            ocr_text_sha256=evidence["text_sha256"], image_sha256=evidence["image_sha256"],
                            tsv_sha256=evidence["tsv_sha256"],
                        )
                        reviewed.add(n)
    if reviewed:
        result["status"] = "partial"
    return sorted(reviewed)


def predictions(result):
    holdings, decisions = [], []
    errors = list(result["rejected"])
    for item in result["holdings"]:
        place = field(item, "cell") or field(item, "name") or field(item, "identifier")
        raw_pct = field(item, "nav_pct").get("quote")
        match = NAV.fullmatch(raw_pct) if raw_pct else None
        if raw_pct and not match:
            errors.append({"location": "holding.nav_pct", "reason": "unparseable cited percentage"})
        holdings.append({
            "page": place["page"], "quote": place["quote"], "name": field(item, "name").get("quote"),
            "identifier": field(item, "identifier").get("quote"), "asset_type": field(item, "asset_type").get("quote"),
            "nav_pct": match.group(1) if match else None, "fields": item["fields"],
        })
    for item in result["resolutions"]:
        cited = field(item, "decision") or field(item, "motion")
        subject = field(item, "subject") or field(item, "motion")
        outcome = item["outcome"]
        if outcome not in OUTCOMES:
            raise ValueError("reader returned a disposition outside the benchmark schema")
        decisions.append({
            "page": cited["page"], "quote": cited["quote"], "subject": subject["quote"], "outcome": outcome,
            "reader_outcome": item["outcome"], "instrument_code": field(item, "identifier").get("quote"),
            "motion_id": item["motion_id"], "fields": item["fields"],
        })
    return holdings, decisions, errors


def costs(meter, phase):
    return sum(r["budget_consumed_usd"] for r in meter.summary() if r["phase"] == phase)


def infer(arm, row, inputs, meter):
    pages, supplied, anchors, _meta = inputs
    if arm == "astra_vision":
        with tempfile.TemporaryDirectory() as d:
            images = image_pages(row["path"], list(pages), Path(d))
        # Route text identically across arms. Extra pages carry pixels only.
        visual_text = {n: supplied.get(n, "") for n in pages}
        return readers.read_astra(visual_text, meter, images=images, mixed=True)
    if not any(t.strip() for t in supplied.values()):
        raise ValueError("no native text in selected pages")
    if arm == "astra_text":
        return readers.read_astra(supplied, meter, mixed=True)
    if arm == "langextract":
        return readers.read_langextract(supplied, meter)
    if not anchors:
        raise ValueError("no independent numbered agenda or resolution anchors")
    return readers.read_decisions(supplied, anchors, meter)


def summarize_system():
    paths = [Path(__file__), Path(readers.__file__), Path(budget.__file__)]
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def exposure(arm, meta):
    if arm == "astra_vision":
        return meta["text_bytes"] + meta["total_pages"] * 4000
    if arm == "decisions":
        return max(1, meta["text_bytes"]) * meta["motion_count"]
    return meta["text_bytes"]


def forecast(calibration, plan, arms):
    estimate = 0
    for arm in arms:
        for row in plan:
            if arm == "decisions" and row["type"] != "assembly":
                continue
            choices = [r for r in calibration if r["arm"] == arm and r["type"] == row["type"]
                       and r["metered_success"] and r["exposure"] > 0]
            if not choices:
                raise ValueError(f"missing successful metered {arm}/{row['type']} calibration")
            estimate += max(r["metered_usd"] * max(1, exposure(arm, row["route"]) / r["exposure"]) for r in choices)
    return 2 * estimate


class UnpricedRequest(RuntimeError):
    """An exact inference request could not be priced or checked against the ledger."""


class RequestCaptured(Exception):
    """The request has been priced without submitting inference."""


def request_key(path, payload):
    p = dict(payload)
    if path == budget.RESPONSES:
        p.update(service_tier="default", store=False)
    return hashed(json.dumps([path, p], sort_keys=True, ensure_ascii=False))


def preflight(docs, routed, arms, meter, cell_keys=None):
    """Construct every request; count inputs and cap outputs before any inference.

    Astra and whole-document LangExtract each produce one request. Decisions
    produces one per literal motion. The live transport rejects any unpriced request.
    """
    bounds, failures = {}, {}
    for row in docs:
        fid = row["id"]
        inputs = routed[fid]
        for arm in arms:
            if arm == "decisions" and row["type"] != "assembly":
                continue
            expected_keys = []

            def inspect(path, payload, expected_keys=expected_keys):
                key = request_key(path, payload)
                try:
                    if key not in bounds:
                        bounds[key] = 0 if meter._cached(key) is not None else meter._bound(path, payload)
                except (OSError, RuntimeError, ValueError, KeyError, httpx.HTTPError) as exc:
                    raise UnpricedRequest(str(exc)) from exc
                expected_keys.append(key)
                raise RequestCaptured

            if arm == "decisions":
                attempts = [(inputs[0], inputs[1], [motion], inputs[3]) for motion in inputs[2]]
            else:
                attempts = [inputs]
            try:
                if not attempts:
                    raise ValueError("no independent numbered agenda or resolution anchors")
                for args in attempts:
                    try:
                        infer(arm, row, args, inspect)
                    except RequestCaptured:
                        continue
                    raise ValueError("reader could not construct its complete request")
            except (OSError, ValueError, ImportError, RuntimeError, httpx.HTTPError, subprocess.SubprocessError) as exc:
                failures[f"{arm}/{fid}"] = f"{type(exc).__name__}: {str(exc)[:320]}"
            if cell_keys is not None:
                cell_keys[f"{arm}/{fid}"] = expected_keys
    return bounds, failures


class PricedPost:
    def __init__(self, meter, allowed):
        self.meter = meter
        self.allowed = allowed
        self.nominal_nano = 0
        self.keys = []

    def __call__(self, path, payload):
        key = request_key(path, payload)
        if key not in self.allowed:
            raise budget.BudgetExceeded("reader produced a request outside the frozen budget preflight")
        response = self.meter(path, payload)
        self.nominal_nano += budget.usage_cost(payload["model"], path, response["usage"])
        self.keys.append(key)
        return response


def write_json(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as f:
        json.dump(data, f, ensure_ascii=False, sort_keys=True, indent=2)
        f.write("\n")
    Path(f.name).replace(path)


def visual_review_receipt(pred, route, reported_pages):
    """Cost eligibility only. Preserve the partial prediction and every citation."""
    pages = list(range(1, route["total_pages"] + 1))
    if pred.get("status") != "partial" or pred.get("rejected") != [] or reported_pages != pages:
        return None
    counts = {"image_unverified": 0, "ocr_unverified": 0}
    for item in pred["holdings"] + pred["decisions"]:
        fields = item.get("fields", {})
        if not any(fields.values()):
            return None
        for spans in fields.values():
            for cite in spans:
                n, grounding = cite.get("page"), cite.get("grounding")
                if type(n) is not int or n not in pages or not isinstance(cite.get("quote"), str) or not cite["quote"].strip():
                    return None
                if grounding == "exact_text":
                    continue
                if grounding not in counts:
                    return None
                if grounding == "ocr_unverified":
                    ocr = route["prose_ocr_pages"]
                    page_info = ocr.get(n, ocr.get(str(n), {}))
                    if (
                        not page_info or page_info["status"] != "text" or cite.get("page_text_origin") != "portuguese_ocr"
                        or cite.get("ocr_snapshot_sha256") != route["prose_ocr_snapshot_sha256"]
                        or cite.get("ocr_text_sha256") != page_info["text_sha256"]
                        or cite.get("image_sha256") != page_info["image_sha256"] or cite.get("tsv_sha256") != page_info["tsv_sha256"]
                    ):
                        return None
                counts[grounding] += 1
    if not any(counts.values()):
        return None
    return {"cost_only": True, "reported_pages": pages, "review_fields": counts,
            "prediction_sha256": hashed(json.dumps(pred, sort_keys=True, ensure_ascii=False))}


def verify_visual_review(dev_dir, record, doc, provider_response):
    witness = record.get("visual_review_calibration")
    if not isinstance(witness, dict):
        raise TypeError("missing visual-review cost receipt")
    with (dev_dir / "astra_vision.jsonl").open() as f:
        matches = [p for line in f if (p := json.loads(line))["id"] == record["id"]]
    if len(matches) != 1 or matches[0]["sha256"] != doc["sha256"]:
        raise ValueError("missing or ambiguous visual-review prediction")
    pred = matches[0]
    if visual_review_receipt(pred, doc["route"], witness.get("reported_pages")) != witness:
        raise ValueError("prediction does not qualify for visual-review cost calibration")
    raw = json.loads(readers._response_text(json.loads(provider_response)))
    for key, saved in (("holdings", pred["holdings"]), ("resolutions", pred["decisions"])):
        if not isinstance(raw.get(key), list) or len(raw[key]) != len(saved):
            raise ValueError("visual-review proposal count differs from completed provider output")
        for original, item in zip(raw[key], saved, strict=True):
            if key == "resolutions" and (original["motion_id"], original["outcome"]) != (item["motion_id"], item["outcome"]):
                raise ValueError("visual-review motion differs from completed provider output")
            # Every provider citation must survive normalization with its original
            # page and quote. Empty schema-required fields are absent in JSONL.
            def literals(fields):
                return {name: [(c["page"], c["quote"]) for c in citations] for name, citations in fields.items() if citations}
            if literals(original["fields"]) != literals(item["fields"]):
                raise ValueError("visual-review citations differ from completed provider output")


def evidenced_calibration(dev_dir, dev_plan, ledger_dir, meter):
    """Require complete coverage of the frozen calibration and successful calls in this ledger."""
    receipt = json.loads((dev_dir / "receipts.json").read_bytes())
    plan_digest = hashlib.sha256((dev_dir / "plan.json").read_bytes()).hexdigest()
    if receipt.get("plan_sha256") != plan_digest or receipt.get("ledger_directory") != str(ledger_dir):
        raise ValueError("calibration receipts do not match the frozen plan and ledger")
    attempt = receipt.get("preflight_sha256")
    if not isinstance(attempt, str) or not re.fullmatch(r"[a-f0-9]{64}", attempt):
        raise ValueError("missing calibration preflight receipt")
    priced_bytes = (dev_dir / "preflight-attempts" / f"{attempt}.json").read_bytes()
    if hashlib.sha256(priced_bytes).hexdigest() != attempt:
        raise ValueError("calibration preflight receipt changed")
    priced = json.loads(priced_bytes)
    if not priced["all_constructed_requests_priced"] or priced["plan_sha256"] != plan_digest:
        raise ValueError("calibration preflight incomplete or changed")
    docs = {d["id"]: d for d in dev_plan["documents"]}
    expected = {(arm, fid) for arm in dev_plan["arms"] for fid in docs}
    seen = set()
    for r in receipt["rows"]:
        key = r["arm"], r["id"]
        if key not in expected or key in seen:
            raise ValueError("unexpected or duplicate calibration row")
        seen.add(key)
        doc = docs[r["id"]]
        diagnostic = (dev_plan.get("allow_visual_review_calibration") is True
                      and r["arm"] == "astra_vision" and r["status"] == "partial")
        if r["sha256"] != doc["sha256"] or r["type"] != doc["type"] or (r["status"] != "complete" and not diagnostic):
            raise ValueError(f"incomplete or mismatched calibration for {key}")
        if r["arm"] == "decisions" and doc["type"] != "assembly":
            continue
        calls = r["request_keys"]
        count = doc["route"]["motion_count"] if r["arm"] == "decisions" else 1
        cell = f"{r['arm']}/{r['id']}"
        if calls != priced["cell_request_digests"].get(cell):
            raise ValueError(f"calibration calls differ from the frozen requests for {key}")
        if not r["metered_success"] or count < 1 or len(set(calls)) != count or len(calls) != count:
            raise ValueError(f"missing successful calibration call coverage for {key}")
        charges = []
        for digest in calls:
            paid = meter.db.execute(
                "SELECT incurred, response, model, endpoint FROM calls WHERE digest=? AND phase='calibration' AND state='ok'", (digest,)
            ).fetchone()
            if paid is None or paid[0] is None:
                raise ValueError(f"calibration request not present as successful in this ledger for {key}")
            if diagnostic:
                if paid[2] != readers.ASTRA or paid[3] != budget.RESPONSES or not paid[1]:
                    raise ValueError("visual-review receipt does not identify a completed Astra Responses call")
                verify_visual_review(dev_dir, r, doc, paid[1])
            charges.append(paid[0])
        if sum(charges) != r["metered_nanodollars"] or r["metered_usd"] != sum(charges) / budget.NANO:
            raise ValueError(f"calibration cost disagrees with the ledger for {key}")
    if seen != expected:
        raise ValueError("calibration receipt omits frozen document/arm rows")
    return receipt["rows"]


def save_preflight(phase_dir, report):
    """Keep every attempt, including unbilled token-counter HTTP refusals."""
    report["observed_at"] = datetime.now(UTC).isoformat()
    data = (json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    path = store_content(phase_dir / "preflight-attempts", data, ".json")
    write_json(phase_dir / "budget-preflight.json", {**report, "attempt_sha256": path.stem})
    return path.stem


def run(args):
    phase_dir = args.output / args.phase
    phase_dir.mkdir(parents=True, exist_ok=True)
    stratum = getattr(args, "document_type", None)
    docs = selected(args.corpus, 0 if args.phase == "calibration" else args.per_type, stratum)
    arms = args.arms.split(",")
    if len(set(arms)) != len(arms) or any(a not in ARMS for a in arms):
        raise ValueError(f"arms must be distinct values from {ARMS}")
    semantic = None
    semantic_config = None
    semantic_digest = None
    if args.semantic_routes is not None:
        data = args.semantic_routes.read_bytes()
        semantic = json.loads(data)
        if not isinstance(semantic.get("model_revision"), str) or not semantic["model_revision"].strip() or not isinstance(semantic.get("documents"), dict):
            raise ValueError("semantic routes require model_revision and documents")
        semantic_digest = hashlib.sha256(data).hexdigest()
        semantic_config = {k: v for k, v in semantic.items() if k != "documents"}
    prose = None
    prose_config = None
    if prose_path := getattr(args, "prose_ocr", None):
        data = prose_path.read_bytes()
        prose = json.loads(data)
        if prose.get("format") != "filing-prose-ocr/1" or prose.get("source_manifest_sha256") != hashlib.sha256(args.corpus.read_bytes()).hexdigest():
            raise ValueError("prose OCR snapshot disagrees with the source manifest or format")
        prose_config = prose.get("config")
        if not isinstance(prose_config, dict) or not prose_config or not isinstance(prose.get("documents"), dict):
            raise ValueError("prose OCR requires a config and documents")
        prose["root"] = prose_path.resolve().parent
        prose["sha256"] = hashlib.sha256(data).hexdigest()
    plan, routed = [], {}
    for row in docs:
        routed[row["id"]] = route(row, semantic, prose)
        plan.append({**row, "route": routed[row["id"]][3]})
    spec = {"phase": args.phase, "seed": SEED, "arms": arms, "system": summarize_system(), "documents": plan, "document_type": stratum,
            "allow_visual_review_calibration": getattr(args, "allow_visual_review_calibration", False),
            "semantic_config": semantic_config, "semantic_routes_sha256": semantic_digest,
            "prose_ocr_config": prose_config, "prose_ocr_sha256": prose["sha256"] if prose else None,
            "corpus_sha256": hashlib.sha256(args.corpus.read_bytes()).hexdigest()}
    ledger = (getattr(args, "ledger_dir", None) or args.corpus.resolve().parent / "meter").resolve()
    frozen_file(args.output, "ledger-location.json", {"directory": str(ledger)})
    locked = frozen_file(phase_dir, "plan.json", spec)
    if args.offline:
        return
    meter = budget.MeteredOpenAI(ledger, args.phase)
    receipts = []
    try:
        if args.phase == "holdout":
            dev = args.output / "calibration"
            dev_plan = json.loads((dev / "plan.json").read_text())
            if any(dev_plan[k] != spec[k] for k in ("system", "arms", "document_type", "semantic_config", "prose_ocr_config", "allow_visual_review_calibration")):
                raise ValueError("calibration used a different system, stratum or route configuration")
            dev_hashes = {r["sha256"] for r in dev_plan["documents"]}
            if any(r["sha256"] in dev_hashes for r in plan):
                raise ValueError("development and holdout bodies overlap")
            calibrated = evidenced_calibration(dev, dev_plan, ledger, meter)
            estimate = forecast(calibrated, plan, arms)
            if estimate > budget.CAPS["holdout"] / budget.NANO:
                raise budget.BudgetExceeded(f"2x calibrated cost projection exceeds holdout budget: {estimate:.2f}")
            write_json(phase_dir / "forecast.json", {"two_times_calibrated_projection_usd": estimate})
        cell_keys = {}
        bounds, unavailable = preflight(docs, routed, arms, meter, cell_keys)
        used = costs(meter, args.phase)
        bound = sum(bounds.values()) / budget.NANO
        unpriced = any(reason.startswith("UnpricedRequest:") for reason in unavailable.values())
        attempt = save_preflight(phase_dir, {
            "cell_request_digests": cell_keys, "plan_sha256": locked.stem, "ledger_directory": str(ledger),
            "already_consumed_usd": used, "additional_bound_for_priced_requests_usd": bound,
            "all_constructed_requests_priced": not unpriced, "request_bounds_nanodollars": bounds,
            "unavailable": unavailable,
        })
        if unpriced:
            raise budget.BenchmarkUnavailable("preflight incomplete; no inference submitted in this attempt")
        if round(used * budget.NANO) + sum(bounds.values()) > budget.CAPS[args.phase]:
            raise budget.BudgetExceeded("complete matched selection exceeds remaining phase budget")
        for arm in arms:
            results = []
            for row in docs:
                inputs = routed[row["id"]]
                scope = arm == "decisions" and row["type"] != "assembly"
                before = costs(meter, args.phase)
                start = time.monotonic()
                pred = {"id": row["id"], "sha256": row["sha256"], "holdings": [], "decisions": []}
                accepted = False
                visual_diagnostic = None
                post = PricedPost(meter, cell_keys.get(f"{arm}/{row['id']}", []))
                if scope:
                    pred.update(status="complete", task_status={"decisions": "out_of_scope", "holdings": "out_of_scope"})
                else:
                    try:
                        if reason := unavailable.get(f"{arm}/{row['id']}"):
                            raise RuntimeError(reason)
                        raw = infer(arm, row, inputs, post)
                        pred["ocr_citation_pages_requiring_review"] = mark_ocr_citations(raw, inputs[3])
                        h, d, rejected = predictions(raw)
                        pred.update(holdings=h, decisions=d, rejected=rejected)
                        pred["status"] = "complete" if raw["status"] == "ok" and not rejected else "partial"
                        expected_calls = inputs[3]["motion_count"] if arm == "decisions" else 1
                        expected_pages = sorted(inputs[0] if arm == "astra_vision" else inputs[1])
                        if raw["pages"] != expected_pages:
                            pred["status"] = "partial"
                            pred["rejected"].append({"location": "pages", "reason": "reader did not cover frozen page route"})
                        accepted = pred["status"] == "complete" and len(post.keys) == expected_calls
                        if (args.phase == "calibration" and spec["allow_visual_review_calibration"]
                                and arm == "astra_vision" and len(post.keys) == expected_calls):
                            visual_diagnostic = visual_review_receipt(pred, inputs[3], raw["pages"])
                            if visual_diagnostic is not None:
                                accepted = True
                        if arm == "decisions":
                            accepted = accepted and len(d) == expected_calls
                    except (ValueError, OSError, RuntimeError, KeyError, TypeError, ImportError, httpx.HTTPError, subprocess.SubprocessError) as exc:
                        pred.update(status="failed", error=f"{type(exc).__name__}: {str(exc)[:320]}")
                    if arm in ("langextract", "decisions"):
                        pred["task_status"] = {"holdings": "out_of_scope", "decisions": pred["status"]}
                elapsed = time.monotonic() - start
                amount = costs(meter, args.phase) - before
                receipts.append({"id": row["id"], "sha256": row["sha256"], "arm": arm, "type": row["type"], "status": pred["status"],
                                 "metered_success": accepted and bool(post.keys), "metered_nanodollars": post.nominal_nano,
                                 "metered_usd": post.nominal_nano / budget.NANO, "incremental_budget_usd": amount,
                                 "provider_responses": len(post.keys), "request_keys": post.keys,
                                 "visual_review_calibration": visual_diagnostic,
                                 "seconds": elapsed, "exposure": exposure(arm, inputs[3])})
                results.append(pred)
                with tempfile.NamedTemporaryFile(mode="w", dir=phase_dir, encoding="utf-8", delete=False) as f:
                    for item in results:
                        f.write(json.dumps(item, ensure_ascii=False) + "\n")
                Path(f.name).replace(phase_dir / f"{arm}.jsonl")
                write_json(phase_dir / "receipts.json", {
                    "preflight_sha256": attempt, "plan_sha256": locked.stem, "ledger_directory": str(ledger),
                    "rows": receipts, "ledger": meter.summary(),
                })
        if args.phase == "calibration":
            evidenced_calibration(phase_dir, spec, ledger, meter)
    finally:
        meter.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--phase", choices=("calibration", "holdout"), required=True)
    parser.add_argument("--allow-visual-review-calibration", action="store_true",
                        help="Allow complete-call Astra vision proposals requiring only visual citation review for cost calibration")
    parser.add_argument("--document-type", choices=("assembly", "report"), help="Freeze a single document stratum across both phases")
    parser.add_argument("--per-type", type=int, default=2, help="Frozen holdout count per filing stratum")
    parser.add_argument("--arms", default=",".join(ARMS))
    parser.add_argument("--ledger-dir", type=Path, help="Both phases and retries share this ledger (default: meter beside corpus)")
    parser.add_argument("--prose-ocr", type=Path, help="Source-hashed Portuguese OCR snapshot for blank native pages")
    parser.add_argument("--semantic-routes", type=Path, help="Frozen multilingual routing snapshot with physical pages")
    parser.add_argument("--offline", action="store_true", help="Freeze routes and selections without provider calls")
    args = parser.parse_args()
    if args.per_type < 1:
        parser.error("--per-type must be positive")
    run(args)


if __name__ == "__main__":
    main()
