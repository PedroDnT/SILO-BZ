"""Score frozen, source-adjudicated filing labels against a single extraction method.

JSONL carries one record per document. A method declares its scope on the CLI.
Only independently complete reference tasks enter precision/recall. Partial and
missing predictions still count against recall. A valid quote is a mechanical
page-text check, independent of whether its proposed interpretation is correct.
"""

import argparse
import hashlib
import json
import math
import random
import re
import subprocess
import unicodedata
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

TASKS = ("holdings", "decisions")
OUTCOMES = {"approved", "rejected", "deferred", "proposed", "unclear"}
SHA256 = re.compile("[0-9a-f]{64}")
STATUS = {"complete", "partial", "failed"}


def text_key(text):
    return " ".join(unicodedata.normalize("NFC", text).split()).casefold()


def read_records(path):
    records = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        fid = record["id"]
        digest = record["sha256"]
        if type(fid) is not int or fid < 1 or fid in records or not SHA256.fullmatch(digest):
            raise ValueError(f"invalid or duplicate document identity in {path}")
        if record["status"] not in STATUS:
            raise ValueError(f"invalid status for {fid}")
        records[fid] = record
    if not records:
        raise ValueError(f"empty document set in {path}")
    return records


def check_corpus(path):
    docs = {}
    for row in json.loads(path.read_bytes()):
        pdf = Path(row["path"])
        with pdf.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        if row["id"] in docs or digest != row["sha256"]:
            raise ValueError("duplicate holdout id or source PDF hash mismatch")
        docs[row["id"]] = row
    return docs


def native_pages(path):
    process = subprocess.run(
        ["pdftotext", "-layout", str(path), "-"], timeout=90, check=True, capture_output=True,
    )
    return [text_key(p) for p in process.stdout.decode("utf-8").split("\f")[:-1]]


def page_number(claim):
    page = claim["page"]
    if type(page) is not int or page < 1:
        raise ValueError("invalid physical PDF page")
    return page


def amount(claim):
    value = claim.get("nav_pct")
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"-?[0-9]+(?:[,.][0-9]+)?", value):
        raise ValueError("nav_pct must be an exact decimal string or null")
    return Decimal(value.replace(",", "."))


def holding_key(claim, *, require_name=False):
    identifier = claim.get("identifier")
    name = text_key(claim.get("name") or "")
    if not (name or identifier):
        raise ValueError("a holding requires a name or identifier")
    identity = ("id", identifier.strip()) if identifier else ("name", name)
    return page_number(claim), identity, amount(claim), name if require_name else None


def series(claim):
    codes = claim.get("identifiers") or []
    if not isinstance(codes, list):
        raise TypeError("identifiers must be a list of exact strings")
    codes = {text_key(code) for code in codes}
    single = claim.get("instrument_code") or claim.get("identifier")
    if single:
        codes.add(text_key(single))
    if codes:
        return ("identifiers", tuple(sorted(codes)))
    label = claim.get("series")
    return ("series", text_key(label)) if label else None


def decision_key(claim, *, include_series=False):
    outcome = claim["outcome"]
    subject = text_key(claim.get("subject") or "")
    if outcome not in OUTCOMES or not subject:
        raise ValueError("decisions require a subject and a supported disposition")
    return page_number(claim), subject, outcome, series(claim) if include_series else None


def measure(tp, fp, fn):
    def ratio(n, d):
        return n / d if d else None
    return {
        "tp": tp, "fp": fp, "fn": fn, "predicted": tp + fp, "reference": tp + fn,
        "precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn),
    }


def doc_interval(n, d):
    if not d:
        return None
    z = 1.959963984540054
    p = n / d
    center = p + z * z / (2 * d)
    radius = z * math.sqrt((p * (1 - p) + z * z / (4 * d)) / d)
    scale = 1 + z * z / d
    return [max(0, (center - radius) / scale), min(1, (center + radius) / scale)]


