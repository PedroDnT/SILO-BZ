"""Offline benchmark of native PDF, geometric table and selective PP-StructureV3 holdings readers."""

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections import Counter
from decimal import Decimal
from pathlib import Path

from src.parsers.filing_page_evidence import extract_filing_pages, extractor_version
from src.portfolio.statement_ocr import PageWords, W, text_layer

VERSION = "holding-bbox-3"
PADDLE = "ppstructurev3-table-3.3.2-cpu-mobile-pt-1600-1"
NAV = re.compile(r"[0-9]+(?:[,.][0-9]+)?%")
IF = re.compile(r"(?:[0-9]{2}[A-L][0-9]{7}|CRA[0-9A-Z]{8}|BR[A-Z0-9]{9}[0-9])")
AGGREGATE = {
    "total",
    "subtotal",
    "caixa e equivalentes",
    "credito estruturado",
    "outros",
    "alocacao alvo",
    "liquidez",
    "credito",
    "renda fixa",
    "ativos alvo",
    "fii",
    "cri",
    "cra",
    "fidc",
    "operacoes estruturadas",
    "caixa",
    "fundos imobiliarios",
}
ASSET_HEADER = (
    "ativo",
    "operacao",
    "emissor",
    "devedor",
    "empreendimento",
    "imovel",
    "risco",
    "nome",
)
TABLE_CONTEXT = {
    "indexador",
    "index",
    "duration",
    "vencimento",
    "garantia",
    "segmento",
    "valor",
    "volume",
    "tipo",
    "quantidade",
    "classe",
    "qnt",
    "posicao",
    "subordinacao",
}


def folded(value):
    return "".join(
        c
        for c in unicodedata.normalize("NFD", value.casefold())
        if not unicodedata.combining(c)
    )


def bbox(words):
    return [
        round(min(w.x0 for w in words), 2),
        round(min(w.y0 for w in words), 2),
        round(max(w.x1 for w in words), 2),
        round(max(w.y1 for w in words), 2),
    ]


def lines_of(words):
    lines = []
    for word in sorted(words, key=lambda w: (w.yc, w.x0)):
        if not lines or abs(word.yc - lines[-1][0].yc) > 0.38 * min(
            word.h, lines[-1][0].h
        ):
            lines.append([word])
        else:
            lines[-1].append(word)
    return [sorted(line, key=lambda w: w.x0) for line in lines]


def _header(line, width):
    tokens = [folded(w.t).strip(":").removeprefix("# ").strip() for w in line]
    if not TABLE_CONTEXT.intersection(t.split()[0] for t in tokens if t):
        return None
    labels = []
    for i, token in enumerate(tokens):
        if token == "%":
            n = (
                3
                if tokens[i + 1 : i + 3] in (["do", "pl"], ["de", "pl"])
                else 2
                if tokens[i + 1 : i + 2] == ["pl"]
                else 0
            )
            if n:
                labels.append((i, i + n))
        elif token in {"%pl", "%dopl", "% pl", "% do pl"}:
            labels.append((i, i + 1))
    if len(labels) != 1:
        return None

    def limits(a, b):
        left = (line[a - 1].x1 + line[a].x0) / 2 if a else 0
        right = (line[b - 1].x1 + line[b].x0) / 2 if b < len(line) else width
        return left, right

    names = next(
        (tokens.index(label) for label in ASSET_HEADER if label in tokens), None
    )
    code = next(
        (
            i
            for i, token in enumerate(tokens)
            if token
            in {
                "codigo",
                "codigo if",
                "codigo cetip",
                "cod.",
                "cetip",
                "ticker",
                "isin",
            }
        ),
        None,
    )
    if names is None and code is None:
        return None
    code_width = (
        2
        if code is not None
        and tokens[code + 1 : code + 2] in (["if"], ["cetip"], ["isin"])
        else 1
    )
    a, b = labels[0]
    return {
        "nav": limits(a, b),
        "name": limits(names, names + 1) if names is not None else None,
        "code": limits(code, code + code_width) if code is not None else None,
        "nav_header": bbox(line[a:b]),
        "title": " ".join(w.t for w in line),
        "numbered_names": names is not None and line[names].t.startswith("# "),
    }


def _column(line, limits):
    if limits is None:
        return []
    return [w for w in line if limits[0] <= (w.x0 + w.x1) / 2 < limits[1]]


