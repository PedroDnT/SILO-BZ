"""Shared diagnosis call interface and provenance. Live reads use gateway.GatewayClient."""

from __future__ import annotations

import abc
import copy
import datetime as dt
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

Clock = Callable[[], dt.datetime]


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


# Infrastructure failures, as opposed to a refusal or a data gap: a statement timeout (57014), a lost or refused
# connection (08xxx, 57Pxx), insufficient resources (53xxx), PostgREST unable to reach the database (PGRST000-003).
_TRANSIENT_SQLSTATE = re.compile(r"^(57014|57P\d\d|08\d{3}|53\d{3}|PGRST00[0-3])$")
_TRANSIENT_TEXT = re.compile(r"PostgREST error HTTP (5\d\d|408|429)\b|^Network error calling|statement timeout")


class ToolError(Exception):
    """A tool call that returned no rows: refusal, HTTP error, network error. ``verbatim`` is the source text.

    ``transient`` says the failure was the infrastructure's (timeout, 5xx, network), so the same call may answer on
    a retry; a refusal (22023), an unknown tool or a bad argument is not transient.
    """

    def __init__(self, tool: str, verbatim: str, sqlstate: str | None = None, *, http_status: int | None = None,
                 network: bool = False):
        self.tool = tool
        self.verbatim = verbatim
        self.sqlstate = sqlstate if sqlstate is not None else _sqlstate(verbatim)
        self.http_status = http_status
        self.network = network
        super().__init__(f"{tool}: {verbatim}")

    @property
    def transient(self) -> bool:
        if self.network:
            return True
        if self.http_status is not None and (self.http_status >= 500 or self.http_status in (408, 429)):
            return True
        if self.sqlstate and _TRANSIENT_SQLSTATE.match(self.sqlstate):
            return True
        return bool(_TRANSIENT_TEXT.search(self.verbatim or ""))


def _sqlstate(text: str) -> str | None:
    m = re.search(r'"code"\s*:\s*"([0-9A-Z]{5}|PGRST\d+)"', text or "")
    return m.group(1) if m else None


@dataclass
class ProvenanceEntry:
    call_id: int
    tool: str
    args: dict
    requested_at_utc: str
    row_count: int | None = None
    error: str | None = None

    operation: str | None = None
    pages: int = 0
    tier: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            **({"operation": self.operation, "pages": self.pages, "tier": self.tier} if self.operation else {}),
            "call_id": self.call_id,
            "tool": self.tool,
            "args": self.args,
            "requested_at_utc": self.requested_at_utc,
            "row_count": self.row_count,
            "error": self.error,
        }


def _iso(ts: dt.datetime) -> str:
    return ts.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class SiloClient(abc.ABC):
    """``call`` records provenance, then delegates to ``_request``."""

    kind = "abstract"
    blocked = False

    def __init__(self, clock: Clock | None = None):
        self._clock = clock or utc_now
        self.provenance: list[ProvenanceEntry] = []

    @property
    def last_call_id(self) -> int | None:
        return self.provenance[-1].call_id if self.provenance else None

    def call(self, tool: str, args: dict | None = None) -> list[dict]:
        args = copy.deepcopy(args or {})
        entry = ProvenanceEntry(
            call_id=len(self.provenance) + 1,
            tool=tool,
            args=args,
            requested_at_utc=_iso(self._clock()),
        )
        self.provenance.append(entry)
        try:
            rows = self._request(tool, copy.deepcopy(args))
        except ToolError as exc:
            entry.error = exc.verbatim
            raise
        except (OSError, ValueError) as exc:
            # Network or decoding failure: recorded verbatim and re-raised as a
            # ToolError so the section that asked becomes unknown, never empty.
            # A network failure (OSError, urllib's timeouts included) is transient.
            entry.error = f"{type(exc).__name__}: {exc}"
            raise ToolError(tool, entry.error, network=isinstance(exc, OSError)) from exc
        entry.row_count = len(rows)
        return rows

    @abc.abstractmethod
    def _request(self, tool: str, args: dict) -> list[dict]: ...


class FakeClient(SiloClient):
    """Canned rows: ``{tool: [{"match": {...}, "rows": [...]} | {"match": {...}, "error": "..."}]}``.

    The first entry whose ``match`` is a subset of the call's args answers it.
    A call nothing matches raises a ToolError, as an unknown tool would.
    """

    kind = "fake"

    def __init__(self, canned: dict[str, list[dict]], clock: Clock | None = None):
        super().__init__(clock)
        self._canned = canned

    def _request(self, tool: str, args: dict) -> list[dict]:
        for entry in self._canned.get(tool, []):
            match = entry.get("match") or {}
            if all(k in args and _same(args[k], v) for k, v in match.items()):
                if "error" in entry:
                    raise ToolError(tool, entry["error"])
                return copy.deepcopy(entry.get("rows", []))
        raise ToolError(tool, f"FakeClient: no canned answer for {tool} with args {json.dumps(args, sort_keys=True)}")


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def load_fake_rows(path: str | Path) -> dict[str, list[dict]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}
