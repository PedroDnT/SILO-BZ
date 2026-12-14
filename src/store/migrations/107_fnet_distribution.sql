-- 107_fnet_distribution.sql — per-quota distributions from the FNET structured notice (#1433).
--
-- Two tables, mirrored verbatim into schema.sql (which stays canonical).
-- Idempotent (IF NOT EXISTS + named UNIQUE constraints) and psql-clean: CI
-- applies with -v ON_ERROR_STOP=1. Design: #1420 (design note and the owner's
-- decisions of 2026-12-12). The fetch is FnetFetcher.download, the parse
-- src/parsers/fnet_distribution.py, the queue src/pipeline/fnet_distribution.py
-- (audit entity 'fnet', doc_type 'distribution').
--
-- WHY THIS EXISTS
-- ---------------
-- fnet_document (migration 42) lists every "Aviso aos Cotistas - Estruturado"
-- notice (tipo_documento 'Rendimentos e Amortizações') but holds no CNPJ, ISIN
-- or amount: those are only in the notice's XML body. This lands the body and
-- the events it declares, as published.
--
-- fnet_distribution_body — one row per downloaded notice body.
--   Grain: fnet_id. content is the body exactly as served (owner decision 4:
--   the raw XML is kept, so a parser change re-parses without a new download).
--   It holds the filer's contact name and phone, so the table is private.
--   This is apart from fnet_document_body (migration 46), which keeps hashes
--   only and is unchanged. declared_cnpj is CNPJFundo when it is exactly 14
--   digits, otherwise NULL (never padded). parse_status:
--     ok                 events stored (n_events, n_dropped say how many)
--     not_xml            a PDF or other non-XML body
--     parse_error        malformed XML, or a DTD
--     unsupported_root   not DadosEconomicoFinanceiros/InformeRendimentos
--     no_events          a notice with no Rendimento or Amortizacao block
--     invalid_cnpj       CNPJFundo is not a valid 14-digit CNPJ: no events stored
--     declared_mismatch  CNPJFundo differs from the document's cnpjFundo link
--     conflicting_events one document repeats (isin, event_kind, base_date)
--                        with different values: refused, never merged
--   A row at the current parser_version takes the document off the queue.
CREATE TABLE IF NOT EXISTS fnet_distribution_body (
    id                 BIGSERIAL    PRIMARY KEY,
    fnet_id            BIGINT       NOT NULL CHECK (fnet_id > 0),
    content            BYTEA        NOT NULL,
    content_type       TEXT,
    filename           TEXT,
    bytes              INT          NOT NULL CHECK (bytes >= 0),
    sha256             TEXT         NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    root_element       TEXT,
    declared_cnpj_raw  TEXT,
    declared_cnpj      TEXT         CHECK (declared_cnpj ~ '^[0-9]{14}$'),
    informed_on        DATE,
    parse_status       TEXT         NOT NULL CHECK (parse_status IN (
        'ok', 'not_xml', 'parse_error', 'unsupported_root', 'no_events',
        'invalid_cnpj', 'declared_mismatch', 'conflicting_events')),
    detail             TEXT,
    n_events           INT          CHECK (n_events >= 0),
    n_dropped          INT          CHECK (n_dropped >= 0),
    parser_version     INT          NOT NULL CHECK (parser_version >= 1),
    fetched_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    parsed_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fnet_distribution_body UNIQUE (fnet_id),
    CONSTRAINT ck_fnet_distribution_body_ok CHECK (
        parse_status <> 'ok' OR (n_events IS NOT NULL AND n_dropped IS NOT NULL))
);

-- fnet_distribution — one row per event block of one FNET document, as published.
--   Grain: (fnet_id, isin, event_kind, base_date). Every version of a notice
--   keeps its own rows; the effective version is chosen by the chain key
--   (cnpj, isin, tipo_documento, reference_raw), highest versao, greatest
--   fnet_id on a tie, cancelled (CC) documents dropped
--   (fnet_distribution.effective_events). A fund or month with no notice has
--   no row: nothing here is ever a zero for a missing notice (owner decision 1).
--   FIDC notices and non-quota ISINs (subscription receipts) are stored too
--   (owner decision 2); total return leaves them out.
--   cnpj is CNPJFundo from the body. isin is CodISIN as printed. ticker is
--   CodNegociacao as printed, a label and never a join key; NULL when blocks
--   that collapse to one key print different tickers (the body keeps them).
--   payment_date NULL when absent or not an ISO date, never derived.
--   period_raw is PeriodoReferencia as printed, never parsed.
CREATE TABLE IF NOT EXISTS fnet_distribution (
    id                 BIGSERIAL    PRIMARY KEY,
    fnet_id            BIGINT       NOT NULL CHECK (fnet_id > 0),
    cnpj               TEXT         NOT NULL CHECK (cnpj ~ '^[0-9]{14}$'),
    isin               TEXT         NOT NULL CHECK (isin ~ '^BR[A-Z0-9]{9}[0-9]$'),
    ticker             TEXT,
    event_kind         TEXT         NOT NULL CHECK (event_kind IN ('rendimento', 'amortizacao')),
    amortization_type  TEXT,
    base_date          DATE         NOT NULL,
    payment_date       DATE,
    value_per_quota    NUMERIC      NOT NULL CHECK (value_per_quota >= 0),
    ir_exempt          BOOLEAN,
    period_raw         TEXT,
    informed_on        DATE,
    parser_version     INT          NOT NULL CHECK (parser_version >= 1),
    fetched_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fnet_distribution UNIQUE (fnet_id, isin, event_kind, base_date)
);
CREATE INDEX IF NOT EXISTS idx_fnet_distribution_isin ON fnet_distribution (isin, base_date);
CREATE INDEX IF NOT EXISTS idx_fnet_distribution_cnpj ON fnet_distribution (cnpj, base_date);

ALTER TABLE fnet_distribution_body ENABLE ROW LEVEL SECURITY;
ALTER TABLE fnet_distribution ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON fnet_distribution_body, fnet_distribution FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON fnet_distribution_body, fnet_distribution FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;
