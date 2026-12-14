"""Capture one public yearly CRI archive and its retrieval receipt."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import httpx

from src.fetchers.cvm_config import DatasetConfig
from src.parsers.cri_party_evidence import load_party_evidence
from src.parsers.cri_registry_evidence import load_cri_registry
from src.pipeline.capture_filing_evidence import store_content

MAX_ARCHIVE_BYTES = 256 * 1024 * 1024


def _source(year: int) -> tuple[str, str]:
    if type(year) is not int or not 1000 <= year <= 9999:
        raise ValueError("expected a four-digit registry year")
    cfg = DatasetConfig.get_dataset_config("securit", "cri_classe")
    return (
        cfg["url_pattern"].format(base_url="https://dados.cvm.gov.br/dados", year=year),
        cfg["csv_name_pattern"].format(year=year),
    )


def capture(year: int, output: Path, client: httpx.Client) -> Path:
    url, member = _source(year)
    archives = output / "archives"
    archives.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=archives) as temp:
        digest = hashlib.sha256()
        length = 0
        with client.stream(
            "GET", url, headers={"Accept-Encoding": "identity"}, timeout=60, follow_redirects=False,
        ) as response:
            response.raise_for_status()
            if response.status_code != 200 or response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ValueError("expected an unencoded full archive response")
            if "content-length" in response.headers and int(response.headers["content-length"]) > MAX_ARCHIVE_BYTES:
                raise ValueError("registry archive exceeds size limit")
            for chunk in response.iter_bytes(chunk_size=64 * 1024):
                length += len(chunk)
                if length > MAX_ARCHIVE_BYTES:
                    raise ValueError("registry archive exceeds size limit")
                temp.write(chunk)
                digest.update(chunk)
        temp.flush()
        registry = load_cri_registry(Path(temp.name), set())
        if registry.source_member != member or registry.source_url != url:
            raise ValueError(f"expected registry member {member}")
        load_party_evidence(Path(temp.name), set(), expected_archive=(digest.hexdigest(), url))
        os.fsync(temp.fileno())
        key = digest.hexdigest()
        path = archives / f"{key}.zip"
        try:
            os.link(temp.name, path)
        except FileExistsError:
            with path.open("rb") as existing:
                if hashlib.file_digest(existing, "sha256").hexdigest() != key:
                    raise OSError("corrupt pre-existing archive at content address")
    receipt = {
        "version": 1, "year": year, "source_url": url, "observed_at": datetime.now(UTC).isoformat(),
        "archive_sha256": key, "zip_path": path.relative_to(output).as_posix(), "byte_length": length,
    }
    return store_content(output, (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode(), ".json")


def read_registry_receipt(receipt_path: Path) -> tuple[Path, dict]:
    if receipt_path.stat().st_size > 16 * 1024:
        raise ValueError("registry receipt exceeds size limit")
    encoded = receipt_path.read_bytes()
    if receipt_path.name != hashlib.sha256(encoded).hexdigest() + ".json":
        raise ValueError("registry receipt content address mismatch")
    row = json.loads(encoded)
    if not isinstance(row, dict) or type(row.get("version")) is not int or row["version"] != 1:
        raise ValueError("unsupported registry receipt")
    url, _ = _source(row.get("year"))
    sha = row.get("archive_sha256")
    if row.get("source_url") != url or not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("invalid registry receipt URL or digest")
    if not isinstance(row.get("observed_at"), str) or datetime.fromisoformat(row["observed_at"]).utcoffset() is None:
        raise ValueError("registry observation needs a timestamp with offset")
    if row.get("zip_path") != f"archives/{sha}.zip":
        raise ValueError("invalid captured registry path")
    path = (receipt_path.parent / row["zip_path"]).resolve()
    if not path.is_relative_to(receipt_path.parent.resolve()):
        raise ValueError("captured registry path escapes receipt directory")
    length = row.get("byte_length")
    if type(length) is not int or not 0 < length <= MAX_ARCHIVE_BYTES or path.stat().st_size != length:
        raise ValueError("invalid captured registry length")
    return path, row


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    with httpx.Client() as client:
        print(capture(args.year, args.output, client))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
