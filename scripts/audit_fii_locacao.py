"""Inspect one local FII quarterly ZIP. Run with python -m scripts.audit_fii_locacao.

Prints aggregates only: hashes, counts per reference date and rejects by reason.
The output is the receipt a reviewer pins before a local rehearsal (#1525).
"""

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

from src.parsers.fii_locacao import evidence, read


def audit(path: Path, year: int) -> dict:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with zipfile.ZipFile(path) as archive:
        return evidence(read(archive, year), digest)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--year", type=int, required=True, help="archive year, 2019 onwards")
    args = parser.parse_args()
    print(json.dumps(audit(args.archive, args.year), indent=2))


if __name__ == "__main__":
    main()
