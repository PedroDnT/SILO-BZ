"""Read the published shareholder shards from Receita Federal's public directory."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import requests

BASE_URL = "https://arquivos.receitafederal.gov.br/public.php/dav/files/YggdBLfdninEJX9"
SHARDS = tuple(range(10))


@contextmanager
def download_shareholders(snapshot: date, shard: int) -> Iterator[tuple[Path, str]]:
    if snapshot.day != 1 or shard not in SHARDS:
        raise ValueError("QSA requires a snapshot month and a published shard number 0..9")
    url = f"{BASE_URL}/{snapshot:%Y-%m}/Socios{shard}.zip"
    with TemporaryDirectory(prefix="silo-qsa-") as temporary:
        path = Path(temporary) / "shareholders.zip"
        with requests.get(url, stream=True, timeout=(20, 120)) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise RuntimeError(f"QSA {snapshot:%Y-%m} shard {shard}: expected complete HTTP 200")
            with path.open("wb") as target:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    target.write(chunk)
        yield path, url
