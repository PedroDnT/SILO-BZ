"""Sentinel check C input. Run from the repo with python -B -m scripts.sentinel_coverage."""

import json
import sys

import httpx

from scripts.smoke_api_v2 import DEFAULT_BASE
from sdk.silo_client import SiloError
from sdk.silo_client.v2 import V2Client

FIELDS = ("dataset", "source", "newest_period", "landed_at")


def _check_page(response: httpx.Response) -> None:
    # collect() merges metadata. A good last page must not mask an earlier
    # empty page or a response from a different operation.
    if response.status_code != 200:
        return  # the SDK raises SiloError with the status
    response.read()
    page = response.json()
    meta = page.get("meta") if isinstance(page, dict) else None
    if (
        not isinstance(meta, dict)
        or meta.get("tier") != "anonymous"
        or meta.get("resource") != "coverage"
        or meta.get("kind") != response.request.url.path.rsplit("/", 1)[-1]
        or not page.get("data")
        or page.get("next_page_url") == ""
    ):
        raise ValueError("Empty or unexpected coverage page")


def _rows(client: V2Client, kind: str) -> list[dict]:
    # The public tier serves at most 50 rows per call in pages of ten.
    result = client.get(f"coverage/{kind}", details=True).collect(max_pages=5)
    if result.incomplete:
        raise ValueError("Incomplete coverage response")
    return result.data


def _read_coverage(http: httpx.Client) -> list[dict]:
    client = V2Client(http, DEFAULT_BASE)
    catalog = _rows(client, "catalog")
    if len(catalog) != 1 or not isinstance(catalog[0].get("research"), dict):
        raise ValueError("Missing research catalog")
    rows = _rows(client, "freshness")
    for row in rows:
        if (
            not all(field in row for field in FIELDS)
            or not isinstance(row["dataset"], str)
            or not row["dataset"].strip()
            or not all(row[key] is None or isinstance(row[key], str) for key in FIELDS[1:])
        ):
            raise ValueError("Invalid freshness row")
    keys = {row["dataset"] for row in rows}
    if len(keys) != len(rows) or keys != catalog[0]["research"].keys():
        raise ValueError("Duplicate or unmatched datasets")
    return [{key: row[key] for key in FIELDS} for row in rows]


def main() -> int:
    # A bare client never inherits a signed-in SDK token or a database credential.
    try:
        with httpx.Client(
            headers={"Accept": "application/json"},
            timeout=25,
            event_hooks={"response": [_check_page]},
        ) as http:
            rows = _read_coverage(http)
    except (SiloError, httpx.HTTPError, httpx.InvalidURL, ValueError, ImportError) as error:
        # Exceptions can contain the cursor URL and response body.
        reason = f"HTTP {error.status}" if isinstance(error, SiloError) else type(error).__name__
        print(f"Check C unknown ({reason})", file=sys.stderr)
        return 1
    print(json.dumps(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