def cluster_intervals(documents, draws=2000):
    """Descriptive percentile intervals; resample whole eligible filings with replacement."""
    counts = [(d["tp"], d["fp"], d["fn"]) for d in documents if "tp" in d]
    values = {"precision": [], "recall": []}
    if len(counts) > 1:
        rng = random.Random(1325)
        for _ in range(draws):
            tp, fp, fn = map(sum, zip(*rng.choices(counts, k=len(counts)), strict=True))
            if tp + fp:
                values["precision"].append(tp / (tp + fp))
            if tp + fn:
                values["recall"].append(tp / (tp + fn))
    result = {"eligible_filings": len(counts), "requested_draws": draws, "seed": 1325}
    for metric, samples in values.items():
        samples.sort()
        result[metric] = {
            "defined_draws": len(samples),
            "percentile95": [
                samples[math.floor((len(samples) - 1) * .025)],
                samples[math.ceil((len(samples) - 1) * .975)],
            ] if samples else None,
        }
    return result


def count_overlap(expected, predicted, key):
    observed = Counter(key(item) for item in expected)
    returned = Counter(key(item) for item in predicted)
    common = sum((observed & returned).values())
    return common, len(predicted) - common, len(expected) - common


def grounded(claim, pages):
    passage = text_key(claim.get("quote") or "")
    page = page_number(claim)
    if pages is None:
        return "unchecked"
    if not passage or page > len(pages):
        return "missing_or_invalid_citation"
    if not pages[page - 1]:
        return "native_text_unavailable"
    return "found_in_native_page" if passage in pages[page - 1] else "not_found_in_native_page"


def _clause_windows(quote, page, pages):
    """Contiguous 8-word fragments that occur on the exact physical source page."""
    if pages is None or not 1 <= page <= len(pages):
        return set()
    words = text_key(quote).split()
    fragments = {" ".join(words[i:i + 8]) for i in range(len(words) - 7)}
    return {(page, fragment) for fragment in fragments if fragment in pages[page - 1]}


def clause_matches(expected, returned, pages):
    """One-to-one diagnostic for same subject passage + disposition, without paraphrase grading.

    Only unique reference windows in the issue or motion citation qualify. A
    prediction touching multiple issues remains ambiguous. Outcome-only approval
    clauses repeated across motions cannot identify a subject.
    """
    owners = defaultdict(set)
    for idx, ref in enumerate(expected):
        for window in _clause_windows(ref["quote"], page_number(ref), pages):
            owners[window].add(idx)
    unique = {window: next(iter(ids)) for window, ids in owners.items() if len(ids) == 1}
    matched = set()
    series_matched = set()
    ambiguous = 0
    for claim in returned:
        fields = claim.get("fields", {})
        citations = [span for kind in ("motion", "subject") for span in fields.get(kind, [])]
        if not citations:
            citations = [claim]
        candidates = {
            unique[window] for cited in citations
            for window in _clause_windows(cited["quote"], page_number(cited), pages) if window in unique
        }
        if len(candidates) != 1:
            ambiguous += len(candidates) > 1
            continue
        idx, = candidates
        if claim["outcome"] != expected[idx]["outcome"]:
            continue
        matched.add(idx)
        exact = series(expected[idx])
        if exact and series(claim) == exact:
            series_matched.add(idx)
    return {
        "reference": len(expected), "predicted": len(returned),
        "reference_with_unique_native_clause": len(set(unique.values())),
        "matched_unique_clause_and_outcome": len(matched),
        "reference_with_explicit_series": sum(bool(series(r)) for r in expected),
        "matched_unique_clause_outcome_and_series": len(series_matched),
        "ambiguous_predictions": ambiguous,
    }


def _task_status(record, task):
    status = record.get("task_status", {}).get(task, record.get(f"{task}_status", record["status"]))
    if status not in STATUS | {"out_of_scope"}:
        raise ValueError(f"unsupported {task} status: {status}")
    return status


def _cri(claim):
    # A typed label or a literal asset class printed in the source name.
    return text_key(claim.get("asset_type") or "") == "cri" or bool(
        re.match(r"^cri\b", text_key(claim.get("name") or ""))
    )


