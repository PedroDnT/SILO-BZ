"""Run the revision diagnostic on synthetic filings, without a live database."""
from pathlib import Path

import duckdb


SQL = (Path(__file__).resolve().parents[1] /
       "scripts/health_diagnostics/20_revision_pair_audit.sql").read_text(encoding="utf-8")
FIXTURE = """
CREATE TABLE fnet_document_pair (id bigint, fnet_id bigint, prev_fnet_id bigint,
                                 cnpj text, status text);
CREATE TABLE fnet_document (fnet_id bigint, delivered_at timestamp, versao int,
                            reference_raw text, categoria text, tipo_documento text, especie text);
CREATE TABLE fnet_document_filter (fnet_id bigint, filter_name text, filter_value text);
INSERT INTO fnet_document VALUES
    (1, '2026-01-09 10:00:00', 2, '2025', 'a', 'b', NULL),
    (2, '2026-01-09 09:59:59', 1, '2025', 'a', 'b', NULL),
    (3, '2026-01-09 10:00:01', 1, '2025', 'a', 'b', NULL),
    (4, '2026-01-09 10:00:00', 1, '2025', 'a', 'b', NULL),
    (5, '2026-01-10 10:00:00', 1, '2025', 'a', 'b', NULL),
    (6, '2026-01-08 10:00:00', 1, '2024', 'a', 'b', NULL);
INSERT INTO fnet_document_pair VALUES
    (1, 1, 2, '00000000000001', 'compared'),
    (2, 1, 3, '00000000000001', 'compared'),
    (3, 1, 4, '00000000000001', 'compared'),
    (4, 1, 5, '00000000000001', 'declared_mismatch'),
    (5, 1, 6, '00000000000001', 'compared'),
    (6, 1, 7, '00000000000001', 'compared');
INSERT INTO fnet_document_filter SELECT fnet_id, 'cnpjFundo', '00000000000001'
    FROM fnet_document WHERE fnet_id <> 6;
INSERT INTO fnet_document_filter VALUES (2, 'cnpjFundo', '00000000000002'),
    (6, 'cnpjFundo', '00000000000002'), (1, 'tipoFundo', '2');
"""


def test_timestamp_order_and_exact_links_without_multiplying_pairs():
    with duckdb.connect() as db:
        db.execute(FIXTURE)
        for _ in range(2):
            result = db.execute(SQL)
            assert dict(zip([c[0] for c in result.description], result.fetchone())) == {
                "sampled_pairs": 6, "compared_pairs": 5, "missing_document": 1,
                "later_predecessor": 1, "tied_delivery": 1, "missing_or_wrong_fund": 2,
                "multiple_fund_links": 1, "invalid_revision_group": 1,
            }


def test_sample_is_bounded_before_joins_and_status_filter():
    with duckdb.connect() as db:
        db.execute(FIXTURE)
        db.execute("""INSERT INTO fnet_document_pair
                      SELECT i, i, NULL, NULL, 'no_predecessor' FROM range(10, 25010) t(i)""")
        assert db.execute(SQL).fetchall() == [(25000, 0, 0, 0, 0, 0, 0, 0)]
