"""Read a single published submission from the official document service."""
import asyncio

import httpx

from src.fetchers.http import Retry, linear, retry_async

_URL = "https://www.rad.cvm.gov.br/ENETCONSULTA/frmDownloadDocumento.aspx"
_MAX_BYTES = 32 * 1024 * 1024


async def fetch_submission(client: httpx.AsyncClient, document: int) -> bytes:
    # Only use the validated document number. A link embedded in the CSV
    # cannot change the host, path or redirect policy.
    if type(document) is not int or document < 1:
        raise ValueError("invalid FRE document number")

    async def attempt(_):
        try:
            async with client.stream(
                "GET", _URL, params={"CodigoInstituicao": 1, "NumeroSequencialDocumento": document},
                follow_redirects=False,
            ) as response:
                if response.status_code in (408, 429, 500, 502, 503, 504):
                    raise Retry(RuntimeError(f"HTTP {response.status_code}"))
                if response.status_code != 200:
                    raise ValueError(f"FRE {document} returned HTTP {response.status_code}")
                body = bytearray()
                async for chunk in response.aiter_bytes(65536):
                    if len(body) + len(chunk) > _MAX_BYTES:
                        raise ValueError(f"FRE {document} exceeds the download limit")
                    body.extend(chunk)
                if not body.startswith(b"PK\x03\x04"):
                    raise ValueError(f"FRE {document} did not return a ZIP")
                return bytes(body)
        except httpx.TransportError as exc:
            raise Retry(exc) from exc

    return await asyncio.wait_for(retry_async(
        attempt, attempts=2, backoff=linear(2),
        exhausted=lambda err, n: RuntimeError(f"FRE {document} failed after {n} attempts: {err}"),
    ), timeout=150)
