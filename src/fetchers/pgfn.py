"""Download the published quarterly PGFN ZIPs to a private temporary file."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory

import requests

BASE_URL = "https://dadosabertos.pgfn.gov.br/"
ARCHIVE_NAMES = {
    "fgts": {"Dados_abertos_FGTS.zip"},
    "divida": {"Dados_abertos_Previdenciario.zip"},
    "sida": {
        "Dados_abertos_Nao_Previdenciario.zip",
        "Dados_abertos_Nao_Previdenciariozip.zip",
        "Dados_abertos_Sistema_SIDA.zip",
    },
}


class _Listing(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self.links.update(value for key, value in attrs if key == "href" and value)


def archive_url(year: int, quarter: int, system: str, listing_html: str) -> str:
    listing = _Listing()
    listing.feed(listing_html)
    matches = listing.links & ARCHIVE_NAMES[system]
    if len(matches) != 1:
        raise ValueError(f"PGFN {year}Q{quarter} {system}: expected one published ZIP, found {len(matches)}")
    return f"{BASE_URL}{year}_trimestre_{quarter:02d}/{matches.pop()}"


@contextmanager
def download_archive(year: int, quarter: int, system: str) -> Iterator[tuple[Path, str, str]]:
    """Yield the complete file, its published URL and its recorded SHA-256."""
    if not 2020 <= year <= 9999 or quarter not in range(1, 5) or system not in ARCHIVE_NAMES:
        raise ValueError("invalid PGFN release or system")
    with requests.Session() as session, TemporaryDirectory(prefix="silo-pgfn-") as temporary:
        directory = f"{BASE_URL}{year}_trimestre_{quarter:02d}/"
        response = session.get(directory, timeout=(15, 60))
        response.raise_for_status()
        url = archive_url(year, quarter, system, response.text)
        path = Path(temporary) / "release.zip"
        digest = hashlib.sha256()
        with session.get(url, stream=True, timeout=(15, 120)) as response, path.open("wb") as target:
            response.raise_for_status()
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                digest.update(chunk)
                target.write(chunk)
        yield path, url, digest.hexdigest()
