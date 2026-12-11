"""Serve the SDK's API v2 calls from a handler written for the v1 function call.

Since #1398 ``SiloClient._rpc`` sends every call an API v2 operation answers
unchanged to the gateway (``GET|POST .../functions/v1/silo-api/v2/<path>``),
and only the rest to ``POST /rest/v1/rpc/<fn>``. Most SDK tests pin what a
method asks the function for (its ``p_`` arguments) and how the client treats
the answer, not the wire format. ``legacy(handler)`` keeps those tests
readable: a v2 request is turned back into the ``POST /rest/v1/rpc/<fn>`` it
stands for (argument names, SQL enum values and JSON types restored from
``contract.json`` and ``openapi.json``), and the handler's PostgREST-shaped
answer is wrapped into the v2 envelope or error object.

The translation itself is pinned without this shim, against literal v2 URLs,
in ``tests/test_sdk_rpc.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import httpx

ROOT = Path(__file__).resolve().parents[1]
_ROUTES = json.loads((ROOT / "sdk/silo_client/contract.json").read_text(encoding="utf-8"))["v2"]
_BY_PATH = {r["path"]: (fn, r) for fn, r in _ROUTES.items()}
_SCHEMAS = {
    path[len("/rpc/"):]: ops["post"]["requestBody"]["content"]["application/json"]["schema"].get("properties", {})
    for path, ops in json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))["paths"].items()
    if path.startswith("/rpc/") and "post" in ops and ops["post"].get("requestBody")
}
V2_MARK = "/functions/v1/silo-api/v2"


def _types(schema: dict) -> set:
    t = schema.get("type")
    return set(t) if isinstance(t, list) else {t}


def _restore(value: Any, schema: dict) -> Any:
    """A query-string value back to the JSON type the function declares."""
    if not isinstance(value, str):
        return value
    types = _types(schema)
    if "array" in types:
        return value.split(",")
    if "integer" in types:
        return int(value)
    if "number" in types:
        return float(value) if "." in value else int(value)
    if "boolean" in types:
        return value == "true"
    return value


def to_legacy(request: httpx.Request) -> httpx.Request:
    """The ``POST /rest/v1/rpc/<fn>`` a v2 request stands for."""
    path = request.url.path.split(V2_MARK, 1)[1]
    fn, route = _BY_PATH[path]
    by_name = {(a["in"], a["name"]): (p, a) for p, a in route["args"].items()}
    schema = _SCHEMAS.get(fn, {})
    body: dict[str, Any] = {}
    sent = [("query", k, v) for k, v in request.url.params.multi_items() if k not in route.get("query", {})]
    if request.content:
        sent += [("body", k, v) for k, v in json.loads(request.content).items()]
    for where, name, value in sent:
        p_name, arg = by_name[(where, name)]
        if arg.get("from_sql"):
            value = {v2: sql for sql, v2 in arg["from_sql"].items()}.get(value, value)
        body[p_name] = _restore(value, schema.get(p_name, {}))
    url = request.url.copy_with(path=f"/rest/v1/rpc/{fn}", query=None)
    return httpx.Request("POST", url, json=body)


def to_v2(response: httpx.Response, fn: str) -> httpx.Response:
    """A PostgREST answer as the gateway would wrap it."""
    text = response.text
    if response.status_code >= 400:
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = {}
        parsed = parsed if isinstance(parsed, dict) else {}
        if "57014" in text:
            code, status = "timeout", 504
        elif "22023" in text:
            code, status = "over_limit", 400
        else:
            code, status = "bad_request", response.status_code
        return httpx.Response(status, json={"error": {
            "code": code, "reason": None, "message": parsed.get("message") or text, "target": None,
            "innererror": {"sqlstate": parsed.get("code"), "hint": parsed.get("hint"), "details": parsed.get("details")},
        }})
    payload = response.json() if text else None
    if _ROUTES[fn].get("single"):
        data = [] if payload is None else [payload]
    else:
        data = payload if isinstance(payload, list) else ([] if payload is None else [payload])
    meta: dict[str, Any] = {"tier": "anonymous"}
    total = (response.headers.get("Content-Range") or "").rpartition("/")[2]
    if total.isdigit() and int(total) > len(data):
        meta["tier_cap_reached"] = True
    return httpx.Response(200, json={"data": data, "meta": meta})


def legacy(handler: Callable[[httpx.Request], httpx.Response]) -> Callable[[httpx.Request], httpx.Response]:
    """Wrap a v1 handler so it also answers the SDK's v2 calls."""

    def wrapped(request: httpx.Request) -> httpx.Response:
        if V2_MARK not in request.url.path:
            return handler(request)
        fn, _ = _BY_PATH[request.url.path.split(V2_MARK, 1)[1]]
        return to_v2(handler(to_legacy(request)), fn)

    return wrapped
