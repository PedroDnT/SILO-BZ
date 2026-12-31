# Python SDK

Install [silo-client 0.11.0](../../sdk/README.md) from this repository.
All hosts must serve [REST v2](../../api-docs/v2/endpoints.mdx). The current
[operation directory](https://silo-wev.vercel.app/api-directory) includes
seven additional POSTs that require a signed-in user.

## Migration

- Use `silo.v2.get` or `silo.v2.post` with operation names. Inspect `data`,
  `meta` and `next_page_url`. Call `collect(max_pages=...)` to follow a cursor.
  DataFrame conversion requires a complete response unless the caller
  explicitly opts into partial results.
- Named helpers and `rpc` validate arguments and map requests to v2. Supply
  explicit dates and identifiers. Unsupported inputs fail locally. Remove
  `allow_legacy`, SQL cursors and calls to `view`, `view_all` or `iter_view`.
  See the [migration examples](../../sdk/README.md#migrating-to-0110).
- `prices` retries a full retrieval if the adjustment revision changes.
  Missing observations remain missing. A partial result or tier cap raises
  `SiloTruncated` in named methods.
- Set `SILO_TOKEN` to a user access token for [signed reads](../../api-docs/v2/signed-reads.mdx).
  Check `meta.tier` for the verified tier. A catalog version mismatch raises
  a warning.

## Maintenance

Regenerate bundled definitions with `python scripts/gen_contracts.py --write` and
check with `python scripts/gen_contracts.py --check`. Run `python -m pytest
tests/test_sdk*.py` for offline coverage. The [credit demo](../../examples/mcp_credit_agent_demo.py)
checks the bundled operations with `--offline`. Its live mode discovers
MCP v2 tools and performs bounded REST reads.

PyPI publishing and a wheel CI job remain open. An asynchronous client
would need the same pagination, revision and completeness checks.
