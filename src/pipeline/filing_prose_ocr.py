"""Freeze a Portuguese Tesseract supplement for physical pages with an empty native text layer."""

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.request import urlopen

from scripts.benchmark_filing_corpus import frozen_file
from src.pipeline.capture_filing_evidence import store_content
from src.pipeline.filing_benchmark_score import check_corpus

TESSDATA_URL = ("https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/"
                "65727574dfcd264acbb0c3e07860e4e9e9b22185/por.traineddata")
TESSDATA_SHA256 = "c4932b937207a9514b7514d518b931a99938c02a28a5a5a553f8599ed58b7deb"
SOURCE_FIELDS = {"id", "path", "type", "source_url", "delivered_at", "group", "sha256"}
TSV_HEADER = ["level", "page_num", "block_num", "par_num", "line_num", "word_num",
              "left", "top", "width", "height", "conf", "text"]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def ensure_model(directory, provided=None):
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "por.traineddata"
    if target.exists():
        if sha(target.read_bytes()) != TESSDATA_SHA256:
            raise ValueError("cached Portuguese model SHA-256 mismatch")
        return target
    if provided:
        data = Path(provided).read_bytes()
    else:
        with urlopen(TESSDATA_URL, timeout=45) as response:
            data = response.read(4 * 1024 * 1024 + 1)
    if len(data) > 4 * 1024 * 1024 or sha(data) != TESSDATA_SHA256:
        raise ValueError("Portuguese model SHA-256 mismatch")
    source = store_content(directory, data, ".traineddata")
    try:
        os.link(source, target)
    except FileExistsError:
        if sha(target.read_bytes()) != TESSDATA_SHA256:
            raise ValueError("Portuguese model changed during publication") from None
    return target


def tsv_text(raw):
    """Assemble TSV words in engine order, with reproducible offsets and top-left pixel boxes."""
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE)
    if reader.fieldnames != TSV_HEADER:
        raise ValueError("unexpected Tesseract TSV header")
    words, parts = [], []
    size = previous = None
    offset = 0
    for row in reader:
        if None in row or None in row.values() or row["page_num"] != "1":
            raise ValueError("invalid Tesseract TSV page or width")
        if row["level"] == "1":
            if size is not None:
                raise ValueError("multiple pages in single-image TSV")
            size = (int(row["width"]), int(row["height"]))
            if min(size) <= 0:
                raise ValueError("invalid rendered dimensions")
        if row["level"] != "5" or not row["text"].strip():
            continue
        line = tuple(int(row[key]) for key in ("block_num", "par_num", "line_num"))
        left, top, width, height = (int(row[key]) for key in ("left", "top", "width", "height"))
        confidence = float(row["conf"])
        if (size is None or min(left, top) < 0 or min(width, height) < 1
                or left + width > size[0] or top + height > size[1]
                or not math.isfinite(confidence) or not 0 <= confidence <= 100):
            raise ValueError("invalid OCR word geometry or confidence")
        if previous is not None:
            parts.append(" " if line == previous else "\n")
            offset += 1
        token = row["text"]
        parts.append(token)
        words.append({"text": token, "start": offset, "end": offset + len(token),
                      "left": left, "top": top, "width": width, "height": height, "confidence": confidence,
                      "block": line[0], "paragraph": line[1], "line": line[2], "word": int(row["word_num"])})
        offset += len(token)
        previous = line
    if size is None:
        raise ValueError("missing page geometry in TSV")
    return "".join(parts), words, size


def command(args, **kwargs):
    return subprocess.run(args, capture_output=True, timeout=120, check=True, **kwargs)


def engine_version(binary, flag):
    proc = command([binary, flag])
    return (proc.stdout or proc.stderr).decode().splitlines()[0]