def read_geometry(page, number, source="native_bbox"):
    """Recognize explicit NAV columns, look for a single value in the same physical row."""
    result, review = [], []
    h = None
    for line in lines_of(page.words):
        header = _header(line, page.width)
        if header:
            h, previous_y = header, line[0].yc
            continue
        if not h:
            continue
        if line[0].yc - previous_y > max(5 * line[0].h, page.height * 0.075):
            h = None
            continue
        quote = " ".join(w.t for w in line)
        tokens = [folded(w.t).strip(":").removeprefix("# ").strip() for w in line]
        if tokens[0] in {"total", "subtotal", "fonte", "nota"}:
            h = None
            continue
        cells = _column(line, h["nav"])
        rates = [w for w in cells if NAV.fullmatch(w.t)]
        if len(rates) != 1:
            continue
        previous_y = line[0].yc
        (rate,) = rates
        name_words = _column(line, h["name"])
        name = " ".join(w.t for w in name_words)
        if h["numbered_names"]:
            name = re.sub(r"^[0-9]+\s+", "", name)
        code_words = _column(line, h["code"])
        codes = [
            w
            for w in code_words
            if re.fullmatch(r"[A-Z0-9][A-Z0-9_.-]{3,24}", w.t)
            and any(c.isalpha() for c in w.t)
            and any(c.isdigit() for c in w.t)
        ]
        if len(codes) > 1:
            review.append(
                {
                    "page": number,
                    "quote": quote,
                    "reason": "multiple identifiers in one cell",
                }
            )
            continue
        code = codes[0].t if codes else None
        if code is None and (
            not name or not any(c.isalpha() for c in name) or folded(name) in AGGREGATE
        ):
            continue
        if code is None and h["code"] is None and len(line) < 5:
            continue
        record = {
            "page": number,
            "identifier": code,
            "name": name or None,
            "nav_pct": str(Decimal(rate.t[:-1].replace(",", "."))),
            "quote": quote,
            "evidence": {
                "method": source,
                "header_quote": h["title"],
                "header_bbox": h["nav_header"],
                "weight_bbox": bbox([rate]),
                "row_bbox": bbox(line),
                "unit": "% PL",
            },
        }
        if code:
            record["evidence"]["identifier_bbox"] = bbox(codes)
        if not code or source != "native_bbox":
            review.append(
                {
                    **record,
                    "reason": "OCR verification required"
                    if source != "native_bbox"
                    else "no filed identifier",
                }
            )
        result.append(record)
    return result, review


def _dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(
            json.dumps(
                data, ensure_ascii=False, sort_keys=True, allow_nan=False
            ).encode()
        )
    os.replace(f.name, path)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _known(page):
    return [
        {
            "page": page["page"],
            "identifier": r["code"],
            "nav_pct": r["nav_pct"],
            "name": None,
            "quote": r["quote"],
            "evidence": {**r, "method": "known_layout"},
        }
        for r in page["mentions"]
        if r["kind"] == "reported_holding"
    ]


def _table_hint(words):
    tokens = {folded(w.t).strip(":") for w in words}
    if len(tokens & TABLE_CONTEXT) >= 3 and tokens & {
        "ativo",
        "operacao",
        "codigo",
        "emissor",
        "devedor",
        "ticker",
    }:
        return True
    codes = [w for w in words if IF.fullmatch(w.t)]
    return len(codes) >= 2 and sum(bool(NAV.fullmatch(w.t)) for w in words) >= 2


def native(doc, cache):
    data = Path(doc["path"]).read_bytes()
    if _sha(data) != doc["sha256"]:
        raise ValueError("PDF hash mismatch")
    version = VERSION + "/" + extractor_version()
    key = _sha((doc["sha256"] + str(doc.get("type")) + version).encode())
    dest = cache / "native" / (key + ".json")
    if dest.exists():
        return json.loads(dest.read_bytes()), True
    parsed = extract_filing_pages(data)
    boxes = text_layer(data)
    if len(boxes) != len(parsed["pages"]):
        raise ValueError("Poppler text and bbox page counts disagree")
    out = []
    for page, words in zip(parsed["pages"], boxes, strict=True):
        if doc.get("type") == "assembly":
            out.append(
                {
                    "page": page["page"],
                    "route": "assembly",
                    "baseline": [],
                    "holdings": [],
                    "review": [],
                    "words": len(words.words),
                    "width": words.width,
                    "height": words.height,
                }
            )
            continue
        existing = _known(page)
        found, review = read_geometry(words, page["page"])
        # The canonical template remains authoritative wherever it emitted data.
        if existing:
            route = "known_layout"
            rows = existing
        elif found:
            route, rows = "native_bbox", found
        else:
            rows = []
            route = (
                "sparse"
                if len(words.words) < 24
                else "unfamiliar_table"
                if _table_hint(words.words)
                else "skipped"
            )
        if route == "unfamiliar_table":
            review.extend(
                {
                    "page": page["page"],
                    "identifier": r["code"],
                    "quote": r["quote"],
                    "reason": "unresolved position or NAV header",
                }
                for r in page["mentions"]
            )
        out.append(
            {
                "page": page["page"],
                "route": route,
                "baseline": existing,
                "holdings": rows,
                "review": review if not existing else [],
                "words": len(words.words),
                "width": words.width,
                "height": words.height,
            }
        )
    _dump(dest, out)
    return out, False