def score_task(task, reference, predictions, corpus, pages, split, document_type):
    key = holding_key if task == "holdings" else decision_key
    docs = []
    totals = Counter()
    strata = {}
    statuses = Counter()
    citations = Counter()
    outcome_citations = Counter()
    polarity = Counter()
    clause_counts = Counter()
    for fid, ref in sorted(reference.items()):
        if split and (ref.get("split") or corpus.get(fid, {}).get("split")) != split:
            continue
        if document_type and corpus.get(fid, {}).get("type") != document_type:
            continue
        status = _task_status(ref, task)
        pred = predictions.get(fid)
        pred_status = _task_status(pred, task) if pred else "missing"
        doc = {"id": fid, "reference_status": status, "prediction_status": pred_status}
        docs.append(doc)
        statuses[(status, pred_status)] += 1
        expected = ref[task]
        returned = pred.get(task, []) if pred else []
        if status != "complete":
            if status == "partial":
                seen, _, missed = count_overlap(expected, returned, key)
                totals["partial_reference_labeled_claims"] += seen + missed
                totals["partial_reference_labeled_claims_recovered"] += seen
                doc.update(labeled_claims=seen + missed, labeled_claims_recovered=seen)
            continue
        if pred_status in {"failed", "out_of_scope"} and returned:
            raise ValueError(f"failed or skipped prediction has {task} claims for {fid}")
        tp, fp, fn = count_overlap(expected, returned, key)
        totals.update({"tp": tp, "fp": fp, "fn": fn})
        full = bool(expected) and fp == fn == 0 and pred_status == "complete"
        doc.update(measure(tp, fp, fn), full_positive_document=full if expected else None)
        doc["all_expected_recovered"] = (fn == 0) if expected else None
        totals["all_expected_recovered_documents"] += bool(expected) and fn == 0
        totals["positive_documents"] += bool(expected)
        totals["full_positive_documents"] += full
        totals["reference_complete_documents"] += 1
        totals["reference_zero_claim_documents"] += not expected
        # A missing document must never gain a "correct empty" result.
        totals["correct_empty_documents"] += not expected and not returned and pred_status == "complete"
        for claim in returned:
            citations[grounded(claim, pages.get(fid))] += 1
            if task == "decisions" and claim.get("outcome_quote"):
                locator = {"page": claim.get("outcome_page", claim["page"]), "quote": claim["outcome_quote"]}
                outcome_citations[grounded(locator, pages.get(fid))] += 1
        if task == "holdings":
            filters = {"identified": lambda c: bool(c.get("identifier")), "name_only": lambda c: not c.get("identifier"),
                       "nav_reported": lambda c: amount(c) is not None, "nav_absent": lambda c: amount(c) is None}
            for name, test in filters.items():
                subgroup = strata.setdefault(name, Counter())
                x, y, z = count_overlap([c for c in expected if test(c)], [c for c in returned if test(c)], key)
                subgroup.update({"tp": x, "fp": y, "fn": z})
            subgroup = strata.setdefault("strict_including_display_name", Counter())
            x, y, z = count_overlap(expected, returned, lambda c: holding_key(c, require_name=True))
            subgroup.update({"tp": x, "fp": y, "fn": z})
            # Compute recall on a known reference class without imputing predicted asset types.
            subset = [c for c in expected if _cri(c)]
            x, _, z = count_overlap(subset, returned, key)
            strata.setdefault("cri_labeled_recall", Counter()).update({"tp": x, "fn": z})
        else:
            doc["unique_native_clause"] = clause_matches(expected, returned, pages.get(fid))
            clause_counts.update(doc["unique_native_clause"])
            for mode, items in [("reference", expected), ("prediction", returned)]:
                for claim in items:
                    polarity[(mode, claim["outcome"])] += 1
            exact = strata.setdefault("explicit_series_recall", Counter())
            x, _, z = count_overlap([c for c in expected if series(c)], returned,
                                    lambda c: decision_key(c, include_series=True))
            exact.update({"tp": x, "fn": z})
        doc["reference_pages"] = sorted({page_number(c) for c in expected})
        doc["predicted_pages"] = sorted({page_number(c) for c in returned})

    output = measure(totals["tp"], totals["fp"], totals["fn"])
    output.update(
        reference_complete_documents=totals["reference_complete_documents"],
        partial_reference_labeled_claims=totals["partial_reference_labeled_claims"],
        partial_reference_labeled_claims_recovered=totals["partial_reference_labeled_claims_recovered"],
        positive_documents=totals["positive_documents"],
        full_positive_documents=totals["full_positive_documents"],
        all_expected_recovered_documents=totals["all_expected_recovered_documents"],
        all_expected_recovered_wilson95=doc_interval(totals["all_expected_recovered_documents"], totals["positive_documents"]),
        full_positive_document_fraction=(totals["full_positive_documents"] / totals["positive_documents"]
                                        if totals["positive_documents"] else None),
        full_positive_document_wilson95=doc_interval(totals["full_positive_documents"], totals["positive_documents"]),
        reference_zero_claim_documents=totals["reference_zero_claim_documents"],
        correct_empty_documents=totals["correct_empty_documents"],
        route_counts=[{"reference_status": s, "prediction_status": p, "count": n}
                      for (s, p), n in sorted(statuses.items())],
        predicted_citation_checks=dict(citations), documents=docs,
        filing_cluster_bootstrap=cluster_intervals(docs),
    )
    if task == "decisions":
        output["unique_native_clause"] = dict(clause_counts)
        output["polarity_counts"] = {
            label: {mode: polarity[(mode, label)] for mode in ("reference", "prediction")}
            for label in sorted(OUTCOMES)
        }
        output["additional_outcome_citation_checks"] = dict(outcome_citations)
    output["strata"] = {}
    for name, counts in strata.items():
        result = measure(counts["tp"], counts["fp"], counts["fn"])
        if name.endswith("_recall"):
            result = {k: result[k] for k in ("tp", "fn", "recall", "reference")}
        output["strata"][name] = result
    return output


