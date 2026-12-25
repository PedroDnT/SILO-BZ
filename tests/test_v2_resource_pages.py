"""The v2 resource pages and their llms.txt lines cannot drift (#1160).

`scripts/gen_v2_operation_docs.py` writes one short page per v2 resource
(`api-docs/v2/resources/<name>.mdx`) from the gateway registry, the tier numbers
of `config.ts` and the recorded responses, plus one llms.txt line per resource.
An agent reads one page instead of the whole catalog, so a page that no longer
says what the gateway serves is worse than none. Like the other generated-contract tests,
this fails until the committed files are what the generator emits: run
`python -m scripts.gen_v2_operation_docs`.

Offline: it reads the repository only.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from scripts.gen_openapi_v2 import load_registry
from scripts.gen_v2_operation_docs import (
    RESOURCES_END,
    RESOURCES_GROUP,
    RESOURCES_START,
    artifacts,
    resource_group,
)

ROOT = Path(__file__).resolve().parents[1]
PAGES = ROOT / "api-docs" / "v2" / "resources"
FIX = "stale: run python -m scripts.gen_v2_operation_docs"


def _resources() -> list[dict]:
    return load_registry()["resources"]


def test_resource_pages_and_llms_txt_are_what_the_generator_emits():
    files, _ = artifacts()
    resource_files = {p: t for p, t in files.items() if p.startswith("api-docs/v2/resources/")}
    assert len(resource_files) == len(_resources())
    for path, text in {**resource_files, "llms.txt": files["llms.txt"]}.items():
        target = ROOT / path
        assert target.is_file() and target.read_text() == text, f"{path} {FIX}"
    on_disk = {p.relative_to(ROOT).as_posix() for p in PAGES.glob("*.mdx")}
    assert on_disk == set(resource_files), f"pages under api-docs/v2/resources/ no resource has: {sorted(on_disk - set(resource_files))}"


def test_one_page_per_resource_with_the_five_parts():
    names = [r["name"] for r in _resources()]
    assert len(names) == 14
    for name in names:
        page = (PAGES / f"{name}.mdx").read_text()
        for heading in ("## What it returns", "## Main parameters", "## Tier limits", "## Example call", "## Example response"):
            assert heading in page, (name, heading)
        rows = page.split("## Main parameters")[1].split("##")[0]
        assert 1 <= len(re.findall(r"^\| `", rows, re.M)) <= 3, name
        response = page.split("## Example response")[1]
        json.loads(response.split("```json\n")[1].split("```")[0])


def test_llms_txt_lists_every_resource_page_once():
    text = (ROOT / "llms.txt").read_text()
    block = text[text.index(RESOURCES_START):text.index(RESOURCES_END)]
    for r in _resources():
        link = f"/api-docs/v2/resources/{r['name']}.md)"
        assert block.count(link) == 1, r["name"]
        assert text.count(link) == 1, r["name"]
    assert len(re.findall(r"^- \[", block, re.M)) == len(_resources())


def test_resource_pages_are_in_the_navigation():
    docs = json.loads((ROOT / "docs.json").read_text())
    groups = docs["navigation"]["tabs"][0]["groups"]
    nav = next(g for g in groups if g["group"] == RESOURCES_GROUP)
    assert nav == resource_group()
    names = [g["group"] for g in groups]
    assert names.index(RESOURCES_GROUP) < names.index("Browse operations")
