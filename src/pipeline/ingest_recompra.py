"""Ingest handler for the listed-company buyback snapshot. On no schedule (#1526)."""

from hashlib import sha256
from io import BytesIO
from typing import Any
from zipfile import ZipFile

from src.parsers.cia_recompra import evidence, read
from src.store.cia_recompra import store_release


def ingest_cia_recompra(conn: Any, archive: bytes, receipt: dict[str, Any], source_url: str) -> int:
    """Store the three members of one reviewed ZIP.

    The receipt is the audit output a person reviewed. Everything it states is
    recomputed from the bytes before any write.
    """
    with ZipFile(BytesIO(archive)) as zf:
        parsed = read(zf)
    digest = sha256(archive).hexdigest()
    if any(receipt.get(key) != value for key, value in evidence(parsed, digest).items()):
        raise ValueError("Share buyback archive does not match the reviewed receipt")
    return store_release(conn, parsed, digest, source_url, receipt.get("previous_id", 0),
                         tuple(receipt.get("reviewed_losses", ())))
