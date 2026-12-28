"""Generate the signed v2 operation table and its OpenAPI supplement."""
import argparse
import json
from pathlib import Path
from runpy import run_path

ROOT = Path(__file__).resolve().parents[1]
SDK = ROOT / "sdk/silo_client"
READS = run_path(str(SDK / "signed_reads.py"))["READS"]
TYPES = {
    "text": {"type": "string", "minLength": 1, "maxLength": 256},
    "flag": {"type": "string", "enum": ["S", "N"]},
    "date": {"type": "string", "format": "date"},
    "instant": {"type": "string", "format": "date-time"},
    "boolean": {"type": "boolean"},
    "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
}
for name, item in {
    "codes": TYPES["text"], "classes": {"anyOf": [TYPES["text"], {"type": "null"}]},
    "series": {"type": ["integer", "null"]}, "cnpjs": {"type": "string", "pattern": "^[0-9]{14}$"},
}.items():
    TYPES[name] = {"type": "array", "minItems": 1, "maxItems": 1000 if name == "cnpjs" else 70, "items": item}


def outputs():
    rpc = json.loads((SDK / "contract.json").read_text())["rpc"]
    operations, paths = {}, {}
    for fn, (path, fields) in READS.items():
        if {"p_" + k for k in fields} != set(rpc[fn]["params"]) or path in operations:
            raise ValueError(fn)
        required = [k.removeprefix("p_") for k in rpc[fn]["required"]]
        operations[path] = dict(endpoint=fn, fields=fields, required=required)
        body = {"type": "object", "additionalProperties": False, "required": required,
                "properties": {k: TYPES[v] for k, v in fields.items()}}
        if path == "fidc/subordination":
            # SQL requires one of these filters even though both have defaults.
            body["anyOf"] = [{"required": ["cnpjs"]}, {"required": ["date_from"]}]
        paths["/" + path] = {"post": {
            "operationId": fn, "summary": "Read api." + fn + " in the caller's user session",
            "parameters": [{"in": "query", "name": "cursor", "schema": {"type": "string"}}],
            "requestBody": {"required": True, "content": {"application/json": {"schema": body}}},
            "responses": {"200": {"description": "v2 envelope. For each next_page_url POST the same body."},
                          "default": {"description": "v2 error. Never retry through another transport."}}}}
    return {
        ROOT / "supabase/functions/silo-api/signed_reads.json": operations,
        ROOT / "api-docs/v2/signed-reads.openapi.json": {
            "openapi": "3.1.0", "info": {"title": "SILO signed reads", "version": "2.0.0"},
            "servers": [{"url": "https://zcjbtpxuhdekpwcxmepn.supabase.co/functions/v1/silo-api/v2"}],
            "security": [{"user": []}],
            "components": {"securitySchemes": {"user": {"type": "http", "scheme": "bearer"}}},
            "paths": paths},
    }


def generate(check: bool) -> int:
    for path, data in outputs().items():
        text = json.dumps(data, indent=2) + "\n"
        if check:
            if not path.exists() or path.read_text() != text:
                print(f"stale {path}")
                return 1
        else:
            path.write_text(text)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    raise SystemExit(generate(parser.parse_args().check))
