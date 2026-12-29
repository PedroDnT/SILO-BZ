"""Inspect one local share-buyback ZIP. Run with python -m scripts.audit_cia_recompra.

Prints aggregates only: hashes, counts and rejects by reason. The output is the
receipt a reviewer pins before a local rehearsal (#1526).
"""

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

from src.parsers.cia_recompra import evidence, read


def audit(path: Path) -> dict:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with zipfile.ZipFile(path) as archive:
        return evidence(read(archive), digest)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    print(json.dumps(audit(parser.parse_args().archive), indent=2))


if __name__ == "__main__":
    main()
