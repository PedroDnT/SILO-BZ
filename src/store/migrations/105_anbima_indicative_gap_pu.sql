-- #1386: the indicative-price gap, back-filled from each bond page's chart.
--
-- The 5-session indicative tables hold no session from 2026-10-27 to
-- 2026-11-30 (debentures) and from 2026-10-22 to 2026-11-30 (CRI/CRA). The
-- 6-month chart on each bond's price page still draws those sessions, as a PU
-- rounded to 1 decimal and no rate. By owner decision (2026-12-11) that PU is
-- stored here, apart from the full-precision tables, never beside them.
-- No rate column: a rate computed from a rounded PU would be calculated, not
-- observed. A session with no PU in the chart has no row. Private: no grant.
BEGIN;

CREATE TABLE IF NOT EXISTS anbima_indicative_gap_pu (
    asset                     TEXT        NOT NULL CHECK (asset IN ('debentures', 'cri_cra')),
    codigo                    TEXT        NOT NULL CHECK (btrim(codigo) <> ''),
    data_referencia           DATE        NOT NULL,
    pu_indicativo_rounded_brl NUMERIC     NOT NULL CHECK (pu_indicativo_rounded_brl > 0),
    precision_note            TEXT        NOT NULL CHECK (btrim(precision_note) <> ''),
    source_url                TEXT        NOT NULL,
    chart_url                 TEXT        NOT NULL,
    payload_sha256            TEXT        NOT NULL,
    capture_id                UUID        NOT NULL,
    observed_at               TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_anbima_indicative_gap_pu UNIQUE (asset, codigo, data_referencia)
);
COMMENT ON TABLE anbima_indicative_gap_pu IS
    'Indicative PU of the sessions missing from anbima_debenture_indicative (2026-10-27 to 2026-11-30) and anbima_cri_cra_indicative (2026-10-22 to 2026-11-30), read once from the 6-month chart of each bond''s price page (#1386). The PU is rounded to 1 decimal; the chart has no rate, bid, ask, duration or NTN-B reference, and none is computed. A session without a PU has no row. capture_id = cvm_ingest_log run_id (anbima/indicative_gap_<asset>); observed_at is SILO retrieval time; payload_sha256 hashes the chart body. Private: no serving grant.';
ALTER TABLE anbima_indicative_gap_pu ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON anbima_indicative_gap_pu FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON anbima_indicative_gap_pu FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

COMMIT;
