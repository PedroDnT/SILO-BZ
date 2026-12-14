-- Exact corporate and certificate edges, and complete scoped PGFN archive facts.
BEGIN;

CREATE TABLE IF NOT EXISTS public.credit_entity_graph (
    edge_type TEXT NOT NULL CHECK (edge_type IN ('underlying_debtor', 'underlying_cedente', 'qsa_corporate_shareholder')),
    cnpj TEXT CHECK (cnpj ~ '^[0-9]{14}$'),
    cnpj_root TEXT NOT NULL CHECK (cnpj_root ~ '^[0-9]{8}$' AND (cnpj IS NULL OR left(cnpj, 8) = cnpj_root)),
    counterparty_cnpj TEXT CHECK (counterparty_cnpj ~ '^[0-9]{14}$'),
    counterparty_root TEXT NOT NULL CHECK (
        counterparty_root ~ '^[0-9]{8}$' AND (counterparty_cnpj IS NULL OR left(counterparty_cnpj, 8) = counterparty_root)
    ),
    instrument_type TEXT CHECK (instrument_type IN ('cri', 'cra', 'ots')),
    instrument_code TEXT,
    source_date DATE NOT NULL,
    source_version INTEGER CHECK (source_version > 0),
    source_url TEXT NOT NULL,
    source_member TEXT NOT NULL,
    row_sha256 TEXT NOT NULL CHECK (row_sha256 ~ '^[0-9a-f]{64}$'),
    raw JSONB NOT NULL CHECK (jsonb_typeof(raw) = 'object'),
    CONSTRAINT ck_credit_entity_graph_edge CHECK (
        (edge_type = 'qsa_corporate_shareholder' AND instrument_type IS NULL AND instrument_code IS NULL)
        OR (edge_type <> 'qsa_corporate_shareholder' AND cnpj IS NOT NULL AND counterparty_cnpj IS NOT NULL
            AND instrument_type IS NOT NULL AND instrument_code IS NOT NULL AND source_version IS NOT NULL)
    ),
    CONSTRAINT uq_credit_entity_graph UNIQUE (source_url, source_member, row_sha256)
);
CREATE INDEX IF NOT EXISTS idx_credit_entity_graph_root ON public.credit_entity_graph (cnpj_root, source_date DESC);
CREATE INDEX IF NOT EXISTS idx_credit_entity_graph_counterparty ON public.credit_entity_graph (counterparty_root, source_date DESC);

CREATE TABLE IF NOT EXISTS public.pgfn_group_arrears (
    cnpj_root TEXT NOT NULL CHECK (cnpj_root ~ '^[0-9]{8}$'),
    system TEXT NOT NULL CHECK (system IN ('fgts', 'sida', 'divida')),
    release_year INTEGER NOT NULL CHECK (release_year >= 2020),
    release_quarter INTEGER NOT NULL CHECK (release_quarter BETWEEN 1 AND 4),
    reference_month DATE NOT NULL CHECK (extract(day FROM reference_month) = 1),
    archive_sha256 TEXT NOT NULL CHECK (archive_sha256 ~ '^[0-9a-f]{64}$'),
    source_url TEXT NOT NULL,
    amount_brl NUMERIC NOT NULL CHECK (amount_brl >= 0),
    inscription_count INTEGER NOT NULL CHECK (inscription_count >= 0),
    source_rows BIGINT NOT NULL CHECK (source_rows > 0),
    raw JSONB NOT NULL CHECK (jsonb_typeof(raw) = 'object'),
    captured_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_pgfn_group_arrears_release CHECK (
        extract(year FROM reference_month) = release_year AND extract(quarter FROM reference_month) = release_quarter
    ),
    CONSTRAINT uq_pgfn_group_arrears UNIQUE (cnpj_root, system, release_year, release_quarter, archive_sha256)
);
CREATE INDEX IF NOT EXISTS idx_pgfn_arrears_latest
    ON public.pgfn_group_arrears (system, release_year DESC, release_quarter DESC, captured_at DESC);

ALTER TABLE public.credit_entity_graph ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.pgfn_group_arrears ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.credit_entity_graph, public.pgfn_group_arrears FROM PUBLIC, anon, authenticated;

COMMENT ON TABLE public.credit_entity_graph IS
    'Exact source-backed corporate edges. Corporate shareholding establishes a reported relationship. Each securitization edge carries the disclosed party role and certificate key of its filing.';
COMMENT ON TABLE public.pgfn_group_arrears IS
    'One complete official archive scan per selected CNPJ root, debt system, release and archive hash. Amount/count cover corporate principal inscriptions explicitly in collection. Raw evidence retains every counted source row and archive member.';

COMMIT;