def read_page(source, digest, number, root, model, config):
    cache = root / "prose-ocr-cache"
    inputs = {"pdf_sha256": digest, "page": number, "config": config}
    key = sha(json.dumps(inputs, sort_keys=True).encode())
    index = cache / "pages" / f"{key}.json"
    if index.exists():
        receipt = json.loads(index.read_bytes())
        if receipt.get("inputs") != inputs:
            raise ValueError("OCR cache key mismatch")
        blobs = []
        for key_name, folder, suffix in (("image_sha256", "images", ".png"), ("tsv_sha256", "tsv", ".tsv")):
            content_hash = receipt[key_name]
            if not re.fullmatch("[0-9a-f]{64}", content_hash):
                raise ValueError("invalid OCR cache artifact digest")
            blob = cache / folder / (content_hash + suffix)
            if sha(blob.read_bytes()) != content_hash:
                raise ValueError("OCR cache content hash mismatch")
            blobs.append(blob)
        image, tsv = blobs
        raw = tsv.read_bytes()
    else:
        with tempfile.TemporaryDirectory() as work:
            prefix = Path(work) / "page"
            command(["pdftoppm", "-f", str(number), "-l", str(number), "-singlefile", "-gray",
                     "-scale-to", str(config["render_scale"]), "-png", str(source), str(prefix)])
            image = store_content(root / "prose-ocr-cache" / "images", prefix.with_suffix(".png").read_bytes(), ".png")
        raw = command(["tesseract", str(image), "stdout", "--tessdata-dir", str(model.parent),
                       "-l", "por", "--oem", "1", "--psm", str(config["psm"]), "-c", "tessedit_create_tsv=1"],
                      env={**os.environ, "OMP_THREAD_LIMIT": "1"}).stdout
        tsv = store_content(root / "prose-ocr-cache" / "tsv", raw, ".tsv")
        frozen_file(index.parent, index.name, {
            "inputs": inputs, "image_sha256": image.stem, "tsv_sha256": tsv.stem,
        })
    text, words, (width, height) = tsv_text(raw)
    return {"page": number, "pdf_sha256": digest, "image_sha256": image.stem, "tsv_sha256": tsv.stem,
            "image_path": str(image.relative_to(root)), "tsv_path": str(tsv.relative_to(root)),
            "width": width, "height": height, "words": words, "text": text,
            "text_sha256": sha(text.encode()), "status": "text" if words else "no_words"}


def freeze(source_manifest, output, provided_model=None):
    # check_corpus recomputes every PDF digest and rejects duplicate registry ids.
    rows = check_corpus(source_manifest)
    if not rows or any(set(row) - SOURCE_FIELDS or row["type"] not in ("report", "assembly") for row in rows.values()):
        raise ValueError("expected a nonempty source-only corpus")
    root = output.parent
    model = ensure_model(root / "prose-ocr-cache" / "model", provided_model)
    config = {
        "ocr_engine_version": engine_version("tesseract", "--version"),
        "renderer_version": engine_version("pdftoppm", "-v"),
        "text_engine_version": engine_version("pdftotext", "-v"),
        "language": "por", "oem": 1, "psm": 3, "render_scale": 2500, "render_mode": "grayscale_png",
        "algorithm": "empty-native-layout/tsv-v1", "tessdata_sha256": TESSDATA_SHA256,
        "tessdata_url": TESSDATA_URL, "traineddata_path": str(model.relative_to(root)),
    }
    documents = {}
    for row in rows.values():
        digest = row["sha256"]
        if digest in documents:
            continue
        pdf = Path(row["path"])
        pages = command(["pdftotext", "-layout", str(pdf), "-"]).stdout.decode().split("\f")
        if len(pages) < 2 or pages[-1].strip():
            raise ValueError(f"incomplete native page boundaries for {digest}")
        documents[digest] = {str(i): read_page(pdf, digest, i, root, model, config)
                             for i, text in enumerate(pages[:-1], 1) if not text.strip()}
    data = {"format": "filing-prose-ocr/1", "source_manifest_sha256": sha(source_manifest.read_bytes()),
            "config": config, "documents": documents}
    return frozen_file(root, output.name, data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--traineddata", type=Path, help="Supply an offline copy of the pinned Portuguese model")
    args = parser.parse_args()
    print(freeze(args.manifest, args.output, args.traineddata))


if __name__ == "__main__":
    main()
