"""Adjudicate paired CRI discovery receipts against independent primary-source review.

Run `queue` to receive blinded source URLs, `append` to freeze a source review and
then its paired verdict, and `score` for observed coverage, lead and verification
time. Review an original before viewing either method. Count the same CETIP,
meeting date and agenda matter once across summaries, minutes and repeat scans.
Review each proposed holder against a separately cited holding as of the filing.
Record actual working intervals separately for each arm. Only independent, human,
paired reviews with matching verified decisions and ownership qualify as labor.
Use `--help` and docs/reference/CRI_SHADOW_REVIEW.md for the record schema.
"""

import argparse
import fcntl
import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from statistics import median
from urllib.parse import urlsplit

from src.pipeline.capture_filing_evidence import store_content

ARMS = ("baseline", "silo")
OUTCOMES = {"approved", "rejected", "deferred"}
SHA = re.compile(r"[a-f0-9]{64}")
CODE = re.compile(r"[0-9]{2}[A-Z][0-9]{7}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def instant(value):
    t = datetime.fromisoformat(value)
    require(t.utcoffset() is not None, "timestamp must include a UTC offset")
    return t


def evidence(item):
    url = urlsplit(item["source_url"])
    require(
        url.scheme == "https" and url.hostname, "source evidence requires an HTTPS URL"
    )
    require(
        type(item["page"]) is int and item["page"] > 0 and text(item["quote"]),
        "page and quote required",
    )


def read_receipts(directory, trial_id, recursive=False):
    result = {}
    paths = directory.rglob("*.json") if recursive else directory.glob("*.json")
    for path in sorted(paths):
        data = path.read_bytes()
        key = hashlib.sha256(data).hexdigest()
        require(path.stem == key, f"invalid receipt digest at {path}")
        row = json.loads(data)
        require(row["trial_id"] == trial_id, f"trial mismatch at {path}")
        result[key] = row
    return result


def load_comparisons(directory, trial_id):
    comps = read_receipts(directory, trial_id, True)
    watchlists = {c["watchlist_sha256"] for c in comps.values()}
    require(len(watchlists) <= 1, "comparison receipts span multiple watchlist freezes")
    for c in comps.values():
        instant(c["compared_at"])
        date.fromisoformat(c["day"])
        ids = set()
        for r in c["rows"]:
            require(
                not r["eligible_for_trial"]
                or (r["published_at"] is not None and not c.get("historical")),
                "historical or undated filings cannot enter prospective metrics",
            )
            require(
                instant(r["observed_at"]) <= instant(c["compared_at"]),
                "comparison predates capture",
            )
            require(r["id"] not in ids, "repeated filing within one comparison")
            ids.add(r["id"])
            require(
                type(r["eligible_for_trial"]) is bool
                and type(r["sampled_neither"]) is bool,
                "comparison missing eligibility or audit assignment",
            )
            require(
                r["sha256"] is None or SHA.fullmatch(r["sha256"]),
                "invalid source digest",
            )
            for arm in ARMS:
                proposal = r["arms"][arm]
                if proposal["candidates"]:
                    require(
                        proposal["detected_at"] is not None,
                        "missing actual detection time",
                    )
                    detected = instant(proposal["detected_at"])
                    require(
                        instant(r["observed_at"]) <= detected,
                        "detection predates capture",
                    )
                    if r["published_at"] is not None:
                        require(
                            instant(r["published_at"]) <= detected,
                            "detection predates publication",
                        )
                    require(
                        detected <= instant(c["compared_at"]),
                        "detection after comparison",
                    )
                else:
                    require(
                        proposal["detected_at"] is None,
                        "non-detection must have null time",
                    )
    return comps


def doc_key(row):
    return row["id"], row["sha256"]


def review_slot(r):
    return (r["kind"], r["id"], r["sha256"], r.get("comparison_sha256"))


def fact_key(fact):
    return fact["cetip"], fact["meeting_date"], fact["motion"]


def latest(records):
    """Reject orphaned revisions, forks and cycles, including edits in imported ledgers."""
    by_slot = defaultdict(set)
    for key, r in records.items():
        by_slot[review_slot(r)].add(key)
    heads = {}
    for slot, keys in by_slot.items():
        parents = [records[k].get("supersedes") for k in keys]
        require(
            len(set(parents)) == len(parents) and parents.count(None) == 1,
            f"forked review chain for {slot}",
        )
        require(
            all(p is None or p in keys for p in parents),
            "unknown or cross-filing review parent",
        )
        ends = keys - set(parents)
        require(len(ends) == 1, "invalid review head")
        head = next(iter(ends))
        seen = set()
        current = head
        while current is not None:
            require(current not in seen, "review revision cycle")
            seen.add(current)
            current = records[current].get("supersedes")
        require(seen == keys, "disconnected review history")
        heads[slot] = head
    return heads


def validate(record, comparisons, records, watch_codes=None):
    kind = record["kind"]
    require(kind in {"source", "pair"}, "kind must be source or pair")
    require(
        text(record["reviewer"]) and record["reviewer_role"] in {"human", "agent"},
        "invalid reviewer",
    )
    reviewed = instant(record["reviewed_at"])
    require(
        type(record["id"]) is int
        and record["id"] > 0
        and SHA.fullmatch(record["sha256"]),
        "review requires identified original PDF",
    )
    if kind == "source":
        rows = [
            r
            for c in comparisons.values()
            for r in c["rows"]
            if doc_key(r) == doc_key(record)
        ]
        require(rows, "source filing absent from comparison receipts")
        require(
            record["blinded"] is True and type(record["complete"]) is bool,
            "source review must be blinded",
        )
        require(text(record["notes"]), "explain source review or unreadable scope")
        keys = set()
        require(
            min(instant(r["observed_at"]) for r in rows) <= reviewed,
            "source review predates capture",
        )
        require(
            record.get("comparison_sha256") is None,
            "blinded source labels span all retries",
        )
        require(isinstance(record["facts"], list), "facts must be a list")
        for fact in record["facts"]:
            require(
                watch_codes is not None and fact["cetip"] in watch_codes,
                "source decisions require an instrument on the frozen watchlist",
            )
            evidence(fact)
            require(
                fact["source_url"] in {r["source_url"] for r in rows},
                "truth must cite this original",
            )
            require(
                CODE.fullmatch(fact["cetip"]) and text(fact["motion"]),
                "invalid fact identity",
            )
            published = [
                instant(row["published_at"]).date()
                for row in rows
                if row["published_at"]
            ]
            require(
                published
                and date.fromisoformat(fact["meeting_date"]) <= min(published),
                "decided matter cannot come from a future meeting",
            )
            require(fact["outcome"] in OUTCOMES, "count decided matters only")
            require(fact_key(fact) not in keys, "duplicate matter in reviewed filing")
            keys.add(fact_key(fact))
        return
    comp = comparisons[record["comparison_sha256"]]
    row = next((r for r in comp["rows"] if doc_key(r) == doc_key(record)), None)
    require(row is not None, "filing missing from paired comparison")
    truth = records[record["truth_sha256"]]
    require(
        truth["kind"] == "source"
        and doc_key(truth) == doc_key(record)
        and truth["complete"],
        "pair must reference completed source review for same PDF",
    )
    require(
        instant(truth["reviewed_at"]) <= reviewed
        and instant(comp["compared_at"]) <= reviewed,
        "paired review predates a prerequisite",
    )
    require(set(record["arms"]) == set(ARMS), "review both arms")
    for arm in ARMS:
        verdict = record["arms"][arm]
        require(
            text(verdict["reviewer"]) and verdict["role"] in {"agent", "human"},
            "invalid arm reviewer",
        )
        require(
            isinstance(verdict["matches"], list)
            and isinstance(verdict["owner_checks"], list),
            "provide explicit matches and owner checks for both arms",
        )
        start = verdict["started_at"]
        end = verdict["finished_at"]
        require((start is None) == (end is None), "provide both timestamps or neither")
        if start is not None:
            require(
                instant(comp["compared_at"])
                <= instant(start)
                < instant(end)
                <= reviewed,
                "invalid verification interval",
            )
        candidates = row["arms"][arm]["candidates"]
        facts = set()
        for m in verdict["matches"]:
            a, b = m["fact"], m["candidate"]
            require(
                type(a) is int and 0 <= a < len(truth["facts"]) and a not in facts,
                "invalid matched fact index",
            )
            require(
                type(b) is int and 0 <= b < len(candidates),
                "invalid matched candidate index",
            )
            require(
                candidates[b]["cetip"] == truth["facts"][a]["cetip"],
                "matched candidate has wrong instrument",
            )
            require(text(m["reason"]), "explain evidence supporting arm match")
            facts.add(a)
        for answer in verdict.get("verified_owner_answers", []):
            evidence(answer)
            require(
                CODE.fullmatch(answer["cetip"])
                and re.fullmatch(r"\d{14}", answer["fund_cnpj"]),
                "invalid independently checked owner answer",
            )
            require(
                date.fromisoformat(answer["as_of"])
                <= instant(row["published_at"]).date(),
                "owner answer reference is later than publication",
            )
            require(
                instant(answer["evidence_published_at"])
                <= instant(comp["compared_at"]),
                "owner answer depends on a later filing",
            )
        owners = set()
        for v in verdict["owner_checks"]:
            b = v["candidate"]
            require(
                type(b) is int and 0 <= b < len(candidates),
                "invalid owner candidate index",
            )
            require(
                v["fund_cnpj"]
                in {o["fund_cnpj"] for o in candidates[b].get("owners", [])},
                "reviewed owner outside candidate",
            )
            key = b, v["fund_cnpj"]
            require(key not in owners, "duplicate owner verdict")
            owners.add(key)
            require(
                v["verdict"] in {"supported", "contradicted", "unverified"},
                "invalid ownership verdict",
            )
            if v["verdict"] != "unverified":
                evidence(v)
                require(
                    date.fromisoformat(v["as_of"])
                    <= instant(row["published_at"]).date(),
                    "owner evidence has reference date after source publication",
                )
                require(
                    instant(v["evidence_published_at"])
                    <= instant(row["arms"][arm]["detected_at"]),
                    "owner evidence was published after the arm claimed it",
                )


def append_record(directory, comparisons, trial_id, record, watch_codes=None):
    require(record["trial_id"] == trial_id, "review belongs to a different trial")
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".review-lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        history = read_receipts(directory, trial_id)
        data = (
            json.dumps(
                record, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
            )
            + "\n"
        ).encode()
        digest = hashlib.sha256(data).hexdigest()
        if digest in history:
            return directory / (digest + ".json")
        heads = latest(history)
        validate(record, comparisons, history, watch_codes)
        require(
            record.get("supersedes") == heads.get(review_slot(record)),
            "review revision must cite current head",
        )
        if record.get("supersedes"):
            require(
                instant(history[record["supersedes"]]["reviewed_at"])
                <= instant(record["reviewed_at"]),
                "revision predates parent review",
            )
        if record["kind"] == "pair":
            require(
                heads.get(("source", *doc_key(record), None)) == record["truth_sha256"],
                "stale source review",
            )
        return store_content(directory, data, ".json")


def pct(n, d):
    return n / d if d else None


def summarize(comps, records, trial_id, watch_codes=None, trial_ends_at=None):
    cutoffs = {
        instant(c["trial_ends_at"]) for c in comps.values() if c.get("trial_ends_at")
    }
    if trial_ends_at:
        cutoffs.add(instant(trial_ends_at))
    require(len(cutoffs) <= 1, "inconsistent trial closing time")
    cutoff = next(iter(cutoffs), None)
    require(
        cutoff
        or not any(r["eligible_for_trial"] for c in comps.values() for r in c["rows"]),
        "eligible comparison requires frozen trial closing time",
    )
    heads = latest(records)
    for r in records.values():
        validate(r, comps, records, watch_codes)
    days = defaultdict(
        lambda: {"receipts": 0, "eligible": set(), "other": set(), "latest": None}
    )
    docs = set()
    selected = set()
    audited = set()
    misses = set()
    true_facts = {}
    hits = {arm: {} for arm in ARMS}
    sightings = {arm: defaultdict(set) for arm in ARMS}
    errors = {arm: defaultdict(set) for arm in ARMS}
    owner_assessments = {arm: defaultdict(set) for arm in ARMS}
    pending_detections = {arm: {} for arm in ARMS}
    observed_candidates = {arm: set() for arm in ARMS}
    reviewed_candidates = {arm: set() for arm in ARMS}
    late_candidates = {arm: set() for arm in ARMS}
    late_verified = {arm: set() for arm in ARMS}
    control_evidence = defaultdict(list)
    blind_queued = set()
    audited_targets = set()
    eligible_refs = set()
    truth_reviewed = set()
    reviewed_pairs = set()
    queue = []
    paired_time = {}
    for sha, comp in sorted(
        comps.items(), key=lambda v: (instant(v[1]["compared_at"]), v[0])
    ):
        day = days[comp["day"]]
        day["receipts"] += 1
        day["latest"] = comp
        for row in comp["rows"]:
            dk = doc_key(row)
            day["eligible" if row["eligible_for_trial"] else "other"].add(dk)
            if not row["eligible_for_trial"]:
                continue
            eligible_refs.add((sha, dk))
            docs.add(dk)
            candidates = {a: row["arms"][a]["candidates"] for a in ARMS}
            in_time = {
                arm: not cs or instant(row["arms"][arm]["detected_at"]) < cutoff
                for arm, cs in candidates.items()
            }
            for arm in ARMS:
                bucket = observed_candidates if in_time[arm] else late_candidates
                bucket[arm].update((*dk, c["cetip"]) for c in candidates[arm])
            wanted = any(candidates.values()) or row["sampled_neither"]
            if row["sampled_neither"]:
                selected.add(dk)
            if wanted:
                audited_targets.add(dk)
            tid = heads.get(("source", *dk, None))
            truth = records.get(tid)
            complete = truth is not None and truth["complete"]
            if complete:
                truth_reviewed.add(dk)
                for fact in truth["facts"]:
                    k = fact_key(fact)
                    if k in true_facts:
                        require(
                            true_facts[k] == fact["outcome"],
                            f"conflicting outcomes for {k}; revise review",
                        )
                    true_facts[k] = fact["outcome"]
                if row["sampled_neither"]:
                    audited.add(dk)
                    misses.update(fact_key(f) for f in truth["facts"])
            pid = heads.get(("pair", *dk, sha))
            pair = records.get(pid)
            if wanted and (
                not complete
                or (
                    any(candidates.values())
                    and (not pair or pair["truth_sha256"] != tid)
                )
            ):
                if complete or dk not in blind_queued:
                    queue.append(
                        {
                            "id": row["id"],
                            "sha256": row["sha256"],
                            "source_url": row["source_url"],
                            "comparison_sha256": sha,
                            "next": "compare_arms"
                            if complete
                            else "read_original"
                            if row["sha256"]
                            else "recover_original",
                        }
                    )
                if not complete:
                    blind_queued.add(dk)
            if not complete or not pair or pair["truth_sha256"] != tid:
                for arm, cs in candidates.items():
                    if not in_time[arm]:
                        continue
                    for c in cs:
                        t = instant(row["arms"][arm]["detected_at"])
                        k = c["cetip"]
                        pending_detections[arm][k] = min(
                            t, pending_detections[arm].get(k, t)
                        )
            if not complete:
                continue
            if not any(candidates.values()):
                reviewed_pairs.add((sha, dk))
                continue
            if not pair or pair["truth_sha256"] != tid:
                continue
            reviewed_pairs.add((sha, dk))
            if instant(comp["compared_at"]) < cutoff:
                control = row.get("public_label_control")
                for fact in truth["facts"]:
                    result = (
                        None
                        if control is None
                        else fact["cetip"] in control["candidate_cetips"]
                    )
                    control_evidence[fact_key(fact)].append(
                        {
                            "comparison_sha256": sha,
                            "fnet_id": row["id"],
                            "surfaced": result,
                        }
                    )
            matched = {}
            owners_good = True
            for arm in ARMS:
                verdict = pair["arms"][arm]
                matched[arm] = {m["fact"] for m in verdict["matches"]}
                matched_candidates = {m["candidate"] for m in verdict["matches"]}
                if not in_time[arm]:
                    late_verified[arm].update(
                        fact_key(truth["facts"][m["fact"]]) for m in verdict["matches"]
                    )
                    continue
                for m in verdict["matches"]:
                    fact = truth["facts"][m["fact"]]
                    k = fact_key(fact)
                    t = instant(row["arms"][arm]["detected_at"])
                    entry = (t, instant(row["published_at"]), row["id"], sha)
                    if k not in hits[arm] or entry < hits[arm][k]:
                        hits[arm][k] = entry
                    sightings[arm][k].add(dk)
                checks = {
                    (v["candidate"], v["fund_cnpj"]): v["verdict"]
                    for v in verdict["owner_checks"]
                }
                for index, candidate in enumerate(candidates[arm]):
                    cid = (*dk, candidate["cetip"])
                    reviewed_candidates[arm].add(cid)
                    if index not in matched_candidates:
                        errors[arm]["irrelevant"].add(cid)
                    else:
                        errors[arm]["relevant"].add(cid)
                    for owner in candidate.get("owners", []):
                        key = (*cid, owner["fund_cnpj"])
                        v = checks.get((index, owner["fund_cnpj"]), "unverified")
                        owner_assessments[arm][key].add(v)
                        owners_good &= v == "supported"
            b, s = (pair["arms"][a] for a in ARMS)
            same_owners = lambda v: {
                (x["cetip"], x["fund_cnpj"], x["as_of"])
                for x in v.get("verified_owner_answers", [])
            }
            labor_pair = (
                bool(candidates["baseline"] and candidates["silo"])
                and all(in_time.values())
                and pair.get("timing_task") in {"decision_only", "decision_and_owners"}
                and (
                    pair["timing_task"] == "decision_only"
                    or (same_owners(b) and same_owners(b) == same_owners(s))
                )
                and matched["baseline"]
                == matched["silo"]
                == set(range(len(truth["facts"])))
                and owners_good
                and b["role"] == s["role"] == "human"
                and len({b["reviewer"], s["reviewer"], truth["reviewer"]}) == 3
                and b["started_at"]
                and s["started_at"]
            )
            if labor_pair and dk not in paired_time:
                paired_time[dk] = {
                    a: (
                        instant(v["finished_at"]) - instant(v["started_at"])
                    ).total_seconds()
                    for a, v in pair["arms"].items()
                }
    events = []
    lead = []
    extra_control = Counter()
    for k in sorted(true_facts):
        b, s = (hits[a].get(k) for a in ARMS)
        earlier_pending = any(
            k[0] in pending_detections[a]
            and (entry is None or pending_detections[a][k[0]] <= entry[0])
            for a, entry in (("baseline", b), ("silo", s))
        )
        delta = (
            (b[0] - s[0]).total_seconds() if b and s and not earlier_pending else None
        )
        if delta is not None:
            lead.append(delta)
        control_category = None
        if s and not b:
            observed = {entry["surfaced"] for entry in control_evidence[k]}
            if True in observed:
                control_category = "same_instrument_surfaced_on_adjudicated_filing"
            elif not observed or None in observed:
                control_category = "unknown_control_evidence"
            else:
                control_category = "absent_on_adjudicated_filings_with_control"
            extra_control[control_category] += 1
        events.append(
            {
                "cetip": k[0],
                "meeting_date": k[1],
                "motion": k[2],
                "outcome": true_facts[k],
                "silo_only_public_label_control": control_category,
                "public_label_control_evidence": control_evidence[k],
                "first_detections": {
                    a: (
                        {
                            "detected_at": e[0].isoformat(),
                            "published_at": e[1].isoformat(),
                            "fnet_id": e[2],
                            "comparison_sha256": e[3],
                        }
                    )
                    if e
                    else None
                    for a, e in (("baseline", b), ("silo", s))
                },
                "lead_pending_prior_review": earlier_pending,
                "baseline_minus_silo_seconds": delta,
                "baseline_minus_silo_publication_seconds": (b[1] - s[1]).total_seconds()
                if b and s
                else None,
            }
        )
    measures = {}
    for arm in ARMS:
        assessments = Counter()
        for outcomes in owner_assessments[arm].values():
            decisive = outcomes - {"unverified"}
            assessments[
                next(iter(decisive))
                if len(decisive) == 1
                else "conflicting"
                if decisive
                else "unverified"
            ] += 1
        relevant = errors[arm]["relevant"]
        reviewed = reviewed_candidates[arm]
        measures[arm] = {
            "candidate_filing_instruments": len(observed_candidates[arm]),
            "reviewed_candidate_filing_instruments": len(reviewed),
            "verified_relevant_candidate_filing_instruments": len(relevant),
            "reviewed_candidates_without_a_verified_decision": len(reviewed - relevant),
            "candidate_relevance_fraction_among_reviewed": pct(
                len(relevant), len(reviewed)
            ),
            "verified_unique_decisions": len(hits[arm]),
            "catch_up_first_detected_filing_instruments": len(
                late_candidates[arm] - observed_candidates[arm]
            ),
            "catch_up_only_verified_decisions": len(
                late_verified[arm] - set(hits[arm])
            ),
            "duplicate_filing_decision_sightings": sum(
                len(v) - 1 for v in sightings[arm].values()
            ),
            "checked_owner_claims": dict(assessments),
        }
    baseline, silo = (set(hits[a]) for a in ARMS)
    savings = [v["baseline"] - v["silo"] for v in paired_time.values()]
    return {
        "trial_id": trial_id,
        "trial_ends_at": cutoff.isoformat() if cutoff else None,
        "coverage_by_day": {
            d: {
                "comparison_receipts": x["receipts"],
                "last_comparison_at": x["latest"]["compared_at"],
                "day_docket_complete": x["latest"].get("day_docket_complete"),
                "membership_complete": x["latest"].get("membership_complete"),
                "historical": x["latest"].get("historical"),
                "eligible_distinct_filing_versions": len(x["eligible"]),
                "outside_trial_filing_versions": len(x["other"]),
            }
            for d, x in sorted(days.items())
        },
        "observation_status": "no_comparison_receipts"
        if not comps
        else "no_eligible_filings_observed"
        if not docs
        else "observations_available",
        "eligible_filing_versions": len(docs),
        "distinct_queued_for_audit": len(audited_targets),
        "source_reviewed_filing_versions": len(truth_reviewed),
        "eligible_observations": len(eligible_refs),
        "paired_adjudicated_observations": len(reviewed_pairs),
        "observed_adjudicated_decisions": len(true_facts),
        "neither_audit": {
            "sampled_filing_versions": len(selected),
            "reviewed_sample": len(audited),
            "unique_decisions_missed_on_sampled_filings": len(misses),
            "still_missed_by_both": len(misses - baseline - silo),
            "sample_filing_review_fraction": pct(len(audited), len(selected)),
        },
        "arms": measures,
        "verified_silo_only": len(silo - baseline),
        "verified_silo_only_vs_public_label_control": {
            key: extra_control[key]
            for key in (
                "same_instrument_surfaced_on_adjudicated_filing",
                "absent_on_adjudicated_filings_with_control",
                "unknown_control_evidence",
            )
        },
        "verified_baseline_only": len(baseline - silo),
        "paired_detected_decisions": len(silo & baseline),
        "unambiguous_paired_first_detections": len(lead),
        "silo_earlier": sum(n > 0 for n in lead),
        "baseline_earlier": sum(n < 0 for n in lead),
        "ties": lead.count(0),
        "median_baseline_minus_silo_seconds": median(lead) if lead else None,
        "human_verification_time": {
            "comparable_paired_filings": len(savings),
            "median_baseline_minus_silo_seconds": median(savings) if savings else None,
            "paired_seconds": [
                {"id": k[0], "sha256": k[1], **v} for k, v in paired_time.items()
            ],
        },
        "decisions": events,
    }, queue


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("queue", "append", "score"))
    parser.add_argument("--trial-id", required=True)
    parser.add_argument("--comparisons", type=Path, required=True)
    parser.add_argument("--reviews", type=Path, required=True)
    parser.add_argument(
        "--watchlist", type=Path, help="frozen JSON whose digest the comparisons record"
    )
    parser.add_argument("--record", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    comps = load_comparisons(args.comparisons, args.trial_id)
    watch_codes = None
    trial_ends_at = None
    if args.watchlist:
        frozen = args.watchlist.read_bytes()
        freeze = json.loads(frozen)
        require(freeze["trial_id"] == args.trial_id, "wrong watchlist trial")
        trial_ends_at = freeze["ends_at"]
        digest = hashlib.sha256(frozen).hexdigest()
        require(
            all(c["watchlist_sha256"] == digest for c in comps.values()),
            "watchlist digest mismatch",
        )
        watch_codes = {position["cetip"] for position in freeze["positions"]}
    if args.command == "append":
        if not args.record:
            parser.error("append requires --record")
        print(
            append_record(
                args.reviews,
                comps,
                args.trial_id,
                json.loads(args.record.read_text()),
                watch_codes,
            )
        )
        return
    history = read_receipts(args.reviews, args.trial_id)
    score, queue = summarize(comps, history, args.trial_id, watch_codes, trial_ends_at)
    result = json.dumps(
        queue if args.command == "queue" else score,
        indent=2,
        sort_keys=True,
        ensure_ascii=False,
    )
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        path = args.output.with_name(args.output.name + f".{os.getpid()}.tmp")
        path.write_text(result + "\n")
        os.replace(path, args.output)
    else:
        print(result)


if __name__ == "__main__":
    main()