def manifest_docs(path):
    data = json.loads(path.read_bytes())
    if isinstance(data, list):
        return data
    return [
        {
            "id": r["fnet_id"],
            "path": str(path.parent / r["pdf_path"]),
            "sha256": r["sha256"],
            "type": "report",
            "source_url": r["source_url"],
        }
        for r in data["documents"]
    ]


def audit_key(seed, digest, page):
    return _sha(f"{seed}/{digest}/{page}".encode())


def _public(rows):
    return [
        {k: r[k] for k in ("page", "identifier", "name", "nav_pct", "quote")}
        for r in rows
    ]


def _jsonl(path, rows):
    with path.open("w") as f:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False), file=f)


def benchmark(manifest, directory, cache, ocr_python=None, budget=0, seed=2147):
    started = time.monotonic()
    docs = manifest_docs(manifest)
    directory.mkdir(parents=True, exist_ok=True)
    pages, failures, hits = {}, {}, 0
    tasks, audits = [], []
    for doc in docs:
        try:
            records, hit = native(doc, cache)
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            failures[doc["id"]] = str(exc)
            continue
        hits += hit
        pages[doc["id"]] = records
        for p in records:
            rank = audit_key(seed, doc["sha256"], p["page"])
            if p["route"] in ("unfamiliar_table", "sparse"):
                tasks.append((rank, doc, p))
            elif p["route"] == "skipped":
                audits.append((rank, doc, p))
    native_s = time.monotonic() - started
    audits.sort(key=lambda x: x[0])
    audits = audits[: math.ceil(len(audits) * 0.05)]
    for _, _, p in audits:
        p["skipped_audit"] = True
    tasks.sort(key=lambda x: x[0])
    # Reserve a sparse page to test the image-only path as well as an unfamiliar native table.
    sparse = next((t for t in tasks if t[2]["route"] == "sparse"), None)
    tasks = [t for t in tasks if t[2]["route"] == "unfamiliar_table"] + [
        t for t in tasks if t[2]["route"] == "sparse"
    ]
    if sparse and budget >= 3:
        tasks.remove(sparse)
        tasks.insert(1, sparse)
    chosen = [audits[0]] if budget >= 2 and audits else []
    chosen += tasks[: max(0, budget - len(chosen))]
    if ocr_python and chosen:
        run_ocr(chosen, directory, cache, ocr_python)
    outputs = {"baseline": [], "routed": []}
    counts = Counter()
    for doc in docs:
        ps = pages.get(doc["id"], [])
        for p in ps:
            counts[p["route"]] += 1
        for variant, output in outputs.items():
            rows = [
                r
                for p in ps
                for r in p["baseline" if variant == "baseline" else "holdings"]
            ]
            lim = []
            if doc["id"] in failures:
                lim.append(failures[doc["id"]])
            else:
                lim.append(
                    "Coverage limited to explicit page/table evidence. Unidentified positions require review."
                )
            output.append(
                {
                    "id": doc["id"],
                    "sha256": doc["sha256"],
                    "status": "failed" if doc["id"] in failures else "partial",
                    "holdings": _public(rows),
                    "decisions": [],
                    "limitations": lim,
                }
            )
    for variant, rows in outputs.items():
        _jsonl(directory / (variant + ".jsonl"), rows)
    _dump(directory / "page-evidence.json", pages)
    audit_records = [
        {
            "id": d["id"],
            "sha256": d["sha256"],
            "page": p["page"],
            "seed": seed,
            "sample_key": k,
            "ocr": p.get("ocr"),
        }
        for k, d, p in audits
    ]
    _dump(directory / "skipped-audit.json", audit_records)
    summary = {
        "manifest_sha256": _sha(manifest.read_bytes()),
        "version": VERSION,
        "known_parser": extractor_version(),
        "docs": len(docs),
        "failed": failures,
        "routes": dict(counts),
        "cache_hits": hits,
        "native_wall_seconds": native_s,
        "total_wall_seconds": time.monotonic() - started,
        "seed": seed,
        "skipped_audit_pages": len(audits),
        "ocr_requested": len(chosen) if ocr_python else 0,
        "ocr_results": dict(
            Counter(p.get("ocr", {}).get("status", "unattempted") for _, _, p in chosen)
        ),
        "baseline_rows": sum(len(r["holdings"]) for r in outputs["baseline"]),
        "routed_rows": sum(len(r["holdings"]) for r in outputs["routed"]),
    }
    _dump(directory / "coverage.json", summary)
    return summary