def score(reference, predictions, corpus, tasks, pages=None, split=None, document_type=None):
    if set(predictions) - set(reference):
        raise ValueError("prediction ids outside reference")
    if corpus and set(reference) != set(corpus):
        raise ValueError("reference must include every selected document, including partials")
    for fid, row in reference.items():
        for other in (predictions, corpus):
            if fid in other and row["sha256"] != other[fid]["sha256"]:
                raise ValueError(f"source SHA-256 mismatch for {fid}")
    return {
        "scope": list(tasks), "split": split, "document_type": document_type,
        "method": "Exact page, source identifier (or normalized display name), and exact NAV for holdings; "
                  "exact page, normalized subject and outcome for decisions. Duplicate claims counted. "
                  "Per-document intervals are descriptive Wilson intervals; purposive and repeated-manager "
                  "sampling limit population inference. Mechanical quote matches do not verify semantics.",
        "tasks": {task: score_task(task, reference, predictions, corpus, pages or {}, split, document_type)
                  for task in tasks},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--holdout", type=Path, required=True)
    parser.add_argument("--scope", choices=("both", *TASKS), required=True)
    parser.add_argument("--split")
    parser.add_argument("--type", choices=("assembly", "report"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    reference = read_records(args.reference)
    predictions = read_records(args.predictions)
    corpus = check_corpus(args.holdout)
    pages = {fid: native_pages(doc["path"]) for fid, doc in corpus.items()}
    tasks = TASKS if args.scope == "both" else (args.scope,)
    result = score(reference, predictions, corpus, tasks, pages, args.split, args.type)
    result["reference_sha256"] = hashlib.sha256(args.reference.read_bytes()).hexdigest()
    result["predictions_sha256"] = hashlib.sha256(args.predictions.read_bytes()).hexdigest()
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
