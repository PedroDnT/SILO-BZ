"""Exact-process DataJud reads for authorized noncommercial research.

This adapter is disconnected from public serving. The caller must affirm
authorization for the specific research use and supply a current CNJ key.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime

import httpx

from src.parsers.legal import process_court, process_number
from src.parsers.validation import validate_date

_BASE = "https://api-publica.datajud.cnj.jus.br"
_MAX_HITS = 100
_FIELDS = (
    "numeroProcesso", "tribunal", "grau", "classe.codigo", "classe.nome",
    "dataAjuizamento", "assuntos.codigo", "assuntos.nome", "orgaoJulgador",
    "movimentos.codigo", "movimentos.nome", "movimentos.dataHora",
)


class DataJudError(RuntimeError):
    """The shard did not yield a complete exact-query response."""


def _filing_date(value: str | None) -> str | None:
    if value is None:
        return None
    if (
        isinstance(value, str) and len(value) == 14 and value.isascii() and value.isdigit()
    ):
        day = datetime.strptime(value, "%Y%m%d%H%M%S").date().isoformat()
    else:
        day = datetime.fromisoformat(value).date().isoformat()
    if not validate_date(day):
        raise ValueError("invalid filing date")
    return day


def _code_name(value: dict) -> dict:
    code = value.get("codigo")
    name = value.get("nome")
    if type(code) is not int or code <= 0 or not isinstance(name, str) or not name.strip():
        raise ValueError("expected a published positive TPU code and label")
    return {"codigo": code, "nome": name}


def _movement(value: dict) -> dict:
    published = value["dataHora"]
    if datetime.fromisoformat(published).utcoffset() is None:
        raise ValueError("movement timestamp has no explicit offset")
    return {**_code_name(value), "dataHora": published}


def process_row(hit: dict, number: str, court: str, url: str) -> dict:
    raw = hit["_source"]
    source_id = hit["_id"]
    if process_number(raw["numeroProcesso"]) != number or raw["tribunal"] != court:
        raise ValueError("result does not match the queried process and court")
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError("result has no source identifier")
    filed_class = _code_name(raw["classe"])
    subjects = [_code_name(item) for item in raw["assuntos"]]
    movements = [_movement(item) for item in raw["movimentos"]]
    body = raw["orgaoJulgador"]
    if not isinstance(body, dict):
        raise TypeError("invalid judging body")
    return {
        "datajud_id": source_id,
        "numero_processo": number,
        "tribunal": court,
        "class_code": filed_class["codigo"],
        "class_name": filed_class["nome"],
        "filed_at": _filing_date(raw.get("dataAjuizamento")),
        "subjects": subjects,
        "judging_body": body,
        "movements": movements,
        "source_url": url,
        "raw": {key: raw[key] for key in (
            "numeroProcesso", "tribunal", "grau", "classe", "dataAjuizamento",
            "assuntos", "orgaoJulgador", "movimentos",
        ) if key in raw},
    }


class DataJudClient:
    """Use the published shard mapping, with at most one request per second."""

    def __init__(
        self,
        api_key: str,
        *,
        research_authorized: bool,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not research_authorized:
            raise DataJudError("DataJud access requires authorization for the noncommercial research use")
        if not api_key.strip():
            raise DataJudError("CNJ_DATAJUD_API_KEY is not configured")
        self._client = httpx.Client(
            headers={"Authorization": f"APIKey {api_key.strip()}"},
            timeout=30, transport=transport,
        )
        self._sleep = sleep
        self._last = float("-inf")

    def close(self) -> None:
        self._client.close()

    def process(self, value: str) -> tuple[list[dict], int]:
        number = process_number(value)
        court = process_court(number)
        url = f"{_BASE}/api_publica_{court.lower()}/_search"
        wait = 1 - (time.monotonic() - self._last)
        if wait > 0:
            self._sleep(wait)
        self._last = time.monotonic()
        try:
            response = self._client.post(url, json={
                "query": {"match": {"numeroProcesso": number}},
                "track_total_hits": True,
                "size": _MAX_HITS,
                "_source": list(_FIELDS),
            })
            response.raise_for_status()
            payload = response.json()
            result = payload["hits"]
            total = result["total"]
            hits = result["hits"]
            if (
                payload.get("timed_out") is not False or payload["_shards"]["failed"] != 0
                or total["relation"] != "eq" or not isinstance(hits, list)
                or total["value"] != len(hits)
            ):
                raise DataJudError("shard returned a partial or uncounted result")
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise DataJudError(f"DataJud {court} query failed: {type(exc).__name__}") from exc
        rows = []
        invalid = 0
        for hit in hits:
            try:
                rows.append(process_row(hit, number, court, url))
            except (ValueError, KeyError, TypeError, AttributeError):
                invalid += 1
        return rows, invalid