def _ocr_config():
    return {
        "device": "cpu",
        "cpu_threads": 2,
        "enable_mkldnn": False,
        "use_doc_orientation_classify": False,
        "use_doc_unwarping": False,
        "use_textline_orientation": False,
        "use_seal_recognition": False,
        "use_formula_recognition": False,
        "use_chart_recognition": False,
        "use_region_detection": False,
        "use_table_recognition": True,
        "text_detection_model_name": "PP-OCRv5_mobile_det",
        "text_recognition_model_name": "latin_PP-OCRv5_mobile_rec",
    }


def model_fingerprint(python):
    models = Path.home() / ".paddlex/official_models"
    files = {}
    for name in (
        "PP-DocLayout_plus-L",
        "PP-OCRv5_mobile_det",
        "latin_PP-OCRv5_mobile_rec",
        "PP-LCNet_x1_0_table_cls",
        "SLANeXt_wired",
        "SLANet_plus",
        "RT-DETR-L_wired_table_cell_det",
        "RT-DETR-L_wireless_table_cell_det",
    ):
        directory = models / name
        if not directory.is_dir():
            return None
        for path in sorted(directory.iterdir()):
            if path.suffix in {".pdiparams", ".yml", ".json"}:
                with path.open("rb") as handle:
                    files[f"{name}/{path.name}"] = hashlib.file_digest(
                        handle, "sha256"
                    ).hexdigest()
    package_versions = subprocess.check_output(
        [
            python,
            "-c",
            "from importlib.metadata import version; print(*(version(v) for v in ('paddleocr','paddlepaddle','paddlex')))",
        ],
        text=True,
        timeout=10,
    ).strip()
    return _sha(
        json.dumps(
            [package_versions, files, _ocr_config(), PADDLE], sort_keys=True
        ).encode()
    )


def _rect_has(rect, x, y):
    return len(rect) == 4 and rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]


def _model_holdings(result, width, height, image_width, image_height, number):
    """Read OCR spans inside detected tables. Require a detected cell around the NAV value."""
    ocr = result.get("overall_ocr_res", {})
    words = []
    for text, box, score in zip(
        ocr.get("rec_texts", []),
        ocr.get("rec_boxes", []),
        ocr.get("rec_scores", []),
        strict=True,
    ):
        if len(box) == 4 and score >= 0.90 and text.strip():
            words.append(W(*box, text, "ocr", conf=score))
    regions = [
        r["coordinate"]
        for r in result.get("layout_det_res", {}).get("boxes", [])
        if r.get("label") == "table"
    ]
    cells = [
        cell
        for t in result.get("table_res_list", [])
        for cell in t.get("cell_box_list", [])
    ]
    found = []
    for region in regions:
        tablewords = [w for w in words if _rect_has(region, (w.x0 + w.x1) / 2, w.yc)]
        rows, _ = read_geometry(
            PageWords(image_width, image_height, tablewords),
            number,
            "paddle_ppstructurev3",
        )
        for row in rows:
            x0, y0, x1, y1 = row["evidence"]["weight_bbox"]
            compatible = [
                c for c in cells if _rect_has(c, (x0 + x1) / 2, (y0 + y1) / 2)
            ]
            if len(compatible) != 1:
                continue
            row["evidence"].update(table_bbox=region, weight_cell=compatible[0])
            for label in (
                "table_bbox",
                "weight_cell",
                "weight_bbox",
                "header_bbox",
                "identifier_bbox",
                "row_bbox",
            ):
                if label in row["evidence"]:
                    v = row["evidence"][label]
                    row["evidence"][label] = [
                        round(v[0] * width / image_width, 2),
                        round(v[1] * height / image_height, 2),
                        round(v[2] * width / image_width, 2),
                        round(v[3] * height / image_height, 2),
                    ]
            found.append(row)
    return found, len(regions), len(cells)


def paddle_worker(batch):
    import struct

    from paddleocr import PPStructureV3

    model = PPStructureV3(**_ocr_config())
    for task in json.loads(batch.read_text()):
        start = time.monotonic()
        try:
            image = Path(task["image"])
            with image.open("rb") as f:
                prefix = f.read(24)
            image_w, image_h = struct.unpack(">II", prefix[16:24])
            predictions = list(model.predict(str(image)))
            if len(predictions) != 1:
                raise ValueError("expected one model result per rendered page")
            result = predictions[0].json["res"]
            rows, tables, cells = _model_holdings(
                result, task["width"], task["height"], image_w, image_h, task["page"]
            )
            out = {
                "status": "processed",
                "tables": tables,
                "detected_cells": cells,
                "rows": rows,
                "image_sha256": _sha(image.read_bytes()),
                "width_px": image_w,
                "height_px": image_h,
            }
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            out = {
                "status": "failed",
                "error": f"{type(exc).__name__}: {str(exc)[:350]}",
            }
        out["seconds"] = time.monotonic() - start
        _dump(Path(task["result"]), out)


def run_ocr(chosen, directory, cache, python):
    fingerprint = model_fingerprint(python)

    def cached(task, model_hash):
        key = _sha(
            f"{VERSION}:{PADDLE}:{model_hash}:{task['sha256']}:{task['page']}".encode()
        )
        return cache / "paddle" / (key + ".json")

    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        tasks = []
        for _, doc, p in chosen:
            task = {
                "sha256": doc["sha256"],
                "page": p["page"],
                "width": p["width"],
                "height": p["height"],
            }
            target = cached(task, fingerprint)
            if fingerprint and target.exists():
                p["ocr"] = {**json.loads(target.read_bytes()), "cache_hit": True}
                continue
            base = work / f"page-{doc['id']}-{p['page']}"
            image = base.with_suffix(".png")
            subprocess.run(
                [
                    "pdftoppm",
                    "-f",
                    str(p["page"]),
                    "-l",
                    str(p["page"]),
                    "-singlefile",
                    "-scale-to",
                    "1600",
                    "-png",
                    doc["path"],
                    str(base),
                ],
                capture_output=True,
                check=True,
                timeout=45,
            )
            tasks.append(
                (
                    {
                        **task,
                        "image": str(image),
                        "result": str(base.with_suffix(".json")),
                    },
                    p,
                )
            )
        if tasks:
            batch = work / "tasks.json"
            _dump(batch, [t for t, _ in tasks])
            env = {
                **os.environ,
                "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK": "True",
                "OMP_NUM_THREADS": "1",
            }
            with (directory / "paddle.log").open("w") as log:
                try:
                    proc = subprocess.run(
                        [
                            python,
                            "-m",
                            "src.parsers.benchmark_holdings",
                            "--paddle-worker",
                            str(batch),
                        ],
                        env=env,
                        check=False,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        timeout=180 + 60 * len(tasks),
                    )
                    issue = f"PP-StructureV3 worker exit {proc.returncode}"
                except subprocess.TimeoutExpired:
                    issue = "PP-StructureV3 worker timed out"
            fingerprint = model_fingerprint(python)
            for task, p in tasks:
                file = Path(task["result"])
                p["ocr"] = (
                    json.loads(file.read_bytes())
                    if file.is_file()
                    else {"status": "failed", "error": issue}
                )
                if fingerprint and p["ocr"]["status"] == "processed":
                    p["ocr"]["model_fingerprint"] = fingerprint
                    _dump(cached(task, fingerprint), p["ocr"])
        for _, _, p in chosen:
            for row in p["ocr"].get("rows", []):
                p["review"].append(
                    {**row, "reason": "OCR table requires visual verification"}
                )
                p["holdings"].append(row)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--paddle-worker", type=Path, help=argparse.SUPPRESS)
    args.add_argument("--manifest", type=Path)
    args.add_argument("--out-dir", type=Path)
    args.add_argument("--cache", type=Path)
    args.add_argument("--ocr-python")
    args.add_argument("--max-ocr-pages", type=int, default=0)
    args.add_argument("--seed", type=int, default=2147)
    parsed = args.parse_args()
    if parsed.paddle_worker:
        paddle_worker(parsed.paddle_worker)
        return 0
    if (
        not all((parsed.manifest, parsed.out_dir, parsed.cache))
        or parsed.max_ocr_pages < 0
    ):
        args.error(
            "supply --manifest, --out-dir, --cache and a nonnegative --max-ocr-pages"
        )
    summary = benchmark(
        parsed.manifest,
        parsed.out_dir,
        parsed.cache,
        parsed.ocr_python,
        parsed.max_ocr_pages,
        parsed.seed,
    )
    print(json.dumps(summary))
    return int(bool(summary["failed"]) or bool(summary["ocr_results"].get("failed")))


if __name__ == "__main__":
    sys.exit(main())
