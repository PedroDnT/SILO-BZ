-- =============================================================================
-- CVM + BACEN schema  —  Supabase / PostgreSQL 14+
--
-- Design principles:
--   • Proper DATE / NUMERIC types for all date and monetary columns
--   • JSONB `raw` column preserves every original CSV field (audit / re-processing)
--   • cvm_fi_diario is partitioned by year  (≈400k rows/month → 5M+ rows/year)
--   • BRIN indexes on date columns of large tables (monotonic append pattern)
--   • cvm_ingest_log tracks every ingest run for idempotence and gap detection
--   • All upserts rely on named UNIQUE constraints so ON CONFLICT is explicit
-- =============================================================================

-- ---------------------------------------------------------------------------
-- Ingest audit log  (populated by ingestor, not by the API)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_ingest_log (
    id            BIGSERIAL    PRIMARY KEY,
    run_id        UUID         NOT NULL DEFAULT gen_random_uuid(),
    entity        TEXT         NOT NULL,   -- fi | fidc | fip | fiagro | fii | securit | cia_aberta | etf | anbima_etf | b3 | bacen
    doc_type      TEXT         NOT NULL,
    period_year   INT,
    period_month  INT,
    rows_upserted INT          NOT NULL DEFAULT 0,
    status        TEXT         NOT NULL DEFAULT 'ok',  -- ok | error | skipped
    error_msg     TEXT,
    started_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    finished_at   TIMESTAMPTZ,
    -- Lineage (migration 44): which code produced the slice. git_sha is
    -- GITHUB_SHA, NULL when unset — never invented. parser_version is
    -- src.pipeline.ingest_log.PARSER_VERSION, bumped when a parser or field
    -- map changes what a stored value means.
    git_sha        TEXT,
    parser_version TEXT,
    -- Stored rows a per-fund replace removed (migration 68, the monthly CDA
    -- blocks). NULL when the slice does not replace.
    rows_deleted   INT
);
-- An existing database never re-runs the CREATE TABLE above, so the lineage
-- columns are also reachable from schema.sql alone (tests/test_schema_upgrade_path.py).
ALTER TABLE cvm_ingest_log ADD COLUMN IF NOT EXISTS git_sha TEXT, ADD COLUMN IF NOT EXISTS parser_version TEXT;
ALTER TABLE cvm_ingest_log ADD COLUMN IF NOT EXISTS rows_deleted INT;
CREATE INDEX IF NOT EXISTS idx_ingest_log_entity_doc
    ON cvm_ingest_log (entity, doc_type, period_year DESC, period_month DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ingest_log_run
    ON cvm_ingest_log (run_id);

-- ---------------------------------------------------------------------------
-- FI — daily fund snapshot  (INF_DIARIO, ~400k rows/month)
-- Partitioned by year so each year is a ~5M-row segment with its own index.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fi_diario (
    id            BIGSERIAL,
    cnpj          TEXT         NOT NULL CHECK (char_length(cnpj) = 14),
    tp_fundo      TEXT,                      -- fund class label
    -- CVM-175 subclasse under one CNPJ_FUNDO_CLASSE, e.g. distinct pools of
    -- money sharing a CNPJ. '' (not NULL) for funds with no subclasse, so the
    -- UNIQUE constraint below actually catches duplicates for them — see
    -- migrations/17_fi_diario_subclasse_key.sql.
    id_subclasse  TEXT         NOT NULL DEFAULT '',
    dt_comptc     DATE         NOT NULL,
    vl_total      NUMERIC(20,6),
    vl_quota      NUMERIC(20,12),
    vl_patrim_liq NUMERIC(20,6),
    captc_dia     NUMERIC(20,6),
    resg_dia      NUMERIC(20,6),
    nr_cotst      INT,
    raw           JSONB        NOT NULL,
    fetched_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fi_diario UNIQUE (cnpj, dt_comptc, id_subclasse)
) PARTITION BY RANGE (dt_comptc);

-- Year partitions  (add new ones each January)
CREATE TABLE IF NOT EXISTS cvm_fi_diario_2019 PARTITION OF cvm_fi_diario
    FOR VALUES FROM ('2019-01-01') TO ('2020-01-01');
CREATE TABLE IF NOT EXISTS cvm_fi_diario_2020 PARTITION OF cvm_fi_diario
    FOR VALUES FROM ('2020-01-01') TO ('2021-01-01');
CREATE TABLE IF NOT EXISTS cvm_fi_diario_2021 PARTITION OF cvm_fi_diario
    FOR VALUES FROM ('2021-01-01') TO ('2022-01-01');
CREATE TABLE IF NOT EXISTS cvm_fi_diario_2022 PARTITION OF cvm_fi_diario
    FOR VALUES FROM ('2022-01-01') TO ('2023-01-01');
CREATE TABLE IF NOT EXISTS cvm_fi_diario_2023 PARTITION OF cvm_fi_diario
    FOR VALUES FROM ('2023-01-01') TO ('2024-01-01');
CREATE TABLE IF NOT EXISTS cvm_fi_diario_2024 PARTITION OF cvm_fi_diario
    FOR VALUES FROM ('2024-01-01') TO ('2025-01-01');
CREATE TABLE IF NOT EXISTS cvm_fi_diario_2025 PARTITION OF cvm_fi_diario
    FOR VALUES FROM ('2025-01-01') TO ('2026-01-01');
CREATE TABLE IF NOT EXISTS cvm_fi_diario_2026 PARTITION OF cvm_fi_diario
    FOR VALUES FROM ('2026-01-01') TO ('2027-01-01');
-- cvm_fi_diario_2027 is created by migrations/76_partition_rollover_2027.sql, not
-- here: on the live database _future already covers 2027, so a CREATE here
-- (applied before the migrations) would overlap it.
CREATE TABLE IF NOT EXISTS cvm_fi_diario_future PARTITION OF cvm_fi_diario
    FOR VALUES FROM ('2028-01-01') TO (MAXVALUE);

-- BRIN index: efficient for monotonically inserted date data
CREATE INDEX IF NOT EXISTS idx_fi_diario_dt    ON cvm_fi_diario USING BRIN (dt_comptc);
CREATE INDEX IF NOT EXISTS idx_fi_diario_cnpj  ON cvm_fi_diario (cnpj);

-- FI daily ZIP editions. The existing partitioned table remains the current
-- projection. A receipt records one observation, never a publication date.
CREATE TABLE IF NOT EXISTS public.cvm_fi_diario_revision (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    period DATE NOT NULL CHECK (extract(day FROM period) = 1 AND period >= DATE '2021-01-01'),
    previous_id BIGINT,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    source_url TEXT NOT NULL,
    source_last_modified TIMESTAMPTZ,
    -- A byte-identical reissue may advance only this HTTP watermark.
    validated_through TIMESTAMPTZ,
    projection_sha256 TEXT NOT NULL CHECK (projection_sha256 ~ '^[0-9a-f]{64}$'),
    archive_sha256 TEXT NOT NULL CHECK (archive_sha256 ~ '^[0-9a-f]{64}$'),
    member_name TEXT NOT NULL,
    member_sha256 TEXT NOT NULL CHECK (member_sha256 ~ '^[0-9a-f]{64}$'),
    parser_version INTEGER NOT NULL CHECK (parser_version > 0),
    source_rows INTEGER NOT NULL CHECK (source_rows > 0),
    current_rows INTEGER NOT NULL CHECK (current_rows BETWEEN 1 AND source_rows),
    fund_count INTEGER NOT NULL CHECK (fund_count BETWEEN 1 AND current_rows),
    removed_rows INTEGER NOT NULL CHECK (removed_rows >= 0),
    CONSTRAINT uq_diario_revision_period UNIQUE (id, period),
    CONSTRAINT uq_diario_revision_time UNIQUE (period, observed_at),
    CONSTRAINT uq_diario_successor UNIQUE NULLS NOT DISTINCT (period, previous_id),
    CONSTRAINT fk_diario_previous FOREIGN KEY (previous_id, period)
        REFERENCES public.cvm_fi_diario_revision (id, period),
    CONSTRAINT ck_diario_forward CHECK (previous_id < id),
    CONSTRAINT ck_diario_observed CHECK (source_last_modified <= observed_at),
    CONSTRAINT ck_diario_validator CHECK (source_last_modified IS NULL OR
        (validated_through IS NOT NULL AND validated_through >= source_last_modified))
);

-- Save the *entire* previous row (including id, fetched_at, raw and exact
-- NUMERIC fields) for changes and retirements only. Legacy rows are preserved
-- on first adoption, without claiming to know their original archive.
CREATE TABLE IF NOT EXISTS public.cvm_fi_diario_history (
    revision_id BIGINT NOT NULL,
    period DATE NOT NULL,
    cnpj TEXT NOT NULL,
    dt_comptc DATE NOT NULL CHECK (date_trunc('month', dt_comptc::timestamp)::date = period),
    id_subclasse TEXT NOT NULL,
    removed BOOLEAN NOT NULL,
    prior JSONB NOT NULL CHECK (jsonb_typeof(prior) = 'object'),
    CONSTRAINT fk_diario_history_revision FOREIGN KEY (revision_id, period)
        REFERENCES public.cvm_fi_diario_revision (id, period),
    CONSTRAINT uq_diario_history UNIQUE (cnpj, dt_comptc, id_subclasse, revision_id)
);

CREATE INDEX IF NOT EXISTS idx_diario_history_revision ON public.cvm_fi_diario_history (revision_id);

ALTER TABLE public.cvm_fi_diario_revision ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cvm_fi_diario_history ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.cvm_fi_diario_revision, public.cvm_fi_diario_history FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon','authenticated','silo_api','api_gateway'] LOOP
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.cvm_fi_diario_revision, public.cvm_fi_diario_history FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- ---------------------------------------------------------------------------
-- FI — portfolio composition  (CDA, monthly ZIP with multiple CSVs)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fi_cda (
    id            BIGSERIAL    PRIMARY KEY,
    cnpj          TEXT         NOT NULL CHECK (char_length(cnpj) = 14),
    period        DATE         NOT NULL,   -- first day of month  e.g. 2024-03-01
    tp_aplic      TEXT,                    -- asset application type
    tp_ativo      TEXT,                    -- asset type
    vl_merc_pos_final NUMERIC(20,6),
    raw           JSONB        NOT NULL,
    fetched_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    -- Migration 49: one row per bond. The old key stopped at tp_ativo, which
    -- reads the same for every government bond, and kept one bond per fund.
    tp_fundo      TEXT,                    -- FI / FIF / CLASSES - FIF, as filed
    tp_negoc      TEXT,                    -- trading intent, as filed
    cd_isin       TEXT,
    cd_selic      TEXT,
    tp_titpub     TEXT,                    -- title family: NTN-B, LFT, LTN, ...
    dt_venc       DATE,                    -- maturity
    qt_pos_final  NUMERIC(28,6),
    -- NULLS DISTINCT on purpose: see migration 49 (legacy FIIM rows).
    CONSTRAINT uq_fi_cda UNIQUE
        (cnpj, period, tp_fundo, tp_aplic, tp_ativo, cd_isin, tp_negoc)
);
CREATE INDEX IF NOT EXISTS idx_fi_cda_cnpj   ON cvm_fi_cda (cnpj);
CREATE INDEX IF NOT EXISTS idx_fi_cda_period ON cvm_fi_cda (period DESC);

-- DENOM_SOCIAL as filed in CDA blocks 1, 2 and 4, once per fund, month and
-- name (migration 60). The ingest keeps it here instead of in every holding
-- row's raw.
CREATE TABLE IF NOT EXISTS cvm_fi_cda_fund_name (
    cnpj          TEXT        NOT NULL CHECK (char_length(cnpj) = 14),
    period        DATE        NOT NULL,   -- first day of month, as the CDA tables
    denom_social  TEXT        NOT NULL,   -- DENOM_SOCIAL, as filed
    fetched_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fi_cda_fund_name UNIQUE (cnpj, period, denom_social)
);

-- ---------------------------------------------------------------------------
-- FI — monthly investor profile  (PERFIL_MENSAL)
-- ---------------------------------------------------------------------------
-- CDA holdings (blocks 4 and 2). See migrations/32_cda_holdings.sql for the
-- unique-key audit that produced these constraints.
CREATE TABLE IF NOT EXISTS cvm_fi_cda_acoes (
    -- No PRIMARY KEY on id: migration 37 dropped it (517 MB, never scanned;
    -- the upsert arbiter is uq_fi_cda_acoes). Same treatment as balancete
    -- after migration 22. Declared here without it so a fresh database does
    -- not build the index only for the migration to drop it.
    id                  BIGSERIAL,
    cnpj                TEXT        NOT NULL CHECK (char_length(cnpj) = 14),
    period              DATE        NOT NULL,   -- first day of month
    tp_fundo            TEXT,                   -- FI / FIF as filed; part of the key
    tp_aplic            TEXT        NOT NULL,   -- application type; part of the key
    tp_ativo            TEXT,
    tp_negoc            TEXT,                   -- "Para negociação" etc.
    cd_ativo            TEXT,                   -- B3 ticker, e.g. ITUB3
    cd_isin             TEXT,
    ds_ativo            TEXT,
    emissor_ligado      TEXT,                   -- 'S' / 'N' related-party flag
    qt_pos_final        NUMERIC(28,6),
    vl_merc_pos_final   NUMERIC(20,2),
    vl_custo_pos_final  NUMERIC(20,2),
    qt_aquis_negoc      NUMERIC(28,6),
    vl_aquis_negoc      NUMERIC(20,2),
    qt_venda_negoc      NUMERIC(28,6),
    vl_venda_negoc      NUMERIC(20,2),
    raw                 JSONB       NOT NULL,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- CREATE TABLE IF NOT EXISTS is a no-op when the table already exists (the
-- live warehouse was created by migration 32 without tp_fundo). schema.sql
-- runs BEFORE migrations, so the unique index below would fail with
-- `column "tp_fundo" does not exist` and migration 33 would never run.
-- Backfill #18 (run 33428561498) died here three times; the apply-schema
-- retry loop misread it as lock contention. ADD COLUMN first. Guarded at
-- apply time so a later replay does not take AccessExclusiveLock.
-- Columns added after this table first shipped (migration 33). On an existing
-- database the CREATE TABLE above is a no-op, so the index below would
-- reference a column that does not exist yet — schema.sql runs BEFORE the
-- migrations. Every post-CREATE column needs its own guarded ALTER here.
ALTER TABLE cvm_fi_cda_acoes ADD COLUMN IF NOT EXISTS tp_fundo TEXT;

-- NULLS NOT DISTINCT: cd_ativo and tp_negoc are empty on a minority of rows,
-- and without it Postgres would treat every such row as distinct and let
-- duplicates through the constraint the audit exists to enforce.
DROP INDEX IF EXISTS uq_fi_cda_acoes;
CREATE UNIQUE INDEX IF NOT EXISTS uq_fi_cda_acoes
    ON cvm_fi_cda_acoes (cnpj, period, tp_fundo, tp_aplic, tp_ativo, cd_ativo, tp_negoc)
    NULLS NOT DISTINCT;

-- The join everyone will actually make: which funds held this ticker.
CREATE INDEX IF NOT EXISTS idx_fi_cda_acoes_ativo
    ON cvm_fi_cda_acoes (cd_ativo, period DESC);

COMMENT ON TABLE cvm_fi_cda_acoes IS
    'FI equity holdings, CDA block 4. One row per (fund, month, application type, ticker, trading intent). cd_ativo is the published B3 ticker, so this is the join between the fund universe and the quote tape. Values are as filed; no adjustment applied.';

CREATE TABLE IF NOT EXISTS cvm_fi_cda_cotas (
    id                  BIGSERIAL   PRIMARY KEY,
    cnpj                TEXT        NOT NULL CHECK (char_length(cnpj) = 14),
    period              DATE        NOT NULL,
    cnpj_cota           TEXT        NOT NULL CHECK (char_length(cnpj_cota) = 14),
    nm_fundo_cota       TEXT,
    tp_fundo            TEXT,                   -- part of the key
    tp_aplic            TEXT,
    tp_ativo            TEXT,
    tp_negoc            TEXT,                   -- part of the key
    emissor_ligado      TEXT,                   -- 'S' = same economic group
    qt_pos_final        NUMERIC(28,6),
    vl_merc_pos_final   NUMERIC(20,2),
    vl_custo_pos_final  NUMERIC(20,2),
    qt_aquis_negoc      NUMERIC(28,6),
    vl_aquis_negoc      NUMERIC(20,2),
    qt_venda_negoc      NUMERIC(28,6),
    vl_venda_negoc      NUMERIC(20,2),
    raw                 JSONB       NOT NULL,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Same replay trap as cvm_fi_cda_acoes: migration 32 created this table
-- without tp_fundo / tp_negoc. The unique index names both.
ALTER TABLE cvm_fi_cda_cotas ADD COLUMN IF NOT EXISTS tp_fundo TEXT;
ALTER TABLE cvm_fi_cda_cotas ADD COLUMN IF NOT EXISTS tp_negoc TEXT;

-- Same reason as cvm_fi_cda_acoes above: migration 33 added these.
ALTER TABLE cvm_fi_cda_cotas ADD COLUMN IF NOT EXISTS tp_fundo TEXT;
ALTER TABLE cvm_fi_cda_cotas ADD COLUMN IF NOT EXISTS tp_negoc TEXT;
ALTER TABLE cvm_fi_cda_cotas DROP CONSTRAINT IF EXISTS uq_fi_cda_cotas;

-- A guard, not the fix for the 2026-08-31 gate outage. It was added as that fix
-- and the diagnosis was wrong, so the reasoning is corrected here rather than
-- left to mislead the next reader.
--
-- What the failing apply log showed was
--
--   duplicate key ... (cnpj, period, tp_fundo, cnpj_cota, tp_aplic, tp_negoc)
--   = (32300050000180, 2023-10-01, null, 43809974000123, Cotas de Fundos, null)
--
-- reported at line 113 of the applied migration 33, which was read as its
-- CREATE UNIQUE INDEX failing over pre-existing duplicates. psql reports a
-- statement's error at its LAST line, and line 113 is the closing line of the
-- UPDATE above that index, not of the index itself. The table holds no
-- duplicates: the CREATE UNIQUE INDEX below builds over the same rows minutes
-- earlier in this very file, and succeeds, every run. Migration 33's repair
-- UPDATE then nulled a filed tp_negoc — `raw` no longer carries TP_NEGOC once
-- the typed column exists — and collided the row with its all-NULL sibling.
-- That statement is fixed in place; see the note there.
--
-- This block is kept because the invariant is still worth asserting: a
-- duplicate here means the index cannot be built at all, which takes down every
-- ingest, and finding out during an apply is expensive. It removed 0 rows on
-- production (no NOTICE in the 2026-09-01 10:28 log), so it is cheap insurance
-- rather than a live repair. If it ever does fire, removing the older copies is
-- what ON CONFLICT DO UPDATE would itself have produced had the index existed
-- when they were written: the newest row per key is the current truth, and the
-- superseded copies are the ones an upsert discards. The count is raised as a
-- NOTICE so an operator sees it in the apply log rather than discovering it
-- later.
DO $cotas_dedup$
DECLARE
    v_removed BIGINT;
BEGIN
    IF to_regclass('public.cvm_fi_cda_cotas') IS NULL THEN
        RETURN;
    END IF;
    WITH ranked AS (
        SELECT id,
               row_number() OVER (
                   PARTITION BY cnpj, period, tp_fundo, cnpj_cota, tp_aplic, tp_negoc
                   ORDER BY fetched_at DESC, id DESC
               ) AS rn
          FROM cvm_fi_cda_cotas
    ), doomed AS (
        DELETE FROM cvm_fi_cda_cotas t
         USING ranked r
         WHERE t.id = r.id AND r.rn > 1
        RETURNING 1
    )
    SELECT count(*) INTO v_removed FROM doomed;
    IF v_removed > 0 THEN
        RAISE NOTICE
            'cvm_fi_cda_cotas: removed % superseded duplicate row(s) before building uq_fi_cda_cotas (kept the newest per key, as ON CONFLICT DO UPDATE would have)',
            v_removed;
    END IF;
END
$cotas_dedup$;

DROP INDEX IF EXISTS uq_fi_cda_cotas;
CREATE UNIQUE INDEX IF NOT EXISTS uq_fi_cda_cotas
    ON cvm_fi_cda_cotas (cnpj, period, tp_fundo, cnpj_cota, tp_aplic, tp_negoc)
    NULLS NOT DISTINCT;

-- The reverse edge: who holds this fund.
CREATE INDEX IF NOT EXISTS idx_fi_cda_cotas_held
    ON cvm_fi_cda_cotas (cnpj_cota, period DESC);

COMMENT ON TABLE cvm_fi_cda_cotas IS
    'FI fund-of-fund holdings, CDA block 2. One row per (holder fund, month, held fund). emissor_ligado is CVM''s published related-party flag, not an inference.';


-- CDA block 6 — debenture holdings. See migrations/35_cda_debentures.sql for the
-- unique-key audit measured on both file eras.
CREATE TABLE IF NOT EXISTS cvm_fi_cda_debentures (
    id                  BIGSERIAL   PRIMARY KEY,
    cnpj                TEXT        NOT NULL CHECK (char_length(cnpj) = 14),
    period              DATE        NOT NULL,   -- first day of month
    tp_fundo            TEXT,                   -- FI / FIF as filed; part of the key
    denom_social        TEXT,
    tp_aplic            TEXT,                   -- "Debêntures" / "Debêntures conversíveis"
    tp_ativo            TEXT,                   -- "Debênture simples" etc.
    tp_negoc            TEXT,
    emissor_ligado      TEXT,                   -- 'S' / 'N' related-party flag, as published
    -- The issuer. PF_PJ_EMISSOR says which of CPF/CNPJ cpf_cnpj_emissor holds,
    -- so it is stored as published text with no 14-digit CHECK: a CPF issuer is
    -- a real filing and a CNPJ constraint would reject it.
    pf_pj_emissor       TEXT,
    cpf_cnpj_emissor    TEXT,
    emissor             TEXT,
    dt_venc             DATE,                   -- maturity; part of the key
    titulo_posfx        TEXT,
    cd_indexador_posfx  TEXT,                   -- 'DI1', 'IPCA', …
    ds_indexador_posfx  TEXT,
    pr_indexador_posfx  NUMERIC(20,6),          -- % of the indexer
    pr_cupom_posfx      NUMERIC(20,6),          -- spread over it
    pr_taxa_prefx       NUMERIC(20,6),          -- pre-fixed rate instead
    titulo_cetip        TEXT,
    titulo_garantia     TEXT,
    cnpj_instituicao_financ_coobr TEXT,
    qt_pos_final        NUMERIC(28,6),
    vl_merc_pos_final   NUMERIC(20,2),
    vl_custo_pos_final  NUMERIC(20,2),
    qt_aquis_negoc      NUMERIC(28,6),
    vl_aquis_negoc      NUMERIC(20,2),
    qt_venda_negoc      NUMERIC(28,6),
    vl_venda_negoc      NUMERIC(20,2),
    -- Tiebreaker, LAST in the key. A debenture has no CD_ATIVO, and two series
    -- of one issuer maturing the same day at different coupons are different
    -- securities holding different money. See the field map for the audit.
    row_hash            TEXT        NOT NULL,
    raw                 JSONB       NOT NULL,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- NULLS NOT DISTINCT: dt_venc, tp_negoc and tp_ativo are empty on a minority of
-- rows; without it Postgres treats every such row as distinct and the constraint
-- stops enforcing anything.
CREATE UNIQUE INDEX IF NOT EXISTS uq_fi_cda_debentures
    ON cvm_fi_cda_debentures
       (cnpj, period, tp_fundo, tp_aplic, tp_ativo, cpf_cnpj_emissor, dt_venc,
        tp_negoc, row_hash)
    NULLS NOT DISTINCT;

-- The join this table exists for: which funds hold this issuer's paper.
CREATE INDEX IF NOT EXISTS idx_fi_cda_deb_emissor
    ON cvm_fi_cda_debentures (cpf_cnpj_emissor, period DESC);
CREATE INDEX IF NOT EXISTS idx_fi_cda_deb_fund
    ON cvm_fi_cda_debentures (cnpj, period DESC);

COMMENT ON TABLE cvm_fi_cda_debentures IS
    'FI debenture holdings, CDA block 6. One row per (fund, month, issuer, maturity, series). cpf_cnpj_emissor is the issuer''s own CPF/CNPJ, so this is the join between the fund universe and the corporate-credit issuer. Values are as filed; no adjustment applied.';


CREATE TABLE IF NOT EXISTS cvm_fi_perfil (
    id            BIGSERIAL    PRIMARY KEY,
    cnpj          TEXT         NOT NULL CHECK (char_length(cnpj) = 14),
    period        DATE         NOT NULL,
    raw           JSONB        NOT NULL,
    fetched_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fi_perfil UNIQUE (cnpj, period)
);
CREATE INDEX IF NOT EXISTS idx_fi_perfil_cnpj   ON cvm_fi_perfil (cnpj);
CREATE INDEX IF NOT EXISTS idx_fi_perfil_period ON cvm_fi_perfil (period DESC);

-- ---------------------------------------------------------------------------
-- FIDC — monthly snapshot  (INF_MENSAL, monthly ZIP)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fidc_mensal (
    id            BIGSERIAL    PRIMARY KEY,
    cnpj          TEXT         NOT NULL CHECK (char_length(cnpj) = 14),
    period        DATE         NOT NULL,
    vl_total      NUMERIC(20,6),
    vl_quota      NUMERIC(20,12),
    vl_patrim_liq NUMERIC(20,6),
    vl_inadimpl   NUMERIC(20,6),
    nr_cotst      INT,
    raw           JSONB        NOT NULL,
    fetched_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fidc_mensal UNIQUE (cnpj, period)
);
CREATE INDEX IF NOT EXISTS idx_fidc_mensal_cnpj   ON cvm_fidc_mensal (cnpj);
CREATE INDEX IF NOT EXISTS idx_fidc_mensal_period ON cvm_fidc_mensal (period DESC);
CREATE INDEX IF NOT EXISTS idx_fidc_mensal_delinq
    ON cvm_fidc_mensal (period DESC) WHERE vl_inadimpl IS NOT NULL;

-- ---------------------------------------------------------------------------
-- FIDC — tranche-level quota, return, and performance  (tabs X_2 + X_3 + X_6)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fidc_tranche (
    id                 BIGSERIAL    PRIMARY KEY,
    cnpj               TEXT         NOT NULL,
    period             DATE         NOT NULL,
    classe_serie       TEXT         NOT NULL,
    qt_cota            NUMERIC(28,8),  -- raw CVM TAB_X_QT_COTA reaches 6.9e13
    vl_cota            NUMERIC(28,8),  -- kept parallel to qt_cota
    vl_rentab_mes      NUMERIC,  -- percent as filed; CVM files dirty values of 1e14 and more (migration 70), never rescaled
    pr_desemp_esperado NUMERIC,  -- same: unconstrained so an implausible filed value is stored, not an overflow
    pr_desemp_real     NUMERIC,  -- same
    raw                JSONB,
    fetched_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fidc_tranche UNIQUE (cnpj, period, classe_serie)
);
CREATE INDEX IF NOT EXISTS idx_fidc_tranche_cnpj   ON cvm_fidc_tranche (cnpj);
CREATE INDEX IF NOT EXISTS idx_fidc_tranche_period ON cvm_fidc_tranche (period DESC);

-- ---------------------------------------------------------------------------
-- FIDC — tranche-level flows  (tab_X_4: captações / resgates per series)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fidc_tranche_flows (
    id           BIGSERIAL    PRIMARY KEY,
    cnpj         TEXT         NOT NULL,
    period       DATE         NOT NULL,
    classe_serie TEXT         NOT NULL,
    tp_oper      TEXT         NOT NULL,
    vl_total     NUMERIC(20,6),
    qt_cota      NUMERIC(28,8),  -- same overflow as cvm_fidc_tranche.qt_cota
    fetched_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fidc_tranche_flows UNIQUE (cnpj, period, classe_serie, tp_oper)
);
CREATE INDEX IF NOT EXISTS idx_fidc_tranche_flows_cnpj   ON cvm_fidc_tranche_flows (cnpj);
CREATE INDEX IF NOT EXISTS idx_fidc_tranche_flows_period ON cvm_fidc_tranche_flows (period DESC);

-- ---------------------------------------------------------------------------
-- FIDC — delinquency aging buckets  (tab_VI: credits without risk)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fidc_aging (
    id                   BIGSERIAL    PRIMARY KEY,
    cnpj                 TEXT         NOT NULL,
    period               DATE         NOT NULL,
    vl_prazo_30          NUMERIC(20,6),
    vl_prazo_60          NUMERIC(20,6),
    vl_prazo_90          NUMERIC(20,6),
    vl_prazo_120         NUMERIC(20,6),
    vl_prazo_150         NUMERIC(20,6),
    vl_prazo_180         NUMERIC(20,6),
    vl_prazo_360         NUMERIC(20,6),
    vl_prazo_720         NUMERIC(20,6),
    vl_prazo_1080        NUMERIC(20,6),
    vl_prazo_maior_1080  NUMERIC(20,6),
    vl_inad_30           NUMERIC(20,6),
    vl_inad_60           NUMERIC(20,6),
    vl_inad_90           NUMERIC(20,6),
    vl_inad_120          NUMERIC(20,6),
    vl_inad_150          NUMERIC(20,6),
    vl_inad_180          NUMERIC(20,6),
    vl_inad_360          NUMERIC(20,6),
    vl_inad_720          NUMERIC(20,6),
    vl_inad_1080         NUMERIC(20,6),
    vl_inad_maior_1080   NUMERIC(20,6),
    vl_total_inad        NUMERIC(20,6),
    raw                  JSONB,
    fetched_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fidc_aging UNIQUE (cnpj, period)
);
CREATE INDEX IF NOT EXISTS idx_fidc_aging_cnpj   ON cvm_fidc_aging (cnpj);
CREATE INDEX IF NOT EXISTS idx_fidc_aging_period ON cvm_fidc_aging (period DESC);

-- ---------------------------------------------------------------------------
-- FIDC — receivables portfolio by sector  (tab_II: total + 32 sector lines)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fidc_setor (
    id                       BIGSERIAL    PRIMARY KEY,
    cnpj                     TEXT         NOT NULL CHECK (char_length(cnpj) = 14),
    period                   DATE         NOT NULL,
    vl_carteira              NUMERIC(20,6),
    vl_a_indust              NUMERIC(20,6),
    vl_b_imobil              NUMERIC(20,6),
    vl_c_comerc              NUMERIC(20,6),
    vl_c1_comerc             NUMERIC(20,6),
    vl_c2_varejo             NUMERIC(20,6),
    vl_c3_arrend             NUMERIC(20,6),
    vl_d_serv                NUMERIC(20,6),
    vl_d1_serv               NUMERIC(20,6),
    vl_d2_serv_publico       NUMERIC(20,6),
    vl_d3_serv_educ          NUMERIC(20,6),
    vl_d4_entret             NUMERIC(20,6),
    vl_e_agroneg             NUMERIC(20,6),
    vl_f_financ              NUMERIC(20,6),
    vl_f1_cred_pessoa        NUMERIC(20,6),
    vl_f2_cred_pessoa_consig NUMERIC(20,6),
    vl_f3_cred_corp          NUMERIC(20,6),
    vl_f4_midmarket          NUMERIC(20,6),
    vl_f5_veiculo            NUMERIC(20,6),
    vl_f6_imobil_empresa     NUMERIC(20,6),
    vl_f7_imobil_resid       NUMERIC(20,6),
    vl_f8_outro              NUMERIC(20,6),
    vl_g_credito             NUMERIC(20,6),
    vl_h_factor              NUMERIC(20,6),
    vl_h1_pessoa             NUMERIC(20,6),
    vl_h2_corp               NUMERIC(20,6),
    vl_i_setor_publico       NUMERIC(20,6),
    vl_i1_precat             NUMERIC(20,6),
    vl_i2_tribut             NUMERIC(20,6),
    vl_i3_royalties          NUMERIC(20,6),
    vl_i4_outro              NUMERIC(20,6),
    vl_j_judicial            NUMERIC(20,6),
    vl_k_marca               NUMERIC(20,6),
    raw                      JSONB,
    fetched_at               TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fidc_setor UNIQUE (cnpj, period)
);
CREATE INDEX IF NOT EXISTS idx_fidc_setor_cnpj   ON cvm_fidc_setor (cnpj);
CREATE INDEX IF NOT EXISTS idx_fidc_setor_period ON cvm_fidc_setor (period DESC);

-- ---------------------------------------------------------------------------
-- FIDC — SCR risk-rating ladder  (tab_X: AA..H by debtor and by operation)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fidc_scr (
    id               BIGSERIAL    PRIMARY KEY,
    cnpj             TEXT         NOT NULL CHECK (char_length(cnpj) = 14),
    period           DATE         NOT NULL,
    vl_devedor_aa    NUMERIC(20,6),
    vl_devedor_a     NUMERIC(20,6),
    vl_devedor_b     NUMERIC(20,6),
    vl_devedor_c     NUMERIC(20,6),
    vl_devedor_d     NUMERIC(20,6),
    vl_devedor_e     NUMERIC(20,6),
    vl_devedor_f     NUMERIC(20,6),
    vl_devedor_g     NUMERIC(20,6),
    vl_devedor_h     NUMERIC(20,6),
    vl_oper_aa       NUMERIC(20,6),
    vl_oper_a        NUMERIC(20,6),
    vl_oper_b        NUMERIC(20,6),
    vl_oper_c        NUMERIC(20,6),
    vl_oper_d        NUMERIC(20,6),
    vl_oper_e        NUMERIC(20,6),
    vl_oper_f        NUMERIC(20,6),
    vl_oper_g        NUMERIC(20,6),
    vl_oper_h        NUMERIC(20,6),
    vl_debito_tribut NUMERIC(20,6),
    raw              JSONB,
    fetched_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fidc_scr UNIQUE (cnpj, period)
);
CREATE INDEX IF NOT EXISTS idx_fidc_scr_cnpj   ON cvm_fidc_scr (cnpj);
CREATE INDEX IF NOT EXISTS idx_fidc_scr_period ON cvm_fidc_scr (period DESC);

-- ---------------------------------------------------------------------------
-- FIDC — the 25 largest sacados, anonymized  (tab_VIII: one row per rank)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fidc_sacado (
    id         BIGSERIAL    PRIMARY KEY,
    cnpj       TEXT         NOT NULL CHECK (char_length(cnpj) = 14),
    period     DATE         NOT NULL,
    -- CVM's rank as filed (1..25). Never recomputed from valor.
    seq        INT          NOT NULL,
    valor      NUMERIC(20,6),
    fetched_at TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fidc_sacado UNIQUE (cnpj, period, seq)
);
CREATE INDEX IF NOT EXISTS idx_fidc_sacado_cnpj   ON cvm_fidc_sacado (cnpj);
CREATE INDEX IF NOT EXISTS idx_fidc_sacado_period ON cvm_fidc_sacado (period DESC);

-- ---------------------------------------------------------------------------
-- FIDC — named cedente concentration  (tab_I blocks A/B, slots 1..9, unpivoted)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fidc_cedente (
    id                BIGSERIAL    PRIMARY KEY,
    cnpj              TEXT         NOT NULL CHECK (char_length(cnpj) = 14),
    period            DATE         NOT NULL,
    -- A = receivables acquired with substantial retention of risks and
    -- benefits by the cedente (TAB_I2A); B = without (TAB_I2B).
    bloco             TEXT         NOT NULL CHECK (bloco IN ('A', 'B')),
    -- CVM's slot 1..9 as filed.
    seq               INT          NOT NULL,
    -- The cedente's own CPF or CNPJ, digits only. No 14-digit CHECK: the
    -- source column is CPF_CNPJ and a CPF is a real filing.
    cpf_cnpj_cedente  TEXT         NOT NULL,
    pr_cedente        NUMERIC(20,6),
    fetched_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fidc_cedente UNIQUE (cnpj, period, bloco, seq)
);
CREATE INDEX IF NOT EXISTS idx_fidc_cedente_cnpj    ON cvm_fidc_cedente (cnpj);
CREATE INDEX IF NOT EXISTS idx_fidc_cedente_period  ON cvm_fidc_cedente (period DESC);
-- The join column: which funds buy from this originator.
CREATE INDEX IF NOT EXISTS idx_fidc_cedente_cedente ON cvm_fidc_cedente (cpf_cnpj_cedente);

-- ---------------------------------------------------------------------------
-- FIDC — guarantees on the credit rights  (tab_X_7: value and %, as filed)
-- Migration 45. From 2019-11; key audit and the unstated denominator are in
-- the migration header.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fidc_garantia (
    id           BIGSERIAL    PRIMARY KEY,
    cnpj         TEXT         NOT NULL CHECK (char_length(cnpj) = 14),
    period       DATE         NOT NULL,
    -- TAB_X_VL_GARANTIA_DIRCRED, as filed.
    vl_garantia  NUMERIC(20,6),
    -- TAB_X_PR_GARANTIA_DIRCRED, as filed; the denominator is CVM's, unstated.
    pr_garantia  NUMERIC(20,6),
    raw          JSONB,
    fetched_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fidc_garantia UNIQUE (cnpj, period)
);
CREATE INDEX IF NOT EXISTS idx_fidc_garantia_cnpj   ON cvm_fidc_garantia (cnpj);
CREATE INDEX IF NOT EXISTS idx_fidc_garantia_period ON cvm_fidc_garantia (period DESC);

-- ---------------------------------------------------------------------------
-- FIAGRO — monthly snapshot  (INF_MENSAL, monthly ZIP, from 2025-05)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fiagro_mensal (
    id            BIGSERIAL    PRIMARY KEY,
    cnpj          TEXT         NOT NULL CHECK (char_length(cnpj) = 14),
    period        DATE         NOT NULL,
    vl_total      NUMERIC(20,6),
    vl_quota      NUMERIC(28,6),   -- Valor_Patrimonial_Cotas can be a total AUM, not a unit price
    vl_patrim_liq NUMERIC(20,6),
    vl_inadimpl   NUMERIC(20,6),
    nr_cotst      INT,
    raw           JSONB        NOT NULL,
    fetched_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fiagro_mensal UNIQUE (cnpj, period)
);
CREATE INDEX IF NOT EXISTS idx_fiagro_mensal_cnpj   ON cvm_fiagro_mensal (cnpj);
CREATE INDEX IF NOT EXISTS idx_fiagro_mensal_period ON cvm_fiagro_mensal (period DESC);

-- ---------------------------------------------------------------------------
-- FIP — periodic reports  (inf_trimestral 2010-2023, inf_quadrimestral 2024+)
-- Generic structure: key CNPJ/period, full data in JSONB
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fip_periodic (
    id             BIGSERIAL    PRIMARY KEY,
    cnpj           TEXT,
    doc_type       TEXT         NOT NULL,  -- inf_trimestral | inf_quadrimestral
    period         DATE,                   -- the filing's own DT_COMPTC
    period_year    INT          NOT NULL,
    classe_cota    TEXT,                   -- share class A/B/C; part of the key
    row_hash       TEXT,                   -- tiebreaker for restated filings
    tp_fundo       TEXT,
    denom_social   TEXT,
    vl_patrim_liq  NUMERIC(20,6),
    qt_cota        NUMERIC(28,8),
    vl_patrim_cota NUMERIC(28,8),
    nr_cotst       NUMERIC(20,2),
    vl_cap_comprom NUMERIC(20,2),
    vl_cap_subscr  NUMERIC(20,2),
    vl_cap_integr  NUMERIC(20,2),
    raw            JSONB        NOT NULL,
    fetched_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- Added by migration 34; guarded here because schema.sql runs before the
-- migrations and the CREATE TABLE above is a no-op on an existing database.
ALTER TABLE cvm_fip_periodic ADD COLUMN IF NOT EXISTS period         DATE;
ALTER TABLE cvm_fip_periodic ADD COLUMN IF NOT EXISTS classe_cota    TEXT;
ALTER TABLE cvm_fip_periodic ADD COLUMN IF NOT EXISTS row_hash       TEXT;
ALTER TABLE cvm_fip_periodic ADD COLUMN IF NOT EXISTS tp_fundo       TEXT;
ALTER TABLE cvm_fip_periodic ADD COLUMN IF NOT EXISTS denom_social   TEXT;
ALTER TABLE cvm_fip_periodic ADD COLUMN IF NOT EXISTS qt_cota        NUMERIC(28,8);
ALTER TABLE cvm_fip_periodic ADD COLUMN IF NOT EXISTS vl_patrim_cota NUMERIC(28,8);
ALTER TABLE cvm_fip_periodic ADD COLUMN IF NOT EXISTS nr_cotst       NUMERIC(20,2);
ALTER TABLE cvm_fip_periodic ADD COLUMN IF NOT EXISTS vl_cap_comprom NUMERIC(20,2);
ALTER TABLE cvm_fip_periodic ADD COLUMN IF NOT EXISTS vl_cap_subscr  NUMERIC(20,2);
ALTER TABLE cvm_fip_periodic ADD COLUMN IF NOT EXISTS vl_cap_integr  NUMERIC(20,2);
ALTER TABLE cvm_fip_periodic DROP CONSTRAINT IF EXISTS uq_fip_periodic;

-- Recover the key columns from the preserved source row before the index is
-- built. Order matters: the new key DROPS period_year, so until these run every
-- year of a fund has (period, classe_cota, row_hash) = (NULL, NULL, NULL) and
-- NULLS NOT DISTINCT makes them all duplicates of each other.
UPDATE cvm_fip_periodic
   SET period = NULLIF(raw ->> 'DT_COMPTC', '')::DATE
 WHERE period IS NULL
   AND NULLIF(raw ->> 'DT_COMPTC', '') IS NOT NULL;

UPDATE cvm_fip_periodic
   SET classe_cota = NULLIF(raw ->> 'CLASSE_COTA', '')
 WHERE classe_cota IS NULL;

-- The marker carries the row's own id. A constant would make every legacy row
-- of a fund identical under the new key — which is precisely the collapse this
-- change exists to end. `raw` holds only the columns the OLD field map did not
-- consume, so the real digest cannot be recomputed here; the next ingest of
-- that slice writes it as a new row and these remain distinguishable as the
-- pre-fix remnant.
UPDATE cvm_fip_periodic
   SET row_hash = 'pre-migration-34:' || id::TEXT
 WHERE row_hash IS NULL;

-- A FIP yearly CSV holds every filing of the year (4 quarters, or 3
-- quadrimestral periods) and one row per share class inside each. Keying on
-- period_year alone discarded 72-77% of every published file.
DROP INDEX IF EXISTS uq_fip_periodic;
CREATE UNIQUE INDEX IF NOT EXISTS uq_fip_periodic
    ON cvm_fip_periodic (cnpj, doc_type, period, classe_cota, row_hash)
    NULLS NOT DISTINCT;
CREATE INDEX IF NOT EXISTS idx_fip_periodic_cnpj      ON cvm_fip_periodic (cnpj) WHERE cnpj IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_fip_periodic_type_year ON cvm_fip_periodic (doc_type, period_year DESC);
CREATE INDEX IF NOT EXISTS idx_fip_periodic_period    ON cvm_fip_periodic (period DESC);

-- ---------------------------------------------------------------------------
-- FII — monthly general summary  (mensal_geral, yearly ZIP)
--   The key gains versao (migration 43, mirrored in the ALTER block near the
--   end of this file): every CVM version of a filing is kept. Read one row per
--   (cnpj, period, doc_subtype) through vw_fii_mensal_latest.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fii_mensal (
    id            BIGSERIAL    PRIMARY KEY,
    cnpj          TEXT         NOT NULL,
    period        DATE         NOT NULL,   -- Data_Referencia parsed to first-of-month
    doc_subtype   TEXT         NOT NULL DEFAULT 'geral',  -- geral | ativo_passivo
    vl_patrim_liq NUMERIC(20,6),
    raw           JSONB        NOT NULL,
    fetched_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fii_mensal UNIQUE (cnpj, period, doc_subtype)
);
CREATE INDEX IF NOT EXISTS idx_fii_mensal_cnpj   ON cvm_fii_mensal (cnpj);
CREATE INDEX IF NOT EXISTS idx_fii_mensal_period ON cvm_fii_mensal (period DESC);

ALTER TABLE cvm_fii_mensal
    ADD COLUMN IF NOT EXISTS nr_cotst               INT,
    ADD COLUMN IF NOT EXISTS vl_ativo               NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS cotas_emitidas         NUMERIC(28,6),  -- raw FII cotas reach 6.46e14
    ADD COLUMN IF NOT EXISTS vl_patrimonial_cotas   NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS pct_rentab_efetiva_mes NUMERIC(20,6),  -- widened: raw CVM pct outliers
    ADD COLUMN IF NOT EXISTS pct_rentab_patrimonial NUMERIC(20,6),  -- same
    ADD COLUMN IF NOT EXISTS pct_dividend_yield_mes NUMERIC(20,6),  -- same
    ADD COLUMN IF NOT EXISTS pct_amortizacao_mes    NUMERIC(20,6),  -- same
    ADD COLUMN IF NOT EXISTS rendimentos_distribuir NUMERIC(20,6);

-- ---------------------------------------------------------------------------
-- FII — periodic reports  (yearly files)
--   doc_type: trimestral_geral | trimestral_complemento | anual | dfin
--   ('trimestral' is retired — see migration 15: it ingested the wrong ZIP member)
--   The uniqueness key is widened to include data_referencia by migration 15
--   (mirrored in the ALTER block at the end of this file) because trimestral_*
--   is quarterly and dfin ships several filings per fund per year. Migration
--   43 then adds versao, so every CVM version is kept. Read one row per former
--   key through vw_fii_periodic_latest.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fii_periodic (
    id            BIGSERIAL    PRIMARY KEY,
    cnpj          TEXT,
    doc_type      TEXT         NOT NULL,
    period_year   INT          NOT NULL,
    raw           JSONB        NOT NULL,
    fetched_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fii_periodic UNIQUE NULLS NOT DISTINCT (cnpj, doc_type, period_year)
);
CREATE INDEX IF NOT EXISTS idx_fii_periodic_cnpj      ON cvm_fii_periodic (cnpj) WHERE cnpj IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_fii_periodic_type_year ON cvm_fii_periodic (doc_type, period_year DESC);

-- ---------------------------------------------------------------------------
-- FII — property register  (INF_TRIMESTRAL _imovel_ member — migration 15)
--
-- A separate table because the grain differs from cvm_fii_periodic: many
-- properties per fund per quarter (20,227 rows in the 2025 archive alone).
-- row_hash is a sha256 over the source row — CVM publishes no property id and
-- the file legitimately repeats identical descriptive rows, so every descriptive
-- key collides and would drop real rows on upsert. See
-- src/parsers/field_maps/fii_imovel.py for the measured collision counts.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fii_imovel (
    id                  BIGSERIAL    PRIMARY KEY,
    cnpj                TEXT         NOT NULL CHECK (char_length(cnpj) = 14),
    data_referencia     DATE         NOT NULL,
    row_hash            TEXT         NOT NULL,
    versao              INT,
    classe              TEXT,
    nome_imovel         TEXT,
    endereco            TEXT,
    area                NUMERIC(20,6),
    numero_unidades     INT,
    outras_caracteristicas TEXT,
    pr_vacancia         NUMERIC(20,8),
    pr_inadimplencia    NUMERIC(20,8),
    pr_receitas_fii     NUMERIC(20,8),
    pr_locado           NUMERIC(20,8),
    pr_vendido          NUMERIC(20,8),
    pr_conclusao_obras_realizado NUMERIC(20,8),
    pr_conclusao_obras_previsto  NUMERIC(20,8),
    custo_construcao_realizado   NUMERIC(20,6),
    custo_construcao_previsto    NUMERIC(20,6),
    pr_imovel_total_investido    NUMERIC(20,8),
    period_year         INT          NOT NULL,
    raw                 JSONB        NOT NULL,
    fetched_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fii_imovel UNIQUE (cnpj, data_referencia, row_hash)
);
CREATE INDEX IF NOT EXISTS idx_fii_imovel_cnpj   ON cvm_fii_imovel (cnpj);
CREATE INDEX IF NOT EXISTS idx_fii_imovel_period ON cvm_fii_imovel (data_referencia DESC);
CREATE INDEX IF NOT EXISTS idx_fii_imovel_classe ON cvm_fii_imovel (classe) WHERE classe IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_fii_imovel_vacancia
    ON cvm_fii_imovel (data_referencia DESC) WHERE pr_vacancia IS NOT NULL;

-- ---------------------------------------------------------------------------
-- SECURIT — monthly emissions  (cra_mensal, cri_mensal, ots_mensal — yearly ZIP)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_securit_mensal (
    id              BIGSERIAL    PRIMARY KEY,
    instrument_type TEXT         NOT NULL,   -- cra_mensal | cri_mensal | ots_mensal
    period_year     INT          NOT NULL,
    cnpj_securit    TEXT,
    dt_emissao      DATE,
    dt_vencto       DATE,
    vl_emissao      NUMERIC(20,6),
    vl_unit         NUMERIC(20,6),
    qt_titulos      NUMERIC(20,0),
    vl_total        NUMERIC(20,6),
    tp_ativo        TEXT,
    raw             JSONB        NOT NULL,
    fetched_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    -- Migration 52: one row per certificate-month. The old key had no
    -- certificate and collapsed reports sharing a month and an issue value.
    -- dt_emissao holds Data_Referencia (a legacy name). The report has no
    -- maturity column, so dt_vencto is always NULL.
    codigo_identificacao TEXT,
    versao          INT,                     -- as filed, not keyed
    occurrence      SMALLINT     NOT NULL DEFAULT 1,
    CONSTRAINT uq_securit_mensal UNIQUE NULLS NOT DISTINCT
        (instrument_type, codigo_identificacao, dt_emissao, occurrence)
);
CREATE INDEX IF NOT EXISTS idx_securit_mensal_cnpj      ON cvm_securit_mensal (cnpj_securit) WHERE cnpj_securit IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_securit_mensal_type_year ON cvm_securit_mensal (instrument_type, period_year DESC);
CREATE INDEX IF NOT EXISTS idx_securit_mensal_tp_ativo  ON cvm_securit_mensal (tp_ativo) WHERE tp_ativo IS NOT NULL;

-- ---------------------------------------------------------------------------
-- SECURIT — per-series status, rating, and yield  (classe CSV)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_securit_serie (
    id                        BIGSERIAL    PRIMARY KEY,
    instrument_type           TEXT         NOT NULL,
    cnpj_securit              TEXT,
    codigo_identificacao      TEXT         NOT NULL,
    data_referencia           DATE         NOT NULL,
    classe                    TEXT,
    numero_serie              INT,
    tipo_oferta               TEXT,
    codigo_cetip              TEXT,
    codigo_isin               TEXT,
    data_vencimento           DATE,
    situacao                  TEXT,
    valor_total_integralizado NUMERIC(20,6),
    taxa_juros                TEXT,
    pagamento_periodicidade   TEXT,
    quantidade_certificados   NUMERIC(20,0),
    valor_certificados        NUMERIC(20,6),
    rendimentos               NUMERIC(20,6),
    amortizacoes              NUMERIC(20,6),
    rentabilidade             NUMERIC(20,8),
    classificacao_risco_atual TEXT,
    indice_subordinacao_minimo NUMERIC(10,6),
    raw                       JSONB,
    fetched_at                TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    -- Migration 52: classe joins the key, and occurrence numbers the rows CVM
    -- files for one series and class that no column tells apart.
    -- cnpj_securit left the key: it is an attribute of the report.
    versao                    INT,                  -- as filed, not keyed
    occurrence                SMALLINT     NOT NULL DEFAULT 1,
    CONSTRAINT uq_securit_serie UNIQUE NULLS NOT DISTINCT
        (instrument_type, codigo_identificacao, data_referencia, numero_serie, classe, occurrence)
);
CREATE INDEX IF NOT EXISTS idx_securit_serie_cnpj     ON cvm_securit_serie (cnpj_securit);
CREATE INDEX IF NOT EXISTS idx_securit_serie_isin     ON cvm_securit_serie (codigo_isin);
CREATE INDEX IF NOT EXISTS idx_securit_serie_situacao ON cvm_securit_serie (situacao, data_referencia DESC);
-- Migration 73: api.portfolio_instruments finds a CRA / CRI by its CETIP code.
CREATE INDEX IF NOT EXISTS idx_securit_serie_cetip    ON cvm_securit_serie (codigo_cetip, data_referencia DESC);

-- ---------------------------------------------------------------------------
-- SECURIT — monthly cash flows by tranche  (fluxo_caixa CSV)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_securit_fluxo (
    id                                BIGSERIAL    PRIMARY KEY,
    instrument_type                   TEXT         NOT NULL,
    cnpj_securit                      TEXT,
    codigo_identificacao              TEXT         NOT NULL,
    data_referencia                   DATE         NOT NULL,
    recebimentos_direitos_creditorios NUMERIC(20,6),
    pagamentos_despesas               NUMERIC(20,6),
    pagamentos_classe_senior          NUMERIC(20,6),
    pagamentos_senior_principal       NUMERIC(20,6),
    pagamentos_senior_juros           NUMERIC(20,6),
    pagamentos_mezanino               NUMERIC(20,6),
    pagamentos_mezanino_principal     NUMERIC(20,6),
    pagamentos_mezanino_juros         NUMERIC(20,6),
    pagamentos_junior                 NUMERIC(20,6),
    pagamentos_junior_principal       NUMERIC(20,6),
    pagamentos_junior_juros           NUMERIC(20,6),
    variacao_liquida_caixa            NUMERIC(20,6),
    raw                               JSONB,
    fetched_at                        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_securit_fluxo UNIQUE NULLS NOT DISTINCT
        (instrument_type, cnpj_securit, codigo_identificacao, data_referencia)
);
CREATE INDEX IF NOT EXISTS idx_securit_fluxo_cnpj ON cvm_securit_fluxo (cnpj_securit);
CREATE INDEX IF NOT EXISTS idx_securit_fluxo_date ON cvm_securit_fluxo (data_referencia DESC);

-- ---------------------------------------------------------------------------
-- SECURIT — financial statements  (dfin_cra, dfin_cri — yearly CSV)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_securit_dfin (
    id              BIGSERIAL    PRIMARY KEY,
    instrument_type TEXT         NOT NULL,   -- dfin_cra | dfin_cri
    period_year     INT          NOT NULL,
    cnpj_securit    TEXT,
    raw             JSONB        NOT NULL,
    fetched_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    -- Migration 52: one row per certificate and reference date. The old key
    -- (instrument_type, period_year, cnpj_securit) with a NULL CNPJ kept one
    -- filing per year of each type.
    codigo_identificacao TEXT,
    data_referencia DATE,
    versao          INT,                     -- as filed, not keyed
    occurrence      SMALLINT     NOT NULL DEFAULT 1,
    CONSTRAINT uq_securit_dfin UNIQUE NULLS NOT DISTINCT
        (instrument_type, codigo_identificacao, data_referencia, occurrence)
);
CREATE INDEX IF NOT EXISTS idx_securit_dfin_cnpj      ON cvm_securit_dfin (cnpj_securit) WHERE cnpj_securit IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_securit_dfin_type_year ON cvm_securit_dfin (instrument_type, period_year DESC);

-- ---------------------------------------------------------------------------
-- Fund registry — DENOM_SOCIAL, SIT/DT_REG from CVM cadastral CSVs
-- Sourced from cad_fi.csv (FI), cad_fii.csv (FII), seeded from FIDC raw data.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fund_registry (
    id           BIGSERIAL    PRIMARY KEY,
    cnpj         TEXT         NOT NULL CHECK (char_length(cnpj) = 14),
    entity_type  TEXT         NOT NULL,   -- fi | fii | fidc | fip | fiagro | securit
    fund_name    TEXT,
    status       TEXT,
    tp_fundo     TEXT,
    dt_reg       DATE,
    dt_cancel    DATE,
    admin_cnpj   TEXT,                       -- administrator CNPJ (14 digits)
    admin_name   TEXT,                       -- administrator legal name
    gestor_id    TEXT,                       -- gestor CPF (PF) or CNPJ (PJ)
    gestor_name  TEXT,                       -- gestor (portfolio manager) name
    -- Net assets as published for THIS record, with its own as-of date: a class
    -- row carries the class PL, a fund row the fund PL. Never read the value
    -- without the date (migration 28).
    vl_patrim_liq NUMERIC(20,2),
    dt_patrim_liq DATE,
    -- The fee as the legacy cad_fi.csv files it, unit as published (CVM's meta
    -- states none). Legacy funds only; the CVM-175 registro files publish no
    -- fee, so their ingest leaves these alone (migration 64).
    taxa_adm       NUMERIC,
    taxa_perfm     NUMERIC,
    inf_taxa_adm   TEXT,
    inf_taxa_perfm TEXT,
    dt_ini_exerc   DATE,                     -- fiscal year start, as filed
    dt_fim_exerc   DATE,                     -- fiscal year end, as filed
    raw          JSONB,
    fetched_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fund_registry UNIQUE (cnpj, entity_type)
);
CREATE INDEX IF NOT EXISTS idx_fund_registry_cnpj   ON cvm_fund_registry (cnpj);
CREATE INDEX IF NOT EXISTS idx_fund_registry_entity ON cvm_fund_registry (entity_type, status);
CREATE INDEX IF NOT EXISTS idx_fund_registry_admin  ON cvm_fund_registry (admin_name);
CREATE INDEX IF NOT EXISTS idx_fund_registry_gestor ON cvm_fund_registry (gestor_name);

-- ---------------------------------------------------------------------------
-- CVM 175 levels fundo -> classe -> subclasse (migration 67, issue #543)
-- One table per member of FI/CAD/DADOS/registro_fundo_classe.zip, keyed on the
-- registry's own ids (TEXT, as filed). A class reaches its fund by
-- id_registro_fundo, a subclass its class by id_registro_classe; never by CNPJ.
-- cvm_fund_registry above cannot hold this: a class with its fund's CNPJ lands
-- on the fund's (cnpj, entity_type) row, and a subclass has no CNPJ at all.
-- No foreign keys: a class whose fund row is absent keeps its row as filed.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_registro_fundo (
    id                 BIGSERIAL   PRIMARY KEY,
    id_registro_fundo  TEXT        NOT NULL,
    cnpj_fundo         TEXT        CHECK (cnpj_fundo IS NULL OR char_length(cnpj_fundo) = 14),
    codigo_cvm         TEXT,
    tipo_fundo         TEXT,
    denominacao_social TEXT,
    situacao           TEXT,
    data_registro      DATE,
    data_cancelamento  DATE,
    raw                JSONB       NOT NULL,
    fetched_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_registro_fundo UNIQUE (id_registro_fundo)
);
CREATE INDEX IF NOT EXISTS ix_registro_fundo_cnpj ON cvm_registro_fundo (cnpj_fundo);

CREATE TABLE IF NOT EXISTS cvm_registro_classe (
    id                   BIGSERIAL   PRIMARY KEY,
    id_registro_classe   TEXT        NOT NULL,
    id_registro_fundo    TEXT        NOT NULL,   -- parent: cvm_registro_fundo
    cnpj_classe          TEXT        CHECK (cnpj_classe IS NULL OR char_length(cnpj_classe) = 14),
    codigo_cvm           TEXT,
    tipo_classe          TEXT,
    denominacao_social   TEXT,
    situacao             TEXT,
    data_registro        DATE,
    classificacao        TEXT,
    classe_cotas         BOOLEAN,                -- Classe_Cotas S/N; NULL when empty
    classificacao_anbima TEXT,
    raw                  JSONB       NOT NULL,
    fetched_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_registro_classe UNIQUE (id_registro_classe)
);
CREATE INDEX IF NOT EXISTS ix_registro_classe_fundo ON cvm_registro_classe (id_registro_fundo);
CREATE INDEX IF NOT EXISTS ix_registro_classe_cnpj  ON cvm_registro_classe (cnpj_classe);

CREATE TABLE IF NOT EXISTS cvm_registro_subclasse (
    id                 BIGSERIAL   PRIMARY KEY,
    id_registro_classe TEXT        NOT NULL,     -- parent: cvm_registro_classe
    id_subclasse       TEXT        NOT NULL,     -- ID_SUBCLASSE of inf_diario / lamina / CDA
    codigo_cvm         TEXT,
    denominacao_social TEXT,
    situacao           TEXT,
    publico_alvo       TEXT,
    raw                JSONB       NOT NULL,
    fetched_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_registro_subclasse UNIQUE (id_registro_classe, id_subclasse)
);
CREATE INDEX IF NOT EXISTS ix_registro_subclasse_id ON cvm_registro_subclasse (id_subclasse);

-- ---------------------------------------------------------------------------
-- FI — monthly balance sheet  (BALANCETE, monthly ZIP)
--
-- CSV columns (actual 2025-01 sample):
--   TP_FUNDO_CLASSE ; CNPJ_FUNDO_CLASSE ; DT_COMPTC
--   PLANO_CONTA_BALCTE ; CD_CONTA_BALCTE ; VL_SALDO_BALCTE
--
-- Natural key: (cnpj, dt_comptc, cd_conta_balcte)
-- One row per fund × reference date × account code.
-- RETIRED by migration 62: emptied once cvm_fi_balancete_resumo (below) covered
-- every stored month; the ingest writes only the summary. Kept as an empty table
-- because migration 22 alters it on every schema apply.
-- ---------------------------------------------------------------------------
-- `id` is a plain BIGSERIAL, deliberately NOT a PRIMARY KEY: migration 22
-- dropped that constraint after pg_stat_user_indexes showed its 2.5 GB index
-- had served 0 queries across 112M inserts (statistics never reset). The
-- natural key lives in uq_fi_balancete, which is what ON CONFLICT uses; `id`
-- is a surrogate nothing in this repo reads. Keep it unconstrained on a fresh
-- database so schema.sql and a migrated one agree.
CREATE TABLE IF NOT EXISTS cvm_fi_balancete (
    id                 BIGSERIAL,
    cnpj               TEXT         NOT NULL CHECK (char_length(cnpj) = 14),
    dt_comptc          DATE         NOT NULL,
    plano_conta_balcte TEXT,                    -- chart-of-accounts plan code (e.g. COFI)
    cd_conta_balcte    TEXT         NOT NULL,   -- account code
    vl_saldo_balcte    NUMERIC(28,2),           -- account balance (monetary total)
    tp_fundo_classe    TEXT,                    -- fund class type flag
    raw                JSONB        NOT NULL,
    fetched_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fi_balancete UNIQUE (cnpj, dt_comptc, cd_conta_balcte)
);
-- Only the date index. idx_fi_balancete_cnpj (redundant — uq_fi_balancete
-- already leads with cnpj) and idx_fi_balancete_conta were dropped in
-- migration 22; both had 0 scans over the life of the database. Do not
-- re-add them without evidence from pg_stat_user_indexes that a real query
-- needs them: every index here is paid for on all ~2M rows of every monthly
-- slice.
CREATE INDEX IF NOT EXISTS idx_fi_balancete_date   ON cvm_fi_balancete (dt_comptc DESC);

-- One row per fund and month: the COFI group totals and administrative-expense
-- (fee) accounts of cvm_fi_balancete (migration 59, which documents the codes,
-- their source and the identities they satisfy). Revenue, expenses and fees
-- accumulate from each fund's own fiscal-year start and are stored as filed.
-- An account a fund did not file is NULL, never zero.
CREATE TABLE IF NOT EXISTS cvm_fi_balancete_resumo (
    cnpj                   TEXT          NOT NULL CHECK (char_length(cnpj) = 14),
    dt_comptc              DATE          NOT NULL,
    tp_fundo_classe        TEXT,
    plano_conta_balcte     TEXT,
    vl_ativo               NUMERIC(28,2),   -- 10000007
    vl_compensacao_ativa   NUMERIC(28,2),   -- 30000001
    vl_passivo             NUMERIC(28,2),   -- 40000008
    vl_patrimonio_sem_resultado NUMERIC(28,2),   -- 60000002, excludes the open result
    vl_receitas            NUMERIC(28,2),   -- 70000009, accumulated
    vl_despesas            NUMERIC(28,2),   -- 80000006, accumulated, negative
    vl_compensacao_passiva NUMERIC(28,2),   -- 90000003
    vl_desp_administrativas      NUMERIC(28,2),   -- 81700006
    vl_desp_servicos_financeiros NUMERIC(28,2),   -- 81754007
    vl_desp_servicos_tecnicos    NUMERIC(28,2),   -- 81763005
    vl_taxa_administracao        NUMERIC(28,2),   -- 81781001
    vl_taxa_adm_efetiva          NUMERIC(28,2),   -- 81781056
    vl_taxa_gestao               NUMERIC(28,2),   -- 81781104
    vl_taxa_distribuicao         NUMERIC(28,2),   -- 81781252
    vl_taxa_performance          NUMERIC(28,2),   -- 81782000
    vl_taxa_ingresso_saida       NUMERIC(28,2),   -- 81783009
    n_contas               INTEGER       NOT NULL CHECK (n_contas > 0),
    fetched_at             TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fi_balancete_resumo UNIQUE (cnpj, dt_comptc)
);
CREATE INDEX IF NOT EXISTS ix_fi_balancete_resumo_date
    ON cvm_fi_balancete_resumo (dt_comptc);

-- ---------------------------------------------------------------------------
-- FI - lamina (CVM fi-doc-lamina): fees, redemption terms, minimums (migration 65)
-- Main member of lamina_fi_YYYYMM.zip. Key (cnpj, dt_comptc, id_subclasse),
-- NULLS NOT DISTINCT: id_subclasse is empty on almost every row. Read the current
-- filing through vw_fi_lamina_latest.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fi_lamina (
    id           BIGSERIAL,
    cnpj         TEXT        NOT NULL CHECK (char_length(cnpj) = 14),
    dt_comptc    DATE        NOT NULL,    -- DT_COMPTC as filed (a month end), not normalised
    id_subclasse TEXT,                    -- NULL on most rows; part of the key, never filled in
    tp_fundo_classe               TEXT,
    denom_social                  TEXT,
    nm_fantasia                   TEXT,
    publico_alvo                  TEXT,
    indice_refer                  TEXT,
    classe_risco_admin            NUMERIC,
    vl_patrim_liq                 NUMERIC,
    tp_taxa_adm                   TEXT,
    taxa_adm                      NUMERIC,
    taxa_adm_min                  NUMERIC,
    taxa_adm_max                  NUMERIC,
    taxa_adm_obs                  TEXT,
    taxa_perfm                    TEXT,
    taxa_entr                     NUMERIC,
    condic_entr                   TEXT,
    taxa_saida                    NUMERIC,
    qt_dia_saida                  NUMERIC,
    condic_saida                  TEXT,
    pr_pl_despesa                 NUMERIC,
    dt_ini_despesa                DATE,
    dt_fim_despesa                DATE,
    invest_inicial_min            NUMERIC,
    invest_adic                   NUMERIC,
    resgate_min                   NUMERIC,
    vl_min_perman                 NUMERIC,
    hora_aplic_resgate            TEXT,
    qt_dia_caren                  NUMERIC,
    condic_caren                  TEXT,
    conversao_cota_compra         TEXT,
    qt_dia_conversao_cota_compra  NUMERIC,
    conversao_cota_canc           TEXT,
    qt_dia_conversao_cota_resgate NUMERIC,
    tp_dia_pagto_resgate          TEXT,
    qt_dia_pagto_resgate          NUMERIC,
    raw          JSONB       NOT NULL,
    fetched_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fi_lamina UNIQUE NULLS NOT DISTINCT (cnpj, dt_comptc, id_subclasse)
);
CREATE INDEX IF NOT EXISTS ix_fi_lamina_date ON cvm_fi_lamina (dt_comptc DESC);

CREATE OR REPLACE VIEW vw_fi_lamina_latest
WITH (security_invoker = true) AS
SELECT DISTINCT ON (l.cnpj, l.id_subclasse)
       l.*,
       (EXTRACT(YEAR  FROM age(CURRENT_DATE, l.dt_comptc)) * 12
      + EXTRACT(MONTH FROM age(CURRENT_DATE, l.dt_comptc)))::int AS age_months
  FROM cvm_fi_lamina l
 ORDER BY l.cnpj, l.id_subclasse, l.dt_comptc DESC, l.fetched_at DESC, l.id DESC;

-- ---------------------------------------------------------------------------
-- FI - Extrato das Informacoes (CVM fi-doc-extrato): fees and terms (migration 66)
-- extrato_fi.csv (current, one row per CNPJ) and extrato_fi_YYYY.csv (versions).
-- Key (cnpj, dt_comptc). taxa_adm is stored as filed (0 and values above 5
-- included); the API applies the rules when reading. Read the current version
-- through vw_fi_extrato_latest.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fi_extrato (
    id           BIGSERIAL,
    cnpj         TEXT        NOT NULL CHECK (char_length(cnpj) = 14),
    dt_comptc    DATE        NOT NULL,    -- DT_COMPTC as filed, not normalised
    source_file  TEXT,                    -- extrato_fi.csv or extrato_fi_YYYY.csv
    tp_fundo_classe              TEXT,
    denom_social                 TEXT,
    condom                       TEXT,
    publico_alvo                 TEXT,
    reg_anbima                   TEXT,
    classe_anbima                TEXT,
    fundo_cotas                  TEXT,
    taxa_adm                     NUMERIC,
    taxa_custodia_max            NUMERIC,
    existe_taxa_perfm            TEXT,
    taxa_perfm                   NUMERIC,
    param_taxa_perfm             TEXT,
    pr_indice_refer_taxa_perfm   NUMERIC,
    calc_taxa_perfm              TEXT,
    inf_taxa_perfm               TEXT,
    existe_taxa_ingresso         TEXT,
    taxa_ingresso_real           NUMERIC,
    taxa_ingresso_pr             NUMERIC,
    existe_taxa_saida            TEXT,
    taxa_saida_real              NUMERIC,
    taxa_saida_pr                NUMERIC,
    taxa_saida_pagto_resgate     TEXT,
    aplic_min                    NUMERIC,
    qt_dia_conversao_cota        NUMERIC,
    qt_dia_pagto_cota            NUMERIC,
    qt_dia_resgate_cotas         NUMERIC,
    qt_dia_pagto_resgate         NUMERIC,
    tp_dia_pagto_resgate         TEXT,
    raw          JSONB       NOT NULL,
    fetched_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fi_extrato UNIQUE (cnpj, dt_comptc)
);
CREATE INDEX IF NOT EXISTS ix_fi_extrato_date ON cvm_fi_extrato (dt_comptc DESC);

CREATE OR REPLACE VIEW vw_fi_extrato_latest
WITH (security_invoker = true) AS
SELECT DISTINCT ON (e.cnpj)
       e.*,
       (CURRENT_DATE - e.dt_comptc)::int AS age_days
  FROM cvm_fi_extrato e
 ORDER BY e.cnpj, e.dt_comptc DESC, e.fetched_at DESC, e.id DESC;

-- ---------------------------------------------------------------------------
-- Additive column migrations for typed-field lifts (idempotent).
-- ---------------------------------------------------------------------------

-- cvm_fidc_mensal: add tp_fundo (source: TP_FUNDO_CLASSE / TP_FUNDO)
ALTER TABLE cvm_fidc_mensal
    ADD COLUMN IF NOT EXISTS tp_fundo TEXT;

-- cvm_fiagro_mensal: add tp_fundo (source: Tipo_Fundo_Classe / TP_FUNDO_CLASSE)
ALTER TABLE cvm_fiagro_mensal
    ADD COLUMN IF NOT EXISTS tp_fundo TEXT;

-- cvm_fii_mensal: add tp_fundo (source: Tipo_Fundo_Classe)
ALTER TABLE cvm_fii_mensal
    ADD COLUMN IF NOT EXISTS tp_fundo TEXT;

-- cvm_fi_perfil: lift high-signal fields from raw JSONB
ALTER TABLE cvm_fi_perfil
    ADD COLUMN IF NOT EXISTS mod_var                          TEXT,
    ADD COLUMN IF NOT EXISTS vedac_taxa_perfm                 TEXT,
    ADD COLUMN IF NOT EXISTS pr_var_carteira                  NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS prazo_carteira_titulo            NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS pr_variacao_diaria_cota          NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS pr_variacao_diaria_cota_estresse NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS pr_ativo_cred_priv               NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS pr_ativo_emissor_ligado          NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS pr_patrim_liq_maior_cotst        NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS nr_cotst_pf_pb                   INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_pj_financ               INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_pj_nao_financ_pb        INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_pj_nao_financ_varejo    INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_banco                   INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_fi_clube                INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_distrib                 INT;

-- cvm_fi_perfil (migration 14): the rest of the PERFIL_MENSAL matrix.
-- The block above stopped at 7 of the 16 NR_COTST_* buckets and omitted
-- NR_COTST_PF_VAREJO (retail individuals) entirely, plus every PR_PL_COTST_*
-- share-of-PL field, the comitente concentration block and the liquidity block.
-- All of them are present in every vintage of the source CSV (verified against
-- perfil_mensal_fi_202012 and _202512, 106/107 fields) and were sitting unused
-- in `raw`.
ALTER TABLE cvm_fi_perfil
    ADD COLUMN IF NOT EXISTS nr_cotst_pf_varejo            INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_corretora_distrib    INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_invnr                INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_eapc                 INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_efpc                 INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_rpps                 INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_segur                INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_capitaliz            INT,
    ADD COLUMN IF NOT EXISTS nr_cotst_outro                INT;

ALTER TABLE cvm_fi_perfil
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_pf_pb                 NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_pf_varejo             NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_pj_nao_financ_pb      NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_pj_nao_financ_varejo  NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_banco                 NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_corretora_distrib     NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_pj_financ             NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_invnr                 NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_eapc                  NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_efpc                  NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_rpps                  NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_segur                 NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_capitaliz             NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_fi_clube              NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_distrib               NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_pl_cotst_outro                 NUMERIC(20,8);

ALTER TABLE cvm_fi_perfil
    ADD COLUMN IF NOT EXISTS pr_comitente_1      NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_comitente_2      NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_comitente_3      NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS comitente_ligado_1  BOOLEAN,
    ADD COLUMN IF NOT EXISTS comitente_ligado_2  BOOLEAN,
    ADD COLUMN IF NOT EXISTS comitente_ligado_3  BOOLEAN;

ALTER TABLE cvm_fi_perfil
    ADD COLUMN IF NOT EXISTS nr_dia_cinqu_perc            NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS nr_dia_cem_perc              NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS st_liqdez                    TEXT,
    ADD COLUMN IF NOT EXISTS pr_patrim_liq_convtd_caixa   NUMERIC(20,8);

CREATE INDEX IF NOT EXISTS idx_fi_perfil_pf_varejo
    ON cvm_fi_perfil (period DESC) WHERE nr_cotst_pf_varejo IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_fi_perfil_maior_cotst
    ON cvm_fi_perfil (period DESC) WHERE pr_patrim_liq_maior_cotst IS NOT NULL;

-- cvm_securit_fluxo: lift extra cashflow categories
ALTER TABLE cvm_securit_fluxo
    ADD COLUMN IF NOT EXISTS recebimentos_alienacao_caixa NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS outros_recebimentos          NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS aquisicao_caixa              NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS aquisicao_novos_creditos     NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS outros_pagamentos            NUMERIC(20,6);

-- cvm_securit_serie: lift schedule / indexer / subordination columns
ALTER TABLE cvm_securit_serie
    ADD COLUMN IF NOT EXISTS indice_subordinacao_data_base DATE,
    ADD COLUMN IF NOT EXISTS pagamento_mes_base            TEXT,
    ADD COLUMN IF NOT EXISTS periodicidade_amortizacao     TEXT,
    ADD COLUMN IF NOT EXISTS taxas_indexadores             TEXT,
    ADD COLUMN IF NOT EXISTS nivel_subordinacao            TEXT;

-- cvm_fii_periodic: property-level columns.
-- NOTE (migration 15): these came from the ALIENACAO_IMOVEL member that the old
-- broken `trimestral` config was accidentally ingesting. They are kept so the
-- historic rows stay readable, but nothing writes them any more — the property
-- register now lands in cvm_fii_imovel at its own grain.
ALTER TABLE cvm_fii_periodic
    ADD COLUMN IF NOT EXISTS data_referencia      DATE,
    ADD COLUMN IF NOT EXISTS nome_imovel          TEXT,
    ADD COLUMN IF NOT EXISTS endereco             TEXT,
    ADD COLUMN IF NOT EXISTS area                 NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS numero_unidades      INT,
    ADD COLUMN IF NOT EXISTS percentual_imovel_pl NUMERIC(20,8);

-- cvm_fii_periodic (migration 15): GERAL + COMPLEMENTO member columns
ALTER TABLE cvm_fii_periodic
    ADD COLUMN IF NOT EXISTS versao              INT,
    ADD COLUMN IF NOT EXISTS data_entrega        DATE,
    ADD COLUMN IF NOT EXISTS nome_fundo          TEXT,
    ADD COLUMN IF NOT EXISTS tp_fundo            TEXT,
    ADD COLUMN IF NOT EXISTS publico_alvo        TEXT,
    ADD COLUMN IF NOT EXISTS codigo_isin         TEXT,
    ADD COLUMN IF NOT EXISTS cotas_emitidas      NUMERIC(28,8),
    ADD COLUMN IF NOT EXISTS fundo_exclusivo     BOOLEAN,
    ADD COLUMN IF NOT EXISTS mandato             TEXT,
    ADD COLUMN IF NOT EXISTS segmento_atuacao    TEXT,
    ADD COLUMN IF NOT EXISTS tipo_gestao         TEXT,
    ADD COLUMN IF NOT EXISTS prazo_duracao       TEXT,
    ADD COLUMN IF NOT EXISTS nome_administrador  TEXT,
    ADD COLUMN IF NOT EXISTS cnpj_administrador  TEXT;

ALTER TABLE cvm_fii_periodic
    ADD COLUMN IF NOT EXISTS pr_indexador_igpm                NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_indexador_inpc                NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_indexador_ipca                NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS pr_indexador_incc                NUMERIC(20,8),
    ADD COLUMN IF NOT EXISTS ativo_liquidez_disponibilidades  NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS ativo_liquidez_titulos_publicos  NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS ativo_liquidez_titulos_privados  NUMERIC(20,6),
    ADD COLUMN IF NOT EXISTS ativo_liquidez_fundos_renda_fixa NUMERIC(20,6);

CREATE INDEX IF NOT EXISTS idx_fii_periodic_segmento
    ON cvm_fii_periodic (segmento_atuacao) WHERE segmento_atuacao IS NOT NULL;

-- cvm_fii_periodic (migration 15): the uniqueness key must include
-- data_referencia — trimestral_* is quarterly and dfin files several times a
-- year, so the year-grain key silently overwrote all but the last filing.
--
-- cvm_fii_mensal / cvm_fii_periodic (migration 43): versao — CVM's `Versao` —
-- is in both keys, so every restatement of a filing is kept as its own row
-- instead of overwriting the original. NULLS NOT DISTINCT keeps rows that
-- carry no version deduping exactly as before. The swaps are catalog-guarded
-- (a no-op once the key names versao). An unconditional re-ADD of a narrower
-- key would fail as soon as two versions of one filing are stored.
-- Readers go through vw_fii_mensal_latest / vw_fii_periodic_latest (one row
-- per former key, highest versao), created by migration 43 and deliberately
-- not here: on a fresh database migration 01 retypes cvm_fii_mensal columns
-- after this file, and a view over the table would block that ALTER.
-- The versao backfill from raw and its column comments also live only in 43
-- (the comment is the backfill's run-once marker).
ALTER TABLE cvm_fii_mensal
    ADD COLUMN IF NOT EXISTS versao INT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'cvm_fii_mensal'::regclass
          AND conname  = 'uq_fii_mensal'
          AND pg_get_constraintdef(oid) ILIKE '%versao%'
    ) THEN
        ALTER TABLE cvm_fii_mensal DROP CONSTRAINT IF EXISTS uq_fii_mensal;
        ALTER TABLE cvm_fii_mensal ADD CONSTRAINT uq_fii_mensal
            UNIQUE NULLS NOT DISTINCT (cnpj, period, doc_subtype, versao);
    END IF;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'cvm_fii_periodic'::regclass
          AND conname  = 'uq_fii_periodic'
          AND pg_get_constraintdef(oid) ILIKE '%versao%'
    ) THEN
        ALTER TABLE cvm_fii_periodic DROP CONSTRAINT IF EXISTS uq_fii_periodic;
        ALTER TABLE cvm_fii_periodic ADD CONSTRAINT uq_fii_periodic
            UNIQUE NULLS NOT DISTINCT (cnpj, doc_type, period_year, data_referencia, versao);
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- BACEN: SGS time series  (SELIC, IPCA, CDI, IGP-M, USD/BRL, …)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS bacen_sgs (
    id             BIGSERIAL    PRIMARY KEY,
    series_code    INT          NOT NULL,
    series_name    TEXT         NOT NULL,
    reference_date DATE         NOT NULL,
    value          NUMERIC,
    fetched_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    ativo          BOOLEAN      NOT NULL DEFAULT TRUE,
    loaded_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_bacen_sgs UNIQUE (series_code, reference_date)
);
-- This file runs before migrations, also on databases with the original table.
ALTER TABLE bacen_sgs
    ADD COLUMN IF NOT EXISTS ativo BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS loaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
CREATE UNIQUE INDEX IF NOT EXISTS uq_bacen_sgs_active
    ON bacen_sgs (series_code, reference_date)
    WHERE ativo;
CREATE INDEX IF NOT EXISTS idx_sgs_code_date ON bacen_sgs (series_code, reference_date DESC);
CREATE INDEX IF NOT EXISTS idx_sgs_name_date ON bacen_sgs (series_name, reference_date DESC);

-- ---------------------------------------------------------------------------
-- IBGE: the IPCA item tree with weights (SIDRA tables 1419 + 7060)
-- ---------------------------------------------------------------------------
-- BACEN's SGS has the group VARIATIONS; IBGE alone publishes the WEIGHTS, and
-- contribution = weight × variation. Grain (reference_month, item_code) where
-- item_code is SIDRA's c315 code (7169 = Índice geral); item_number is IBGE's
-- structure number ('1', '11', '1101', '1101002'; NULL for the general index)
-- and level its depth (0 geral … 4 subitem). Values as published, in percent;
-- "..." / "-" / "X" are NULL. See migration 41 for the verified contract.
CREATE TABLE IF NOT EXISTS ibge_ipca_item_monthly (
    id                 BIGSERIAL     PRIMARY KEY,
    reference_month    DATE          NOT NULL,
    item_code          INT           NOT NULL,
    item_number        TEXT,
    item_name          TEXT          NOT NULL,
    level              SMALLINT      NOT NULL,
    variacao_mensal    NUMERIC(12,4),
    peso_mensal        NUMERIC(12,4),
    variacao_acum_ano  NUMERIC(12,4),
    variacao_acum_12m  NUMERIC(12,4),
    sidra_table        INT           NOT NULL,
    fetched_at         TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_ibge_ipca_item_monthly UNIQUE (reference_month, item_code),
    CONSTRAINT ck_ibge_ipca_item_level CHECK (level BETWEEN 0 AND 4)
);
CREATE INDEX IF NOT EXISTS idx_ibge_ipca_item_level_month
    ON ibge_ipca_item_monthly (level, reference_month DESC);
CREATE INDEX IF NOT EXISTS idx_ibge_ipca_item_number_month
    ON ibge_ipca_item_monthly (item_number, reference_month DESC);

-- ---------------------------------------------------------------------------
-- Tesouro Direto: the Treasury's daily posted rates and prices (migration 86)
-- ---------------------------------------------------------------------------
-- Grain (tipo_titulo, data_vencimento, data_base). Rates in percent a year as
-- published (can be negative); PU in R$, NULL where the source prints 0,00
-- (not on sale). Posted retail quotes, not trades. ODbL licence.
CREATE TABLE IF NOT EXISTS tesouro_direto_daily (
    id               BIGSERIAL     PRIMARY KEY,
    tipo_titulo      TEXT          NOT NULL,
    data_vencimento  DATE          NOT NULL,
    data_base        DATE          NOT NULL,
    taxa_compra      NUMERIC(10,4),
    taxa_venda       NUMERIC(10,4),
    pu_compra        NUMERIC(18,6),
    pu_venda         NUMERIC(18,6),
    pu_base          NUMERIC(18,6),
    fetched_at       TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_tesouro_direto_daily UNIQUE (tipo_titulo, data_vencimento, data_base)
);
CREATE INDEX IF NOT EXISTS idx_tesouro_direto_daily_base
    ON tesouro_direto_daily (data_base DESC);
ALTER TABLE tesouro_direto_daily ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON tesouro_direto_daily FROM PUBLIC;

-- B3 Fundos.NET document register with versions (migration 42; contract in
-- src/fetchers/fnet_fetcher.py).
-- fnet_document — one row per FNET document id (each version is a new id).
--   Grain: fnet_id. Values as FNET publishes them. reference_date is parsed
--   only from dd/mm/yyyy (that day) or mm/yyyy (first of the month);
--   anything else stays NULL beside reference_raw. delivered_at is FNET's
--   dataEntrega, São Paulo local time, stored as printed (no zone).
--   status is AS OF fetched_at: a document fetched while active reads AC
--   until a later fetch sees it superseded (IC).
--   fund_name is FNET's label and is NEVER joined on — see the next table.
CREATE TABLE IF NOT EXISTS fnet_document (
    id               BIGSERIAL    PRIMARY KEY,
    fnet_id          BIGINT       NOT NULL CHECK (fnet_id > 0),
    fund_name        TEXT,
    fundo_ou_classe  TEXT,
    categoria        TEXT,
    tipo_documento   TEXT,
    especie          TEXT,
    reference_raw    TEXT,
    reference_format TEXT,
    reference_date   DATE,
    delivered_at     TIMESTAMP    NOT NULL,
    versao           INT          NOT NULL CHECK (versao >= 1),
    modalidade       TEXT,
    status           TEXT,
    situacao         TEXT,
    alta_prioridade  BOOLEAN,
    raw              JSONB,
    fetched_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fnet_document UNIQUE (fnet_id)
);
CREATE INDEX IF NOT EXISTS idx_fnet_document_delivered ON fnet_document (delivered_at DESC);
CREATE INDEX IF NOT EXISTS idx_fnet_document_modalidade ON fnet_document (modalidade, delivered_at DESC);
CREATE INDEX IF NOT EXISTS idx_fnet_document_type_ref ON fnet_document (tipo_documento, reference_date);

-- fnet_document_filter — "FNET returned this document for this query filter".
--   FNET's search rows carry NO fund CNPJ (cnpjFundo is null on every row,
--   even when the query filters on it) and no fund type. Both are known only
--   because the ingest ASKED for them, so that is what is recorded:
--     filter_name = 'tipoFundo', filter_value = '1' (FII) | '2' (FIDC) | '3' (ETF)
--     filter_name = 'cnpjFundo', filter_value = the 14-digit CNPJ queried
--   A document's fund CNPJ is a row here or it is unknown. It is never
--   inferred from fund_name (docs/agents/dataset-notes.md: no name matching, ever).
CREATE TABLE IF NOT EXISTS fnet_document_filter (
    id            BIGSERIAL    PRIMARY KEY,
    fnet_id       BIGINT       NOT NULL,
    filter_name   TEXT         NOT NULL CHECK (filter_name IN ('tipoFundo', 'cnpjFundo')),
    filter_value  TEXT         NOT NULL,
    fetched_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fnet_document_filter UNIQUE (fnet_id, filter_name, filter_value),
    CONSTRAINT ck_fnet_filter_cnpj CHECK (filter_name <> 'cnpjFundo' OR filter_value ~ '^[0-9]{14}$')
);
CREATE INDEX IF NOT EXISTS idx_fnet_filter_value ON fnet_document_filter (filter_name, filter_value);

-- FNET restatement diffs (migration 46; design docs/planning/DOCUMENTS.md,
-- parse and diff src/parsers/fnet_xml.py, queue src/pipeline/fnet_diff.py).
-- Hashes and diffs only: no document body is stored.
-- fnet_document_body — one row per downloaded document body.
--   Grain: fnet_id. Every column comes from the HTTP response or the document
--   itself. sha256 is of the bytes as served; canonical_sha256 of the parsed,
--   whitespace-free form the diff compares (fnet_xml.canonical_lines), so two
--   bodies that differ only in indentation share it. declared_cnpj_raw /
--   declared_reference_raw are the XML's own NR_CNPJ_FUNDO / DT_COMPT as
--   printed; declared_cnpj is the digits only when there are exactly 14,
--   otherwise NULL (decision 5: a 13-digit CNPJ is never padded).
--   parse_status: ok | not_xml (a PDF, say) | parse_error | unsupported_root.
CREATE TABLE IF NOT EXISTS fnet_document_body (
    id                      BIGSERIAL    PRIMARY KEY,
    fnet_id                 BIGINT       NOT NULL CHECK (fnet_id > 0),
    content_type            TEXT,
    bytes                   INT          NOT NULL CHECK (bytes >= 0),
    sha256                  TEXT         NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    canonical_sha256        TEXT         CHECK (canonical_sha256 ~ '^[0-9a-f]{64}$'),
    filename                TEXT,
    root_element            TEXT,
    schema_version          TEXT,
    declared_cnpj_raw       TEXT,
    declared_cnpj           TEXT         CHECK (declared_cnpj ~ '^[0-9]{14}$'),
    declared_reference_raw  TEXT,
    leaf_count              INT          CHECK (leaf_count >= 0),
    parse_status            TEXT         NOT NULL
        CHECK (parse_status IN ('ok', 'not_xml', 'parse_error', 'unsupported_root')),
    parse_error             TEXT,
    fetched_at              TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fnet_document_body UNIQUE (fnet_id),
    CONSTRAINT ck_fnet_body_parsed CHECK (
        parse_status <> 'ok' OR (canonical_sha256 IS NOT NULL AND leaf_count IS NOT NULL))
);

-- fnet_document_pair — one row per re-filed document (versao > 1): the
--   predecessor it was compared with, or why it could not be.
--   Grain: (fnet_id, prev_fnet_id); NULLS NOT DISTINCT (as migration 43) lets
--   an unpairable document hold exactly one row with prev_fnet_id NULL.
--   Analytical 24 validates the exact fund, category, type, species and
--   reference. group_key_v2 selects the highest eligible lower version
--   and latest strictly earlier delivery. Unresolved ties stay in the
--   register without a new receipt. A legacy rule retains its provenance.
--   A validated compared receipt with n_changed + n_added + n_removed = 0
--   records zero differences. Waits are rechecked against each new snapshot.
CREATE TABLE IF NOT EXISTS fnet_document_pair (
    id                   BIGSERIAL    PRIMARY KEY,
    fnet_id              BIGINT       NOT NULL CHECK (fnet_id > 0),
    prev_fnet_id         BIGINT       CHECK (prev_fnet_id > 0 AND prev_fnet_id <> fnet_id),
    cnpj                 TEXT         CHECK (cnpj ~ '^[0-9]{14}$'),
    pair_rule            TEXT         NOT NULL,
    status               TEXT         NOT NULL CHECK (status IN (
        'compared', 'unpairable_no_link', 'unpairable_no_reference', 'no_predecessor',
        'body_not_xml', 'parse_error', 'unsupported_root', 'declared_mismatch',
        'body_hash_mismatch')),
    detail               TEXT,
    n_changed            INT          CHECK (n_changed >= 0),
    n_added              INT          CHECK (n_added >= 0),
    n_removed            INT          CHECK (n_removed >= 0),
    identical_bytes      BOOLEAN,
    identical_canonical  BOOLEAN,
    diff_version         INT          NOT NULL CHECK (diff_version >= 1),
    compared_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fnet_document_pair UNIQUE NULLS NOT DISTINCT (fnet_id, prev_fnet_id),
    CONSTRAINT ck_fnet_pair_compared CHECK (
        status <> 'compared'
        OR (prev_fnet_id IS NOT NULL AND n_changed IS NOT NULL
            AND n_added IS NOT NULL AND n_removed IS NOT NULL)),
    CONSTRAINT ck_fnet_pair_unpaired CHECK (
        status NOT IN ('unpairable_no_link', 'unpairable_no_reference', 'no_predecessor')
        OR prev_fnet_id IS NULL)
);
CREATE INDEX IF NOT EXISTS idx_fnet_pair_cnpj ON fnet_document_pair (cnpj);

-- fnet_document_diff — one row per leaf that differs within a compared pair.
--   Grain: (fnet_id, prev_fnet_id, field_path). field_path is relative to the
--   root; repeated blocks are addressed by their declared key
--   (CLASSE_SENIOR[SERIE=Série 1]) or, lacking one, by position ([#2]), and
--   match_basis says which (path | key | position: position rows are
--   approximate by construction, flagged and never hidden). old_value /
--   new_value are the text exactly as printed (NULL for nil or absent);
--   old_num / new_num only where the leaf's number rule parses it, never
--   coerced. cvm_column / silo_column stay NULL until the crosswalk exists
--   (decision 7).
CREATE TABLE IF NOT EXISTS fnet_document_diff (
    id             BIGSERIAL    PRIMARY KEY,
    fnet_id        BIGINT       NOT NULL CHECK (fnet_id > 0),
    prev_fnet_id   BIGINT       NOT NULL CHECK (prev_fnet_id > 0),
    field_path     TEXT         NOT NULL,
    block          TEXT         NOT NULL,
    leaf           TEXT         NOT NULL,
    change_kind    TEXT         NOT NULL
        CHECK (change_kind IN ('changed', 'added', 'removed', 'nil_to_value', 'value_to_nil')),
    old_value      TEXT,
    new_value      TEXT,
    old_num        NUMERIC,
    new_num        NUMERIC,
    match_basis    TEXT         NOT NULL CHECK (match_basis IN ('path', 'key', 'position')),
    cvm_column     TEXT,
    silo_column    TEXT,
    diff_version   INT          NOT NULL CHECK (diff_version >= 1),
    CONSTRAINT uq_fnet_document_diff UNIQUE (fnet_id, prev_fnet_id, field_path)
);

-- ---------------------------------------------------------------------------
-- BACEN: PTAX exchange rates
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS bacen_ptax (
    id             BIGSERIAL    PRIMARY KEY,
    currency       TEXT         NOT NULL,
    reference_date DATE         NOT NULL,
    buy_rate       NUMERIC,
    sell_rate      NUMERIC,
    fetched_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_bacen_ptax UNIQUE (currency, reference_date)
);
CREATE INDEX IF NOT EXISTS idx_ptax_currency_date ON bacen_ptax (currency, reference_date DESC);

-- ---------------------------------------------------------------------------
-- BACEN: Focus / market expectations
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS bacen_expectativas (
    id             BIGSERIAL    PRIMARY KEY,
    endpoint_name  TEXT         NOT NULL,
    indicador      TEXT,
    reference_date DATE,
    median         NUMERIC,
    mean_val       NUMERIC,
    std_dev        NUMERIC,
    -- Forecast horizon (DataReferencia): a year for the annual endpoints,
    -- month/year for the monthly ones, the COPOM meeting for the Selic one. Part of the natural key — one survey
    -- date carries one forecast PER horizon, so omitting it collapses ~97% of
    -- the published data to an arbitrary survivor. See migration 16.
    horizon        TEXT,
    raw            JSONB        NOT NULL,
    fetched_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    -- horizon is DataReferencia, or Reuniao (the COPOM meeting, e.g. "R6/2028")
    -- on ExpectativasMercadoSelic, which has no DataReferencia (#945). baseCalculo and Suavizada are *not* in the
    -- key: the fetcher filters to baseCalculo=0 (and Suavizada='N' on the
    -- Inflacao12/13-24 endpoints). A filter regression would silently collide
    -- again — do not "fix" that by widening the key without also storing the
    -- extra dimension; the intended grain is one 30-day unsmoothed statistic
    -- per (endpoint, indicador, survey date, horizon).
    CONSTRAINT uq_bacen_expectativas UNIQUE NULLS NOT DISTINCT (endpoint_name, indicador, reference_date, horizon)
);
CREATE INDEX IF NOT EXISTS idx_expectativas_endpoint_indicador
    ON bacen_expectativas (endpoint_name, indicador, reference_date DESC);
-- api.coverage() probes MAX(reference_date) over the whole table (migration 47).
CREATE INDEX IF NOT EXISTS idx_expectativas_date
    ON bacen_expectativas (reference_date DESC);
-- idx_expectativas_horizon is NOT created here on purpose. schema.sql runs
-- before the migrations on every apply, and CREATE TABLE IF NOT EXISTS is a
-- no-op on a database where bacen_expectativas already exists (production
-- did) -- so the horizon column this index needs does not exist yet at this
-- point in the run; only migration 16's ALTER TABLE adds it. A CREATE INDEX
-- here failed with "column horizon does not exist" on exactly that path.
-- Migration 16 creates the index itself (CREATE INDEX IF NOT EXISTS) right
-- after adding the column, which is correct on both a fresh database (the
-- CREATE TABLE above already has horizon, migration 16's ALTER is a no-op,
-- the index gets created once) and an upgrading one (column added, then
-- indexed, in the right order).

-- ---------------------------------------------------------------------------
-- ETF market snapshots scraped from etfsbrasil.com.br (see migration 12_etf_market.sql).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS etf_market_snapshot (
    ticker            TEXT          NOT NULL,
    snapshot_date     DATE          NOT NULL,
    source            TEXT          NOT NULL DEFAULT 'etfsbrasil',
    cnpj              TEXT,
    isin              TEXT,
    fund_name         TEXT,
    categoria         TEXT,
    regiao            TEXT,
    indice            TEXT,
    provedor_indice   TEXT,
    taxa_adm_pct      NUMERIC(10, 4),
    nav               NUMERIC(20, 6),   -- BRL (page shows R$ MM; ×1e6 on ingest)
    cotistas          INTEGER,
    price             NUMERIC(20, 6),
    ret_ytd_pct       NUMERIC(12, 4),
    ret_12m_pct       NUMERIC(12, 4),
    ret_36m_pct       NUMERIC(12, 4),
    vol_12m_pct       NUMERIC(12, 4),
    sharpe_12m        NUMERIC(12, 4),
    max_drawdown_pct  NUMERIC(12, 4),
    launch_date       DATE,
    raw               JSONB,
    scraped_at        TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_etf_market_snapshot UNIQUE (ticker, snapshot_date)
);
CREATE INDEX IF NOT EXISTS idx_etf_market_snapshot_date   ON etf_market_snapshot (snapshot_date DESC);
CREATE INDEX IF NOT EXISTS idx_etf_market_snapshot_ticker ON etf_market_snapshot (ticker, snapshot_date DESC);

-- ---------------------------------------------------------------------------
-- ANBIMA "Boletim de Fundos de Investimento" — monthly metrics for every ANBIMA
-- class (Renda Fixa, Ações, Multimercados, Cambial, Previdência, ETF, FIDC, FIP,
-- FIAGRO, FII, Off Shore) and ~110 ANBIMA types. See migration
-- 13_anbima_all_classes.sql, which widened this from the ETF-only
-- anbima_etf_class_monthly of migration 09 and keeps that name alive as a view.
--
-- Values are stored exactly as published: monetary metrics in R$ milhões (NOT
-- full BRL), rentabilidade in percentage points (4.37 = 4.37 %).
--
-- The `level` column is part of the key on purpose: in the type sheets the
-- labels "Cambial", "FIP" and "FIAGRO" each appear BOTH as a class aggregate and
-- as an ANBIMA type of the very same name. Keying on the name alone let the type
-- row silently overwrite the class aggregate.
--   'category' → class aggregate row       (anbima_type_id IS NULL)
--   'type'     → ANBIMA type row           (anbima_type_id set when published)
--   'total'    → industry total row, stored with anbima_category = 'TOTAL'
--
-- ORDERING NOTE: the compatibility view anbima_etf_class_monthly is created by
-- migration 13, NOT here. Migration 09 runs between this file and 13 and
-- unconditionally re-creates anbima_etf_class_monthly as a table with indexes;
-- CREATE INDEX against a view is a hard error, so the view must not exist while
-- 09 runs. The guarded drop below clears it on every apply and 13 re-creates it.
-- ---------------------------------------------------------------------------
DO $anbima_compat_view$
BEGIN
    IF EXISTS (
        SELECT 1
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public'
           AND c.relname = 'anbima_etf_class_monthly'
           AND c.relkind = 'v'
    ) THEN
        DROP VIEW public.anbima_etf_class_monthly;
    END IF;
END
$anbima_compat_view$;

CREATE TABLE IF NOT EXISTS anbima_class_monthly (
    reference_date          DATE            NOT NULL,
    anbima_category         TEXT            NOT NULL,
    anbima_type_id          INT,
    anbima_type_name        TEXT            NOT NULL,
    metric                  TEXT            NOT NULL,
    value                   NUMERIC(20, 6),
    level                   TEXT            NOT NULL DEFAULT 'category',
    source_sheet            TEXT,
    boletim_ref             TEXT,
    updated_at              TIMESTAMPTZ     NOT NULL DEFAULT NOW(),

    CONSTRAINT anbima_class_monthly_pkey
        PRIMARY KEY (reference_date, anbima_category, anbima_type_name, metric, level)
);

-- Named natural key (AGENTS.md rule 5; migration 77, #880). Added by ALTER, not
-- inline: CREATE TABLE silently drops a UNIQUE whose columns match the primary
-- key, while ALTER TABLE ADD CONSTRAINT keeps it. Guarded, so a replay is a no-op.
DO $anbima_uq$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
         WHERE conrelid = 'public.anbima_class_monthly'::regclass
           AND conname  = 'uq_anbima_class_monthly'
    ) THEN
        ALTER TABLE public.anbima_class_monthly
            ADD CONSTRAINT uq_anbima_class_monthly
            UNIQUE (reference_date, anbima_category, anbima_type_name, metric, level);
    END IF;
END
$anbima_uq$;

CREATE INDEX IF NOT EXISTS idx_anbima_class_cat_type_metric
    ON anbima_class_monthly (anbima_category, anbima_type_name, metric, reference_date DESC);
CREATE INDEX IF NOT EXISTS idx_anbima_class_metric_date
    ON anbima_class_monthly (metric, reference_date DESC);
CREATE INDEX IF NOT EXISTS idx_anbima_class_boletim_ref
    ON anbima_class_monthly (boletim_ref);

-- ---------------------------------------------------------------------------
-- B3 COTAHIST — daily exchange quotes (see migration 18_b3_cotahist.sql)
--
-- Public yearly/daily zip from B3 (not CVM). One row per
-- (codneg, trade_date, tpmerc, codbdi, prazot) as published. Prices are
-- unadjusted. Join to cia_*/cvm_* is deferred (ISIN + ticker are stored).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS b3_cotahist (
    id                  BIGSERIAL,
    codneg              TEXT         NOT NULL,
    trade_date          DATE         NOT NULL,
    tpmerc              TEXT         NOT NULL,
    codbdi              TEXT         NOT NULL,
    prazot              TEXT         NOT NULL DEFAULT '',
    nome_resumido       TEXT,
    especi              TEXT,
    moeda               TEXT,
    preco_abertura      NUMERIC(20,6),
    preco_maximo        NUMERIC(20,6),
    preco_minimo        NUMERIC(20,6),
    preco_medio         NUMERIC(20,6),
    preco_fechamento    NUMERIC(20,6),
    oferta_compra       NUMERIC(20,6),
    oferta_venda        NUMERIC(20,6),
    negocios            INT,
    quantidade          NUMERIC(28,0),
    volume              NUMERIC(28,2),
    preco_exercicio     NUMERIC(20,6),
    data_vencimento     DATE,
    fator_cotacao       INT,
    isin                TEXT,
    source              TEXT         NOT NULL DEFAULT 'b3_cotahist',
    raw                 JSONB        NOT NULL,
    fetched_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_b3_cotahist UNIQUE (codneg, trade_date, tpmerc, codbdi, prazot)
) PARTITION BY RANGE (trade_date);

CREATE TABLE IF NOT EXISTS b3_cotahist_pre2019 PARTITION OF b3_cotahist
    FOR VALUES FROM (MINVALUE) TO ('2019-01-01');
CREATE TABLE IF NOT EXISTS b3_cotahist_2019 PARTITION OF b3_cotahist
    FOR VALUES FROM ('2019-01-01') TO ('2020-01-01');
CREATE TABLE IF NOT EXISTS b3_cotahist_2020 PARTITION OF b3_cotahist
    FOR VALUES FROM ('2020-01-01') TO ('2021-01-01');
CREATE TABLE IF NOT EXISTS b3_cotahist_2021 PARTITION OF b3_cotahist
    FOR VALUES FROM ('2021-01-01') TO ('2022-01-01');
CREATE TABLE IF NOT EXISTS b3_cotahist_2022 PARTITION OF b3_cotahist
    FOR VALUES FROM ('2022-01-01') TO ('2023-01-01');
CREATE TABLE IF NOT EXISTS b3_cotahist_2023 PARTITION OF b3_cotahist
    FOR VALUES FROM ('2023-01-01') TO ('2024-01-01');
CREATE TABLE IF NOT EXISTS b3_cotahist_2024 PARTITION OF b3_cotahist
    FOR VALUES FROM ('2024-01-01') TO ('2025-01-01');
CREATE TABLE IF NOT EXISTS b3_cotahist_2025 PARTITION OF b3_cotahist
    FOR VALUES FROM ('2025-01-01') TO ('2026-01-01');
CREATE TABLE IF NOT EXISTS b3_cotahist_2026 PARTITION OF b3_cotahist
    FOR VALUES FROM ('2026-01-01') TO ('2027-01-01');
-- b3_cotahist_2027 is created by migrations/76_partition_rollover_2027.sql, not
-- here: on the live database _future already covers 2027, so a CREATE here
-- (applied before the migrations) would overlap it.
CREATE TABLE IF NOT EXISTS b3_cotahist_future PARTITION OF b3_cotahist
    FOR VALUES FROM ('2028-01-01') TO (MAXVALUE);

CREATE INDEX IF NOT EXISTS idx_b3_cotahist_dt
    ON b3_cotahist USING BRIN (trade_date);
-- UNIQUE (codneg, trade_date, …) already covers all-market ticker+date lookups.
-- Serve path is cash (tpmerc='010'); a partial covering index keeps option rows
-- (the bulk of COTAHIST) out of the quote-card plan.
CREATE INDEX IF NOT EXISTS idx_b3_cotahist_vista
    ON b3_cotahist (codneg, trade_date DESC)
    INCLUDE (
        preco_abertura, preco_maximo, preco_minimo, preco_fechamento,
        volume, negocios, quantidade, isin
    )
    WHERE tpmerc = '010';
CREATE INDEX IF NOT EXISTS idx_b3_cotahist_isin
    ON b3_cotahist (isin) WHERE isin IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_b3_cotahist_tpmerc_dt
    ON b3_cotahist (tpmerc, trade_date DESC);
-- ISIN-keyed lookup (migration 36). idx_b3_cotahist_isin is unordered and
-- idx_b3_cotahist_vista is keyed on codneg with isin only as payload, so
-- "last close on or before date D for this ISIN" had no index and scanned the
-- instrument's whole history. That is the lookup vw_b3_share_count_event makes
-- twice per corporate event, and the one any event-sourced adjustment needs.
CREATE INDEX IF NOT EXISTS idx_b3_cotahist_isin_dt
    ON b3_cotahist (isin, trade_date DESC)
    INCLUDE (preco_fechamento, fator_cotacao)
    WHERE tpmerc = '010' AND isin IS NOT NULL;
-- Option serve path (api.option_chain / api.option_history, migration 21):
-- options (tpmerc 070/080) are ~89% of each session, so per-codneg lookups get
-- the same partial-index treatment as vista. Termo ('030') deliberately has no
-- index: ~135 rows/session; idx_b3_cotahist_tpmerc_dt already narrows it.
CREATE INDEX IF NOT EXISTS idx_b3_cotahist_option
    ON b3_cotahist (codneg, trade_date DESC)
    WHERE tpmerc IN ('070', '080');

COMMENT ON TABLE b3_cotahist IS
    'B3 COTAHIST register-01 quotes. Unadjusted. Natural key (codneg, trade_date, tpmerc, codbdi, prazot).';
COMMENT ON COLUMN b3_cotahist.tpmerc IS
    'Market type: 010 vista, 020 fracionario, 070/080 options, 030 termo.';
COMMENT ON COLUMN b3_cotahist.prazot IS
    'Forward-market term in days; empty string for cash market (part of UNIQUE).';

-- Read-side cash tape. Dashboards / Data API should query this, not the parent
-- (parent is ~options-heavy). Filter is the same predicate as idx_b3_cotahist_vista.
CREATE OR REPLACE VIEW vw_b3_quote_vista AS
SELECT
    codneg,
    trade_date,
    codbdi,
    prazot,
    nome_resumido,
    especi,
    moeda,
    preco_abertura,
    preco_maximo,
    preco_minimo,
    preco_medio,
    preco_fechamento,
    oferta_compra,
    oferta_venda,
    negocios,
    quantidade,
    volume,
    isin,
    fator_cotacao,
    source,
    fetched_at
FROM b3_cotahist
WHERE tpmerc = '010';

COMMENT ON VIEW vw_b3_quote_vista IS
    'Cash-market (tpmerc=010) COTAHIST quotes. Unadjusted. Grain is still (codneg, trade_date, codbdi, prazot); board 02 is the standard lot.';

-- DB-side instrument taxonomy (migration 23 keeps this text in sync). Keep the
-- landing fact at B3's register-01 grain: the view derives type, fund-quota
-- subtype, share class and listing segment from published TPMERC/CODBDI/ESPECI
-- while preserving every source field. See migration 23 for the validation
-- evidence (CODBDI split vs cvm_etf_registry; ESPECI class vs ISIN class code).
CREATE OR REPLACE VIEW vw_b3_instrument_typed AS
SELECT
    q.*,
    CASE
        WHEN q.tpmerc = '070' THEN 'option_call'
        WHEN q.tpmerc = '080' THEN 'option_put'
        WHEN q.tpmerc = '012' THEN 'option_exercise_call'
        WHEN q.tpmerc = '013' THEN 'option_exercise_put'
        WHEN q.tpmerc = '017' THEN 'auction'
        WHEN q.tpmerc = '030' THEN 'forward'
        WHEN q.tpmerc IN ('010', '020', '021') THEN
            CASE
                WHEN UPPER(COALESCE(q.especi, '')) LIKE 'DR%'  THEN 'bdr'
                WHEN UPPER(COALESCE(q.especi, '')) LIKE 'UNT%' THEN 'unit'
                WHEN UPPER(COALESCE(q.especi, '')) LIKE 'CI%'
                  OR UPPER(COALESCE(q.especi, '')) LIKE 'FIDC%' THEN 'fund_quota'
                WHEN UPPER(COALESCE(q.especi, '')) LIKE 'ON%'
                  OR UPPER(COALESCE(q.especi, '')) LIKE 'PN%'  THEN 'equity'
                ELSE 'cash_security'
            END
        ELSE 'other'
    END AS instrument_type,
    CASE
        WHEN q.tpmerc IN ('010', '020', '021')
         AND (UPPER(COALESCE(q.especi, '')) LIKE 'CI%'
           OR UPPER(COALESCE(q.especi, '')) LIKE 'FIDC%') THEN
            CASE
                WHEN q.codbdi IN ('05', '12') THEN 'fii'
                WHEN q.codbdi = '13' THEN 'fiagro'
                WHEN q.codbdi = '14' THEN
                    CASE WHEN UPPER(COALESCE(q.especi, '')) LIKE 'FIDC%'
                         THEN 'fidc' ELSE 'etf' END
                ELSE NULL
            END
        ELSE NULL
    END AS instrument_subtype,
    CASE
        WHEN split_part(btrim(COALESCE(q.especi, '')), ' ', 1)
             IN ('ON', 'PN', 'PNA', 'PNB', 'PNC', 'PND', 'UNT')
        THEN split_part(btrim(q.especi), ' ', 1)
        ELSE NULL
    END AS share_class,
    CASE
        WHEN btrim(substr(COALESCE(q.especi, ''), 9, 2))
             IN ('NM', 'N1', 'N2', 'MA', 'M2', 'MB')
        THEN btrim(substr(q.especi, 9, 2))
        ELSE NULL
    END AS governance_segment
FROM b3_cotahist q;

COMMENT ON VIEW vw_b3_instrument_typed IS
    'COTAHIST rows classified from published TPMERC/CODBDI/ESPECI only. tpmerc 012/013 are option exercise EVENTS (not quotes); 017 is an auction print. fund_quota is split into etf/fii/fidc/fiagro via instrument_subtype using CODBDI board codes (validated vs cvm_etf_registry); NULL when the board carries no family signal. Grain and natural key unchanged.';
COMMENT ON COLUMN vw_b3_instrument_typed.instrument_type IS
    'option_call | option_put | option_exercise_call | option_exercise_put | auction | forward | bdr | unit | fund_quota | equity | cash_security | other';
COMMENT ON COLUMN vw_b3_instrument_typed.instrument_subtype IS
    'fund_quota family from CODBDI: etf (14) | fii (05/12) | fiagro (13) | fidc (14 + ESPECI FIDC*). NULL for non-fund rows and for boards with no family signal (odd lot 93/96). Never guessed from ticker shape.';
COMMENT ON COLUMN vw_b3_instrument_typed.share_class IS
    'Share class token from ESPECI: ON | PN | PNA | PNB | PNC | PND | UNT. Cross-checked against the ISIN class code (chars 10-11: OR/PR/PA/PB/PC) with zero disagreements on the 2026-08 cash tape. NULL when ESPECI carries no recognized class.';
COMMENT ON COLUMN vw_b3_instrument_typed.governance_segment IS
    'B3 listing segment from ESPECI cols 9-10: NM (Novo Mercado) | N1 | N2 | MA | M2 | MB. NULL when absent.';

-- ---------------------------------------------------------------------------
-- B3 corporate events (migration 26). Published splits/groupings/bonuses/
-- dividends per ISIN. No adjustment factor is derived here - see the
-- migration header for why the convention must be verified first.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS b3_corporate_event (
    id                BIGSERIAL PRIMARY KEY,
    -- B3's 4-letter issuing company code (PETR, MGLU). Not the ticker: one
    -- issuer carries several tickers, and the events are per ISIN.
    issuing_company   TEXT        NOT NULL,
    -- The join key to b3_cotahist.isin. Published on every event row.
    isin              TEXT        NOT NULL,
    -- stock = changes the share count (adjustment-relevant)
    -- cash  = dividends / JCP (total-return relevant, not price-adjustment)
    -- subscription = rights offering
    event_class       TEXT        NOT NULL
        CHECK (event_class IN ('stock', 'cash', 'subscription')),
    -- B3's own label, upper-cased: DESDOBRAMENTO, GRUPAMENTO, BONIFICACAO,
    -- DIVIDENDO, JRS CAP PROPRIO, SUBSCRICAO. Stored as published — this
    -- table does not translate or bucket it.
    label             TEXT        NOT NULL,
    -- lastDatePrior: the LAST session on which the old entitlement still
    -- applied. The ex-date is the following TRADING session, which is a
    -- calendar question, so the derivation is left to the consumer and B3's
    -- own field is what gets stored.
    last_date_prior   DATE,
    approved_on       DATE,
    -- Published verbatim. See the header: the convention varies by label and
    -- is NOT interpreted here.
    factor            NUMERIC(28, 12),
    -- Cash events only: per-share amount.
    rate              NUMERIC(28, 12),
    payment_date      DATE,
    -- assetIssued: the asset the event delivers. A stock dividend can pay
    -- the holders of one ISIN in another class, an ON holder receiving PN,
    -- and in two at once: migration 72, #353.
    asset_issued      TEXT,
    raw               JSONB       NOT NULL,
    source            TEXT        NOT NULL DEFAULT 'b3_listed_companies',
    fetched_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
-- A database created before migration 72 has the table without the column.
ALTER TABLE b3_corporate_event ADD COLUMN IF NOT EXISTS asset_issued TEXT;

-- Idempotency. An event is identified by what B3 publishes about it; NULLS NOT
-- DISTINCT so rows with a missing date or factor still collide instead of
-- duplicating on every re-fetch. payment_date and asset_issued are in it since
-- migration 72 (#353): a JCP paid in installments and a stock dividend paid in
-- two assets are several published rows that agree on everything else.
CREATE UNIQUE INDEX IF NOT EXISTS uq_b3_corporate_event
    ON b3_corporate_event (isin, label, last_date_prior, approved_on, factor, rate,
                           payment_date, asset_issued)
    NULLS NOT DISTINCT;

CREATE INDEX IF NOT EXISTS idx_b3_corporate_event_isin_date
    ON b3_corporate_event (isin, last_date_prior DESC);

CREATE INDEX IF NOT EXISTS idx_b3_corporate_event_class
    ON b3_corporate_event (event_class, label);

COMMENT ON TABLE b3_corporate_event IS
    'Published B3 corporate actions per ISIN (splits, groupings, bonuses, cash dividends, subscriptions). Fields verbatim from B3''s listed-companies proxy. No adjustment factor is derived here: B3''s factor convention varies by label and is not yet verified against the tape, so quotes stay unadjusted and honest rather than rescaled by a guess.';

-- Events joined to the tape, so the factor convention can be CHECKED rather
-- than assumed: for each share-count event, what did the close actually do
-- across it? This view is the evidence for that verification and a research
-- surface in its own right; it applies no adjustment.
CREATE OR REPLACE VIEW vw_b3_share_count_event AS
SELECT
    e.issuing_company,
    e.isin,
    e.label,
    e.last_date_prior,
    e.approved_on,
    e.factor,
    -- The last cash print on or before the entitlement date, and the first one
    -- after it. Their ratio is what any candidate factor convention has to
    -- reproduce.
    (SELECT b.preco_fechamento / NULLIF(b.fator_cotacao, 0)
       FROM public.b3_cotahist b
      WHERE b.isin = e.isin AND b.tpmerc = '010'
        AND b.trade_date <= e.last_date_prior
      ORDER BY b.trade_date DESC, b.codbdi
      LIMIT 1)                                    AS close_unit_before,
    (SELECT b.preco_fechamento / NULLIF(b.fator_cotacao, 0)
       FROM public.b3_cotahist b
      WHERE b.isin = e.isin AND b.tpmerc = '010'
        AND b.trade_date > e.last_date_prior
      ORDER BY b.trade_date, b.codbdi
      LIMIT 1)                                    AS close_unit_after,
    e.raw
FROM b3_corporate_event e
WHERE e.event_class = 'stock';

COMMENT ON VIEW vw_b3_share_count_event IS
    'Share-count events (splits/groupings/bonuses) with the unit close on each side of the entitlement date. Evidence for verifying B3''s per-label factor convention against the tape before any adjusted price series is served. Applies no adjustment itself.';

-- ---------------------------------------------------------------------------
-- B3 cash distributions, full history (migration 51). The supplement's cash
-- array in b3_corporate_event is a ~12-month window; this is the paged
-- GetListedCashDividends history. See the migration header for why the row
-- carries no ISIN and how vw_b3_cash_dividend_isin resolves one.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS b3_cash_dividend (
    id                          BIGSERIAL PRIMARY KEY,
    -- The 4-letter code we derived tradingName from (B3's GetInitialCompanies
    -- issuingCompany). Needed for the tape join; not a B3 field on this row.
    issuing_company             TEXT        NOT NULL,
    -- tradingName as B3 publishes it: the catalog's ("KLABIN S/A"), or for
    -- a delisted code the tape's own nome_resumido. The request
    -- sends it normalized as B3's own page does (the fetcher's
    -- cash_dividend_query_name): a name that keeps its slash matches nothing.
    trading_name                TEXT        NOT NULL,
    -- The company's CNPJ as B3's catalog (GetInitialCompanies) publishes it.
    -- B3 lists companies under their CURRENT code: Eletrobras is AXIA, and
    -- its ELET-era distributions come back under that name. The CNPJ joins
    -- to cia_ticker (CVM's published ticker history), which is how the view
    -- reaches ELET3/ELET6 for the pre-rename rows. NULL if B3 omits it.
    cnpj                        TEXT,
    -- typeStock verbatim: ON, PN, PNA, PNB, UNT ...
    type_stock                  TEXT        NOT NULL,
    -- corporateAction verbatim: DIVIDENDO, JRS CAP PROPRIO, RENDIMENTO ...
    corporate_action            TEXT        NOT NULL,
    date_approval               DATE,
    -- lastDatePriorEx: the last session with the entitlement. The ex-date is
    -- the next trading session; that derivation is left to the consumer.
    last_date_prior_ex          DATE,
    -- valueCash, per `quoted_per_shares` shares (1 today; 1000 on records
    -- from the era when B3 quoted per thousand shares).
    value_cash                  NUMERIC(28, 12),
    ratio                       NUMERIC(28, 12),
    quoted_per_shares           NUMERIC(28, 12),
    -- B3's own pre-ex reference close and the session it comes from.
    date_closing_price_prior_ex DATE,
    closing_price_prior_ex      NUMERIC(28, 12),
    -- corporateActionPrice: B3's published yield in percent
    -- (value_cash / closing_price_prior_ex * 100; PETR 1996: 5.1471/114.99).
    corporate_action_price      NUMERIC(28, 12),
    -- 1, 2, ... among rows B3 publishes byte-identically. Petrobras pays some
    -- distributions in equal installments and this endpoint (which carries no
    -- payment date) lists each as an identical row: PETR has 14 such pairs,
    -- e.g. two JRS CAP PROPRIO of 0.35048636 on 2026-06-01. Without this the
    -- unique key would collapse them and silently drop half the payout.
    -- Deterministic from the fetch (a count, not an order), so re-fetches
    -- land on the same keys.
    occurrence                  SMALLINT    NOT NULL DEFAULT 1,
    raw                         JSONB       NOT NULL,
    source                      TEXT        NOT NULL DEFAULT 'b3_listed_cash_dividends',
    fetched_at                  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Idempotency on what B3 publishes about the distribution. Two JCP rows on
-- the same date with different amounts stay distinct (PETR 2026-08-21 has
-- two); identical installments stay distinct through `occurrence`.
CREATE UNIQUE INDEX IF NOT EXISTS uq_b3_cash_dividend
    ON b3_cash_dividend (trading_name, type_stock, corporate_action,
                         last_date_prior_ex, date_approval, value_cash, occurrence)
    NULLS NOT DISTINCT;

CREATE INDEX IF NOT EXISTS idx_b3_cash_dividend_issuer_date
    ON b3_cash_dividend (issuing_company, type_stock, last_date_prior_ex DESC);

COMMENT ON TABLE b3_cash_dividend IS
    'Full published history of B3 cash distributions per company tradingName and share class (GetListedCashDividends), fields verbatim. No ISIN is published; vw_b3_cash_dividend_isin resolves it against the tape with evidence. Supersedes the ~12-month cash window in b3_corporate_event for total-return use.';

-- vw_b3_cash_dividend_isin (the ISIN resolved against the tape, with its
-- evidence) is created by migration 51 and deliberately not here: it reads
-- cia_ticker, which only migration 25 creates, so on a fresh database this
-- file runs before that table exists.

-- Per-issuer proof that the corporate-event sweep covered a code (migration
-- 53, #413). Written only for a code whose supplement came back and whose
-- events were stored in the same run; api.quote_history serves a
-- price-adjusted close only for proven codes.
CREATE TABLE IF NOT EXISTS b3_corporate_event_sweep (
    issuing_company TEXT        NOT NULL,
    n_events        INT         NOT NULL,
    proven_at       TIMESTAMPTZ NOT NULL,
    run_id          TEXT,
    CONSTRAINT uq_b3_corporate_event_sweep UNIQUE (issuing_company)
);

COMMENT ON TABLE b3_corporate_event_sweep IS
    'One row per B3 issuing code whose listed-company supplement (its full published corporate-event history) came back and was stored by the corporate-event sweep; proven_at is the latest such run. A code with no row is unproven, and api.quote_history serves its price-adjusted close as NULL with a reason.';

-- Daily levels of B3-published indices (migration 55, #412): IBOV from
-- 1968-01-02, as published. divisor_step marks the first session after B3
-- re-scaled the series; the level is not adjusted. Served by api.index_history.
CREATE TABLE IF NOT EXISTS b3_index_level (
    index_code   TEXT        NOT NULL,
    trade_date   DATE        NOT NULL,
    level        NUMERIC(24, 6) NOT NULL CHECK (level > 0),
    divisor_step BOOLEAN     NOT NULL DEFAULT FALSE,
    source       TEXT        NOT NULL DEFAULT 'b3_index_statistics',
    fetched_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_b3_index_level UNIQUE (index_code, trade_date)
);

COMMENT ON TABLE b3_index_level IS
    'Daily levels of B3-published indices (IBOV from 1968-01-02), as published by B3''s index statistics proxy, one row per index and session. divisor_step marks the first session after B3 re-scaled the series: the level is not adjusted, so a ratio across a step is not a return. Served by api.index_history.';

-- B3's consolidated trade file, segment FORWARD (migration 57): the fixed
-- income ETFs COTAHIST does not carry (IMAB11, B5P211, LFTS11, ...). No
-- opening price in the source; ref_price is not a trade.
CREATE TABLE IF NOT EXISTS b3_trade_consolidated (
    trade_date       DATE        NOT NULL,
    ticker           TEXT        NOT NULL,
    isin             TEXT,
    segment          TEXT        NOT NULL,
    min_price        NUMERIC(20, 8) CHECK (min_price > 0),
    max_price        NUMERIC(20, 8) CHECK (max_price > 0),
    avg_price        NUMERIC(20, 8) CHECK (avg_price > 0),
    last_price       NUMERIC(20, 8) CHECK (last_price > 0),
    oscillation_pct  NUMERIC(20, 8),
    adjusted_qty     NUMERIC(24, 8),
    adjusted_qty_tax NUMERIC(24, 8),
    ref_price        NUMERIC(20, 8),
    trade_count      BIGINT      CHECK (trade_count >= 0),
    quantity         BIGINT      CHECK (quantity >= 0),
    notional_brl     NUMERIC(24, 2) CHECK (notional_brl >= 0),
    file_status      TEXT        NOT NULL,
    source           TEXT        NOT NULL DEFAULT 'b3_trade_consolidated_file',
    fetched_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_b3_trade_consolidated UNIQUE (ticker, trade_date)
);

CREATE INDEX IF NOT EXISTS ix_b3_trade_consolidated_date
    ON b3_trade_consolidated (trade_date);

COMMENT ON TABLE b3_trade_consolidated IS
    'B3 TradeInformationConsolidatedFile rows for segment FORWARD (fixed income ETFs, which COTAHIST does not carry), one row per ticker and session, as published. No opening price exists in the source. ref_price is a reference, not a trade. notional_brl is this file''s volume and differs from COTAHIST''s VOLTOT for the same session.';

-- ---------------------------------------------------------------------------
-- B3 instrument typing v3 (migration 27): index/right/bonus split out of the
-- residual bucket; fund subtype falls back to the ISIN's own classified
-- sessions so an ETF survives a board-code change.
-- ---------------------------------------------------------------------------
-- Per-ISIN subtype, learned from the sessions where CODBDI is decisive.
--
-- WITH NO DATA is load-bearing. CREATE MATERIALIZED VIEW ... AS SELECT
-- (implicit WITH DATA) inserts the composite type into pg_type and holds
-- that insert uncommitted for the whole b3_cotahist scan. A concurrent
-- schema apply does not see the uncommitted relation, tries to CREATE the
-- same name, and waits on pg_type_typname_nsp_index until lock_timeout —
-- Daily CVM Ingest #184 (run 33180429771) failed three times at this
-- statement with exactly that error. CREATE WITH NO DATA commits the type
-- in milliseconds; population is the REFRESH below (empty only) or the
-- 06:12 UTC pg_cron CONCURRENTLY job. Do not fold the SELECT back into
-- CREATE. Migration 27 keeps the original WITH DATA text (historical
-- migrations are not edited); apply-time rewrite in guard_noop_ddl.py
-- adds WITH NO DATA there too.
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_b3_isin_subtype AS
SELECT
    t.isin,
    -- Modal subtype: an ISIN whose board codes disagree across its history
    -- takes the one it printed under most often, and ties break
    -- deterministically by name so the view is stable between refreshes.
    (ARRAY_AGG(t.subtype ORDER BY t.n DESC, t.subtype))[1] AS subtype,
    SUM(t.n)                                               AS classified_sessions
FROM (
    SELECT
        q.isin,
        CASE
            WHEN q.codbdi IN ('05', '12') THEN 'fii'
            WHEN q.codbdi = '13'          THEN 'fiagro'
            WHEN q.codbdi = '14'          THEN
                CASE WHEN UPPER(COALESCE(q.especi, '')) LIKE 'FIDC%'
                     THEN 'fidc' ELSE 'etf' END
        END        AS subtype,
        COUNT(*)   AS n
    FROM public.b3_cotahist q
    WHERE q.tpmerc IN ('010', '020', '021')
      AND q.isin IS NOT NULL
      AND q.codbdi IN ('05', '12', '13', '14')
      AND (UPPER(COALESCE(q.especi, '')) LIKE 'CI%'
        OR UPPER(COALESCE(q.especi, '')) LIKE 'FIDC%')
    GROUP BY 1, 2
) t
WHERE t.subtype IS NOT NULL
GROUP BY t.isin
WITH NO DATA;

-- UNIQUE so the LEFT JOIN below cannot multiply rows of the tape, and so the
-- refresh can run CONCURRENTLY without blocking readers.
CREATE UNIQUE INDEX IF NOT EXISTS uq_b3_isin_subtype ON mv_b3_isin_subtype (isin);

-- First populate is a SEPARATE statement from CREATE so the composite type
-- is already committed before we scan b3_cotahist. Skip when already
-- populated (daily replay). Do not SELECT from the matview to decide —
-- an unpopulated MV (WITH NO DATA, not yet REFRESH-ed) raises
-- "has not been populated" (SQL compile on this PR). relispopulated is
-- the catalog flag. Non-concurrent: CONCURRENTLY cannot run inside a
-- DO block. Subsequent refreshes are pg_cron CONCURRENTLY
-- (08_cron_schedules.sql).
DO $silo_refresh_mv_b3_isin_subtype$
BEGIN
  IF EXISTS (
    SELECT 1
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relname = 'mv_b3_isin_subtype'
      AND c.relkind = 'm'
      AND NOT c.relispopulated
  ) THEN
    REFRESH MATERIALIZED VIEW public.mv_b3_isin_subtype;
  END IF;
END
$silo_refresh_mv_b3_isin_subtype$;

COMMENT ON MATERIALIZED VIEW mv_b3_isin_subtype IS
    'ISIN -> fund subtype (etf/fii/fiagro/fidc), learned only from sessions whose CODBDI is decisive. Lets an instrument keep its identity across sessions where B3 printed it under a different board code (measured: BOVA11/BOVV11/IVVB11 under codbdi 02 from 2019-08-19 to 2019-12-30).';

CREATE OR REPLACE VIEW vw_b3_instrument_typed AS
SELECT
    q.*,
    CASE
        WHEN q.tpmerc = '070' THEN 'option_call'
        WHEN q.tpmerc = '080' THEN 'option_put'
        WHEN q.tpmerc = '012' THEN 'option_exercise_call'
        WHEN q.tpmerc = '013' THEN 'option_exercise_put'
        WHEN q.tpmerc = '017' THEN 'auction'
        WHEN q.tpmerc = '030' THEN 'forward'
        WHEN q.tpmerc IN ('010', '020', '021') THEN
            CASE
                WHEN UPPER(COALESCE(q.especi, '')) LIKE 'DR%'  THEN 'bdr'
                WHEN UPPER(COALESCE(q.especi, '')) LIKE 'UNT%' THEN 'unit'
                WHEN UPPER(COALESCE(q.especi, '')) LIKE 'CI%'
                  OR UPPER(COALESCE(q.especi, '')) LIKE 'FIDC%' THEN 'fund_quota'
                WHEN UPPER(COALESCE(q.especi, '')) LIKE 'ON%'
                  OR UPPER(COALESCE(q.especi, '')) LIKE 'PN%'  THEN 'equity'
                -- New in v3, each from a published ESPECI prefix that was
                -- previously falling into the residual bucket.
                -- 'index' also requires the ISIN's IND instrument segment, so a
                -- ticker merely starting with IBO cannot become an index.
                WHEN UPPER(COALESCE(q.especi, '')) LIKE 'IBO%'
                 AND COALESCE(q.isin, '') LIKE 'BR____IND%'   THEN 'index'
                WHEN UPPER(COALESCE(q.especi, '')) LIKE 'DIR%' THEN 'right'
                WHEN UPPER(COALESCE(q.especi, '')) LIKE 'BNS%' THEN 'bonus'
                -- Residual, and now genuinely residual: whatever ESPECI B3
                -- prints that none of the above names.
                ELSE 'cash_security'
            END
        ELSE 'other'
    END AS instrument_type,
    CASE
        WHEN q.tpmerc IN ('010', '020', '021')
         AND (UPPER(COALESCE(q.especi, '')) LIKE 'CI%'
           OR UPPER(COALESCE(q.especi, '')) LIKE 'FIDC%') THEN
            COALESCE(
                CASE
                    WHEN q.codbdi IN ('05', '12') THEN 'fii'
                    WHEN q.codbdi = '13' THEN 'fiagro'
                    WHEN q.codbdi = '14' THEN
                        CASE WHEN UPPER(COALESCE(q.especi, '')) LIKE 'FIDC%'
                             THEN 'fidc' ELSE 'etf' END
                    ELSE NULL
                END,
                -- Same ISIN, same instrument: recover the subtype from the
                -- sessions where the board code was decisive.
                m.subtype
            )
        ELSE NULL
    END AS instrument_subtype,
    CASE
        WHEN q.tpmerc IN ('010', '020', '021')
         AND (UPPER(COALESCE(q.especi, '')) LIKE 'ON%'
           OR UPPER(COALESCE(q.especi, '')) LIKE 'PN%')
         AND SPLIT_PART(BTRIM(COALESCE(q.especi, '')), ' ', 1)
             IN ('ON', 'PN', 'PNA', 'PNB', 'PNC', 'PND', 'UNT')
        THEN SPLIT_PART(BTRIM(COALESCE(q.especi, '')), ' ', 1)
        ELSE NULL
    END AS share_class,
    CASE
        WHEN BTRIM(COALESCE(SUBSTR(q.especi, 9, 2), '')) IN ('NM','N1','N2','MA','M2','MB')
        THEN BTRIM(SUBSTR(q.especi, 9, 2))
        ELSE NULL
    END AS governance_segment
FROM public.b3_cotahist q
LEFT JOIN mv_b3_isin_subtype m ON m.isin = q.isin;

COMMENT ON VIEW vw_b3_instrument_typed IS
    'B3 COTAHIST rows classified from PUBLISHED fields only (TPMERC, ESPECI, CODBDI, ISIN). v3: index/right/bonus split out of the residual cash_security bucket, and fund subtype falls back to the ISIN''s own classified sessions so an ETF stays an ETF across a board-code change.';

-- ---------------------------------------------------------------------------
-- mv_b3_monthly_activity — monthly COTAHIST aggregates (migration 30)
--
-- Exists so the dashboard stops aggregating the full 2019-2026 tape on every
-- build. Five sources did; on 2026-08-28 that ran the production build past
-- Vercel's 45-minute ceiling and the site did not rebuild. The same scans held
-- AccessShareLock long enough to kill two schema applies the same day.
--
-- GROUPING SETS because COUNT(DISTINCT ...) does not re-aggregate; `grain` is
-- an explicit label because a NULL subtype means "rolled up" on one row and
-- "this instrument has no subtype" on another. Declared AFTER
-- vw_b3_instrument_typed's final definition below, so it is created here only
-- once that view exists — see the ordering note in migration 30.
-- ---------------------------------------------------------------------------
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_b3_monthly_activity AS
WITH src AS (
    SELECT
        date_trunc('month', v.trade_date)::date AS period,
        v.trade_date,
        v.codneg,
        v.tpmerc,
        v.instrument_type,
        v.instrument_subtype,
        v.volume,
        v.preco_fechamento,
        CASE
            WHEN v.tpmerc IN ('010', '020', '021') THEN 'cash'
            WHEN v.tpmerc IN ('070', '080')        THEN 'option'
            WHEN v.tpmerc IN ('012', '013')        THEN 'option_exercise'
            WHEN v.tpmerc = '030'                  THEN 'forward'
            WHEN v.tpmerc = '017'                  THEN 'auction'
            ELSE 'other'
        END AS market_segment
    FROM vw_b3_instrument_typed v
)
SELECT
    CASE
        WHEN GROUPING(s.instrument_subtype) = 0 THEN 'subtype'
        WHEN GROUPING(s.instrument_type)    = 0 THEN 'type'
        WHEN GROUPING(s.tpmerc)             = 0 THEN 'tpmerc'
        ELSE                                         'segment'
    END                                                              AS grain,
    s.period,
    s.market_segment,
    s.tpmerc,
    s.instrument_type,
    s.instrument_subtype,
    SUM(s.volume)                                                    AS volume,
    COUNT(DISTINCT s.codneg)                                         AS n_tickers,
    COUNT(DISTINCT s.trade_date)                                     AS n_sessions,
    percentile_cont(0.5) WITHIN GROUP (ORDER BY s.preco_fechamento)  AS median_close
FROM src s
GROUP BY GROUPING SETS (
    -- monthly volume by board code, and the option call/put split
    (s.period, s.market_segment, s.tpmerc),
    -- distinct series across a whole segment: a call and a put are different
    -- codneg, but that is a fact about B3's naming, not something to lean on
    (s.period, s.market_segment),
    -- volume and ticker counts per instrument type (cash boards)
    (s.period, s.market_segment, s.tpmerc, s.instrument_type),
    -- ETF/FII splits and the ETF median close
    (s.period, s.market_segment, s.tpmerc, s.instrument_type, s.instrument_subtype)
)
WITH NO DATA;

-- REFRESH ... CONCURRENTLY (pg_cron, 08_cron_schedules.sql) requires a unique
-- index. NULLS NOT DISTINCT: the rolled-up grains carry NULLs in the columns
-- they roll up, and without it those rows would not be unique to the index.
CREATE UNIQUE INDEX IF NOT EXISTS uq_b3_monthly_activity
    ON mv_b3_monthly_activity (grain, period, market_segment, tpmerc,
                               instrument_type, instrument_subtype)
    NULLS NOT DISTINCT;

CREATE INDEX IF NOT EXISTS idx_b3_monthly_activity_grain
    ON mv_b3_monthly_activity (grain, period);

DO $silo_refresh_mv_b3_monthly_activity$
BEGIN
  IF EXISTS (
    SELECT 1
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relname = 'mv_b3_monthly_activity'
      AND c.relkind = 'm'
      AND NOT c.relispopulated
  ) THEN
    REFRESH MATERIALIZED VIEW mv_b3_monthly_activity;
  END IF;
END
$silo_refresh_mv_b3_monthly_activity$;

COMMENT ON MATERIALIZED VIEW mv_b3_monthly_activity IS
  'Monthly COTAHIST aggregates at four grains (see the grain column). Exists so the dashboard stops scanning the full tape on every build — that cost a production deploy on 2026-08-28. Refreshed daily by pg_cron; filter on grain, never on NULL.';

-- ===========================================================================
-- ---------------------------------------------------------------------------
-- B3 securities lending (BTC/BTB) and investor-type participation.
--
-- WHY THESE TABLES EXIST AS A RATCHET
-- -----------------------------------
-- B3 publishes all of this free, with no auth, through the BDI export API
-- (see src/fetchers/b3_bdi_fetcher.py for the verified contract) — but it
-- retains only a ~21-BUSINESS-DAY ROLLING WINDOW. Verified 2026-09-16:
-- 2026-08-17 returns data, 2026-08-14 returns "Nenhum resultado", and a
-- request spanning 2024-01-02..2026-09-10 comes back HTTP 200 with 5.2 MB
-- containing exactly 18 sessions. There is no archive: the legacy
-- requestname API still serves >1 year but knows none of these tables, and
-- the pesquisapregao bulletin archive returns empty zips.
--
-- So unlike every CVM table in this schema, a gap here is PERMANENT. A missed
-- cron run is not "re-run the backfill", it is a hole in the series forever.
-- That is why run_backfill offers no lending option and why
-- scripts/check_staleness.py must escalate a gap in these tables harder than
-- a gap in a CVM one.
-- ---------------------------------------------------------------------------

-- Open short interest per ticker. Source table: BTBLendingOpenPosition.
--
-- THE 'Total' TRAP. For every (date, ticker, tipo) B3 publishes the per-market
-- rows AND a Mercado = 'Total' row that is exactly their sum — 1036 of 1036
-- groups on 2026-09-10 carried one. SUM(saldo_brl) over this table is
-- therefore 2x the real short balance. Every published row is kept (integrity
-- rule 3: we do not drop what the source published), and `is_total` marks
-- B3's own aggregate so a consumer cannot double-count by accident. Read the
-- is_total rows, or the others, never both.
CREATE TABLE IF NOT EXISTS b3_lending_open_position (
    id                BIGSERIAL PRIMARY KEY,
    trade_date        DATE         NOT NULL,
    -- "Código IF" — the B3 ticker (PETR4). Joins b3_cotahist.codneg.
    codneg            TEXT         NOT NULL,
    isin              TEXT,
    empresa           TEXT,
    -- "Tipo de empréstimo" is B3's specification code for the security
    -- (ON, ON NM, PN N2, DRE, CI ...), not a kind of loan. Part of the key
    -- because one ticker can carry more than one.
    tipo_emprestimo   TEXT         NOT NULL,
    -- Registro | Neg. Eletrônica D+0 | Neg. Eletrônica D+1 | ETF Renda Fixa | Total
    mercado           TEXT         NOT NULL,
    is_total          BOOLEAN      NOT NULL DEFAULT FALSE,
    -- Shares on loan and their market value. NUMERIC(28,4) rather than an
    -- integer: B3 publishes integers today, and a scale of 0 would silently
    -- ROUND a fractional quantity if that ever changed.
    saldo_quantidade  NUMERIC(28, 4),
    preco_medio       NUMERIC(20, 6),
    saldo_brl         NUMERIC(28, 2),
    source            TEXT         NOT NULL DEFAULT 'b3_bdi',
    raw               JSONB        NOT NULL,
    fetched_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_b3_lending_open_position
        UNIQUE (trade_date, codneg, tipo_emprestimo, mercado)
);

CREATE INDEX IF NOT EXISTS idx_b3_lending_open_position_codneg
    ON b3_lending_open_position (codneg, trade_date DESC);
-- api.coverage() probes MAX(trade_date) over the whole table (migration 47).
CREATE INDEX IF NOT EXISTS idx_b3_lending_open_position_date
    ON b3_lending_open_position (trade_date DESC);
-- The analytical layer only ever reads B3's own aggregate, and it reads it
-- one session at a time.
CREATE INDEX IF NOT EXISTS idx_b3_lending_open_position_total
    ON b3_lending_open_position (trade_date DESC, codneg)
    WHERE is_total;

COMMENT ON TABLE b3_lending_open_position IS
    'Open securities-lending positions per ticker (B3 BTBLendingOpenPosition), i.e. the short balance. B3 retains ~21 business days, so this table can only ever be as deep as the daily job has been running — there is no backfill. Mercado = ''Total'' rows are B3''s own sum of the other markets: filter on is_total or you will double-count.';

-- Lending rates per ticker. Source table: BTBLoanBalance.
--
-- Rates are annualized percentage points as published (0.15 = 0,15% a.a.),
-- the same convention as anbima_class_monthly.rentabilidade_pct. The doador
-- (lender) and tomador (borrower) trios are distinguished by the export's
-- band row, never by column order — see src/parsers/b3_bdi.py.
CREATE TABLE IF NOT EXISTS b3_lending_rate (
    id                 BIGSERIAL    PRIMARY KEY,
    trade_date         DATE         NOT NULL,
    codneg             TEXT         NOT NULL,
    isin               TEXT,
    empresa            TEXT,
    mercado            TEXT         NOT NULL,
    num_contratos      INTEGER,
    quantidade         NUMERIC(28, 4),
    valor_brl          NUMERIC(28, 2),
    taxa_doador_min    NUMERIC(12, 4),
    taxa_doador_media  NUMERIC(12, 4),
    taxa_doador_max    NUMERIC(12, 4),
    taxa_tomador_min   NUMERIC(12, 4),
    taxa_tomador_media NUMERIC(12, 4),
    taxa_tomador_max   NUMERIC(12, 4),
    source             TEXT         NOT NULL DEFAULT 'b3_bdi',
    raw                JSONB        NOT NULL,
    fetched_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_b3_lending_rate UNIQUE (trade_date, codneg, mercado)
);

CREATE INDEX IF NOT EXISTS idx_b3_lending_rate_codneg
    ON b3_lending_rate (codneg, trade_date DESC);
CREATE INDEX IF NOT EXISTS idx_b3_lending_rate_date
    ON b3_lending_rate (trade_date DESC);

COMMENT ON TABLE b3_lending_rate IS
    'Registered securities-lending contracts and their annualized rates per ticker (B3 BTBLoanBalance). taxa_* are percentage points as published; media is B3''s trade-count-weighted average for the session. Same ~21-business-day retention as b3_lending_open_position.';

-- Daily investor-type participation. Source table: SharesInvesVolum.
--
-- MONTH-TO-DATE, T+2. Each export is cumulative from the first of the month
-- to the caption date, and the caption runs two sessions behind the request
-- (a 2026-09-10 request is captioned 08/09/2026). reference_date is the
-- CAPTION date — keying on the request date would file two different
-- snapshots on one day and manufacture a flow out of nothing.
--
-- Daily net flow is therefore a DERIVED first difference of consecutive
-- snapshots within a month (fact_investor_flow_daily), not a stored column.
--
-- Values are R$ thousands exactly as B3 publishes them; the column name says
-- so rather than rescaling into a unit the source never used.
CREATE TABLE IF NOT EXISTS b3_investor_participation (
    id                       BIGSERIAL    PRIMARY KEY,
    reference_date           DATE         NOT NULL,
    -- Institucionais | Instituições Financeiras | Investidor Estrangeiro |
    -- Investidores Individuais | Outros — B3's labels, stored as published.
    investor_type            TEXT         NOT NULL,
    compras_brl_mil          NUMERIC(28, 2),
    compras_participacao_pct NUMERIC(12, 4),
    vendas_brl_mil           NUMERIC(28, 2),
    vendas_participacao_pct  NUMERIC(12, 4),
    source                   TEXT         NOT NULL DEFAULT 'b3_bdi',
    raw                      JSONB        NOT NULL,
    fetched_at               TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_b3_investor_participation UNIQUE (reference_date, investor_type)
);

CREATE INDEX IF NOT EXISTS idx_b3_investor_participation_date
    ON b3_investor_participation (reference_date DESC);

COMMENT ON TABLE b3_investor_participation IS
    'Month-to-date buy/sell volume by investor type (B3 SharesInvesVolum), R$ thousands as published, dated by the export''s own "até o dia" caption (B3 publishes with a T+2 lag). Cumulative within a month and resets on the 1st — take first differences via fact_investor_flow_daily, never subtract across a month boundary.';

-- Previous-month investor participation by market. Source: SharesInvesVolumMonthly.
-- Only the latest month is ever available (past dates return "Nenhum
-- resultado"), so this table is also forward-only.
CREATE TABLE IF NOT EXISTS b3_investor_participation_monthly (
    id                BIGSERIAL    PRIMARY KEY,
    reference_month   DATE         NOT NULL,   -- first day of the month
    investor_type     TEXT         NOT NULL,
    -- À vista | A termo | Opções | Exercícios de opções | Blocos | Total geral
    market            TEXT         NOT NULL,
    valor_brl         NUMERIC(28, 2),
    participacao_pct  NUMERIC(12, 4),
    source            TEXT         NOT NULL DEFAULT 'b3_bdi',
    raw               JSONB        NOT NULL,
    fetched_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_b3_investor_participation_monthly
        UNIQUE (reference_month, investor_type, market)
);

COMMENT ON TABLE b3_investor_participation_monthly IS
    'Previous-month buy+sell volume by investor type and market segment (B3 SharesInvesVolumMonthly), R$ as published. Only the most recent month is retrievable, so history accrues one month per run.';

-- Index constituents with B3's free-float-adjusted share count and sector.
-- Source: sistemaswebb3-listados indexProxy GetPortfolioDay.
--
-- theoricalQty is the FREE FLOAT (the index's float-adjusted share count),
-- not shares outstanding — which is why dim_ticker_float prefers it and
-- records float_basis when it has to fall back.
CREATE TABLE IF NOT EXISTS b3_index_portfolio (
    id               BIGSERIAL    PRIMARY KEY,
    reference_date   DATE         NOT NULL,
    index_code       TEXT         NOT NULL,     -- IBOV, IBRA, SMLL, IBXX
    codneg           TEXT         NOT NULL,
    asset_name       TEXT,
    especificacao    TEXT,
    -- B3's own sector label ("Bens Indls / Mat Transporte"), returned only
    -- when the request asks for segment "2".
    b3_sector        TEXT,
    participacao_pct NUMERIC(12, 6),
    theoretical_qty  NUMERIC(28, 4),
    source           TEXT         NOT NULL DEFAULT 'b3_bdi',
    raw              JSONB        NOT NULL,
    fetched_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_b3_index_portfolio UNIQUE (reference_date, index_code, codneg)
);

CREATE INDEX IF NOT EXISTS idx_b3_index_portfolio_codneg
    ON b3_index_portfolio (codneg, reference_date DESC);

COMMENT ON TABLE b3_index_portfolio IS
    'B3 index theoretical portfolios: free-float-adjusted share count (theoretical_qty) and B3 sector per constituent. The only free, B3-published free float available; covers index members only (IBOV 76, IBRA ~148), which is why dim_ticker_float falls back to shares outstanding for the tail and labels which basis it used.';

-- Cash-market instrument registry. Source: InstrumentsEquities, filtered to
-- Mercado = 'EQUITY-CASH' (the raw export is ~110k rows/day, ~95% of them
-- option series that have no business here).
--
-- capital_social is the share count for that instrument class — the
-- denominator dim_ticker_float uses when a ticker is in no B3 index.
CREATE TABLE IF NOT EXISTS b3_instrument_registry (
    id               BIGSERIAL    PRIMARY KEY,
    reference_date   DATE         NOT NULL,
    instrumento      TEXT         NOT NULL,     -- the ticker (PETR4)
    ativo            TEXT,                      -- the issuer stem (PETR)
    descricao        TEXT,
    segmento         TEXT,
    mercado          TEXT,
    categoria        TEXT,                      -- SHARES | UNIT | BDR | ETF ...
    isin             TEXT,
    nome_instituicao TEXT,
    capital_social   NUMERIC(28, 4),
    nivel_governanca TEXT,                      -- NIVEL 1 | NIVEL 2 | NOVO MERCADO ...
    source           TEXT         NOT NULL DEFAULT 'b3_bdi',
    raw              JSONB        NOT NULL,
    fetched_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_b3_instrument_registry UNIQUE (reference_date, instrumento)
);

CREATE INDEX IF NOT EXISTS idx_b3_instrument_registry_instrumento
    ON b3_instrument_registry (instrumento, reference_date DESC);
CREATE INDEX IF NOT EXISTS idx_b3_instrument_registry_isin
    ON b3_instrument_registry (isin, reference_date DESC);

COMMENT ON TABLE b3_instrument_registry IS
    'B3 cash-market instrument registry (InstrumentsEquities, Mercado = EQUITY-CASH): ISIN, category, governance level and capital_social (shares outstanding for that class). Sourced daily; the option series in the raw export are not stored.';

-- ===========================================================================
-- ---------------------------------------------------------------------------
-- B3 securities-lending trades, one row per individual trade (BTBTrade).
--
-- The other lending tables say how much is on loan and at what rate.
-- This one says WHO traded it: every trade carries the brokerage on each leg.
--
-- READ THIS BEFORE INFERRING ANYTHING DIRECTIONAL
-- -----------------------------------------------
-- `doador` and `tomador` are BROKERAGES, not beneficial owners. Verified on
-- 2026-09-10: the whole session names only 33 distinct participants, and
-- 32,197 of 43,165 trades (74.6%) carry the SAME code on both legs — the
-- broker intermediating its own clients' book. So "XP borrowed 2m shares"
-- means XP's clients were net borrowers through XP, not that XP is short.
-- Anything published off this table has to say so, which is why
-- fact_lending_participant_daily carries `internal_trades` beside the totals
-- rather than quietly netting them away.
--
-- SIZE AND WHY IT IS PARTITIONED
-- ------------------------------
-- ~43k rows per session, ~5.9 MB of CSV — roughly 10M rows a year, an order
-- of magnitude more than every other table in migration 39 combined. Ranged
-- by trade_date like b3_cotahist so a year can be detached or vacuumed on its
-- own. Partitions run to 2029; beyond that rows land in `_future` and the
-- yearly rollover in docs/reference/DATABASE_MAINTENANCE.md §6 applies to this table
-- too.
--
-- Same ~21-business-day retention and the same ratchet as migration 39: a
-- session not captured is gone. Worse here, because there is no aggregate to
-- fall back on — b3_lending_rate keeps the session's average rate, but the
-- individual trades behind it exist nowhere else.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS b3_lending_trade (
    id                BIGSERIAL,
    trade_date        DATE         NOT NULL,
    -- "Número do negócio". Unique within a session (verified: 0 duplicates in
    -- 43,165 rows), so it keys the row with its date. B3 publishes it with
    -- thousand separators ("113.392.202"); stored as the integer it is.
    numero_negocio    BIGINT       NOT NULL,
    codneg            TEXT         NOT NULL,
    quantidade        NUMERIC(28, 4),
    -- Annualized, in percentage points as published (40,00% -> 40.00), the
    -- same convention as b3_lending_rate.taxa_*.
    taxa_pct          NUMERIC(12, 4),
    -- Balcão | Eletrônico D+1 | Eletrônico D0. NOTE these labels differ from
    -- b3_lending_open_position.mercado ("Registro", "Neg. Eletrônica D+1"):
    -- B3 names the same venues differently across its own exports, so do not
    -- join the two on this column.
    mercado           TEXT,
    -- Wall clock as published. B3 names no timezone on this export, so the
    -- date and time stay separate rather than being fused into a timestamptz
    -- whose offset we would have had to invent.
    hora              TEXT,
    acao_atualizacao  TEXT,        -- "Novo (0)"; the field exists for amendments
    tipo_sessao       TEXT,        -- "Regular (1)"
    doador_codigo     TEXT,        -- lender leg: B3 participant code
    doador_nome       TEXT,
    tomador_codigo    TEXT,        -- borrower leg
    tomador_nome      TEXT,
    source            TEXT         NOT NULL DEFAULT 'b3_bdi',
    -- NO `raw` COLUMN, deliberately. Most landing tables here keep one because
    -- their CSV has dozens of columns and the field map selects a subset, so
    -- raw is where the rest survives. This export publishes exactly 13 columns
    -- and all 13 are typed above, making raw a re-encoding of the same values:
    -- measured at 324 of 506 bytes per row, 64% of the heap, ~4 GB a year for
    -- no information. cvm_fidc_cedente, cvm_fidc_sacado, bacen_sgs and four
    -- others omit it on the same grounds.
    --
    -- What raw would otherwise have caught — B3 adding a column — is caught
    -- instead by the parser, which logs every unmapped header label loudly
    -- rather than dropping it silently. Detection without the storage.
    fetched_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_b3_lending_trade UNIQUE (trade_date, numero_negocio)
) PARTITION BY RANGE (trade_date);

-- This table can only ever hold what the daily job has captured, and capture
-- starts the day it is deployed — so there is no history before 2026. The
-- MINVALUE partition exists anyway: a backfilled or mis-dated row must land
-- somewhere rather than abort the insert.
CREATE TABLE IF NOT EXISTS b3_lending_trade_pre2026 PARTITION OF b3_lending_trade
    FOR VALUES FROM (MINVALUE) TO ('2026-01-01');
CREATE TABLE IF NOT EXISTS b3_lending_trade_2026 PARTITION OF b3_lending_trade
    FOR VALUES FROM ('2026-01-01') TO ('2027-01-01');
CREATE TABLE IF NOT EXISTS b3_lending_trade_2027 PARTITION OF b3_lending_trade
    FOR VALUES FROM ('2027-01-01') TO ('2028-01-01');
CREATE TABLE IF NOT EXISTS b3_lending_trade_2028 PARTITION OF b3_lending_trade
    FOR VALUES FROM ('2028-01-01') TO ('2029-01-01');
CREATE TABLE IF NOT EXISTS b3_lending_trade_2029 PARTITION OF b3_lending_trade
    FOR VALUES FROM ('2029-01-01') TO ('2030-01-01');
CREATE TABLE IF NOT EXISTS b3_lending_trade_future PARTITION OF b3_lending_trade
    FOR VALUES FROM ('2030-01-01') TO (MAXVALUE);

CREATE INDEX IF NOT EXISTS idx_b3_lending_trade_codneg
    ON b3_lending_trade (codneg, trade_date DESC);
CREATE INDEX IF NOT EXISTS idx_b3_lending_trade_date
    ON b3_lending_trade (trade_date DESC);
-- The question this table exists to answer: what did one broker do.
CREATE INDEX IF NOT EXISTS idx_b3_lending_trade_tomador
    ON b3_lending_trade (tomador_codigo, trade_date DESC);
CREATE INDEX IF NOT EXISTS idx_b3_lending_trade_doador
    ON b3_lending_trade (doador_codigo, trade_date DESC);

COMMENT ON TABLE b3_lending_trade IS
    'Individual B3 securities-lending trades (BTBTrade): ticker, quantity, annualized rate, venue, time, and the brokerage on each leg. doador/tomador are BROKERS intermediating, not beneficial owners — ~75% of trades carry the same code on both legs. ~43k rows/session; same ~21-business-day source retention as the rest of the lending group, and no aggregate preserves the individual trades, so an uncaptured session is unrecoverable.';

-- ---------------------------------------------------------------------------
-- DI1 futures, B3 reference curves, global market series (migration 48).
-- Sources, coverage and point-in-time rules: docs/reference/research/dustin_br_data_sources.md.
--   b3_futures_settlement  B3 Price Report, (session, outright futures ticker);
--                          DI1 price columns are RATES, settlement_price the PU.
--   b3_reference_rate      B3 TaxaSwap, (session, curve, calendar days); PRE and DOC.
--   mkt_series             Treasury par yields, Cboe VIX, EIA Brent; long.
-- Not served through schema api.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS b3_futures_settlement (
    id                            BIGSERIAL    PRIMARY KEY,
    trade_date                    DATE         NOT NULL,
    ticker                        TEXT         NOT NULL,
    instrument_id                 BIGINT,
    trades                        INT,
    contracts                     BIGINT,
    notional_brl                  NUMERIC,
    open_interest                 BIGINT,
    open_px                       NUMERIC,
    low_px                        NUMERIC,
    high_px                       NUMERIC,
    avg_px                        NUMERIC,
    close_px                      NUMERIC,
    best_bid                      NUMERIC,
    best_ask                      NUMERIC,
    settlement_price              NUMERIC      NOT NULL CHECK (settlement_price > 0),
    settlement_rate               NUMERIC,
    settlement_status             TEXT,
    prev_settlement_price         NUMERIC,
    prev_settlement_rate          NUMERIC,
    prev_settlement_status        TEXT,
    variation_points              NUMERIC,
    settlement_value_per_contract NUMERIC,
    report_created_at             TIMESTAMP,
    raw                           JSONB        NOT NULL,
    fetched_at                    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_b3_futures_settlement UNIQUE (trade_date, ticker)
);
CREATE INDEX IF NOT EXISTS idx_b3_futures_settlement_ticker_date
    ON b3_futures_settlement (ticker, trade_date DESC);

CREATE TABLE IF NOT EXISTS b3_reference_rate (
    id             BIGSERIAL    PRIMARY KEY,
    trade_date     DATE         NOT NULL,
    curve          TEXT         NOT NULL,
    curve_desc     TEXT,
    calendar_days  INT          NOT NULL CHECK (calendar_days > 0),
    business_days  INT          NOT NULL CHECK (business_days >= 0),
    rate           NUMERIC      NOT NULL,
    vertex_type    CHAR(1)      NOT NULL CHECK (vertex_type IN ('F', 'M')),
    vertex_code    TEXT,
    fetched_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_b3_reference_rate UNIQUE (curve, trade_date, calendar_days)
);
CREATE INDEX IF NOT EXISTS idx_b3_reference_rate_date
    ON b3_reference_rate (trade_date DESC);

CREATE TABLE IF NOT EXISTS mkt_series (
    id                BIGSERIAL    PRIMARY KEY,
    source            TEXT         NOT NULL,
    series_id         TEXT         NOT NULL,
    observation_date  DATE         NOT NULL,
    value             NUMERIC      NOT NULL,
    unit              TEXT         NOT NULL,
    first_seen_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_mkt_series UNIQUE (source, series_id, observation_date)
);
CREATE INDEX IF NOT EXISTS idx_mkt_series_series_date
    ON mkt_series (series_id, observation_date DESC);


-- B3 credit retrieval vintages and long observations (migration 74).

CREATE TABLE IF NOT EXISTS b3_credit_capture (
    capture_id      UUID PRIMARY KEY,
    source          TEXT NOT NULL,
    requested_from  DATE NOT NULL,
    requested_to    DATE NOT NULL CHECK (requested_to >= requested_from),
    observed_at     TIMESTAMPTZ NOT NULL,
    source_url      TEXT NOT NULL,
    payload_sha256  TEXT NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    raw_csv         TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('captured', 'incomplete', 'complete')),
    expected_dates  JSONB NOT NULL CHECK (jsonb_typeof(expected_dates) = 'array'),
    delivered_dates JSONB NOT NULL CHECK (jsonb_typeof(delivered_dates) = 'array'),
    missing_dates   JSONB NOT NULL CHECK (jsonb_typeof(missing_dates) = 'array'),
    source_rows     INTEGER NOT NULL CHECK (source_rows >= 0),
    debenture_rows  INTEGER NOT NULL CHECK (debenture_rows >= 0),
    dropped_rows    INTEGER NOT NULL CHECK (dropped_rows >= 0),
    CONSTRAINT ck_credit_capture_complete CHECK (
        status <> 'complete' OR (
            jsonb_array_length(expected_dates) > 0 AND jsonb_array_length(missing_dates) = 0
            AND dropped_rows = 0 AND source_rows > 0
            AND delivered_dates @> expected_dates
        )
    )
);
CREATE INDEX IF NOT EXISTS idx_credit_capture_asof
    ON b3_credit_capture (source, observed_at DESC) WHERE status = 'complete';

CREATE TABLE IF NOT EXISTS fact_credit_market (
    capture_id            UUID NOT NULL REFERENCES b3_credit_capture(capture_id),
    source                TEXT NOT NULL,
    instrument_code       TEXT NOT NULL CHECK (btrim(instrument_code) <> ''),
    trade_date            DATE NOT NULL,
    settlement_date       DATE NOT NULL CHECK (settlement_date >= trade_date),
    trade_classification  TEXT NOT NULL CHECK (btrim(trade_classification) <> ''),
    isin                  TEXT,
    issuer_name           TEXT,
    metric                TEXT NOT NULL,
    unit                  TEXT NOT NULL,
    value                 NUMERIC,
    row_sha256            TEXT NOT NULL CHECK (row_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT uq_fact_credit_market UNIQUE (
        capture_id, instrument_code, trade_date, settlement_date, trade_classification, metric
    )
);
CREATE INDEX IF NOT EXISTS idx_credit_market_instrument_date
    ON fact_credit_market (instrument_code, trade_date DESC, capture_id);

COMMENT ON TABLE b3_credit_capture IS
    'One B3 ConsolidatedRecords retrieval with its full decoded CSV and hash. observed_at is SILO retrieval time, never original publication time. Read complete captures only; choose the latest eligible capture PER TRADE DATE before joining facts, so removed rows do not survive revisions. Captured/incomplete snapshots are diagnostic evidence, never a complete market day.';
COMMENT ON TABLE fact_credit_market IS
    'Long DEB-only observations, keyed by capture plus source instrument/date/settlement/classification/metric. min/avg/max prices, quantity, count and volume are grouping-specific. last_price and reference_price are instrument-wide, repeated across groupings; reference_price may be modeled. No CNPJ, obligor, yield, outstanding or total return is inferred. NULL means unpublished. Private until a reviewed serving contract exists.';

ALTER TABLE b3_credit_capture ENABLE ROW LEVEL SECURITY;
ALTER TABLE fact_credit_market ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON b3_credit_capture, fact_credit_market FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON b3_credit_capture, fact_credit_market FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;


-- RJ cases and links to their documents (migration 75, #845).

CREATE TABLE IF NOT EXISTS rj_case (
    id               BIGSERIAL    PRIMARY KEY,
    numero_processo  TEXT         NOT NULL CHECK (numero_processo ~ '^[0-9]{20}$'),
    source           TEXT         NOT NULL CHECK (btrim(source) <> ''),
    tribunal         TEXT,
    vara             TEXT,
    classe           TEXT,
    devedor_nome     TEXT,
    devedor_cnpj     TEXT         CHECK (devedor_cnpj ~ '^[0-9]{14}$'),
    aj_name          TEXT,
    aj_case_url      TEXT,
    first_seen_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    last_seen_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_rj_case UNIQUE (numero_processo, source)
);
CREATE INDEX IF NOT EXISTS idx_rj_case_last_seen ON rj_case (source, last_seen_at DESC);

CREATE TABLE IF NOT EXISTS rj_document (
    id               BIGSERIAL    PRIMARY KEY,
    numero_processo  TEXT         NOT NULL CHECK (numero_processo ~ '^[0-9]{20}$'),
    url              TEXT         NOT NULL CHECK (url ~ '^https?://'),
    tipo             TEXT         NOT NULL CHECK (tipo IN (
                         'peticao_inicial', 'relacao_credores_devedor', 'relacao_credores_aj',
                         'plano', 'aditivo_plano', 'rma', 'qgc', 'ata_agc', 'edital_agc',
                         'decisao_deferimento', 'sentenca_concessao',
                         'demonstracoes_contabeis', 'termo_compromisso', 'constatacao_previa',
                         'nomeacao_aj', 'sentenca_encerramento', 'outros')),
    titulo           TEXT,
    source           TEXT         NOT NULL CHECK (btrim(source) <> ''),
    found_on         TEXT         NOT NULL,
    data_publicacao  DATE,
    http_status      INT,
    first_seen_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    last_seen_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_rj_document UNIQUE (numero_processo, url)
);
CREATE INDEX IF NOT EXISTS idx_rj_document_first_seen ON rj_document (first_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_rj_document_source ON rj_document (source, last_seen_at DESC);

COMMENT ON TABLE rj_case IS
    'RJ / extrajudicial cases, one row per (CNJ process number, source), as the source prints them. devedor_cnpj only when printed, never inferred. first_seen_at is set once; last_seen_at is the newest run that listed the case. Landing table, no client grant (#845).';
COMMENT ON TABLE rj_document IS
    'Links to RJ case documents found on a fetched case page that shows the process number. Links only, never files. tipo is a title rule; titulo is as published; found_on is the page the link was read from. first_seen_at on the run day = a new document. Landing table, no client grant (#845).';

ALTER TABLE rj_case ENABLE ROW LEVEL SECURITY;
ALTER TABLE rj_document ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON rj_case, rj_document FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON rj_case, rj_document FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- Conditional download validators (#874; migration 79)
CREATE TABLE IF NOT EXISTS cvm_source_validator (
    id             BIGSERIAL    PRIMARY KEY,
    entity         TEXT         NOT NULL,
    doc_type       TEXT         NOT NULL,
    period_year    INT          NOT NULL DEFAULT 0,   -- 0 = the slice has no period
    period_month   INT          NOT NULL DEFAULT 0,
    url            TEXT         NOT NULL CHECK (url ~ '^https?://'),
    etag           TEXT,
    last_modified  TEXT,                              -- the header as the server sent it
    content_length BIGINT,
    parser_version TEXT,
    verified_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_source_validator UNIQUE (entity, doc_type, period_year, period_month, url),
    CONSTRAINT ck_cvm_source_validator_header CHECK (etag IS NOT NULL OR last_modified IS NOT NULL)
);

COMMENT ON TABLE cvm_source_validator IS
    'ETag / Last-Modified of the CVM file a slice last loaded ok with rows (#874). The daily run sends them as If-None-Match / If-Modified-Since and logs a 304 as skipped (error_msg starts with unchanged:). Written only after an ok slice; ignored after CVM_CONDITIONAL_MAX_AGE_DAYS or a parser_version change. Landing table, no client grant.';

ALTER TABLE cvm_source_validator ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_source_validator FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cvm_source_validator FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- ANBIMA public debenture pages (#1006; migration 80). Private: no serving grant.

CREATE TABLE IF NOT EXISTS anbima_debenture_capture (
    capture_id     UUID NOT NULL,
    codigo         TEXT NOT NULL CHECK (btrim(codigo) <> ''),
    page           TEXT NOT NULL CHECK (page IN ('caracteristicas', 'agenda', 'precos')),
    observed_at    TIMESTAMPTZ NOT NULL,
    source_url     TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('parsed', 'no_data', 'not_published', 'fetch_error', 'parse_error')),
    rows_parsed    INTEGER NOT NULL DEFAULT 0 CHECK (rows_parsed >= 0),
    payload_sha256 TEXT CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    raw_text       TEXT,
    error          TEXT,
    compact_prices BOOLEAN NOT NULL DEFAULT false,
    CONSTRAINT uq_anbima_debenture_capture UNIQUE (capture_id, codigo, page),
    CONSTRAINT ck_anbima_debenture_capture_evidence CHECK (
        (status IN ('parsed', 'no_data', 'not_published') AND payload_sha256 IS NOT NULL AND error IS NULL)
        OR (status = 'parse_error' AND raw_text IS NOT NULL AND error IS NOT NULL)
        OR (status = 'fetch_error' AND error IS NOT NULL)
    )
);
CREATE TABLE IF NOT EXISTS anbima_debenture (
    codigo                   TEXT NOT NULL CHECK (btrim(codigo) <> ''),
    isin                     TEXT,
    serie                    TEXT,
    emissao                  TEXT,
    emissor                  TEXT NOT NULL,
    emissor_cnpj             TEXT NOT NULL CHECK (emissor_cnpj ~ '^\d{14}$'),
    setor                    TEXT,
    remuneracao              TEXT NOT NULL,
    indexador                TEXT,
    forma_remuneracao        TEXT CHECK (forma_remuneracao IN ('spread', 'percentual', 'prefixado')),
    taxa_remuneracao_pct     NUMERIC,
    data_emissao             DATE NOT NULL,
    data_vencimento          DATE NOT NULL,
    data_inicio_rentabilidade DATE,
    proxima_repactuacao      DATE,
    expressao_papel          TEXT,
    quantidade_serie_emissao NUMERIC,
    volume_serie_emissao_brl NUMERIC,
    vne_brl                  NUMERIC,
    vna_brl                  NUMERIC,
    quantidade_mercado_b3    NUMERIC,
    estoque_mercado_b3_brl   NUMERIC,
    volume_emissao_brl       NUMERIC,
    quantidade_emissao       NUMERIC,
    resgate_antecipado       BOOLEAN,
    lei_12431                BOOLEAN,
    lei_12431_artigo         TEXT,
    coordenador_lider        TEXT,
    coordenador_lider_cnpj   TEXT,
    agente_fiduciario        TEXT,
    agente_fiduciario_cnpj   TEXT,
    banco_mandatario         TEXT,
    banco_mandatario_cnpj    TEXT,
    garantia                 TEXT,
    capture_id               UUID NOT NULL,
    observed_at              TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_anbima_debenture UNIQUE (codigo)
);
CREATE INDEX IF NOT EXISTS idx_anbima_debenture_isin ON anbima_debenture (isin);
CREATE TABLE IF NOT EXISTS anbima_debenture_event (
    codigo              TEXT NOT NULL CHECK (btrim(codigo) <> ''),
    data_evento         DATE NOT NULL,
    evento              TEXT NOT NULL CHECK (btrim(evento) <> ''),
    data_liquidacao     DATE,
    percentual_taxa_pct NUMERIC NOT NULL,
    valor_pago_brl      NUMERIC,
    status              TEXT,
    capture_id          UUID NOT NULL,
    observed_at         TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_anbima_debenture_event UNIQUE (codigo, data_evento, evento, percentual_taxa_pct)
);
CREATE TABLE IF NOT EXISTS anbima_debenture_indicative (
    codigo              TEXT NOT NULL CHECK (btrim(codigo) <> ''),
    data_referencia     DATE NOT NULL,
    intervalo_min_pct   NUMERIC,
    intervalo_max_pct   NUMERIC,
    taxa_compra_pct     NUMERIC,
    taxa_venda_pct      NUMERIC,
    taxa_indicativa_pct NUMERIC,
    desvio_padrao       NUMERIC,
    duration_du         NUMERIC,
    pct_pu_par          NUMERIC,
    pu_indicativo_brl   NUMERIC,
    pct_reune           NUMERIC,
    referencia_ntnb     DATE,
    capture_id          UUID NOT NULL,
    observed_at         TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_anbima_debenture_indicative UNIQUE (codigo, data_referencia)
);
CREATE INDEX IF NOT EXISTS idx_anbima_debenture_indicative_date
    ON anbima_debenture_indicative (data_referencia DESC);
COMMENT ON TABLE anbima_debenture_capture IS
    'One ANBIMA public debenture page read per run (capture_id = cvm_ingest_log run_id). raw_text is kept only for parse_error. not_published: the agenda tab of a rendered asset says the page does not exist, so no event row is written (not the same as no_data, a published empty agenda). observed_at is SILO retrieval time.';
COMMENT ON TABLE anbima_debenture IS
    'Latest characteristics of each debenture as ANBIMA publishes them (data.anbima.com.br/debentures/<codigo>/caracteristicas). remuneracao is the published text; indexador, forma_remuneracao and taxa_remuneracao_pct are split from it and NULL when the text is not recognised. Private: no serving grant.';
COMMENT ON TABLE anbima_debenture_event IS
    'Event agenda (interest, amortisation, maturity) as published, keyed on (codigo, data_evento, evento, percentual_taxa_pct): two events on one date and name with different rates are two rows. A later capture updates a row with the same key; an event ANBIMA drops, or whose rate it changes, keeps its old row and capture_id, so read the rows of the latest capture per codigo. Private.';
COMMENT ON TABLE anbima_debenture_indicative IS
    'ANBIMA indicative prices for the last 5 sessions, as published, captured forward only. taxa_indicativa_pct is an ANBIMA model value, not a trade; for percentual (% DI) bonds every rate is a percent of DI. Private.';
ALTER TABLE anbima_debenture_capture ENABLE ROW LEVEL SECURITY;
ALTER TABLE anbima_debenture ENABLE ROW LEVEL SECURITY;
ALTER TABLE anbima_debenture_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE anbima_debenture_indicative ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON anbima_debenture_capture, anbima_debenture, anbima_debenture_event,
    anbima_debenture_indicative FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON anbima_debenture_capture, anbima_debenture, '
                           'anbima_debenture_event, anbima_debenture_indicative FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- CVM public offerings (#1005; migration 81). Landing tables, no client grant.

CREATE TABLE IF NOT EXISTS cvm_oferta_distrib_160 (
    numero_requerimento    TEXT NOT NULL CHECK (btrim(numero_requerimento) <> ''),
    rito_requerimento      TEXT,
    numero_processo        TEXT,
    data_requerimento      DATE,
    data_registro          DATE,
    data_encerramento      DATE,
    status_requerimento    TEXT,
    valor_mobiliario       TEXT,
    tipo_requerimento      TEXT,
    cnpj_emissor           TEXT NOT NULL CHECK (cnpj_emissor ~ '^\d{14}$'),
    nome_emissor           TEXT,
    cnpj_lider             TEXT,
    nome_lider             TEXT,
    tipo_oferta            TEXT,
    emissao                TEXT,
    qtde_total_registrada  NUMERIC,
    valor_total_registrado NUMERIC,
    oferta_inicial         TEXT,
    publico_alvo           TEXT,
    titulo_incentivado     TEXT,
    titulo_sustentavel     TEXT,
    regime_distribuicao    TEXT,
    mercado_negociacao     TEXT,
    tipo_lastro            TEXT,
    regime_fiduciario      TEXT,
    tipo_societario        TEXT,
    agente_fiduciario      TEXT,
    data_deliberacao       DATE,
    source_file            TEXT NOT NULL,
    raw                    JSONB,
    ingested_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_oferta_distrib_160 UNIQUE (numero_requerimento)
);
CREATE INDEX IF NOT EXISTS idx_cvm_oferta_160_emissor
    ON cvm_oferta_distrib_160 (cnpj_emissor, emissao);
CREATE TABLE IF NOT EXISTS cvm_oferta_distrib_400 (
    numero_registro_oferta   TEXT NOT NULL CHECK (btrim(numero_registro_oferta) <> ''),
    serie                    TEXT NOT NULL CHECK (btrim(serie) <> ''),
    tipo_oferta              TEXT,
    tipo_componente          TEXT,
    numero_processo          TEXT,
    tipo_ativo               TEXT NOT NULL,
    rito_oferta              TEXT NOT NULL,
    modalidade_registro      TEXT,
    cnpj_emissor             TEXT CHECK (cnpj_emissor ~ '^\d{14}$'),
    nome_emissor             TEXT,
    cnpj_lider               TEXT,
    nome_lider               TEXT,
    data_protocolo           DATE,
    data_registro_oferta     DATE,
    data_inicio_oferta       DATE,
    data_encerramento_oferta DATE,
    emissao                  TEXT,
    classe_ativo             TEXT,
    especie_ativo            TEXT,
    forma_ativo              TEXT,
    data_emissao             DATE,
    data_vencimento          DATE,
    quantidade_total         NUMERIC,
    preco_unitario           NUMERIC,
    valor_total              NUMERIC,
    oferta_incentivo_fiscal  TEXT,
    atualizacao_monetaria    TEXT,
    juros                    TEXT,
    tipo_societario_emissor  TEXT,
    ultimo_comunicado        TEXT,
    data_comunicado          DATE,
    source_file              TEXT NOT NULL,
    raw                      JSONB,
    ingested_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_oferta_distrib_400 UNIQUE (numero_registro_oferta, serie)
);
CREATE INDEX IF NOT EXISTS idx_cvm_oferta_400_emissor
    ON cvm_oferta_distrib_400 (cnpj_emissor, emissao);
COMMENT ON TABLE cvm_oferta_distrib_160 IS
    'Every Resolução CVM 160 offering (2023 on, all security types), one row per Numero_Requerimento, as filed in oferta_resolucao_160.csv. No ISIN, series or remuneration. Landing table, no client grant.';
COMMENT ON TABLE cvm_oferta_distrib_400 IS
    'Registered ICVM 400 debenture offerings from the legacy oferta_distribuicao.csv, one row per (Numero_Registro_Oferta, Serie). ICVM 476 offerings have no natural key and are not loaded; a repeated key is dropped. cnpj_emissor is NULL when CVM published none (mostly before 2005). Landing table, no client grant.';
ALTER TABLE cvm_oferta_distrib_160 ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_oferta_distrib_400 ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_oferta_distrib_160, cvm_oferta_distrib_400 FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cvm_oferta_distrib_160, cvm_oferta_distrib_400 FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- ANBIMA public CRI and CRA pages (#1014; migration 82). Private: no serving grant.

CREATE TABLE IF NOT EXISTS anbima_cri_cra_capture (
    capture_id     UUID NOT NULL,
    codigo         TEXT NOT NULL CHECK (btrim(codigo) <> ''),
    page           TEXT NOT NULL CHECK (page IN ('caracteristicas', 'agenda', 'precos')),
    observed_at    TIMESTAMPTZ NOT NULL,
    source_url     TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('parsed', 'no_data', 'not_published', 'fetch_error', 'parse_error')),
    rows_parsed    INTEGER NOT NULL DEFAULT 0 CHECK (rows_parsed >= 0),
    payload_sha256 TEXT CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    raw_text       TEXT,
    error          TEXT,
    CONSTRAINT uq_anbima_cri_cra_capture UNIQUE (capture_id, codigo, page),
    CONSTRAINT ck_anbima_cri_cra_capture_evidence CHECK (
        (status IN ('parsed', 'no_data', 'not_published') AND payload_sha256 IS NOT NULL AND error IS NULL)
        OR (status = 'parse_error' AND raw_text IS NOT NULL AND error IS NOT NULL)
        OR (status = 'fetch_error' AND error IS NOT NULL)
    )
);
CREATE TABLE IF NOT EXISTS anbima_cri_cra (
    codigo                    TEXT NOT NULL CHECK (btrim(codigo) <> ''),
    tipo                      TEXT NOT NULL CHECK (tipo IN ('CRI', 'CRA')),
    isin                      TEXT,
    serie                     TEXT,
    emissao                   TEXT,
    devedor                   TEXT,
    cedente                   TEXT,
    securitizadora            TEXT NOT NULL,
    securitizadora_cnpj       TEXT NOT NULL CHECK (securitizadora_cnpj ~ '^\d{14}$'),
    remuneracao               TEXT NOT NULL,
    indexador                 TEXT,
    forma_remuneracao         TEXT CHECK (forma_remuneracao IN ('spread', 'percentual', 'prefixado')),
    taxa_remuneracao_pct      NUMERIC,
    data_emissao              DATE NOT NULL,
    data_vencimento           DATE NOT NULL,
    data_inicio_rentabilidade DATE,
    expressao_papel           TEXT,
    quantidade_serie_emissao  NUMERIC,
    volume_serie_emissao_brl  NUMERIC,
    vne_brl                   NUMERIC,
    vna_brl                   NUMERIC,
    quantidade_emissao        NUMERIC,
    volume_emissao_brl        NUMERIC,
    resgate_antecipado        BOOLEAN,
    classe                    TEXT,
    concentracao              TEXT,
    categoria                 TEXT,
    setor                     TEXT,
    tipo_lastro               TEXT,
    coordenador_lider         TEXT,
    coordenador_lider_cnpj    TEXT,
    agente_fiduciario         TEXT,
    agente_fiduciario_cnpj    TEXT,
    capture_id                UUID NOT NULL,
    observed_at               TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_anbima_cri_cra UNIQUE (codigo)
);
CREATE INDEX IF NOT EXISTS idx_anbima_cri_cra_isin ON anbima_cri_cra (isin);
CREATE TABLE IF NOT EXISTS anbima_cri_cra_event (
    codigo              TEXT NOT NULL CHECK (btrim(codigo) <> ''),
    data_evento         DATE NOT NULL,
    evento              TEXT NOT NULL CHECK (btrim(evento) <> ''),
    data_liquidacao     DATE,
    percentual_taxa_pct NUMERIC NOT NULL,
    valor_pago_brl      NUMERIC,
    status              TEXT,
    capture_id          UUID NOT NULL,
    observed_at         TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_anbima_cri_cra_event UNIQUE (codigo, data_evento, evento, percentual_taxa_pct)
);
CREATE TABLE IF NOT EXISTS anbima_cri_cra_indicative (
    codigo              TEXT NOT NULL CHECK (btrim(codigo) <> ''),
    data_referencia     DATE NOT NULL,
    taxa_compra_pct     NUMERIC,
    taxa_venda_pct      NUMERIC,
    taxa_indicativa_pct NUMERIC,
    desvio_padrao       NUMERIC,
    duration_du         NUMERIC,
    pct_pu_par          NUMERIC,
    pu_indicativo_brl   NUMERIC,
    pct_reune           NUMERIC,
    referencia_ntnb     DATE,
    capture_id          UUID NOT NULL,
    observed_at         TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_anbima_cri_cra_indicative UNIQUE (codigo, data_referencia)
);
CREATE INDEX IF NOT EXISTS idx_anbima_cri_cra_indicative_date
    ON anbima_cri_cra_indicative (data_referencia DESC);
COMMENT ON TABLE anbima_cri_cra_capture IS
    'One ANBIMA public CRI/CRA page read per run (capture_id = cvm_ingest_log run_id). raw_text is kept only for parse_error. not_published: the agenda tab of a rendered asset says the page does not exist, so no event row is written (not the same as no_data, a published empty agenda). observed_at is SILO retrieval time.';
COMMENT ON TABLE anbima_cri_cra IS
    'Latest characteristics of each CRI and CRA as ANBIMA publishes them (data.anbima.com.br/certificado-de-recebiveis/<codigo>/caracteristicas). The issuer is the securitizadora; the devedor has no CNPJ on the page. remuneracao is the published text; indexador, forma_remuneracao and taxa_remuneracao_pct are split from it and NULL when the text is not recognised. Private: no serving grant.';
COMMENT ON TABLE anbima_cri_cra_event IS
    'CRI/CRA event agenda (interest, amortisation, maturity) as published, keyed on (codigo, data_evento, evento, percentual_taxa_pct): two events on one date and name with different rates are two rows. An event ANBIMA drops, or whose rate it changes, keeps its old row and capture_id, so read the rows of the latest capture per codigo. Private.';
COMMENT ON TABLE anbima_cri_cra_indicative IS
    'ANBIMA CRI/CRA indicative prices for the last 5 sessions, as published, captured forward only. taxa_indicativa_pct is an ANBIMA model value, not a trade; for a DI-indexed CRI/CRA it is the spread over DI (or the percent of DI). Private.';
ALTER TABLE anbima_cri_cra_capture ENABLE ROW LEVEL SECURITY;
ALTER TABLE anbima_cri_cra ENABLE ROW LEVEL SECURITY;
ALTER TABLE anbima_cri_cra_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE anbima_cri_cra_indicative ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON anbima_cri_cra_capture, anbima_cri_cra, anbima_cri_cra_event,
    anbima_cri_cra_indicative FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON anbima_cri_cra_capture, anbima_cri_cra, '
                           'anbima_cri_cra_event, anbima_cri_cra_indicative FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- Indicative PU of the 5-session gap, rounded, from each bond page's chart (migration 105, #1386).
-- Never written into the two indicative tables above. Private: no serving grant.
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

-- Implied rates from B3 traded debenture PUs (migration 83, #1007). Private: no serving grant.

CREATE TABLE IF NOT EXISTS anbima_holiday (
    holiday_date DATE        NOT NULL,
    name         TEXT        NOT NULL CHECK (btrim(name) <> ''),
    source_url   TEXT        NOT NULL,
    observed_at  TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_anbima_holiday UNIQUE (holiday_date)
);
CREATE TABLE IF NOT EXISTS b3_credit_implied_rate (
    codigo               TEXT        NOT NULL CHECK (btrim(codigo) <> ''),
    trade_date           DATE        NOT NULL,
    settlement_date      DATE        NOT NULL CHECK (settlement_date >= trade_date),
    trade_classification TEXT        NOT NULL CHECK (btrim(trade_classification) <> ''),
    method_version       TEXT        NOT NULL CHECK (btrim(method_version) <> ''),
    is_calculated        BOOLEAN     NOT NULL DEFAULT TRUE CHECK (is_calculated),
    b3_capture_id        UUID        NOT NULL REFERENCES b3_credit_capture(capture_id),
    pu_brl               NUMERIC     NOT NULL CHECK (pu_brl > 0),
    quantity             NUMERIC,
    volume_brl           NUMERIC,
    trade_count          INTEGER,
    indexador            TEXT        NOT NULL,
    forma_remuneracao    TEXT        NOT NULL,
    contract_rate_pct    NUMERIC     NOT NULL,
    implied_rate_pct     NUMERIC     NOT NULL,
    rate_basis           TEXT        NOT NULL CHECK (rate_basis IN (
        'pre_aa', 'ipca_real_aa', 'di_spread_aa', 'pct_di')),
    flows_used           INTEGER     NOT NULL CHECK (flows_used > 0),
    inputs               JSONB       NOT NULL,
    solver               JSONB       NOT NULL,
    computed_at          TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_b3_credit_implied_rate UNIQUE (
        codigo, trade_date, settlement_date, trade_classification, method_version)
);
CREATE INDEX IF NOT EXISTS idx_b3_credit_implied_rate_date
    ON b3_credit_implied_rate (trade_date DESC, codigo);
COMMENT ON TABLE anbima_holiday IS
    'ANBIMA national holiday list (anbima.com.br/feriados/arqs/feriados_nacionais.xls), one row per date as published. Used only for business-day counts. Private.';
COMMENT ON TABLE b3_credit_implied_rate IS
    'CALCULATED, not observed: the yield that discounts the published agenda of a debenture (anbima_debenture_event) to a B3 traded average PU (fact_credit_market, avg_price), by method_version. rate_basis says what implied_rate_pct is: pre_aa, ipca_real_aa and di_spread_aa are percent a year on 252 business days; pct_di is a percent of DI. inputs and solver hold everything the result used. Compare with anbima_debenture_indicative (an ANBIMA model value). Private: no serving grant until the owner approves.';
ALTER TABLE anbima_holiday ENABLE ROW LEVEL SECURITY;
ALTER TABLE b3_credit_implied_rate ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON anbima_holiday, b3_credit_implied_rate FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON anbima_holiday, b3_credit_implied_rate FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- API v2 tiers and the per-minute rate limit (#1064); in sync with migrations/84_api_v2_tiers.sql.
-- Two private tables behind api.my_tier() and api.rate_hit() (39_api_tiers.sql).
-- api_user_tier: the callers above signed_in, one row per Supabase Auth user. The
-- owner inserts rows by hand (no write path from any API); 'pro' is the only tier.
-- api_rate_counter: one row per bucket and minute. bucket is 'u:<user id>' for a
-- signed-in caller and 'ip:<address>' for an anonymous one. api.rate_hit() deletes
-- rows older than one hour itself, a bounded delete on minute.
-- No grant to anon, authenticated or silo_api: only the SECURITY DEFINER functions
-- read or write them. RLS on with no policy, so the Data API sees nothing either.
-- The foreign key to auth.users is added only where the auth schema exists
-- (Supabase); a plain Postgres (the CI SQL compile) has none and gets the table
-- without it.
CREATE TABLE IF NOT EXISTS api_user_tier (
    user_id    UUID        NOT NULL,
    tier       TEXT        NOT NULL CHECK (tier IN ('pro')),
    granted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    note       TEXT,
    CONSTRAINT uq_api_user_tier UNIQUE (user_id)
);
CREATE TABLE IF NOT EXISTS api_rate_counter (
    bucket TEXT        NOT NULL CHECK (bucket ~ '^(u|ip):' AND length(bucket) <= 80),
    minute TIMESTAMPTZ NOT NULL CHECK (minute = date_trunc('minute', minute)),
    hits   INTEGER     NOT NULL DEFAULT 1 CHECK (hits >= 0),
    CONSTRAINT uq_api_rate_counter UNIQUE (bucket, minute)
);
CREATE INDEX IF NOT EXISTS idx_api_rate_counter_minute ON api_rate_counter (minute);
COMMENT ON TABLE api_user_tier IS
    'API v2 tiers above signed_in (#1064): one row per Supabase Auth user, tier pro only. Rows are inserted by the owner by hand; no API writes here. Read by api.my_tier() (SECURITY DEFINER). Private: no client grant.';
COMMENT ON TABLE api_rate_counter IS
    'API v2 requests per minute (#1064): hits per bucket (u:<user id> signed in, ip:<address> anonymous) and minute, written by api.rate_hit() (SECURITY DEFINER), which deletes rows older than one hour in bounded batches. Private: no client grant.';
DO $fk$
BEGIN
    IF to_regclass('auth.users') IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM pg_constraint
                        WHERE conname = 'fk_api_user_tier_user'
                          AND conrelid = 'public.api_user_tier'::regclass) THEN
        ALTER TABLE api_user_tier
            ADD CONSTRAINT fk_api_user_tier_user
            FOREIGN KEY (user_id) REFERENCES auth.users (id) ON DELETE CASCADE;
    END IF;
END
$fk$;
ALTER TABLE api_user_tier ENABLE ROW LEVEL SECURITY;
ALTER TABLE api_rate_counter ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON api_user_tier, api_rate_counter FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON api_user_tier, api_rate_counter FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- Subscriptions for people; in sync with migrations/90_api_billing.sql.
ALTER TABLE api_user_tier
    ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'manual'
        CHECK (source IN ('manual', 'stripe'));

CREATE TABLE IF NOT EXISTS api_billing_subscription (
    user_id                UUID        NOT NULL,
    stripe_customer_id     TEXT        NOT NULL CHECK (stripe_customer_id ~ '^cus_'),
    stripe_subscription_id TEXT        NOT NULL CHECK (stripe_subscription_id ~ '^sub_'),
    status                 TEXT        NOT NULL,
    current_period_end     TIMESTAMPTZ,
    event_at               TIMESTAMPTZ NOT NULL,
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_api_billing_subscription_sub UNIQUE (stripe_subscription_id)
);
CREATE INDEX IF NOT EXISTS ix_api_billing_subscription_user
    ON api_billing_subscription (user_id);
COMMENT ON TABLE api_billing_subscription IS
    'Stripe subscriptions (migration 90): one row per Stripe subscription (a user may hold several), written only by api.billing_apply() from the silo-billing webhook. Private: no client grant.';

DO $fk$
BEGIN
    IF to_regclass('auth.users') IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM pg_constraint
                        WHERE conname = 'fk_api_billing_subscription_user'
                          AND conrelid = 'public.api_billing_subscription'::regclass) THEN
        ALTER TABLE api_billing_subscription
            ADD CONSTRAINT fk_api_billing_subscription_user
            FOREIGN KEY (user_id) REFERENCES auth.users (id) ON DELETE CASCADE;
    END IF;
END
$fk$;

ALTER TABLE api_billing_subscription ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON api_billing_subscription FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON api_billing_subscription FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- api.coverage()'s company_events dates are two index probes on this index
-- (migration 85, #1100). cia_event is created by migration 04, which runs after
-- this file, so on a fresh database the table does not exist yet here and the
-- migration creates the index.
DO $cia_event_idx$
BEGIN
    IF to_regclass('public.cia_event') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS idx_cia_event_data_entrega
            ON cia_event (data_entrega);
    END IF;
END
$cia_event_idx$;

-- Share counts and the free float of listed companies (#1161), as CVM
-- publishes them. Three CSV members, each read as filed:
--   cia_share_count     ITR / DFP composição do capital (2020 on): issued and
--                       treasury shares, ON / PN / total, per filed period.
--   cia_fre_capital     FRE capital social (2010 on): shares per capital type
--                       (emitido, subscrito, integralizado, autorizado).
--   cia_fre_free_float  FRE distribuição do capital (2010 on): shares in
--                       circulation (free float), ON / PN / total and percent.
-- Every Versao is kept; readers take the newest. Keys come from the source.
CREATE TABLE IF NOT EXISTS cia_share_count (
    id                BIGSERIAL    PRIMARY KEY,
    cnpj_cia          TEXT         NOT NULL,
    doc_type          TEXT         NOT NULL CHECK (doc_type IN ('itr', 'dfp')),
    dt_refer          DATE         NOT NULL,
    versao            INT,
    qt_ordin          NUMERIC(20, 0),
    qt_pref           NUMERIC(20, 0),
    qt_total          NUMERIC(20, 0),
    qt_ordin_tesouro  NUMERIC(20, 0),
    qt_pref_tesouro   NUMERIC(20, 0),
    qt_total_tesouro  NUMERIC(20, 0),
    raw               JSONB        NOT NULL DEFAULT '{}'::jsonb,
    fetched_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cia_share_count UNIQUE NULLS NOT DISTINCT (cnpj_cia, doc_type, dt_refer, versao)
);

CREATE INDEX IF NOT EXISTS idx_cia_share_count_cnpj_date
    ON cia_share_count (cnpj_cia, dt_refer DESC);

COMMENT ON TABLE cia_share_count IS
    'CVM ITR / DFP composição do capital (2020 on): issued (paid-in) and treasury share counts per company, ON / PN / total, per filed period and version, as filed. Served by api.share_counts.';

CREATE TABLE IF NOT EXISTS cia_fre_capital (
    id                   BIGSERIAL    PRIMARY KEY,
    cnpj_cia             TEXT         NOT NULL,
    data_refer           DATE         NOT NULL,
    versao               INT,
    id_documento         TEXT,
    id_capital_social    TEXT,
    tipo_capital         TEXT,
    dt_autorizacao       DATE,
    valor_capital        NUMERIC(28, 2),
    prazo_integralizacao TEXT,
    qt_ordin             NUMERIC(20, 0),
    qt_pref              NUMERIC(20, 0),
    qt_total             NUMERIC(20, 0),
    raw                  JSONB        NOT NULL DEFAULT '{}'::jsonb,
    fetched_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cia_fre_capital UNIQUE NULLS NOT DISTINCT (cnpj_cia, data_refer, versao, id_capital_social)
);

CREATE INDEX IF NOT EXISTS idx_cia_fre_capital_cnpj_date
    ON cia_fre_capital (cnpj_cia, data_refer DESC);

COMMENT ON TABLE cia_fre_capital IS
    'CVM FRE capital social (2010 on): share counts ON / PN / total per capital type (tipo_capital: emitido, subscrito, integralizado, autorizado), per form version, as filed. data_refer is the form''s reference date, not a filing date. Served by api.share_counts.';

CREATE TABLE IF NOT EXISTS cia_fre_free_float (
    id                   BIGSERIAL    PRIMARY KEY,
    cnpj_cia             TEXT         NOT NULL,
    data_refer           DATE         NOT NULL,
    versao               INT,
    id_documento         TEXT,
    n_acionistas_pf      INT,
    n_acionistas_pj      BIGINT,      -- migration 93 (#1292): 2010 FRE rows file values above INT
    n_acionistas_inst    INT,
    qt_ordin_circ        NUMERIC(20, 0),
    pct_ordin_circ       NUMERIC(12, 6),
    qt_pref_circ         NUMERIC(20, 0),
    pct_pref_circ        NUMERIC(12, 6),
    qt_total_circ        NUMERIC(20, 0),
    pct_total_circ       NUMERIC(12, 6),
    dt_ultima_assembleia DATE,
    raw                  JSONB        NOT NULL DEFAULT '{}'::jsonb,
    fetched_at           TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cia_fre_free_float UNIQUE NULLS NOT DISTINCT (cnpj_cia, data_refer, versao)
);

CREATE INDEX IF NOT EXISTS idx_cia_fre_free_float_cnpj_date
    ON cia_fre_free_float (cnpj_cia, data_refer DESC);

COMMENT ON TABLE cia_fre_free_float IS
    'CVM FRE distribuição do capital (2010 on): shares in circulation (the free float: not held by the controller, its related parties, management or treasury), ON / PN / total and percent, with shareholder counts, per form version, as filed. data_refer is the form''s reference date, not a filing date. Served by api.free_float.';
-- CVM FRE other securities: debt issues of listed companies (#1164; migration 86).
-- Landing table, no client grant.

CREATE TABLE IF NOT EXISTS cvm_fre_outro_valor_mobiliario (
    cnpj_cia              TEXT NOT NULL CHECK (cnpj_cia ~ '^\d{14}$'),
    data_refer            DATE NOT NULL,
    versao                INT  NOT NULL,
    id_documento          TEXT NOT NULL,
    row_hash              TEXT NOT NULL,
    nome_companhia        TEXT,
    valor_mobiliario      TEXT,
    identificacao         TEXT,
    data_emissao          DATE,
    data_vencimento       DATE,
    quantidade            NUMERIC,
    valor                 NUMERIC,
    saldo_devedor         NUMERIC,
    restricao_circulacao  BOOLEAN,
    conversibilidade      BOOLEAN,
    resgatavel            BOOLEAN,
    caracteristicas_divida TEXT,
    raw                   JSONB NOT NULL DEFAULT '{}'::jsonb,
    fetched_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_outro_valor_mobiliario
        UNIQUE (cnpj_cia, data_refer, versao, id_documento, row_hash)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_ovm_cnpj
    ON cvm_fre_outro_valor_mobiliario (cnpj_cia, data_refer DESC, versao DESC);
COMMENT ON TABLE cvm_fre_outro_valor_mobiliario IS
    'FRE item "outros valores mobiliários" (fre_cia_aberta_outro_valor_mobiliario_<year>.csv, 2010 on): one row per issue (debentures, commercial notes, CRI, ...) of a listed company, every FRE version, as filed. The file has no unique row key, so row_hash (sha256 of the source row) ends the key. Rate and indexer exist only as free text (caracteristicas_divida); they are not parsed. Landing table, no client grant.';
ALTER TABLE cvm_fre_outro_valor_mobiliario ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fre_outro_valor_mobiliario FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cvm_fre_outro_valor_mobiliario FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- Debenture rate and indexer read from FRE free text (#1212, migration 88).

-- One row per span a language model proposed and the fixed gates of
-- src/parsers/fre_debt_terms.py accepted. The source is the raw row
-- (id_documento, row_hash) of cvm_fre_outro_valor_mobiliario; span_text is the
-- source slice [char_start, char_end) of caracteristicas_divida, never the
-- model's copy. These are model readings of company text, not CVM fields.
CREATE TABLE IF NOT EXISTS cvm_fre_debt_terms_extracted (
    cnpj_cia          TEXT         NOT NULL CHECK (cnpj_cia ~ '^\d{14}$'),
    data_refer        DATE         NOT NULL,
    versao            INT          NOT NULL,
    id_documento      TEXT         NOT NULL,
    row_hash          TEXT         NOT NULL,
    prompt_version    TEXT         NOT NULL,
    extraction_class  TEXT         NOT NULL CHECK (extraction_class IN ('indexador', 'taxa')),
    char_start        INT          NOT NULL CHECK (char_start >= 0),
    char_end          INT          NOT NULL CHECK (char_end > char_start),
    span_text         TEXT         NOT NULL,
    serie             TEXT,
    indexer           TEXT         CHECK (indexer IN ('IPCA', 'DI', 'IGP-M', 'SELIC', 'PRE', 'USD')),
    rate_kind         TEXT         CHECK (rate_kind IN ('spread', 'percent_of_index', 'fixed')),
    rate_value        NUMERIC,
    rate_unit         TEXT         CHECK (rate_unit IN ('a.a.', 'a.m.')),
    conflict          BOOLEAN      NOT NULL DEFAULT FALSE,
    model_id          TEXT         NOT NULL,
    extracted_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_debt_terms_extracted
        UNIQUE (id_documento, row_hash, prompt_version, extraction_class, char_start, char_end)
);

CREATE INDEX IF NOT EXISTS idx_cvm_fre_debt_terms_cnpj
    ON cvm_fre_debt_terms_extracted (cnpj_cia, data_refer DESC, versao DESC);

COMMENT ON TABLE cvm_fre_debt_terms_extracted IS
    'Debenture rate and indexer READ BY A LANGUAGE MODEL from cvm_fre_outro_valor_mobiliario.caracteristicas_divida (#1212), one row per accepted span. Gates (src/parsers/fre_debt_terms.py): grounded span, rate value printed in its span, indexer named in its span, caps/swaps/penalties dropped, two indexers in one series set conflict. rate_kind is the model''s label and is not checked against the text. Null stays null: no row means the text stated nothing the gates accepted. Internal, no client grant.';

-- One row per source row read, also when nothing was accepted, so a rerun skips it.
CREATE TABLE IF NOT EXISTS cvm_fre_debt_terms_run (
    cnpj_cia        TEXT         NOT NULL CHECK (cnpj_cia ~ '^\d{14}$'),
    data_refer      DATE         NOT NULL,
    versao          INT          NOT NULL,
    id_documento    TEXT         NOT NULL,
    row_hash        TEXT         NOT NULL,
    prompt_version  TEXT         NOT NULL,
    model_id        TEXT         NOT NULL,
    proposed        INT          NOT NULL,
    accepted        INT          NOT NULL,
    dropped         JSONB        NOT NULL DEFAULT '{}'::jsonb,
    extracted_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_debt_terms_run UNIQUE (id_documento, row_hash, prompt_version)
);

COMMENT ON TABLE cvm_fre_debt_terms_run IS
    'Which FRE debt rows the rate/indexer extractor read (#1212), with model, prompt version and counts of proposed, accepted and dropped (by reason) spans. Internal, no client grant.';

ALTER TABLE cvm_fre_debt_terms_extracted ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_debt_terms_run ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fre_debt_terms_extracted FROM PUBLIC;
REVOKE ALL ON cvm_fre_debt_terms_run FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cvm_fre_debt_terms_extracted FROM %I', role_name);
            EXECUTE format('REVOKE ALL ON cvm_fre_debt_terms_run FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;


-- Debenture rate and indexer read from IPE escritura PDFs (#1228, migration 91).

-- One row per span a language model proposed in the remuneração / atualização
-- monetária clauses of a debenture escritura (or its amendment) filed on CVM's IPE,
-- and the gates of src/parsers/fre_debt_terms.py accepted. The source is the
-- cia_event filing (protocolo, versao); the text is the PDF's own text layer
-- (no OCR), and span_text is its slice [char_start, char_end), never the model's
-- copy. emissao is the issue number printed in cia_event.assunto, else null.
-- These are model readings of company text, not CVM fields.
CREATE TABLE IF NOT EXISTS cia_escritura_debt_terms_extracted (
    cd_cvm            TEXT         NOT NULL,
    cnpj_cia          TEXT         CHECK (cnpj_cia ~ '^\d{14}$'),
    protocolo         TEXT         NOT NULL,
    versao            INT          NOT NULL,
    emissao           INT          CHECK (emissao > 0),
    prompt_version    TEXT         NOT NULL,
    extraction_class  TEXT         NOT NULL CHECK (extraction_class IN ('indexador', 'taxa')),
    char_start        INT          NOT NULL CHECK (char_start >= 0),
    char_end          INT          NOT NULL CHECK (char_end > char_start),
    span_text         TEXT         NOT NULL,
    serie             TEXT,
    indexer           TEXT         CHECK (indexer IN ('IPCA', 'DI', 'IGP-M', 'SELIC', 'PRE', 'USD')),
    rate_kind         TEXT         CHECK (rate_kind IN ('spread', 'percent_of_index', 'fixed')),
    rate_value        NUMERIC,
    rate_unit         TEXT         CHECK (rate_unit IN ('a.a.', 'a.m.')),
    conflict          BOOLEAN      NOT NULL DEFAULT FALSE,
    model_id          TEXT         NOT NULL,
    extracted_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cia_escritura_debt_terms_extracted
        UNIQUE (protocolo, versao, prompt_version, extraction_class, char_start, char_end)
);

CREATE INDEX IF NOT EXISTS idx_cia_escritura_debt_terms_cnpj
    ON cia_escritura_debt_terms_extracted (cnpj_cia, emissao);

COMMENT ON TABLE cia_escritura_debt_terms_extracted IS
    'Debenture rate and indexer READ BY A LANGUAGE MODEL from the text layer of escritura PDFs filed on IPE (cia_event, category Escrituras e aditamentos de debêntures; #1228), one row per accepted span, keyed on the IPE protocol. Same gates as cvm_fre_debt_terms_extracted (src/parsers/fre_debt_terms.py). char_start/char_end index the text pypdf extracted from the whole PDF (text_sha256 in cia_escritura_debt_terms_run). emissao is the number printed in cia_event.assunto, else null; no link to a series is synthesized. Internal, no client grant.';

-- One row per filing read, also when nothing was accepted or the PDF had no text,
-- so a rerun skips it.
CREATE TABLE IF NOT EXISTS cia_escritura_debt_terms_run (
    cd_cvm          TEXT         NOT NULL,
    cnpj_cia        TEXT         CHECK (cnpj_cia ~ '^\d{14}$'),
    protocolo       TEXT         NOT NULL,
    versao          INT          NOT NULL,
    emissao         INT          CHECK (emissao > 0),
    prompt_version  TEXT         NOT NULL,
    model_id        TEXT         NOT NULL,
    status          TEXT         NOT NULL CHECK (status IN ('read', 'no_text', 'no_clause', 'not_pdf')),
    pages           INT,
    text_chars      INT,
    text_sha256     TEXT,
    clause_chars    INT          NOT NULL DEFAULT 0,
    proposed        INT          NOT NULL DEFAULT 0,
    accepted        INT          NOT NULL DEFAULT 0,
    dropped         JSONB        NOT NULL DEFAULT '{}'::jsonb,
    extracted_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cia_escritura_debt_terms_run UNIQUE (protocolo, versao, prompt_version)
);

COMMENT ON TABLE cia_escritura_debt_terms_run IS
    'Which IPE escritura filings the rate/indexer extractor read (#1228): status read, no_text (PDF without a text layer, skipped, no OCR), no_clause (no remuneração / atualização monetária clause found, no model call) or not_pdf; with model, prompt version, page and character counts, the SHA-256 of the extracted text and counts of proposed, accepted and dropped (by reason) spans. Internal, no client grant.';

ALTER TABLE cia_escritura_debt_terms_extracted ENABLE ROW LEVEL SECURITY;
ALTER TABLE cia_escritura_debt_terms_run ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cia_escritura_debt_terms_extracted FROM PUBLIC;
REVOKE ALL ON cia_escritura_debt_terms_run FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cia_escritura_debt_terms_extracted FROM %I', role_name);
            EXECUTE format('REVOKE ALL ON cia_escritura_debt_terms_run FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- ---------------------------------------------------------------------------
-- Migration 92: legacy FI registry history
-- ---------------------------------------------------------------------------
-- Legacy FI registry history (cad_fi_hist.zip, #1287): one row per published
-- attribute value with its validity dates, so a past month reads the class,
-- declared benchmark (rentab), fees and status as they were then. Values are the
-- published text; fee parsing happens in the reader. dt_fim is NULL while a value
-- is open, and the fee members publish no end date at all. A fund can carry two
-- rows that differ only in dt_fim, so dt_fim is part of the key, and
-- NULLS NOT DISTINCT keeps an open row unique. detail holds the second column of
-- a member (gestor CPF or CNPJ, INF_TAXA_ADM, DS_TAXA_PERFM), so it is text.
CREATE TABLE IF NOT EXISTS cvm_fi_cad_hist (
    id          BIGSERIAL    PRIMARY KEY,
    cnpj        TEXT         NOT NULL CHECK (cnpj ~ '^\d{14}$'),
    dt_reg      DATE,
    attribute   TEXT         NOT NULL CHECK (attribute IN (
                    'classe', 'sit', 'fic', 'exclusivo', 'condom', 'rentab',
                    'publico_alvo', 'denom_social', 'gestor', 'taxa_adm', 'taxa_perfm')),
    value       TEXT,
    detail      TEXT,
    dt_ini      DATE         NOT NULL,
    dt_fim      DATE,
    raw         JSONB,
    fetched_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fi_cad_hist UNIQUE NULLS NOT DISTINCT
        (cnpj, dt_reg, attribute, dt_ini, value, detail, dt_fim)
);
CREATE INDEX IF NOT EXISTS idx_fi_cad_hist_attr_cnpj ON cvm_fi_cad_hist (attribute, cnpj, dt_ini);
COMMENT ON TABLE cvm_fi_cad_hist IS
    'CVM legacy FI registry history (cad_fi_hist.zip): attribute values with validity dates, as published. Internal landing table, no client grant.';
ALTER TABLE cvm_fi_cad_hist ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fi_cad_hist FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cvm_fi_cad_hist FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- ---------------------------------------------------------------------------
-- Migration 94: FI month-end quotas before 2019
-- ---------------------------------------------------------------------------
-- One row per fund and month, 2005 to 2018: the last daily report CVM holds for
-- that fund in that month (dt_comptc_last, as filed, with its quota, net assets,
-- total and holders), plus the month's summed inflows and redemptions over the
-- n_reports daily rows. cvm_fi_diario holds the daily rows from 2019; the owner
-- chose month-end rows only for the earlier years (2026-12-02), because the fund
-- performance method needs monthly returns and daily rows would add about 100M
-- rows. Only reports with a quota above zero count (a zero or missing quota is
-- an empty vehicle, not a price). Nothing is filled: a month without such a
-- report has no row.
CREATE TABLE IF NOT EXISTS cvm_fi_month_end_hist (
    id              BIGSERIAL      PRIMARY KEY,
    cnpj            TEXT           NOT NULL CHECK (cnpj ~ '^\d{14}$'),
    competencia     DATE           NOT NULL CHECK (EXTRACT(DAY FROM competencia) = 1),
    dt_comptc_last  DATE           NOT NULL,
    vl_quota        NUMERIC,
    vl_patrim_liq   NUMERIC,
    vl_total        NUMERIC,
    nr_cotst        INT,
    captc_mes       NUMERIC,
    resg_mes        NUMERIC,
    n_reports       INT            NOT NULL CHECK (n_reports > 0),
    fetched_at      TIMESTAMPTZ    NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fi_month_end_hist UNIQUE (cnpj, competencia),
    CONSTRAINT ck_fi_month_end_hist_same_month
        CHECK (date_trunc('month', dt_comptc_last)::date = competencia)
);
CREATE INDEX IF NOT EXISTS idx_fi_month_end_hist_comp ON cvm_fi_month_end_hist (competencia);
COMMENT ON TABLE cvm_fi_month_end_hist IS
    'CVM FI daily reports 2005-2018 reduced to the last report of each fund-month (as filed) plus the month''s summed flows. Internal landing table, no client grant.';
ALTER TABLE cvm_fi_month_end_hist ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fi_month_end_hist FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cvm_fi_month_end_hist FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- ---------------------------------------------------------------------------
-- Migration 95: fund performance result tables
-- ---------------------------------------------------------------------------
-- Fund performance results (#1286 step 4), written by the monthly job
-- src/fund_performance/job.py (workflow fund_performance.yml). Derived results,
-- not source data (DECISIONS.md): every row carries its run_id, and a run is
-- read only once fund_perf_run.status = 'complete'. A rerun writes a new run_id
-- beside the old one; nothing is overwritten or deleted. Internal tables, no
-- client grant (the v2 API reads them through api.* functions, step 5).
CREATE TABLE IF NOT EXISTS fund_perf_run (
    run_id          UUID         PRIMARY KEY,
    method_version  TEXT         NOT NULL,
    end_month       DATE         NOT NULL CHECK (EXTRACT(DAY FROM end_month) = 1),
    start_month     DATE         NOT NULL CHECK (EXTRACT(DAY FROM start_month) = 1),
    status          TEXT         NOT NULL CHECK (status IN ('running', 'complete')),
    n_classes       INT,
    n_strategies    INT,
    inputs          JSONB        NOT NULL,   -- per input: first and last month read
    notes           TEXT,                    -- e.g. a model skipped for short factors
    computed_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_fund_perf_run_end ON fund_perf_run (end_month DESC, computed_at DESC);

-- Each class (CNPJ) that was ever eligible, and the strategy it pools into.
CREATE TABLE IF NOT EXISTS fund_perf_member (
    run_id          UUID         NOT NULL,
    cnpj            TEXT         NOT NULL CHECK (cnpj ~ '^\d{14}$'),
    strategy_id     TEXT         NOT NULL,
    entry_month     DATE         NOT NULL,
    last_month      DATE         NOT NULL,
    entry_category  TEXT,
    CONSTRAINT uq_fund_perf_member UNIQUE (run_id, cnpj)
);
CREATE INDEX IF NOT EXISTS idx_fund_perf_member_cnpj ON fund_perf_member (cnpj, run_id);

-- One row per strategy and eligible month: pooled return and attributes.
CREATE TABLE IF NOT EXISTS fund_perf_panel (
    run_id              UUID     NOT NULL,
    strategy_id         TEXT     NOT NULL,
    month               DATE     NOT NULL CHECK (EXTRACT(DAY FROM month) = 1),
    ret                 NUMERIC,
    bench_ret           NUMERIC,              -- category benchmark that month
    pl                  NUMERIC,
    prev_pl             NUMERIC,
    pl_real             NUMERIC,
    holders             NUMERIC,
    inflow              NUMERIC,
    outflow             NUMERIC,
    n_members           INT,
    category            TEXT,
    benchmark           TEXT,
    declared_benchmark  TEXT,
    name                TEXT,
    gestor              TEXT,
    taxa_adm            NUMERIC,
    taxa_perfm          NUMERIC,
    class_source        TEXT,
    CONSTRAINT uq_fund_perf_panel UNIQUE (run_id, strategy_id, month)
);

CREATE TABLE IF NOT EXISTS fund_perf_scorecard (
    run_id                     UUID     NOT NULL,
    category                   TEXT     NOT NULL,
    horizon_y                  INT      NOT NULL,
    benchmark_kind             TEXT     NOT NULL CHECK (benchmark_kind IN ('category', 'declared')),
    fee_basis                  TEXT     NOT NULL CHECK (fee_basis IN ('net', 'gross_mgmt_fee')),
    start_month                DATE     NOT NULL,
    end_month                  DATE     NOT NULL,
    n_start                    INT      NOT NULL,
    pct_underperform           NUMERIC,
    survivorship               NUMERIC,
    style_consistency          NUMERIC,
    funds_with_missing_months  INT,
    benchmark                  TEXT,
    benchmark_ann              NUMERIC,
    ew_ann                     NUMERIC,
    aw_ann                     NUMERIC,
    q75                        NUMERIC,
    q50                        NUMERIC,
    q25                        NUMERIC,
    CONSTRAINT uq_fund_perf_scorecard UNIQUE (run_id, category, horizon_y, benchmark_kind, fee_basis)
);

-- Per strategy alive at the run's end month and horizon (years): annualized
-- return over a window with every month present, its category benchmark's,
-- the difference, and the rank inside the category (1 = best of n_ranked).
CREATE TABLE IF NOT EXISTS fund_perf_trailing (
    run_id       UUID     NOT NULL,
    strategy_id  TEXT     NOT NULL,
    horizon_y    INT      NOT NULL,
    category     TEXT,
    benchmark    TEXT,
    ret_ann      NUMERIC,
    bench_ann    NUMERIC,
    excess_ann   NUMERIC,
    rank         INT      NOT NULL,
    n_ranked     INT      NOT NULL,
    CONSTRAINT uq_fund_perf_trailing UNIQUE (run_id, strategy_id, horizon_y)
);

CREATE TABLE IF NOT EXISTS fund_perf_alpha (
    run_id       UUID     NOT NULL,
    strategy_id  TEXT     NOT NULL,
    model        TEXT     NOT NULL,
    category     TEXT     NOT NULL,
    n_months     INT      NOT NULL,
    alpha_m      NUMERIC,
    alpha_ann    NUMERIC,
    t_alpha_nw   NUMERIC,
    p_alpha      NUMERIC,
    r2           NUMERIC,
    bh_skilled   BOOLEAN  NOT NULL,   -- Benjamini-Hochberg at q = 10%, positive alpha
    betas        JSONB    NOT NULL,
    CONSTRAINT uq_fund_perf_alpha UNIQUE (run_id, strategy_id, model)
);

CREATE TABLE IF NOT EXISTS fund_perf_alpha_summary (
    run_id              UUID     NOT NULL,
    category            TEXT     NOT NULL,
    model               TEXT     NOT NULL,
    n_funds             INT      NOT NULL,
    pi0_zero_alpha      NUMERIC,
    pi_plus_skilled     NUMERIC,
    pi_minus_unskilled  NUMERIC,
    fdr_plus            NUMERIC,
    median_alpha_ann    NUMERIC,
    bootstrap           JSONB    NOT NULL,   -- percentile -> actual t, simulated mean t, % sims below
    n_sims              INT      NOT NULL,
    CONSTRAINT uq_fund_perf_alpha_summary UNIQUE (run_id, category, model)
);

DO $grants$
DECLARE t TEXT; role_name TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['fund_perf_run', 'fund_perf_member', 'fund_perf_panel',
                             'fund_perf_scorecard', 'fund_perf_trailing', 'fund_perf_alpha',
                             'fund_perf_alpha_summary'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('REVOKE ALL ON %I FROM PUBLIC', t);
        FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
                EXECUTE format('REVOKE ALL ON %I FROM %I', t, role_name);
            END IF;
        END LOOP;
    END LOOP;
END
$grants$;

-- Judicial watchlist and private enrichment (migration 96).
-- An act returned for a watched process or mentioning a watched corporate
-- identifier. The match is a lead and does not establish a party's role.
CREATE TABLE IF NOT EXISTS public.legal_djen_notice (
    communication_hash TEXT NOT NULL CHECK (communication_hash ~ '^[A-Za-z0-9_-]+$'),
    numero_processo TEXT NOT NULL CHECK (numero_processo ~ '^[0-9]{20}$'),
    tribunal TEXT NOT NULL CHECK (tribunal IN ('TJSP', 'TJRJ', 'TJMG', 'TRF3', 'TRT2')),
    data_disponibilizacao DATE NOT NULL,
    class_code INTEGER NOT NULL CHECK (class_code > 0),
    class_name TEXT NOT NULL CHECK (btrim(class_name) <> ''),
    matched_cnpj TEXT CHECK (matched_cnpj ~ '^[0-9]{14}$'),
    matched_cnpj_root TEXT GENERATED ALWAYS AS (left(matched_cnpj, 8)) STORED,
    source_url TEXT NOT NULL CHECK (source_url ~ '^https://comunicaapi[.]pje[.]jus[.]br/api/v1/comunicacao/'),
    raw JSONB NOT NULL CHECK (jsonb_typeof(raw) = 'object'),
    CONSTRAINT uq_legal_djen_notice UNIQUE NULLS NOT DISTINCT (communication_hash, matched_cnpj)
);
CREATE INDEX IF NOT EXISTS idx_legal_djen_notice_process ON public.legal_djen_notice
    (numero_processo, data_disponibilizacao DESC);
CREATE INDEX IF NOT EXISTS idx_legal_djen_notice_cnpj ON public.legal_djen_notice
    (matched_cnpj, data_disponibilizacao DESC);
CREATE INDEX IF NOT EXISTS idx_legal_djen_notice_root ON public.legal_djen_notice
    (matched_cnpj_root, data_disponibilizacao DESC);

-- DataJud use is authorization-bound. The analytical API never reads this
-- landing table. A case can have several documents, one per origin and degree.
CREATE TABLE IF NOT EXISTS public.legal_process_enriched (
    datajud_id TEXT NOT NULL CHECK (btrim(datajud_id) <> ''),
    numero_processo TEXT NOT NULL CHECK (numero_processo ~ '^[0-9]{20}$'),
    tribunal TEXT NOT NULL CHECK (tribunal IN ('TJSP', 'TJRJ', 'TJMG', 'TRF3', 'TRT2')),
    class_code INTEGER NOT NULL CHECK (class_code > 0),
    class_name TEXT NOT NULL CHECK (btrim(class_name) <> ''),
    filed_at DATE,
    subjects JSONB NOT NULL CHECK (jsonb_typeof(subjects) = 'array'),
    judging_body JSONB NOT NULL CHECK (jsonb_typeof(judging_body) = 'object'),
    movements JSONB NOT NULL CHECK (jsonb_typeof(movements) = 'array'),
    source_url TEXT NOT NULL CHECK (source_url ~ '^https://api-publica[.]datajud[.]cnj[.]jus[.]br/'),
    raw JSONB NOT NULL CHECK (jsonb_typeof(raw) = 'object'),
    CONSTRAINT uq_legal_process_enriched UNIQUE (tribunal, datajud_id)
);
CREATE INDEX IF NOT EXISTS idx_legal_process_enriched_numero ON public.legal_process_enriched
    (numero_processo);

ALTER TABLE public.legal_djen_notice ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.legal_process_enriched ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.legal_djen_notice, public.legal_process_enriched FROM PUBLIC;
DO $grants$
DECLARE
    role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.legal_djen_notice, public.legal_process_enriched FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- Exact corporate and certificate edges, and complete scoped PGFN archive facts.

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
    is_complete BOOLEAN NOT NULL DEFAULT TRUE,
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

CREATE TABLE IF NOT EXISTS public.pgfn_archive_editions (
    system TEXT NOT NULL CHECK (system IN ('fgts', 'sida', 'divida')),
    release_year INTEGER NOT NULL CHECK (release_year >= 2020),
    release_quarter INTEGER NOT NULL CHECK (release_quarter BETWEEN 1 AND 4),
    archive_sha256 TEXT NOT NULL CHECK (archive_sha256 ~ '^[0-9a-f]{64}$'),
    source_url TEXT NOT NULL,
    source_rows BIGINT NOT NULL CHECK (source_rows > 0),
    captured_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_pgfn_archive_editions UNIQUE (system, release_year, release_quarter, archive_sha256)
);

ALTER TABLE public.pgfn_archive_editions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.pgfn_archive_editions FROM PUBLIC, anon, authenticated;

COMMENT ON TABLE public.pgfn_archive_editions IS
    'One record per fully scanned fiscal archive edition, independent of complete watched-root observations.';

ALTER TABLE public.b3_credit_capture
    ADD COLUMN IF NOT EXISTS debenture_gap_dates JSONB
    CONSTRAINT ck_credit_capture_debenture_gap_dates CHECK (
        debenture_gap_dates IS NULL OR (
            status = 'complete' AND jsonb_typeof(debenture_gap_dates) = 'array'
            AND delivered_dates @> debenture_gap_dates
        )
    );

COMMENT ON COLUMN public.b3_credit_capture.debenture_gap_dates IS
    'Delivered ISO dates with no DEB rows in the source publication. An empty array confirms no gap in this capture. NULL means the classification was not recorded or the capture is incomplete.';

-- Migration 102: B3 credit raw files stored once per trade-date piece (#1364).

CREATE TABLE IF NOT EXISTS b3_credit_raw_piece (
    piece_sha256  TEXT NOT NULL CHECK (piece_sha256 ~ '^[0-9a-f]{64}$'),
    byte_length   INTEGER NOT NULL CHECK (byte_length >= 0),
    body          TEXT NOT NULL,
    CONSTRAINT uq_b3_credit_raw_piece UNIQUE (piece_sha256),
    CONSTRAINT ck_b3_credit_raw_piece_hash CHECK (
        encode(sha256(convert_to(body, 'UTF8')), 'hex') = piece_sha256
        AND octet_length(convert_to(body, 'UTF8')) = byte_length
    )
);

-- No foreign key to b3_credit_capture, on purpose: the manifest is written
-- BEFORE its capture row, so a capture row exists only once every piece of its
-- file is listed. A failed run can leave a manifest with no capture; its
-- capture_id is the cvm_ingest_log run_id of that failed run.
CREATE TABLE IF NOT EXISTS b3_credit_capture_piece (
    capture_id    UUID NOT NULL,
    ordinal       INTEGER NOT NULL CHECK (ordinal >= 0),
    piece_sha256  TEXT NOT NULL REFERENCES b3_credit_raw_piece(piece_sha256),
    trade_date    DATE,
    CONSTRAINT uq_b3_credit_capture_piece UNIQUE (capture_id, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_b3_credit_capture_piece_sha
    ON b3_credit_capture_piece (piece_sha256);

ALTER TABLE public.b3_credit_capture ALTER COLUMN raw_csv DROP NOT NULL;
ALTER TABLE public.b3_credit_capture
    ADD COLUMN IF NOT EXISTS raw_pieces INTEGER
    CONSTRAINT ck_credit_capture_raw_storage CHECK (
        (raw_csv IS NOT NULL AND raw_pieces IS NULL)
        OR (raw_csv IS NULL AND raw_pieces IS NOT NULL AND raw_pieces > 0)
    );

-- Every reader of a capture's file reads raw_csv here, never the table: inline
-- for an old capture, rebuilt from its pieces for a new one. A manifest that
-- does not hold every piece yields NULL, never a partial file.
CREATE OR REPLACE VIEW b3_credit_capture_full WITH (security_invoker = true) AS
SELECT c.capture_id, c.source, c.requested_from, c.requested_to, c.observed_at,
       c.source_url, c.payload_sha256,
       COALESCE(c.raw_csv, (
           SELECT CASE WHEN count(*) = c.raw_pieces
                       THEN string_agg(p.body, '' ORDER BY m.ordinal) END
           FROM public.b3_credit_capture_piece m
           JOIN public.b3_credit_raw_piece p USING (piece_sha256)
           WHERE m.capture_id = c.capture_id
       )) AS raw_csv,
       c.status, c.expected_dates, c.delivered_dates, c.missing_dates,
       c.source_rows, c.debenture_rows, c.dropped_rows, c.debenture_gap_dates,
       c.raw_pieces
FROM public.b3_credit_capture c;

COMMENT ON TABLE b3_credit_raw_piece IS
    'Raw B3 ConsolidatedRecords bytes, one row per distinct piece (a run of lines of one trade date, or the header). Keyed by the SHA-256 of its UTF-8 bytes, so a session repeated across captures is stored once and a changed session is stored again.';
COMMENT ON TABLE b3_credit_capture_piece IS
    'The ordered pieces that rebuild one capture''s exact raw file. trade_date is NULL for the header and for lines without a parseable trade date.';
COMMENT ON COLUMN public.b3_credit_capture.raw_csv IS
    'Inline raw file for captures stored before migration 102; NULL when the file is stored as pieces (raw_pieces). Read the file through b3_credit_capture_full.';
COMMENT ON COLUMN public.b3_credit_capture.raw_pieces IS
    'Number of b3_credit_capture_piece rows that rebuild this capture''s raw file; NULL for an inline raw_csv.';
COMMENT ON VIEW b3_credit_capture_full IS
    'b3_credit_capture with raw_csv always holding the full raw file: inline, or rebuilt from its pieces in order. Its SHA-256 equals payload_sha256. NULL raw_csv means the manifest is incomplete.';

ALTER TABLE b3_credit_raw_piece ENABLE ROW LEVEL SECURITY;
ALTER TABLE b3_credit_capture_piece ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON b3_credit_raw_piece, b3_credit_capture_piece, b3_credit_capture_full FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON b3_credit_raw_piece, b3_credit_capture_piece, b3_credit_capture_full FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;


-- Migration 103: B3 credit facts stored once per source row (#1388).
CREATE TABLE IF NOT EXISTS fact_credit_observation (
    source                TEXT NOT NULL,
    instrument_code       TEXT NOT NULL CHECK (btrim(instrument_code) <> ''),
    trade_date            DATE NOT NULL,
    settlement_date       DATE NOT NULL CHECK (settlement_date >= trade_date),
    trade_classification  TEXT NOT NULL CHECK (btrim(trade_classification) <> ''),
    isin                  TEXT,
    issuer_name           TEXT,
    metric                TEXT NOT NULL,
    unit                  TEXT NOT NULL,
    value                 NUMERIC,
    -- The 32 raw bytes of the SHA-256 (migration 106, #1431); readers get hex.
    row_sha256            BYTEA NOT NULL CHECK (octet_length(row_sha256) = 32),
    CONSTRAINT uq_fact_credit_observation UNIQUE (
        instrument_code, trade_date, settlement_date, trade_classification, metric, row_sha256
    )
);
CREATE INDEX IF NOT EXISTS idx_fact_credit_observation_row
    ON fact_credit_observation (row_sha256, trade_date);

-- One row per source row a capture held, never per metric. The capture row is
-- written (status captured) before its facts and links, so the key holds.
CREATE TABLE IF NOT EXISTS b3_credit_capture_row (
    capture_id    UUID NOT NULL REFERENCES b3_credit_capture(capture_id),
    trade_date    DATE NOT NULL,
    row_sha256    BYTEA NOT NULL CHECK (octet_length(row_sha256) = 32),
    CONSTRAINT uq_b3_credit_capture_row UNIQUE (capture_id, trade_date, row_sha256)
);
CREATE INDEX IF NOT EXISTS idx_b3_credit_capture_row_sha
    ON b3_credit_capture_row (row_sha256, trade_date);

-- Migration 106 (#1431): a database built before it holds row_sha256 as hex
-- TEXT; convert it here, before the view below needs bytea. Same block as 106.
-- Guarded per table on the column's type, so a replay changes nothing. The
-- views that read the column block ALTER TYPE: fact_credit_market_full comes
-- back right below, and vw_fre_debt_terms_ticker (analytical, file 46) is
-- recreated here from its own definition, so its readers never miss it.
DO $credit_sha_bytea$
DECLARE
    pending TEXT[];
    t TEXT;
    c RECORD;
    ticker_def TEXT;
    ticker_comment TEXT;
    role_name TEXT;
BEGIN
    SELECT array_agg(a.attrelid::regclass::text) INTO pending
      FROM pg_attribute a
     WHERE a.attrelid IN (to_regclass('public.fact_credit_observation'),
                          to_regclass('public.b3_credit_capture_row'))
       AND a.attname = 'row_sha256' AND NOT a.attisdropped
       AND a.atttypid = 'text'::regtype;
    IF pending IS NULL THEN
        RETURN;
    END IF;
    IF to_regclass('public.vw_fre_debt_terms_ticker') IS NOT NULL THEN
        ticker_def := pg_get_viewdef('public.vw_fre_debt_terms_ticker'::regclass);
        ticker_comment := obj_description('public.vw_fre_debt_terms_ticker'::regclass, 'pg_class');
        DROP VIEW public.vw_fre_debt_terms_ticker;
    END IF;
    DROP VIEW IF EXISTS public.fact_credit_market_full;
    FOREACH t IN ARRAY pending LOOP
        FOR c IN SELECT conname FROM pg_constraint
                  WHERE conrelid = t::regclass AND contype = 'c'
                    AND pg_get_constraintdef(oid) LIKE '%row_sha256%' LOOP
            EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', t, c.conname);
        END LOOP;
        EXECUTE format('ALTER TABLE %s ALTER COLUMN row_sha256 TYPE BYTEA '
                       'USING decode(row_sha256, ''hex'')', t);
        EXECUTE format('ALTER TABLE %s ADD CONSTRAINT %I CHECK (octet_length(row_sha256) = 32)',
                       t, (SELECT relname FROM pg_class WHERE oid = t::regclass) || '_row_sha256_check');
    END LOOP;
    IF ticker_def IS NOT NULL THEN
        EXECUTE 'CREATE VIEW public.vw_fre_debt_terms_ticker AS ' || ticker_def;
        EXECUTE format('COMMENT ON VIEW public.vw_fre_debt_terms_ticker IS %L', ticker_comment);
        REVOKE ALL ON public.vw_fre_debt_terms_ticker FROM PUBLIC;
        FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
                EXECUTE format('REVOKE ALL ON public.vw_fre_debt_terms_ticker FROM %I', role_name);
            END IF;
        END LOOP;
    END IF;
END
$credit_sha_bytea$;

-- Every reader of a capture's facts reads them here, never a table: legacy rows
-- keyed by capture, and the rows each newer capture links to.
CREATE OR REPLACE VIEW fact_credit_market_full WITH (security_invoker = true) AS
SELECT f.capture_id, f.source, f.instrument_code, f.trade_date, f.settlement_date,
       f.trade_classification, f.isin, f.issuer_name, f.metric, f.unit, f.value,
       f.row_sha256
FROM public.fact_credit_market f
UNION ALL
SELECT r.capture_id, o.source, o.instrument_code, o.trade_date, o.settlement_date,
       o.trade_classification, o.isin, o.issuer_name, o.metric, o.unit, o.value,
       encode(o.row_sha256, 'hex') AS row_sha256
FROM public.b3_credit_capture_row r
JOIN public.fact_credit_observation o
  ON o.trade_date = r.trade_date AND o.row_sha256 = r.row_sha256;

COMMENT ON TABLE fact_credit_observation IS
    'Long DEB-only observations stored once per source row: source instrument/date/settlement/classification/metric plus row_sha256, the SHA-256 of the whole source row as 32 bytes (fact_credit_market_full returns it as hex). A capture reaches its rows through b3_credit_capture_row; read both through fact_credit_market_full. A revised row is a new row_sha256 and a new fact. Same metric semantics as fact_credit_market. Private until a reviewed serving contract exists.';
COMMENT ON TABLE b3_credit_capture_row IS
    'The source rows one B3 credit capture held, by trade date and row_sha256. A row absent here was not in that capture, so selecting the latest eligible capture per trade date keeps removed rows removed.';
COMMENT ON VIEW fact_credit_market_full IS
    'Every credit fact by capture, in fact_credit_market''s columns (row_sha256 as hex text in both arms): legacy rows of fact_credit_market and the fact_credit_observation rows each newer capture links to in b3_credit_capture_row. Choose the latest eligible capture per trade date before joining.';

ALTER TABLE fact_credit_observation ENABLE ROW LEVEL SECURITY;
ALTER TABLE b3_credit_capture_row ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON fact_credit_observation, b3_credit_capture_row, fact_credit_market_full FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON fact_credit_observation, b3_credit_capture_row, fact_credit_market_full FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- FNET distributions from the structured notice (migration 107, #1433; parse
-- src/parsers/fnet_distribution.py, queue src/pipeline/fnet_distribution.py).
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

-- BCB IF.data quarterly bank data (migration 108, #1456).
-- bcb_ifdata_institution — IfDataCadastro(AnoMes): the institution register.
--   Grain: (cod_inst, ano_mes). cod_inst is the 8-character code as published.
--   ano_mes is the quarter-end YYYYMM as published (text, never a date).
--   cnpj_instituicao_lider is the 8-digit CNPJ root IF.data gives, never padded
--   to 14 digits and never completed; NULL when IF.data gives none.
CREATE TABLE IF NOT EXISTS bcb_ifdata_institution (
    id                           BIGSERIAL    PRIMARY KEY,
    cod_inst                     TEXT         NOT NULL CHECK (cod_inst ~ '^[A-Z0-9]{8}$'),
    ano_mes                      TEXT         NOT NULL CHECK (ano_mes ~ '^[0-9]{4}(03|06|09|12)$'),
    nome_instituicao             TEXT,
    data_inicio_atividade        INT,
    tcb                          TEXT,
    td                           TEXT,
    tc                           INT,
    segmento_tb                  TEXT,
    atividade                    TEXT,
    uf                           TEXT,
    municipio                    TEXT,
    sr                           TEXT,
    cod_conglomerado_financeiro  TEXT,
    cod_conglomerado_prudencial  TEXT,
    cnpj_instituicao_lider       TEXT         CHECK (cnpj_instituicao_lider ~ '^[0-9]{8}$'),
    situacao                     TEXT,
    fetched_at                   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_bcb_ifdata_institution UNIQUE (cod_inst, ano_mes)
);
-- Repeated register key: every source row, including exact repeats.
-- The scalar fields above carry only information common to the group.
ALTER TABLE public.bcb_ifdata_institution
    ADD COLUMN IF NOT EXISTS source_variants JSONB;

-- bcb_ifdata_account — the labels of each report column, per quarter.
--   Grain: (ano_mes, tipo_instituicao, relatorio, conta, grupo). nome_relatorio,
--   nome_coluna and descricao_coluna as published; the same on every
--   institution's row of a slice (measured on every slice of 2024Q2), so they
--   live here once instead of on ~800k fact rows per quarter. Kept per quarter
--   because a column's label can change between quarters.
CREATE TABLE IF NOT EXISTS bcb_ifdata_account (
    id                 BIGSERIAL    PRIMARY KEY,
    ano_mes            TEXT         NOT NULL CHECK (ano_mes ~ '^[0-9]{4}(03|06|09|12)$'),
    tipo_instituicao   SMALLINT     NOT NULL CHECK (tipo_instituicao BETWEEN 1 AND 4),
    relatorio          TEXT         NOT NULL CHECK (relatorio ~ '^[0-9]{1,2}$'),
    conta              TEXT         NOT NULL,
    grupo              TEXT,
    nome_relatorio     TEXT,
    nome_coluna        TEXT,
    descricao_coluna   TEXT,
    fetched_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_bcb_ifdata_account UNIQUE NULLS NOT DISTINCT
        (ano_mes, tipo_instituicao, relatorio, conta, grupo)
);

-- bcb_ifdata_value — IfDataValores(AnoMes, TipoInstituicao, Relatorio): long fact.
--   Grain: (ano_mes, tipo_instituicao, relatorio, cod_inst, conta, grupo); keys
--   and saldo only, the labels are in bcb_ifdata_account (same key less
--   cod_inst). cod_inst holds institution codes (8 digits) and conglomerate
--   codes ("C" + 7 digits) as published, so there is no foreign key to
--   bcb_ifdata_institution. relatorio is NumeroRelatorio ('1'..'16'). grupo is
--   part of the key because report 2 (Ativo) publishes account 78196 twice per
--   institution, once with no group and once under "Arrendamento Mercantil"
--   (measured 2014Q1 and 2024Q2); NULLS NOT DISTINCT makes the NULL group one
--   key. saldo is NULL when IF.data publishes no value: never 0. No surrogate
--   id and no second index: the key leads with the slice, so its one index also
--   answers "which slices of a quarter are stored".
CREATE TABLE IF NOT EXISTS bcb_ifdata_value (
    ano_mes            TEXT         NOT NULL CHECK (ano_mes ~ '^[0-9]{4}(03|06|09|12)$'),
    tipo_instituicao   SMALLINT     NOT NULL CHECK (tipo_instituicao BETWEEN 1 AND 4),
    relatorio          TEXT         NOT NULL CHECK (relatorio ~ '^[0-9]{1,2}$'),
    cod_inst           TEXT         NOT NULL CHECK (cod_inst ~ '^[A-Z0-9]{8}$'),
    conta              TEXT         NOT NULL,
    grupo              TEXT,
    saldo              NUMERIC,
    CONSTRAINT uq_bcb_ifdata_value UNIQUE NULLS NOT DISTINCT
        (ano_mes, tipo_instituicao, relatorio, cod_inst, conta, grupo)
);

ALTER TABLE bcb_ifdata_institution ENABLE ROW LEVEL SECURITY;
ALTER TABLE bcb_ifdata_value ENABLE ROW LEVEL SECURITY;
ALTER TABLE bcb_ifdata_account ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON bcb_ifdata_institution, bcb_ifdata_value, bcb_ifdata_account FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON bcb_ifdata_institution, bcb_ifdata_value, bcb_ifdata_account FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- ---------------------------------------------------------------------------
-- CVM VLMO insider positions and trades (#1457, migration 109). Filing index
-- and consolidated movements of CIA_ABERTA/DOC/VLMO, 2018 on, as filed.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_vlmo_filing (
    cnpj                  TEXT    NOT NULL CHECK (cnpj ~ '^[0-9]{14}$'),
    data_referencia       DATE    NOT NULL,
    versao                INT     NOT NULL CHECK (versao >= 1),
    nome_companhia        TEXT,
    cd_cvm                TEXT,
    categoria             TEXT,
    tipo                  TEXT,
    data_entrega          DATE,
    tipo_apresentacao     TEXT,
    motivo_reapresentacao TEXT,
    protocolo_entrega     TEXT,
    protocolos_entrega    JSONB,
    link_download         TEXT,
    is_current            BOOLEAN NOT NULL,
    fetched_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_vlmo_filing UNIQUE (cnpj, data_referencia, versao)
);
CREATE INDEX IF NOT EXISTS idx_cvm_vlmo_filing_current
    ON cvm_vlmo_filing (cnpj, data_referencia DESC) WHERE is_current;
COMMENT ON TABLE cvm_vlmo_filing IS
    'CVM VLMO filing index (vlmo_cia_aberta_<year>.csv, 2018 on): one row per monthly insider-holdings filing of a listed company and version, as filed. is_current marks the newest versao of each cnpj and data_referencia; older versions stay. The source repeats a few keys: the last row is kept and every distinct protocol is in protocolos_entrega (a JSON array, source order). No CPF or birth date; a free-text cell holding a CPF-shaped number is stored NULL. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_vlmo_movement (
    cnpj                            TEXT    NOT NULL CHECK (cnpj ~ '^[0-9]{14}$'),
    data_referencia                 DATE    NOT NULL,
    versao                          INT     NOT NULL CHECK (versao >= 1),
    ordinal                         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                  TEXT,
    tipo_empresa                    TEXT,
    empresa                         TEXT,
    tipo_cargo                      TEXT,
    tipo_movimentacao               TEXT,
    descricao_movimentacao          TEXT,
    tipo_operacao                   TEXT,
    tipo_ativo                      TEXT,
    caracteristica_valor_mobiliario TEXT,
    intermediario                   TEXT,
    data_movimentacao               DATE,
    quantidade                      NUMERIC,
    preco_unitario                  NUMERIC,
    volume                          NUMERIC,
    fetched_at                      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_vlmo_movement UNIQUE (cnpj, data_referencia, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_vlmo_movement_ref
    ON cvm_vlmo_movement (data_referencia, cnpj, versao);
COMMENT ON TABLE cvm_vlmo_movement IS
    'CVM VLMO consolidated movements (vlmo_cia_aberta_con_<year>.csv, 2018 on): positions and trades of controllers, directors, board, fiscal council and related people, consolidated by group, every filing version, as filed (quantidade can be negative). The file has no row id: ordinal is the 1-based position of the row within its filing (cnpj, data_referencia, versao) in source order, counted before any dropped row. A re-read filing is replaced whole. Join to cvm_vlmo_filing on (cnpj, data_referencia, versao). Landing table, no client grant.';

ALTER TABLE cvm_vlmo_filing ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_vlmo_movement ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_vlmo_filing, cvm_vlmo_movement FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cvm_vlmo_filing, cvm_vlmo_movement FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- ---------------------------------------------------------------------------
-- CVM FRE governance (#1458, migration 110): shareholder positions, pay per
-- management body, related-party transactions, directors and fiscal council,
-- from the yearly FRE ZIP, 2010 on, as filed. No birth date stored; CPF columns
-- are added by migration 111 (below).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fre_posicao_acionaria (
    cnpj_companhia                    TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                   DATE    NOT NULL,
    versao                            INT     NOT NULL CHECK (versao >= 1),
    id_documento                      BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                    TEXT,
    id_acionista                      BIGINT  NOT NULL CHECK (id_acionista >= 1),
    acionista                         TEXT,
    tipo_pessoa_acionista             TEXT,
    cnpj_acionista                    TEXT    CHECK (cnpj_acionista ~ '^[0-9]{14}$'),
    id_acionista_relacionado          BIGINT,
    acionista_relacionado             TEXT,
    tipo_pessoa_acionista_relacionado TEXT,
    cnpj_acionista_relacionado        TEXT    CHECK (cnpj_acionista_relacionado ~ '^[0-9]{14}$'),
    qt_acao_ordinaria                 NUMERIC,
    pct_acao_ordinaria                NUMERIC,
    qt_acao_preferencial              NUMERIC,
    pct_acao_preferencial             NUMERIC,
    qt_total_acoes                    NUMERIC,
    pct_total_acoes                   NUMERIC,
    nacionalidade                     TEXT,
    sigla_uf                          TEXT,
    residente_exterior                TEXT,
    representante_legal               TEXT,
    tipo_pessoa_representante_legal   TEXT,
    cnpj_representante_legal          TEXT    CHECK (cnpj_representante_legal ~ '^[0-9]{14}$'),
    data_composicao_capital_social    DATE,
    data_ultima_alteracao             DATE,
    acionista_controlador             TEXT,
    participante_acordo_acionistas    TEXT,
    fetched_at                        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_posicao_acionaria UNIQUE (cnpj_companhia, id_documento, versao, id_acionista)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_posicao_acionaria_ref
    ON cvm_fre_posicao_acionaria (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_posicao_acionaria IS
    'CVM FRE posição acionária (fre_cia_aberta_posicao_acionaria_<year>.csv, 2010 on): shareholders of listed companies and their positions, one row per ID_Acionista of a document version, as filed. id_acionista_relacionado points one level up the control chain within the document. cnpj_* holds a legal entity''s CNPJ only (valid check digits); a natural person''s CPF is never stored. The archive keeps the newest version of each document; older versions stay here. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_remuneracao_orgao (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    total_remuneracao            NUMERIC,
    orgao_administracao          TEXT,
    numero_membros               NUMERIC,
    total_remuneracao_orgao      NUMERIC,
    numero_membros_remunerados   NUMERIC,
    salario                      NUMERIC,
    beneficios_diretos_indiretos NUMERIC,
    participacoes_comites        NUMERIC,
    outros_valores_fixos         NUMERIC,
    descricao_outros_fixos       TEXT,
    bonus                        NUMERIC,
    participacao_resultados      NUMERIC,
    participacao_reunioes        NUMERIC,
    outros_valores_variaveis     NUMERIC,
    comissoes                    NUMERIC,
    descricao_outros_variaveis   TEXT,
    pos_emprego                  NUMERIC,
    cessacao_cargo               NUMERIC,
    baseada_acoes                NUMERIC,
    observacao                   TEXT,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_remuneracao_orgao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_remuneracao_orgao_ref
    ON cvm_fre_remuneracao_orgao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_remuneracao_orgao IS
    'CVM FRE remuneração total por órgão (fre_cia_aberta_remuneracao_total_orgao_<year>.csv, 2010 on): pay per management body (board, statutory executives, fiscal council) and fiscal year, as filed; a document carries the last three fiscal years and the current one. total_remuneracao repeats the company total on each row of a year. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_transacao_parte_relacionada (
    cnpj_companhia                       TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                      DATE    NOT NULL,
    versao                               INT     NOT NULL CHECK (versao >= 1),
    id_documento                         BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                              INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                       TEXT,
    parte_relacionada                    TEXT,
    tipo_pessoa                          TEXT,
    cnpj_parte_relacionada               TEXT    CHECK (cnpj_parte_relacionada ~ '^[0-9]{14}$'),
    relacao_emissor                      TEXT,
    data_transacao                       DATE,
    objeto_contrato                      TEXT,
    montante_envolvido                   NUMERIC,
    saldo_existente                      TEXT,
    montante_interesse_parte_relacionada TEXT,
    garantia_seguro                      TEXT,
    duracao_transacao                    TEXT,
    emprestimo_divida                    TEXT,
    rescisao                             TEXT,
    natureza_razao_operacao              TEXT,
    taxa_juros                           TEXT,
    posicao_contratual_emissor           TEXT,
    especificacao_posicao_contratual     TEXT,
    fetched_at                           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_transacao_parte_relacionada UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_transacao_parte_relacionada_ref
    ON cvm_fre_transacao_parte_relacionada (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_transacao_parte_relacionada IS
    'CVM FRE transações com partes relacionadas (fre_cia_aberta_transacao_parte_relacionada_<year>.csv, 2010 on): related-party transactions of listed companies, as filed. montante_envolvido is a number; saldo_existente, montante_interesse_parte_relacionada and taxa_juros are free text in the source and kept as text. cnpj_parte_relacionada holds a legal entity''s CNPJ only; a CPF is never stored. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_administrador (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    orgao_administracao          TEXT,
    nome                         TEXT,
    profissao                    TEXT,
    cargo_eletivo_ocupado        TEXT,
    complemento_cargo            TEXT,
    data_eleicao                 DATE,
    data_posse                   DATE,
    data_inicio_primeiro_mandato DATE,
    prazo_mandato                TEXT,
    eleito_controlador           TEXT,
    outro_cargo_funcao           TEXT,
    experiencia_profissional     TEXT,
    numero_mandatos_consecutivos NUMERIC,
    pct_participacao_reunioes    NUMERIC,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_administrador UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_administrador_ref
    ON cvm_fre_administrador (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_administrador IS
    'CVM FRE administradores e membros do conselho fiscal (fre_cia_aberta_administrador_membro_conselho_fiscal_<year>.csv, 2010 on): directors, board and fiscal council members of listed companies, as filed. The source CPF and birth date are not stored; names are, as filed (public in the FRE). A free-text cell holding a CPF-shaped number is stored NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

ALTER TABLE cvm_fre_posicao_acionaria ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_remuneracao_orgao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_transacao_parte_relacionada ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_administrador ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fre_posicao_acionaria, cvm_fre_remuneracao_orgao,
    cvm_fre_transacao_parte_relacionada, cvm_fre_administrador FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cvm_fre_posicao_acionaria, cvm_fre_remuneracao_orgao, '
                           'cvm_fre_transacao_parte_relacionada, cvm_fre_administrador FROM %I',
                           role_name);
        END IF;
    END LOOP;
END
$grants$;

-- CVM FRE governance CPF columns (#1470, migration 111): a natural person's CPF,
-- by owner decision (2026-12-18). Birth date is not stored.
ALTER TABLE cvm_fre_administrador
    ADD COLUMN IF NOT EXISTS cpf TEXT CHECK (cpf ~ '^[0-9]{11}$');
ALTER TABLE cvm_fre_posicao_acionaria
    ADD COLUMN IF NOT EXISTS cpf_acionista TEXT CHECK (cpf_acionista ~ '^[0-9]{11}$'),
    ADD COLUMN IF NOT EXISTS cpf_acionista_relacionado TEXT CHECK (cpf_acionista_relacionado ~ '^[0-9]{11}$'),
    ADD COLUMN IF NOT EXISTS cpf_representante_legal TEXT CHECK (cpf_representante_legal ~ '^[0-9]{11}$');
ALTER TABLE cvm_fre_transacao_parte_relacionada
    ADD COLUMN IF NOT EXISTS cpf_parte_relacionada TEXT CHECK (cpf_parte_relacionada ~ '^[0-9]{11}$');
COMMENT ON TABLE cvm_fre_posicao_acionaria IS
    'CVM FRE posição acionária (fre_cia_aberta_posicao_acionaria_<year>.csv, 2010 on): shareholders of listed companies and their positions, one row per ID_Acionista of a document version, as filed. id_acionista_relacionado points one level up the control chain within the document. Each CPF_CNPJ cell is split by person type: a PJ''s CNPJ with valid check digits in cnpj_*, a PF''s CPF with 11 digits and valid check digits in cpf_* (owner decision 2026-12-18, #1470); anything else is NULL. The archive keeps the newest version of each document; older versions stay here. Landing table, no client grant.';
COMMENT ON TABLE cvm_fre_transacao_parte_relacionada IS
    'CVM FRE transações com partes relacionadas (fre_cia_aberta_transacao_parte_relacionada_<year>.csv, 2010 on): related-party transactions of listed companies, as filed. montante_envolvido is a number; saldo_existente, montante_interesse_parte_relacionada and taxa_juros are free text in the source and kept as text. Documento_Parte_Relacionada is split by person type: a PJ''s CNPJ with valid check digits in cnpj_parte_relacionada, a PF''s CPF with 11 digits and valid check digits in cpf_parte_relacionada (owner decision 2026-12-18, #1470). No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';
COMMENT ON TABLE cvm_fre_administrador IS
    'CVM FRE administradores e membros do conselho fiscal (fre_cia_aberta_administrador_membro_conselho_fiscal_<year>.csv, 2010 on): directors, board and fiscal council members of listed companies, as filed. cpf holds the CPF when it has 11 digits and valid check digits (owner decision 2026-12-18, #1470), else NULL; the source birth date is not stored. Names and free text are stored as filed (public in the FRE). No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

-- ---------------------------------------------------------------------------
-- CVM FRE governance (#1471, migration 112): committees, pay range, variable
-- and share-based pay, shares delivered, family and subordination ties, from
-- the yearly FRE ZIP, as filed. CPF stored (#1470), no birth date.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fre_membro_comite (
    cnpj_companhia                TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia               DATE    NOT NULL,
    versao                        INT     NOT NULL CHECK (versao >= 1),
    id_documento                  BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                       INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                TEXT,
    nome                          TEXT,
    cpf                           TEXT    CHECK (cpf ~ '^[0-9]{11}$'),
    profissao                     TEXT,
    tipo_comite                   TEXT,
    descricao_outros_comites      TEXT,
    cargo_ocupado                 TEXT,
    descricao_outro_cargo_ocupado TEXT,
    data_eleicao                  DATE,
    data_posse                    DATE,
    data_inicio_primeiro_mandato  DATE,
    prazo_mandato                 TEXT,
    outro_cargo_funcao            TEXT,
    experiencia_profissional      TEXT,
    numero_mandatos_consecutivos  NUMERIC,
    pct_participacao_reunioes     NUMERIC,
    fetched_at                    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_membro_comite UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_membro_comite_ref
    ON cvm_fre_membro_comite (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_membro_comite IS
    'CVM FRE membros de comitês (fre_cia_aberta_membro_comite_<year>.csv, 2010 on): members of the audit, risk, pay, finance and other committees of listed companies, as filed. cpf holds the CPF when it has 11 digits and valid check digits (owner decision 2026-12-18, #1470), else NULL; the source birth date is not stored. Names and free text are stored as filed (public in the FRE). No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_remuneracao_maxima_minima_media (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    orgao_administracao          TEXT,
    numero_membros               NUMERIC,
    numero_membros_remunerados   NUMERIC,
    valor_maior_remuneracao      NUMERIC,
    valor_menor_remuneracao      NUMERIC,
    valor_medio_remuneracao      NUMERIC,
    observacao                   TEXT,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_remuneracao_maxima_minima_media UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_remuneracao_maxima_minima_media_ref
    ON cvm_fre_remuneracao_maxima_minima_media (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_remuneracao_maxima_minima_media IS
    'CVM FRE remuneração máxima, mínima e média (fre_cia_aberta_remuneracao_maxima_minima_media_<year>.csv, 2010 on): highest, lowest and average individual pay per management body and fiscal year, as filed. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_remuneracao_variavel (
    cnpj_companhia                     TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                    DATE    NOT NULL,
    versao                             INT     NOT NULL CHECK (versao >= 1),
    id_documento                       BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                            INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                     TEXT,
    data_inicio_exercicio_social       DATE,
    data_fim_exercicio_social          DATE,
    orgao_administracao                TEXT,
    qt_total_membros                   NUMERIC,
    qt_membros_remunerados             NUMERIC,
    bonus_valor_minimo                 NUMERIC,
    bonus_valor_maximo                 NUMERIC,
    bonus_valor_metas_atingidas        NUMERIC,
    bonus_valor_efetivo                NUMERIC,
    participacao_valor_minimo          NUMERIC,
    participacao_valor_maximo          NUMERIC,
    participacao_valor_metas_atingidas NUMERIC,
    participacao_valor_efetivo         NUMERIC,
    fetched_at                         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_remuneracao_variavel UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_remuneracao_variavel_ref
    ON cvm_fre_remuneracao_variavel (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_remuneracao_variavel IS
    'CVM FRE remuneração variável (fre_cia_aberta_remuneracao_variavel_<year>.csv, 2023 on): bonus and profit sharing (participacao_*) per management body and fiscal year: minimum, maximum, on target and effective, as filed. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_remuneracao_acao (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    orgao_administracao          TEXT,
    qt_total_membros             NUMERIC,
    qt_membros_remunerados       NUMERIC,
    diluicao_potencial           NUMERIC,
    preco_medio_opcoes_em_aberto NUMERIC,
    preco_medio_opcoes_perdidas  NUMERIC,
    preco_medio_opcoes_exercidas NUMERIC,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_remuneracao_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_remuneracao_acao_ref
    ON cvm_fre_remuneracao_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_remuneracao_acao IS
    'CVM FRE remuneração baseada em ações (fre_cia_aberta_remuneracao_acao_<year>.csv, 2023 on): potential dilution and weighted average option prices per management body and fiscal year, as filed. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_acao_entregue (
    cnpj_companhia                    TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                   DATE    NOT NULL,
    versao                            INT     NOT NULL CHECK (versao >= 1),
    id_documento                      BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                           INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                    TEXT,
    data_inicio_exercicio_social      DATE,
    data_fim_exercicio_social         DATE,
    orgao_administracao               TEXT,
    qt_total_membros                  NUMERIC,
    qt_membros_remunerados            NUMERIC,
    qt_acoes                          NUMERIC,
    preco_medio_aquisicao             NUMERIC,
    preco_medio_mercado               NUMERIC,
    valor_diferenca_aquisicao_mercado NUMERIC,
    fetched_at                        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_acao_entregue UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_acao_entregue_ref
    ON cvm_fre_acao_entregue (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_acao_entregue IS
    'CVM FRE ações entregues (fre_cia_aberta_acao_entregue_<year>.csv, 2023 on): shares delivered to management per body and fiscal year, with the acquisition and market weighted average prices, as filed. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_relacao_familiar (
    cnpj_companhia                  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                 DATE    NOT NULL,
    versao                          INT     NOT NULL CHECK (versao >= 1),
    id_documento                    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                  TEXT,
    nome_administrador              TEXT,
    cpf_administrador               TEXT    CHECK (cpf_administrador ~ '^[0-9]{11}$'),
    nome_emissor                    TEXT,
    cnpj_emissor                    TEXT    CHECK (cnpj_emissor ~ '^[0-9]{14}$'),
    cargo_administrador             TEXT,
    nome_pessoa_relacionada         TEXT,
    cpf_pessoa_relacionada          TEXT    CHECK (cpf_pessoa_relacionada ~ '^[0-9]{11}$'),
    nome_emissor_pessoa_relacionada TEXT,
    cnpj_emissor_pessoa_relacionada TEXT    CHECK (cnpj_emissor_pessoa_relacionada ~ '^[0-9]{14}$'),
    cargo_pessoa_relacionada        TEXT,
    tipo_parentesco                 TEXT,
    observacao                      TEXT,
    fetched_at                      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_relacao_familiar UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_relacao_familiar_ref
    ON cvm_fre_relacao_familiar (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_relacao_familiar IS
    'CVM FRE relações familiares (fre_cia_aberta_relacao_familiar_<year>.csv, 2010 on): family ties of the managers of listed companies, as filed. cpf_* hold a CPF with 11 digits and valid check digits (owner decision 2026-12-18, #1470), cnpj_emissor* the company where each person holds the post, with valid check digits; anything else is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_relacao_subordinacao (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    nome_administrador           TEXT,
    cpf_administrador            TEXT    CHECK (cpf_administrador ~ '^[0-9]{11}$'),
    cargo_administrador          TEXT,
    nome_pessoa_relacionada      TEXT,
    tipo_pessoa_relacionada      TEXT,
    cnpj_pessoa_relacionada      TEXT    CHECK (cnpj_pessoa_relacionada ~ '^[0-9]{14}$'),
    cpf_pessoa_relacionada       TEXT    CHECK (cpf_pessoa_relacionada ~ '^[0-9]{11}$'),
    cargo_pessoa_relacionada     TEXT,
    categoria_pessoa_relacionada TEXT,
    tipo_relacao                 TEXT,
    observacao                   TEXT,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_relacao_subordinacao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_relacao_subordinacao_ref
    ON cvm_fre_relacao_subordinacao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_relacao_subordinacao IS
    'CVM FRE relações de subordinação, prestação de serviço ou controle (fre_cia_aberta_relacao_subordinacao_<year>.csv, 2010 on): ties between managers and controlled, controlling, supplier, client, creditor or debtor persons, per fiscal year, as filed. cpf_administrador holds a CPF with 11 digits and valid check digits (owner decision 2026-12-18, #1470). Documento_Pessoa_Relacionada is split by person type: a PJ''s CNPJ with valid check digits in cnpj_pessoa_relacionada, a PF''s valid CPF in cpf_pessoa_relacionada; anything else is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

ALTER TABLE cvm_fre_membro_comite ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_remuneracao_maxima_minima_media ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_remuneracao_variavel ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_remuneracao_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_acao_entregue ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_relacao_familiar ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_relacao_subordinacao ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fre_membro_comite,
    cvm_fre_remuneracao_maxima_minima_media,
    cvm_fre_remuneracao_variavel,
    cvm_fre_remuneracao_acao,
    cvm_fre_acao_entregue,
    cvm_fre_relacao_familiar,
    cvm_fre_relacao_subordinacao FROM PUBLIC;
DO $grants$
DECLARE
    role_name TEXT;
    tbl TEXT;
    tables CONSTANT TEXT[] := ARRAY[
        'cvm_fre_membro_comite',
        'cvm_fre_remuneracao_maxima_minima_media',
        'cvm_fre_remuneracao_variavel',
        'cvm_fre_remuneracao_acao',
        'cvm_fre_acao_entregue',
        'cvm_fre_relacao_familiar',
        'cvm_fre_relacao_subordinacao'
    ];
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            FOREACH tbl IN ARRAY tables LOOP
                EXECUTE format('REVOKE ALL ON %I FROM %I', tbl, role_name);
            END LOOP;
        END IF;
    END LOOP;
END
$grants$;

-- ---------------------------------------------------------------------------
-- CVM FRE capital and holdings (#1472, migration 113): stakes in other
-- companies, positions, capital and free float per share class, convertible
-- securities, securities issued and traded abroad, number of holders, from
-- the yearly FRE ZIP, as filed.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cvm_fre_participacao_sociedade (
    cnpj_companhia             TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia            DATE    NOT NULL,
    versao                     INT     NOT NULL CHECK (versao >= 1),
    id_documento               BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia             TEXT,
    id_sociedade               BIGINT  NOT NULL CHECK (id_sociedade >= 1),
    razao_social               TEXT,
    cnpj_sociedade             TEXT    CHECK (cnpj_sociedade ~ '^[0-9]{14}$'),
    tipo_sociedade             TEXT,
    descricao_atividades       TEXT,
    pais_sede                  TEXT,
    uf_sede                    TEXT,
    municipio_sede             TEXT,
    pct_participacao_emissor   NUMERIC,
    possui_registro_cvm        TEXT,
    cd_cvm                     TEXT,
    razao_aquisicao_manutencao TEXT,
    data_valor_mercado         DATE,
    data_valor_contabil        DATE,
    valor_mercado              NUMERIC,
    valor_contabil             NUMERIC,
    fetched_at                 TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_participacao_sociedade UNIQUE (cnpj_companhia, id_documento, versao, id_sociedade)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_participacao_sociedade_ref
    ON cvm_fre_participacao_sociedade (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_participacao_sociedade IS
    'CVM FRE participação em sociedades (fre_cia_aberta_participacao_sociedade_<year>.csv, 2010 on): companies in which a listed company holds a stake, one row per ID_Sociedade of a document version, as filed. cnpj_sociedade is the invested company''s CNPJ with valid check digits, else NULL; cd_cvm its CVM code without leading zeros. From 2023 only name, CNPJ and stake are filed (42 rows of 2023 excepted). Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_posicao_acionaria_classe_acao (
    cnpj_companhia   TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia  DATE    NOT NULL,
    versao           INT     NOT NULL CHECK (versao >= 1),
    id_documento     BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal          INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia   TEXT,
    id_acionista     BIGINT,
    tipo_classe_acao TEXT,
    qt_acoes         NUMERIC,
    pct_acoes        NUMERIC,
    fetched_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_posicao_acionaria_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_posicao_acionaria_classe_acao_ref
    ON cvm_fre_posicao_acionaria_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_posicao_acionaria_classe_acao IS
    'CVM FRE posição acionária por classe (fre_cia_aberta_posicao_acionaria_classe_acao_<year>.csv, 2010 on): shares held by each shareholder per share class, as filed. id_acionista names the shareholder of the same document in cvm_fre_posicao_acionaria; about 5% of the rows have no shareholder row there in the source. Four rows in five have no class, most of them with a zero quantity. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_classe_acao (
    cnpj_companhia    TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia   DATE    NOT NULL,
    versao            INT     NOT NULL CHECK (versao >= 1),
    id_documento      BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal           INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia    TEXT,
    id_capital_social BIGINT,
    tipo_classe_acao  TEXT,
    qt_acoes          NUMERIC,
    fetched_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_classe_acao_ref
    ON cvm_fre_capital_social_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_classe_acao IS
    'CVM FRE capital social por classe de ação (fre_cia_aberta_capital_social_classe_acao_<year>.csv, 2010 on): shares per class of each capital row, as filed. id_capital_social points at the capital row of the same document in cia_fre_capital, where the id is text. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_titulo_conversivel (
    cnpj_companhia      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia     DATE    NOT NULL,
    versao              INT     NOT NULL CHECK (versao >= 1),
    id_documento        BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal             INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia      TEXT,
    id_capital_social   BIGINT,
    titulo_conversivel  TEXT,
    condicoes_conversao TEXT,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_titulo_conversivel UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_titulo_conversivel_ref
    ON cvm_fre_capital_social_titulo_conversivel (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_titulo_conversivel IS
    'CVM FRE títulos conversíveis em ações (fre_cia_aberta_capital_social_titulo_conversivel_<year>.csv, 2010 on): securities convertible into shares and their conversion terms, as filed, also when the filer writes that there is none. id_capital_social points at the capital row of the same document in cia_fre_capital, where the id is text. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_distribuicao_capital_classe_acao (
    cnpj_companhia       TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia      DATE    NOT NULL,
    versao               INT     NOT NULL CHECK (versao >= 1),
    id_documento         BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal              INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia       TEXT,
    sigla_classe_acao    TEXT,
    classe_acao          TEXT,
    qt_acoes_circulacao  NUMERIC,
    pct_acoes_circulacao NUMERIC,
    fetched_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_distribuicao_capital_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_distribuicao_capital_classe_acao_ref
    ON cvm_fre_distribuicao_capital_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_distribuicao_capital_classe_acao IS
    'CVM FRE distribuição do capital por classe (fre_cia_aberta_distribuicao_capital_classe_acao_<year>.csv, 2010 on): shares in circulation (free float) per share class, as filed; ordinary classes are filed here too. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_titulo_exterior (
    cnpj_companhia                 TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                DATE    NOT NULL,
    versao                         INT     NOT NULL CHECK (versao >= 1),
    id_documento                   BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                        INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                 TEXT,
    valor_mobiliario               TEXT,
    identificacao_valor_mobiliario TEXT,
    data_emissao                   DATE,
    data_vencimento                DATE,
    quantidade                     NUMERIC,
    valor_nominal                  NUMERIC,
    saldo_devedor                  NUMERIC,
    restricao_circulacao           TEXT,
    descricao_restricao_circulacao TEXT,
    conversibilidade               TEXT,
    condicao_conversibilidade      TEXT,
    possibilidade_resgate          TEXT,
    hipotese_calculo_resgate       TEXT,
    caracteristicas_divida         TEXT,
    condicao_alteracao_direitos    TEXT,
    outras_caracteristicas         TEXT,
    fetched_at                     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_titulo_exterior UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_titulo_exterior_ref
    ON cvm_fre_titulo_exterior (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_titulo_exterior IS
    'CVM FRE títulos emitidos no exterior (fre_cia_aberta_titulo_exterior_<year>.csv, 2016 on): securities a listed company issued abroad, with terms, as filed. There is no currency column: valor_nominal and saldo_devedor are in the currency the filer chose, which some name in the free text. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_mercado_estrangeiro (
    cnpj_companhia                    TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                   DATE    NOT NULL,
    versao                            INT     NOT NULL CHECK (versao >= 1),
    id_documento                      BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                           INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                    TEXT,
    valor_mobiliario                  TEXT,
    identificacao_valor_mobiliario    TEXT,
    pais_negociacao                   TEXT,
    mercado                           TEXT,
    administradora                    TEXT,
    data_emissao                      DATE,
    data_inicio_listagem              DATE,
    percentual                        NUMERIC,
    descricao_segmento                TEXT,
    descricao_proporcao_certificado   TEXT,
    descricao_banco_depositario       TEXT,
    descricao_instituicao_custodiante TEXT,
    fetched_at                        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_mercado_estrangeiro UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_mercado_estrangeiro_ref
    ON cvm_fre_mercado_estrangeiro (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_mercado_estrangeiro IS
    'CVM FRE negociação em mercados estrangeiros (fre_cia_aberta_mercado_estrangeiro_<year>.csv, 2019 on): securities of a listed company admitted to trading abroad: country, market, listing date, depositary and custodian, as filed. percentual is as filed; some filers write a quantity in it. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_titular_valor_mobiliario (
    cnpj_companhia     TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia    DATE    NOT NULL,
    versao             INT     NOT NULL CHECK (versao >= 1),
    id_documento       BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal            INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia     TEXT,
    valor_mobiliario   TEXT,
    qt_pessoa_fisica   NUMERIC,
    qt_pessoa_juridica NUMERIC,
    qt_investidor      NUMERIC,
    fetched_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_titular_valor_mobiliario UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_titular_valor_mobiliario_ref
    ON cvm_fre_titular_valor_mobiliario (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_titular_valor_mobiliario IS
    'CVM FRE titulares de valores mobiliários (fre_cia_aberta_titular_valor_mobiliario_<year>.csv, 2018 on): number of holders of each security type other than shares: natural persons, legal entities and qt_investidor, which the source dictionary does not describe and is not the sum of the other two, as filed. No holder is named. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row; exact repeats are kept as filed. Landing table, no client grant.';

ALTER TABLE cvm_fre_participacao_sociedade ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_posicao_acionaria_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_titulo_conversivel ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_distribuicao_capital_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_titulo_exterior ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_mercado_estrangeiro ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_titular_valor_mobiliario ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fre_participacao_sociedade,
    cvm_fre_posicao_acionaria_classe_acao,
    cvm_fre_capital_social_classe_acao,
    cvm_fre_capital_social_titulo_conversivel,
    cvm_fre_distribuicao_capital_classe_acao,
    cvm_fre_titulo_exterior,
    cvm_fre_mercado_estrangeiro,
    cvm_fre_titular_valor_mobiliario FROM PUBLIC;
DO $grants$
DECLARE
    role_name TEXT;
    tbl TEXT;
    tables CONSTANT TEXT[] := ARRAY[
        'cvm_fre_participacao_sociedade',
        'cvm_fre_posicao_acionaria_classe_acao',
        'cvm_fre_capital_social_classe_acao',
        'cvm_fre_capital_social_titulo_conversivel',
        'cvm_fre_distribuicao_capital_classe_acao',
        'cvm_fre_titulo_exterior',
        'cvm_fre_mercado_estrangeiro',
        'cvm_fre_titular_valor_mobiliario'
    ];
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            FOREACH tbl IN ARRAY tables LOOP
                EXECUTE format('REVOKE ALL ON %I FROM %I', tbl, role_name);
            END LOOP;
        END IF;
    END LOOP;
END
$grants$;

-- Independently verified sections missing from an annual export (121).
-- Native field names and codes stay separate from the CSV dictionary.
CREATE TABLE IF NOT EXISTS cvm_fre_native_section (
    doc_type          TEXT NOT NULL CHECK (doc_type IN (
        'fre_mercado_estrangeiro', 'fre_posicao_acionaria_classe_acao', 'fre_titular_valor_mobiliario')),
    cnpj_companhia    TEXT NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    cd_cvm            TEXT NOT NULL CHECK (cd_cvm ~ '^[0-9]{6}$'),
    data_referencia   DATE NOT NULL,
    id_documento      BIGINT NOT NULL CHECK (id_documento > 0),
    versao            INTEGER NOT NULL CHECK (versao > 0),
    dt_receb          DATE NOT NULL,
    xml_sha256        TEXT NOT NULL CHECK (xml_sha256 ~ '^[0-9a-f]{64}$'),
    archive_sha256    TEXT NOT NULL CHECK (archive_sha256 ~ '^[0-9a-f]{64}$'),
    section_rows      JSONB NOT NULL CHECK (
        jsonb_typeof(section_rows) = 'array' AND
        (jsonb_array_length(section_rows) > 0 OR doc_type = 'fre_posicao_acionaria_classe_acao')
    ),
    fetched_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_native_section UNIQUE (doc_type, cnpj_companhia, id_documento, versao, xml_sha256, archive_sha256)
);
ALTER TABLE cvm_fre_native_section ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fre_native_section FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon','authenticated','silo_api','api_gateway'] LOOP
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.cvm_fre_native_section FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- API v1 is retired (#1065, migration 100): anon holds nothing in schema api.
-- Migration 118 below also closes direct access for authenticated clients.
DO $retire_v1$
BEGIN
    IF to_regnamespace('api') IS NOT NULL
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON ALL TABLES IN SCHEMA api FROM anon;
        REVOKE ALL ON ALL ROUTINES IN SCHEMA api FROM anon;
        REVOKE ALL ON SCHEMA api FROM anon;
    END IF;
END
$retire_v1$;

-- After the gateway verifies Auth sessions, client roles no longer need
-- direct access. Leave the shared public schema and internal readers alone.
DO $retire_direct_api$
BEGIN
    IF to_regnamespace('api') IS NOT NULL
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'api_gateway')
           OR to_regprocedure('api.gateway_user_id()') IS NULL THEN
            RAISE EXCEPTION 'Apply the gateway identity helpers before retiring direct signed access';
        END IF;
        REVOKE ALL ON ALL TABLES IN SCHEMA api FROM PUBLIC, authenticated;
        REVOKE ALL ON ALL ROUTINES IN SCHEMA api FROM PUBLIC, authenticated;
        REVOKE ALL ON SCHEMA api FROM PUBLIC, authenticated;
    END IF;
END
$retire_direct_api$;

-- CVM FRE filing index, auditors and signatories (#1473): three members of the
-- yearly FRE ZIP (CIA_ABERTA/DOC/FRE), as filed.
-- The index has one row per document version (cnpj_companhia, id_documento,
-- versao), every version; data_referencia is the date the form refers to and
-- data_recebimento the day CVM received the version (NULL: unknown). The two
-- other tables add a row key: id_auditor, and ordinal, the row's position.
-- Landing tables: RLS on, no client grant.
CREATE TABLE IF NOT EXISTS cvm_fre_documento (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia  TEXT,
    cd_cvm              TEXT,
    categoria_documento TEXT,
    data_recebimento    DATE,
    link_documento      TEXT,
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_documento UNIQUE (cnpj_companhia, id_documento, versao)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_documento_ref
    ON cvm_fre_documento (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_documento IS
    'CVM FRE filing index (fre_cia_aberta_<year>.csv, 2010 on): one row per document version, every version. data_referencia is the date the form refers to; data_recebimento is the day CVM received the version, the documented availability date, NULL when the source gives none (unknown, not available). The other cvm_fre_* tables hold only the versions that a read found in the archive, which keeps the newest one: for a past date, pick the version here and join it on (cnpj_companhia, id_documento, versao); no rows means unknown content, never the newest version. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_auditor (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia  TEXT,
    id_auditor                    BIGINT NOT NULL CHECK (id_auditor >= 1),
    auditor                       TEXT,
    cpf_auditor                   TEXT CHECK (cpf_auditor ~ '^[0-9]{11}$'),
    cnpj_auditor                  TEXT CHECK (cnpj_auditor ~ '^[0-9]{14}$'),
    codigo_cvm_auditor            TEXT,
    tipo_origem_auditor           TEXT,
    data_inicio_contratacao       DATE,
    data_fim_contratacao          DATE,
    data_inicio_prestacao_servico DATE,
    servico_contratado            TEXT,
    remuneracao_auditor           TEXT,
    justificativa_substituicao    TEXT,
    razao_apresentada             TEXT,
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_auditor UNIQUE (cnpj_companhia, id_documento, versao, id_auditor)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_auditor_ref
    ON cvm_fre_auditor (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_auditor IS
    'CVM FRE auditores (fre_cia_aberta_auditor_<year>.csv, 2010 on): the independent auditors named in a document version, one row per ID_Auditor, as filed. cnpj_auditor and cpf_auditor only with valid check digits, else NULL. remuneracao_auditor is free text. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_responsavel (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia  TEXT,
    ordinal           INT  NOT NULL CHECK (ordinal >= 1),
    nome_responsavel  TEXT,
    cargo_responsavel TEXT,
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_responsavel UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_responsavel_ref
    ON cvm_fre_responsavel (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_responsavel IS
    'CVM FRE responsáveis (fre_cia_aberta_responsavel_<year>.csv, 2010 on): the people who signed a document version, as filed. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

ALTER TABLE cvm_fre_documento ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_auditor ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_responsavel ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cvm_fre_documento, cvm_fre_auditor, cvm_fre_responsavel FROM PUBLIC;
DO $grants$
DECLARE
    role_name TEXT;
    tbl TEXT;
    tables CONSTANT TEXT[] := ARRAY[
        'cvm_fre_documento',
        'cvm_fre_auditor',
        'cvm_fre_responsavel'
    ];
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            FOREACH tbl IN ARRAY tables LOOP
                EXECUTE format('REVOKE ALL ON %I FROM %I', tbl, role_name);
            END LOOP;
        END IF;
    END LOOP;
END
$grants$;

-- ITR / DFP parecer: auditor's report and statements (#1512, migration 115).
CREATE TABLE IF NOT EXISTS cia_parecer (
    cnpj_cia         TEXT    NOT NULL CHECK (cnpj_cia ~ '^[0-9]{14}$'),
    doc_type         TEXT    NOT NULL CHECK (doc_type IN ('itr', 'dfp')),
    dt_refer         DATE    NOT NULL,
    versao           INT     NOT NULL CHECK (versao >= 1),
    ordinal          INT     NOT NULL CHECK (ordinal >= 1),
    denom_cia        TEXT,
    tp_relat         TEXT,
    tp_parecer_decl  TEXT,
    num_item         INT     CHECK (num_item >= 1),
    txt_parecer_decl TEXT,
    fetched_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cia_parecer UNIQUE (cnpj_cia, doc_type, dt_refer, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cia_parecer_ref
    ON cia_parecer (doc_type, dt_refer);
COMMENT ON TABLE cia_parecer IS
    'CVM ITR / DFP parecer (<doc>_cia_aberta_parecer_<year>.csv, DFP 2010 on, ITR 2011 on): text of the auditor''s report and of the directors'' and audit bodies'' statements, one row per published item of at most 8,000 characters (a longer text continues in the next num_item). tp_relat is the auditor''s opinion type (TP_RELAT_AUD in the DFP, TP_RELAT_ESP in the ITR), blank on the other items. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

ALTER TABLE cia_parecer ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON cia_parecer FROM PUBLIC;
DO $grants$
DECLARE
    role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON cia_parecer FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- #1523. An accepted release owns the entire BLC_5 month. Never overwrite
-- earlier releases, including the first A when A -> B -> A.
CREATE TABLE IF NOT EXISTS public.cvm_fi_cda_bancos_release (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    period DATE NOT NULL CHECK (extract(day FROM period) = 1 AND period >= DATE '2023-01-01'),
    first_observed_at TIMESTAMPTZ NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    published_at TIMESTAMPTZ, -- NULL unless independently verified
    archive_sha256 TEXT NOT NULL CHECK (archive_sha256 ~ '^[0-9a-f]{64}$'),
    member_sha256 TEXT NOT NULL CHECK (member_sha256 ~ '^[0-9a-f]{64}$'),
    member_name TEXT NOT NULL,
    source_url TEXT NOT NULL,
    parser_version INTEGER NOT NULL,
    source_rows INTEGER NOT NULL CHECK (source_rows > 0),
    fund_count INTEGER NOT NULL CHECK (fund_count > 0),
    reported_brl NUMERIC,
    unresolved_rows INTEGER NOT NULL CHECK (unresolved_rows BETWEEN 0 AND source_rows),
    CONSTRAINT uq_bancos_observation UNIQUE (period, first_observed_at),
    CONSTRAINT uq_bancos_release_period UNIQUE (id, period)
);

CREATE TABLE IF NOT EXISTS public.cvm_fi_cda_bancos (
    release_id BIGINT NOT NULL,
    period DATE NOT NULL,
    source_record INTEGER NOT NULL CHECK (source_record > 0),
    row_hash TEXT NOT NULL CHECK (row_hash ~ '^[0-9a-f]{64}$'),
    cnpj TEXT NOT NULL CHECK (cnpj ~ '^[0-9]{14}$'),
    fund_as_filed TEXT NOT NULL,
    tp_fundo TEXT,
    dt_comptc DATE NOT NULL CHECK (date_trunc('month', dt_comptc::timestamp)::date = period),
    dt_confid_aplic DATE,
    cnpj_emissor TEXT CHECK (cnpj_emissor ~ '^[0-9]{14}$'),
    issuer_as_filed TEXT,
    emissor TEXT,
    tp_aplic TEXT, tp_ativo TEXT, tp_negoc TEXT, cd_ativo TEXT, cd_isin TEXT,
    vl_merc_pos_final NUMERIC, dt_venc DATE,
    titulo_posfx TEXT, cd_indexador_posfx TEXT, ds_indexador_posfx TEXT,
    pr_indexador_posfx NUMERIC, pr_cupom_posfx NUMERIC, pr_taxa_prefx NUMERIC,
    risco_emissor TEXT, ag_risco TEXT, dt_risco DATE, grau_risco TEXT,
    raw JSONB NOT NULL,
    CONSTRAINT fk_bancos_release FOREIGN KEY (release_id, period)
        REFERENCES public.cvm_fi_cda_bancos_release (id, period),
    CONSTRAINT uq_bancos_occurrence UNIQUE (release_id, source_record)
);
CREATE INDEX IF NOT EXISTS idx_bancos_holder ON public.cvm_fi_cda_bancos (cnpj, period, release_id);
ALTER TABLE public.cvm_fi_cda_bancos_release ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cvm_fi_cda_bancos ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.cvm_fi_cda_bancos, public.cvm_fi_cda_bancos_release FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon','authenticated','silo_api','api_gateway'] LOOP
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.cvm_fi_cda_bancos, public.cvm_fi_cda_bancos_release FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- #1527. One separately approved withdrawal per release. Keep the original
-- receipt, observation time and positions available at earlier cutoffs.
CREATE TABLE IF NOT EXISTS public.cvm_fi_cda_bancos_withdrawal (
    release_id BIGINT NOT NULL,
    period DATE NOT NULL,
    withdrawn_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    reason TEXT NOT NULL CHECK (reason ~ '[^[:space:]]'),
    approval_id UUID NOT NULL,
    CONSTRAINT fk_bancos_withdrawal_release FOREIGN KEY (release_id, period)
        REFERENCES public.cvm_fi_cda_bancos_release (id, period),
    CONSTRAINT uq_bancos_withdrawal UNIQUE (release_id),
    CONSTRAINT uq_bancos_withdrawal_approval UNIQUE (approval_id)
);
ALTER TABLE public.cvm_fi_cda_bancos_withdrawal ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.cvm_fi_cda_bancos_withdrawal FROM PUBLIC;
DO $grants$
DECLARE role_name TEXT;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon','authenticated','silo_api','api_gateway'] LOOP
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = role_name) THEN
            EXECUTE format('REVOKE ALL ON public.cvm_fi_cda_bancos_withdrawal FROM %I', role_name);
        END IF;
    END LOOP;
END
$grants$;

-- The restatement denominator includes original filings as well as revisions.
-- Project ids through the date window, then resolve only the surviving labels.
CREATE INDEX IF NOT EXISTS idx_fnet_screen_window
    ON public.fnet_document (delivered_at DESC, fnet_id DESC)
    INCLUDE (versao, modalidade);
CREATE INDEX IF NOT EXISTS idx_fnet_screen_fund
    ON public.fnet_document_filter (fnet_id) INCLUDE (filter_value)
    WHERE filter_name = 'cnpjFundo';

-- Match vw_fi_extrato_latest exactly. Filtering by class before choosing
-- the latest filing would bring back funds that changed class.
CREATE INDEX IF NOT EXISTS idx_fi_extrato_latest_class
    ON public.cvm_fi_extrato (cnpj, dt_comptc DESC, fetched_at DESC, id DESC)
    INCLUDE (classe_anbima, fundo_cotas);

-- Sector totals group only the exchange's total rows, one position per
-- date, ticker, ISIN and company before the sector roll-up.
CREATE INDEX IF NOT EXISTS idx_lending_sector_positions
    ON public.b3_lending_open_position (trade_date DESC, codneg, isin, empresa)
    INCLUDE (saldo_quantidade, saldo_brl, tipo_emprestimo)
    WHERE is_total;

-- CVM FRE workforce and management diversity (#1512, group B; migration 122).
CREATE TABLE IF NOT EXISTS cvm_fre_administrador_declaracao_genero (
    cnpj_companhia      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia     DATE    NOT NULL,
    versao              INT     NOT NULL CHECK (versao >= 1),
    id_documento        BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal             INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia      TEXT,
    orgao_administracao TEXT,
    qt_feminino         NUMERIC CHECK (qt_feminino >= 0),
    qt_masculino        NUMERIC CHECK (qt_masculino >= 0),
    qt_nao_binario      NUMERIC CHECK (qt_nao_binario >= 0),
    qt_outros           NUMERIC CHECK (qt_outros >= 0),
    qt_sem_resposta     NUMERIC CHECK (qt_sem_resposta >= 0),
    nao_aplicavel       TEXT,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_administrador_declaracao_genero UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_administrador_declaracao_genero_ref
    ON cvm_fre_administrador_declaracao_genero (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_administrador_declaracao_genero IS
    'CVM FRE diversidade de gênero da administração: self-declared gender per management body (fre_cia_aberta_administrador_declaracao_genero_<year>.csv, 2023 on), as filed. One row per management body. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_administrador_declaracao_raca (
    cnpj_companhia      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia     DATE    NOT NULL,
    versao              INT     NOT NULL CHECK (versao >= 1),
    id_documento        BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal             INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia      TEXT,
    orgao_administracao TEXT,
    qt_amarelo          NUMERIC CHECK (qt_amarelo >= 0),
    qt_branco           NUMERIC CHECK (qt_branco >= 0),
    qt_preto            NUMERIC CHECK (qt_preto >= 0),
    qt_pardo            NUMERIC CHECK (qt_pardo >= 0),
    qt_indigena         NUMERIC CHECK (qt_indigena >= 0),
    qt_outros           NUMERIC CHECK (qt_outros >= 0),
    qt_sem_resposta     NUMERIC CHECK (qt_sem_resposta >= 0),
    nao_aplicavel       TEXT,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_administrador_declaracao_raca UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_administrador_declaracao_raca_ref
    ON cvm_fre_administrador_declaracao_raca (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_administrador_declaracao_raca IS
    'CVM FRE diversidade racial da administração: self-declared race per management body (fre_cia_aberta_administrador_declaracao_raca_<year>.csv, 2023 on), as filed. One row per management body. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_administrador_pcd (
    cnpj_companhia      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia     DATE    NOT NULL,
    versao              INT     NOT NULL CHECK (versao >= 1),
    id_documento        BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal             INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia      TEXT,
    orgao_administracao TEXT,
    qt_pcd              NUMERIC CHECK (qt_pcd >= 0),
    qt_nao_pcd          NUMERIC CHECK (qt_nao_pcd >= 0),
    qt_sem_resposta     NUMERIC CHECK (qt_sem_resposta >= 0),
    nao_aplicavel       TEXT,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_administrador_pcd UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_administrador_pcd_ref
    ON cvm_fre_administrador_pcd (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_administrador_pcd IS
    'CVM FRE administradores com deficiência: people with disabilities per management body (fre_cia_aberta_administrador_PCD_<year>.csv, 2023 on), as filed. One row per management body. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_local_declaracao_genero (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia  TEXT,
    local           TEXT,
    qt_feminino     NUMERIC CHECK (qt_feminino >= 0),
    qt_masculino    NUMERIC CHECK (qt_masculino >= 0),
    qt_nao_binario  NUMERIC CHECK (qt_nao_binario >= 0),
    qt_outros       NUMERIC CHECK (qt_outros >= 0),
    qt_sem_resposta NUMERIC CHECK (qt_sem_resposta >= 0),
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_local_declaracao_genero UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_local_declaracao_genero_ref
    ON cvm_fre_empregado_local_declaracao_genero (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_local_declaracao_genero IS
    'CVM FRE empregados por gênero e região: employees by self-declared gender per region (fre_cia_aberta_empregado_local_declaracao_genero_<year>.csv, 2023 on), as filed. One row per region. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_local_declaracao_raca (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia  TEXT,
    local           TEXT,
    qt_amarelo      NUMERIC CHECK (qt_amarelo >= 0),
    qt_branco       NUMERIC CHECK (qt_branco >= 0),
    qt_preto        NUMERIC CHECK (qt_preto >= 0),
    qt_pardo        NUMERIC CHECK (qt_pardo >= 0),
    qt_indigena     NUMERIC CHECK (qt_indigena >= 0),
    qt_outros       NUMERIC CHECK (qt_outros >= 0),
    qt_sem_resposta NUMERIC CHECK (qt_sem_resposta >= 0),
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_local_declaracao_raca UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_local_declaracao_raca_ref
    ON cvm_fre_empregado_local_declaracao_raca (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_local_declaracao_raca IS
    'CVM FRE empregados por raça e região: employees by self-declared race per region (fre_cia_aberta_empregado_local_declaracao_raca_<year>.csv, 2023 on), as filed. One row per region. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_local_faixa_etaria (
    cnpj_companhia   TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia  DATE    NOT NULL,
    versao           INT     NOT NULL CHECK (versao >= 1),
    id_documento     BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal          INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia   TEXT,
    local            TEXT,
    qt_ate_30_anos   NUMERIC CHECK (qt_ate_30_anos >= 0),
    qt_30_a_50_anos  NUMERIC CHECK (qt_30_a_50_anos >= 0),
    qt_acima_50_anos NUMERIC CHECK (qt_acima_50_anos >= 0),
    fetched_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_local_faixa_etaria UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_local_faixa_etaria_ref
    ON cvm_fre_empregado_local_faixa_etaria (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_local_faixa_etaria IS
    'CVM FRE empregados por faixa etária e região: employees by age band per region (fre_cia_aberta_empregado_local_faixa_etaria_<year>.csv, 2023 on), as filed. One row per region. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_posicao_declaracao_genero (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia  TEXT,
    posicao         TEXT,
    qt_feminino     NUMERIC CHECK (qt_feminino >= 0),
    qt_masculino    NUMERIC CHECK (qt_masculino >= 0),
    qt_nao_binario  NUMERIC CHECK (qt_nao_binario >= 0),
    qt_outros       NUMERIC CHECK (qt_outros >= 0),
    qt_sem_resposta NUMERIC CHECK (qt_sem_resposta >= 0),
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_posicao_declaracao_genero UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_posicao_declaracao_genero_ref
    ON cvm_fre_empregado_posicao_declaracao_genero (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_posicao_declaracao_genero IS
    'CVM FRE empregados por gênero e posição: employees by self-declared gender, leadership or not (fre_cia_aberta_empregado_posicao_declaracao_genero_<year>.csv, 2023 on), as filed. One row per position. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_posicao_declaracao_raca (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia  TEXT,
    posicao         TEXT,
    qt_amarelo      NUMERIC CHECK (qt_amarelo >= 0),
    qt_branco       NUMERIC CHECK (qt_branco >= 0),
    qt_preto        NUMERIC CHECK (qt_preto >= 0),
    qt_pardo        NUMERIC CHECK (qt_pardo >= 0),
    qt_indigena     NUMERIC CHECK (qt_indigena >= 0),
    qt_outros       NUMERIC CHECK (qt_outros >= 0),
    qt_sem_resposta NUMERIC CHECK (qt_sem_resposta >= 0),
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_posicao_declaracao_raca UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_posicao_declaracao_raca_ref
    ON cvm_fre_empregado_posicao_declaracao_raca (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_posicao_declaracao_raca IS
    'CVM FRE empregados por raça e posição: employees by self-declared race, leadership or not (fre_cia_aberta_empregado_posicao_declaracao_raca_<year>.csv, 2023 on), as filed. One row per position. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_posicao_faixa_etaria (
    cnpj_companhia   TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia  DATE    NOT NULL,
    versao           INT     NOT NULL CHECK (versao >= 1),
    id_documento     BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal          INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia   TEXT,
    posicao          TEXT,
    qt_ate_30_anos   NUMERIC CHECK (qt_ate_30_anos >= 0),
    qt_30_a_50_anos  NUMERIC CHECK (qt_30_a_50_anos >= 0),
    qt_acima_50_anos NUMERIC CHECK (qt_acima_50_anos >= 0),
    fetched_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_posicao_faixa_etaria UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_posicao_faixa_etaria_ref
    ON cvm_fre_empregado_posicao_faixa_etaria (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_posicao_faixa_etaria IS
    'CVM FRE empregados por faixa etária e posição: employees by age band, leadership or not (fre_cia_aberta_empregado_posicao_faixa_etaria_<year>.csv, 2023 on), as filed. One row per position. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_posicao_local (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia  TEXT,
    posicao         TEXT,
    qt_norte        NUMERIC CHECK (qt_norte >= 0),
    qt_nordeste     NUMERIC CHECK (qt_nordeste >= 0),
    qt_centro_oeste NUMERIC CHECK (qt_centro_oeste >= 0),
    qt_sudeste      NUMERIC CHECK (qt_sudeste >= 0),
    qt_sul          NUMERIC CHECK (qt_sul >= 0),
    qt_exterior     NUMERIC CHECK (qt_exterior >= 0),
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_posicao_local UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_posicao_local_ref
    ON cvm_fre_empregado_posicao_local (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_posicao_local IS
    'CVM FRE empregados por região e posição: employees by region, leadership or not (fre_cia_aberta_empregado_posicao_local_<year>.csv, 2023 on), as filed. One row per position. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_empregado_pcd (
    cnpj_companhia  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia DATE    NOT NULL,
    versao          INT     NOT NULL CHECK (versao >= 1),
    id_documento    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia  TEXT,
    codigo_posicao  TEXT,
    posicao         TEXT,
    qt_pcd          NUMERIC CHECK (qt_pcd >= 0),
    qt_nao_pcd      NUMERIC CHECK (qt_nao_pcd >= 0),
    qt_sem_resposta NUMERIC CHECK (qt_sem_resposta >= 0),
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_empregado_pcd UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_empregado_pcd_ref
    ON cvm_fre_empregado_pcd (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_empregado_pcd IS
    'CVM FRE empregados com deficiência: employees with disabilities, leadership or not (fre_cia_aberta_empregado_PCD_<year>.csv, 2023 on), as filed. One row per position. Counts only; an empty count is NULL. No row id: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

ALTER TABLE cvm_fre_administrador_declaracao_genero ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_administrador_declaracao_raca ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_administrador_pcd ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_local_declaracao_genero ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_local_declaracao_raca ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_local_faixa_etaria ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_posicao_declaracao_genero ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_posicao_declaracao_raca ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_posicao_faixa_etaria ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_posicao_local ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_empregado_pcd ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON
    cvm_fre_administrador_declaracao_genero,
    cvm_fre_administrador_declaracao_raca,
    cvm_fre_administrador_pcd,
    cvm_fre_empregado_local_declaracao_genero,
    cvm_fre_empregado_local_declaracao_raca,
    cvm_fre_empregado_local_faixa_etaria,
    cvm_fre_empregado_posicao_declaracao_genero,
    cvm_fre_empregado_posicao_declaracao_raca,
    cvm_fre_empregado_posicao_faixa_etaria,
    cvm_fre_empregado_posicao_local,
    cvm_fre_empregado_pcd
    FROM PUBLIC;
DO $grants$
DECLARE
    role_name TEXT;
    tbl TEXT;
    tables CONSTANT TEXT[] := ARRAY[
        'cvm_fre_administrador_declaracao_genero',
        'cvm_fre_administrador_declaracao_raca',
        'cvm_fre_administrador_pcd',
        'cvm_fre_empregado_local_declaracao_genero',
        'cvm_fre_empregado_local_declaracao_raca',
        'cvm_fre_empregado_local_faixa_etaria',
        'cvm_fre_empregado_posicao_declaracao_genero',
        'cvm_fre_empregado_posicao_declaracao_raca',
        'cvm_fre_empregado_posicao_faixa_etaria',
        'cvm_fre_empregado_posicao_local',
        'cvm_fre_empregado_pcd'
    ];
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            FOREACH tbl IN ARRAY tables LOOP
                EXECUTE format('REVOKE ALL ON %I FROM %I', tbl, role_name);
            END LOOP;
        END IF;
    END LOOP;
END
$grants$;

-- #1525. Tenant sectors and contract descriptions of finished rental
-- properties, from the FII quarterly reports. A release is one observation of
-- both archive members. A filing row is written only when the filing changed,
-- so A -> B -> A keeps three states and an unchanged replay adds nothing.
-- Nothing here is ever updated or deleted. No row is loaded by any schedule.
CREATE TABLE IF NOT EXISTS public.cvm_fii_locacao_release (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    archive_year INTEGER NOT NULL CHECK (archive_year >= 2019),
    first_observed_at TIMESTAMPTZ NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    published_at TIMESTAMPTZ, -- NULL unless independently verified
    archive_sha256 TEXT NOT NULL CHECK (archive_sha256 ~ '^[0-9a-f]{64}$'),
    source_url TEXT NOT NULL,
    parser_version INTEGER NOT NULL,
    filings INTEGER NOT NULL CHECK (filings > 0),
    CONSTRAINT uq_fii_locacao_observation UNIQUE (archive_year, first_observed_at)
);

CREATE TABLE IF NOT EXISTS public.cvm_fii_locacao_member (
    release_id BIGINT NOT NULL REFERENCES public.cvm_fii_locacao_release (id),
    kind TEXT NOT NULL CHECK (kind IN ('inquilino', 'contrato')),
    member_name TEXT NOT NULL,
    member_sha256 TEXT NOT NULL CHECK (member_sha256 ~ '^[0-9a-f]{64}$'),
    member_bytes BIGINT NOT NULL CHECK (member_bytes > 0),
    source_rows INTEGER NOT NULL CHECK (source_rows > 0),
    accepted_rows INTEGER NOT NULL CHECK (accepted_rows >= 0),
    rejected_rows INTEGER NOT NULL CHECK (rejected_rows >= 0),
    CONSTRAINT uq_fii_locacao_member UNIQUE (release_id, kind),
    CONSTRAINT ck_fii_locacao_member_rows CHECK (source_rows = accepted_rows + rejected_rows)
);

CREATE TABLE IF NOT EXISTS public.cvm_fii_locacao_filing (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    release_id BIGINT NOT NULL REFERENCES public.cvm_fii_locacao_release (id),
    cnpj TEXT NOT NULL CHECK (cnpj ~ '^[0-9]{14}$'),
    data_referencia DATE NOT NULL,
    versao INTEGER NOT NULL CHECK (versao >= 1),
    tenant_rows INTEGER NOT NULL CHECK (tenant_rows >= 0),
    contract_rows INTEGER NOT NULL CHECK (contract_rows >= 0),
    content_sha256 TEXT NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT uq_fii_locacao_filing UNIQUE (release_id, cnpj, data_referencia),
    CONSTRAINT uq_fii_locacao_filing_version UNIQUE (id, cnpj, data_referencia, versao)
);
CREATE INDEX IF NOT EXISTS idx_fii_locacao_filing_fund
    ON public.cvm_fii_locacao_filing (cnpj, data_referencia, release_id);

CREATE TABLE IF NOT EXISTS public.cvm_fii_inquilino_setor (
    filing_id BIGINT NOT NULL,
    cnpj TEXT NOT NULL,
    data_referencia DATE NOT NULL,
    versao INTEGER NOT NULL,
    source_record INTEGER NOT NULL CHECK (source_record > 0),
    row_hash TEXT NOT NULL CHECK (row_hash ~ '^[0-9a-f]{64}$'),
    nome_imovel TEXT,
    setor_atuacao TEXT,
    pr_receita_imovel NUMERIC,
    pr_receitas_fii NUMERIC,
    CONSTRAINT fk_fii_inquilino_filing FOREIGN KEY (filing_id, cnpj, data_referencia, versao)
        REFERENCES public.cvm_fii_locacao_filing (id, cnpj, data_referencia, versao),
    CONSTRAINT uq_fii_inquilino_occurrence UNIQUE (filing_id, source_record)
);

CREATE TABLE IF NOT EXISTS public.cvm_fii_contrato_locacao (
    filing_id BIGINT NOT NULL,
    cnpj TEXT NOT NULL,
    data_referencia DATE NOT NULL,
    versao INTEGER NOT NULL,
    source_record INTEGER NOT NULL CHECK (source_record > 0),
    row_hash TEXT NOT NULL CHECK (row_hash ~ '^[0-9a-f]{64}$'),
    nome_endereco_imovel TEXT,
    caracteristicas_contratuais TEXT,
    CONSTRAINT fk_fii_contrato_filing FOREIGN KEY (filing_id, cnpj, data_referencia, versao)
        REFERENCES public.cvm_fii_locacao_filing (id, cnpj, data_referencia, versao),
    CONSTRAINT uq_fii_contrato_occurrence UNIQUE (filing_id, source_record)
);

-- Rows held back, by reason. No source text, so no malformed identifier is kept.
CREATE TABLE IF NOT EXISTS public.cvm_fii_locacao_reject (
    release_id BIGINT NOT NULL,
    kind TEXT NOT NULL,
    source_record INTEGER NOT NULL CHECK (source_record > 0),
    row_hash TEXT NOT NULL CHECK (row_hash ~ '^[0-9a-f]{64}$'),
    reason TEXT NOT NULL,
    cnpj TEXT NOT NULL CHECK (cnpj ~ '^[0-9]{14}$'),
    data_referencia DATE NOT NULL,
    CONSTRAINT fk_fii_locacao_reject_member FOREIGN KEY (release_id, kind)
        REFERENCES public.cvm_fii_locacao_member (release_id, kind),
    CONSTRAINT uq_fii_locacao_reject UNIQUE (release_id, kind, source_record)
);

COMMENT ON TABLE public.cvm_fii_inquilino_setor IS
    'FII quarterly report, tenant sectors per finished rental property, as filed. One row per source line of a filing version, identical lines included. Percentages are fractions as filed: the source dictionary gives no description. A sector is not a tenant. Internal, no client grant.';
COMMENT ON TABLE public.cvm_fii_contrato_locacao IS
    'FII quarterly report, contract characteristics per finished rental property, as filed. Free text only: the source publishes no term, area, amount or weight. One row is one description, not one lease. Internal, no client grant.';

DO $grants$
DECLARE
    tbl TEXT;
    role_name TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'cvm_fii_locacao_release', 'cvm_fii_locacao_member', 'cvm_fii_locacao_filing',
        'cvm_fii_inquilino_setor', 'cvm_fii_contrato_locacao', 'cvm_fii_locacao_reject'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', tbl);
        EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC', tbl);
        FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api', 'api_gateway'] LOOP
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = role_name) THEN
                EXECUTE format('REVOKE ALL ON public.%I FROM %I', tbl, role_name);
            END IF;
        END LOOP;
    END LOOP;
END
$grants$;

-- #1526. Share buyback programmes of listed companies, from the one daily file
-- that holds every programme. A release is one observation of its three
-- members. The source has no version, so a programme row here is one observed
-- state of the programme with all its lines. It is written only when that state
-- changed: A -> B -> A keeps three states, an unchanged replay adds nothing.
-- Nothing here is ever updated or deleted. No row is loaded by any schedule.
CREATE TABLE IF NOT EXISTS public.cvm_cia_recompra_release (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    first_observed_at TIMESTAMPTZ NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    published_at TIMESTAMPTZ, -- NULL unless independently verified
    archive_sha256 TEXT NOT NULL CHECK (archive_sha256 ~ '^[0-9a-f]{64}$'),
    source_url TEXT NOT NULL,
    parser_version INTEGER NOT NULL,
    programmes INTEGER NOT NULL CHECK (programmes > 0),
    receipt JSONB NOT NULL, -- every reviewed count and hash, aggregates only
    CONSTRAINT uq_cia_recompra_observation UNIQUE (first_observed_at)
);

CREATE TABLE IF NOT EXISTS public.cvm_cia_recompra_member (
    release_id BIGINT NOT NULL REFERENCES public.cvm_cia_recompra_release (id),
    kind TEXT NOT NULL CHECK (kind IN ('programa', 'quantidade', 'intermediario')),
    member_name TEXT NOT NULL,
    member_sha256 TEXT NOT NULL CHECK (member_sha256 ~ '^[0-9a-f]{64}$'),
    member_bytes BIGINT NOT NULL CHECK (member_bytes > 0),
    source_rows INTEGER NOT NULL CHECK (source_rows > 0),
    accepted_rows INTEGER NOT NULL CHECK (accepted_rows >= 0),
    rejected_rows INTEGER NOT NULL CHECK (rejected_rows >= 0),
    CONSTRAINT uq_cia_recompra_member UNIQUE (release_id, kind),
    CONSTRAINT ck_cia_recompra_member_rows CHECK (source_rows = accepted_rows + rejected_rows)
);

CREATE TABLE IF NOT EXISTS public.cvm_cia_recompra_programa (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    release_id BIGINT NOT NULL REFERENCES public.cvm_cia_recompra_release (id),
    id_programa INTEGER NOT NULL CHECK (id_programa > 0),
    cnpj TEXT NOT NULL CHECK (cnpj ~ '^[0-9]{14}$'),
    nome_companhia TEXT,
    data_deliberacao DATE NOT NULL,
    data_final_prazo DATE,
    situacao TEXT,
    tipo_operacao TEXT,
    motivo TEXT,
    finalidade_compra TEXT,
    quantidade_acoes_ordinarias NUMERIC(38) CHECK (quantidade_acoes_ordinarias >= 0),
    quantidade_acoes_preferenciais NUMERIC(38) CHECK (quantidade_acoes_preferenciais >= 0),
    source_record INTEGER NOT NULL CHECK (source_record > 0),
    row_hash TEXT NOT NULL CHECK (row_hash ~ '^[0-9a-f]{64}$'),
    quantity_rows INTEGER NOT NULL CHECK (quantity_rows >= 0),
    intermediary_rows INTEGER NOT NULL CHECK (intermediary_rows >= 0),
    content_sha256 TEXT NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    CONSTRAINT uq_cia_recompra_programa UNIQUE (release_id, id_programa),
    CONSTRAINT uq_cia_recompra_programa_version UNIQUE (id, id_programa)
);
CREATE INDEX IF NOT EXISTS idx_cia_recompra_programa_company
    ON public.cvm_cia_recompra_programa (cnpj, id_programa);
CREATE INDEX IF NOT EXISTS idx_cia_recompra_programa_versions
    ON public.cvm_cia_recompra_programa (id_programa, release_id);

CREATE TABLE IF NOT EXISTS public.cvm_cia_recompra_quantidade (
    version_id BIGINT NOT NULL,
    id_programa INTEGER NOT NULL,
    source_record INTEGER NOT NULL CHECK (source_record > 0),
    row_hash TEXT NOT NULL CHECK (row_hash ~ '^[0-9a-f]{64}$'),
    tipo_acao TEXT NOT NULL CHECK (tipo_acao IN ('ORDINÁRIAS', 'PREFERENCIAIS')),
    classe_acao TEXT,
    quantidade_circulacao NUMERIC(38) CHECK (quantidade_circulacao >= 0),
    quantidade_operacao NUMERIC(38) NOT NULL CHECK (quantidade_operacao >= 0),
    CONSTRAINT fk_cia_recompra_quantidade_version FOREIGN KEY (version_id, id_programa)
        REFERENCES public.cvm_cia_recompra_programa (id, id_programa),
    CONSTRAINT uq_cia_recompra_quantidade UNIQUE (version_id, source_record)
);

CREATE TABLE IF NOT EXISTS public.cvm_cia_recompra_intermediario (
    version_id BIGINT NOT NULL,
    id_programa INTEGER NOT NULL,
    source_record INTEGER NOT NULL CHECK (source_record > 0),
    row_hash TEXT NOT NULL CHECK (row_hash ~ '^[0-9a-f]{64}$'),
    cnpj_intermediario TEXT CHECK (cnpj_intermediario ~ '^[0-9]{14}$'),
    intermediario TEXT,
    CONSTRAINT ck_cia_recompra_intermediario_private
        CHECK (cnpj_intermediario IS NOT NULL OR intermediario IS NULL),
    CONSTRAINT fk_cia_recompra_intermediario_version FOREIGN KEY (version_id, id_programa)
        REFERENCES public.cvm_cia_recompra_programa (id, id_programa),
    CONSTRAINT uq_cia_recompra_intermediario UNIQUE (version_id, source_record)
);

-- Programmes seen before that this release no longer lists. Absence is not
-- cancellation: the source gives no reason and no list of withdrawals.
CREATE TABLE IF NOT EXISTS public.cvm_cia_recompra_absence (
    release_id BIGINT NOT NULL REFERENCES public.cvm_cia_recompra_release (id),
    id_programa INTEGER NOT NULL CHECK (id_programa > 0),
    CONSTRAINT uq_cia_recompra_absence UNIQUE (release_id, id_programa)
);

-- Rows held back, by reason. No source text, so no malformed identifier is kept.
CREATE TABLE IF NOT EXISTS public.cvm_cia_recompra_reject (
    release_id BIGINT NOT NULL,
    kind TEXT NOT NULL,
    source_record INTEGER NOT NULL CHECK (source_record > 0),
    row_hash TEXT NOT NULL CHECK (row_hash ~ '^[0-9a-f]{64}$'),
    reason TEXT NOT NULL,
    id_programa INTEGER NOT NULL CHECK (id_programa > 0),
    CONSTRAINT fk_cia_recompra_reject_member FOREIGN KEY (release_id, kind)
        REFERENCES public.cvm_cia_recompra_member (release_id, kind),
    CONSTRAINT uq_cia_recompra_reject UNIQUE (release_id, kind, source_record)
);

COMMENT ON TABLE public.cvm_cia_recompra_programa IS
    'Share buyback and disposal programmes of listed companies, as filed. One row per observed state of a programme. Quantities are an authorised ceiling: the source publishes no execution. situacao is as filed and says nothing about an early end. nome_companhia is the current name, also on old programmes. Internal, no client grant.';
COMMENT ON TABLE public.cvm_cia_recompra_quantidade IS
    'Authorised quantity per share type and class of one programme state, in the unit filed. quantidade_circulacao has no date in the source and is 0 on programmes before 2001. Internal, no client grant.';
COMMENT ON TABLE public.cvm_cia_recompra_intermediario IS
    'Brokers named by one programme state. No quantity is attributed to a broker. A line with an unusable identifier is kept without identifier and name. Internal, no client grant.';

DO $grants$
DECLARE
    tbl TEXT;
    role_name TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY[
        'cvm_cia_recompra_release', 'cvm_cia_recompra_member', 'cvm_cia_recompra_programa',
        'cvm_cia_recompra_quantidade', 'cvm_cia_recompra_intermediario',
        'cvm_cia_recompra_absence', 'cvm_cia_recompra_reject'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', tbl);
        EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC', tbl);
        FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api', 'api_gateway'] LOOP
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = role_name) THEN
                EXECUTE format('REVOKE ALL ON public.%I FROM %I', tbl, role_name);
            END IF;
        END LOOP;
    END LOOP;
END
$grants$;

-- CVM FRE historical members (#1512, group A; migration 126): the 25 members of the yearly
-- FRE ZIP (CIA_ABERTA/DOC/FRE) that the source stopped publishing in 2016, 2022
-- or 2023, as filed. Backfill only.
-- Each table is keyed on the document (cnpj_companhia, id_documento, versao)
-- plus the member's natural row key, or ordinal, the row's position, where the
-- source has none. Landing tables: RLS on, no client grant.
CREATE TABLE IF NOT EXISTS cvm_fre_participacao_sociedade_valorizacao_acao (
    cnpj_companhia                      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                     DATE    NOT NULL,
    versao                              INT     NOT NULL CHECK (versao >= 1),
    id_documento                        BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                      TEXT,
    id_sociedade                        BIGINT  NOT NULL CHECK (id_sociedade >= 1),
    data_encerramento                   DATE    NOT NULL,
    variacao_percentual_valor_contabil  NUMERIC,
    variacao_percentual_valor_mercado   NUMERIC,
    valor_montante_dividendos_recebidos NUMERIC,
    fetched_at                          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_participacao_sociedade_valorizacao_acao UNIQUE (cnpj_companhia, id_documento, versao, id_sociedade, data_encerramento)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_participacao_sociedade_valorizacao_acao_ref
    ON cvm_fre_participacao_sociedade_valorizacao_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_participacao_sociedade_valorizacao_acao IS
    'CVM FRE change in value of, and dividends from, each stake per year end (fre_cia_aberta_participacao_sociedade_valorizacao_acao_<year>.csv, 2010 to 2023), as filed. Row key within the document version: id_sociedade, data_encerramento. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_ativo_intangivel (
    cnpj_companhia             TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia            DATE    NOT NULL,
    versao                     INT     NOT NULL CHECK (versao >= 1),
    id_documento               BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                    INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia             TEXT,
    tipo_ativo                 TEXT,
    descricao_ativo            TEXT,
    duracao                    TEXT,
    evento_perda_direito       TEXT,
    consequencia_perda_direito TEXT,
    fetched_at                 TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_ativo_intangivel UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_ativo_intangivel_ref
    ON cvm_fre_ativo_intangivel (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_ativo_intangivel IS
    'CVM FRE intangible assets: trademarks, patents, concessions and licences, with duration and loss events (fre_cia_aberta_ativo_intangivel_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_informacao_financeira (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE    NOT NULL,
    codigo_conta                 TEXT    NOT NULL,
    descricao_conta              TEXT,
    valor                        NUMERIC,
    informacao_financeira        TEXT,
    tipo_moeda                   TEXT,
    escala_moeda                 TEXT,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_informacao_financeira UNIQUE (cnpj_companhia, id_documento, versao, data_fim_exercicio_social, codigo_conta)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_informacao_financeira_ref
    ON cvm_fre_informacao_financeira (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_informacao_financeira IS
    'CVM FRE selected financial information per fiscal year (fre_cia_aberta_informacao_financeira_<year>.csv, 2010 to 2023), as filed. Row key within the document version: data_fim_exercicio_social, codigo_conta. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_ativo_imobilizado (
    cnpj_companhia      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia     DATE    NOT NULL,
    versao              INT     NOT NULL CHECK (versao >= 1),
    id_documento        BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal             INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia      TEXT,
    descricao_bem_ativo TEXT,
    pais                TEXT,
    uf                  TEXT,
    municipio           TEXT,
    tipo_propriedade    TEXT,
    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_ativo_imobilizado UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_ativo_imobilizado_ref
    ON cvm_fre_ativo_imobilizado (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_ativo_imobilizado IS
    'CVM FRE relevant fixed assets by place and form of ownership (fre_cia_aberta_ativo_imobilizado_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_volume_valor_mobiliario (
    cnpj_companhia                   TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                  DATE    NOT NULL,
    versao                           INT     NOT NULL CHECK (versao >= 1),
    id_documento                     BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                          INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                   TEXT,
    data_inicio_exercicio_social     DATE,
    data_fim_exercicio_social        DATE,
    data_fim_trimestre               DATE,
    valor_mobiliario                 TEXT,
    mercado_valor_mobiliario         TEXT,
    entidade_administradora_mercado  TEXT,
    especie_acao                     TEXT,
    classe_acao_preferencial         TEXT,
    descricao_outro_valor_mobiliario TEXT,
    valor_volume_negociado           NUMERIC,
    valor_maior_cotacao              NUMERIC,
    valor_menor_cotacao              NUMERIC,
    escala_cotacao                   TEXT,
    valor_cotacao_media              NUMERIC,
    fetched_at                       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_volume_valor_mobiliario UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_volume_valor_mobiliario_ref
    ON cvm_fre_volume_valor_mobiliario (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_volume_valor_mobiliario IS
    'CVM FRE volume traded and price range of each security per quarter (fre_cia_aberta_volume_valor_mobiliario_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_distribuicao_dividendos_classe_acao (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    especie_acao                 TEXT,
    classe_acao                  TEXT,
    dividendo_distribuido        TEXT,
    montante                     NUMERIC,
    data_pagamento_dividendo     DATE,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_distribuicao_dividendos_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_distribuicao_dividendos_classe_acao_ref
    ON cvm_fre_distribuicao_dividendos_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_distribuicao_dividendos_classe_acao IS
    'CVM FRE dividends and interest on equity per share class and payment date (fre_cia_aberta_distribuicao_dividendos_classe_acao_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_aumento (
    cnpj_companhia                      TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                     DATE    NOT NULL,
    versao                              INT     NOT NULL CHECK (versao >= 1),
    id_documento                        BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                      TEXT,
    id_capital_social_aumento           BIGINT  NOT NULL CHECK (id_capital_social_aumento >= 1),
    data_deliberacao                    DATE,
    orgao_deliberacao_aumento           TEXT,
    data_emissao                        DATE,
    valor_total_emissao                 NUMERIC,
    tipo_subscricao                     TEXT,
    quantidade_acoes_ordinarias         NUMERIC,
    quantidade_acoes_preferenciais      NUMERIC,
    quantidade_total_acoes              NUMERIC,
    subscricao_capital_anterior         NUMERIC,
    fator_cotacao                       TEXT,
    preco_emissao                       NUMERIC,
    criterio_determinacao_preco_emissao TEXT,
    forma_integralizacao                TEXT,
    fetched_at                          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_aumento UNIQUE (cnpj_companhia, id_documento, versao, id_capital_social_aumento)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_aumento_ref
    ON cvm_fre_capital_social_aumento (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_aumento IS
    'CVM FRE capital increases: date, amount, shares issued, price and form of payment (fre_cia_aberta_capital_social_aumento_<year>.csv, 2010 to 2023), as filed. Row key within the document version: id_capital_social_aumento. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_auditor_responsavel (
    cnpj_companhia                  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                 DATE    NOT NULL,
    versao                          INT     NOT NULL CHECK (versao >= 1),
    id_documento                    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                  TEXT,
    id_auditor                      BIGINT  CHECK (id_auditor >= 1),
    data_inicio_responsavel_tecnico DATE,
    data_fim_responsavel_tecnico    DATE,
    responsavel_tecnico             TEXT,
    cpf_responsavel_tecnico         TEXT    CHECK (cpf_responsavel_tecnico ~ '^[0-9]{11}$'),
    fetched_at                      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_auditor_responsavel UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_auditor_responsavel_ref
    ON cvm_fre_auditor_responsavel (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_auditor_responsavel IS
    'CVM FRE technical partner of the independent auditor, CPF stored, no contact data (fre_cia_aberta_auditor_responsavel_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. cpf_responsavel_tecnico holds only 11 digits with valid check digits, else NULL. The address, phone, fax and e-mail columns of the source are not stored. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_distribuicao_dividendos (
    cnpj_companhia                               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                              DATE    NOT NULL,
    versao                                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                               TEXT,
    data_inicio_exercicio_social                 DATE,
    data_fim_exercicio_social                    DATE    NOT NULL,
    lucro_liquido_ajustado                       NUMERIC,
    taxa_retorno_patrimonio_liquido_emissor      NUMERIC,
    lucro_liquido_retido                         NUMERIC,
    dividendo_distribuido_lucro_liquido_ajustado NUMERIC,
    dividendo_distribuido_total                  NUMERIC,
    data_aprovacao_retencao                      DATE,
    fetched_at                                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_distribuicao_dividendos UNIQUE (cnpj_companhia, id_documento, versao, data_fim_exercicio_social)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_distribuicao_dividendos_ref
    ON cvm_fre_distribuicao_dividendos (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_distribuicao_dividendos IS
    'CVM FRE net income, dividends and retained earnings per fiscal year (fre_cia_aberta_distribuicao_dividendos_<year>.csv, 2010 to 2023), as filed. Row key within the document version: data_fim_exercicio_social. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_obrigacao (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia               TEXT,
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    tipo_obrigacao               TEXT,
    tipo_garantia                TEXT,
    descricao_outras_garantias   TEXT,
    divida_inferior_1_ano        NUMERIC,
    divida_1a3anos               NUMERIC,
    divida_3a5anos               NUMERIC,
    divida_superior_5anos        NUMERIC,
    divida_total                 NUMERIC,
    observacao                   TEXT,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_obrigacao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_obrigacao_ref
    ON cvm_fre_obrigacao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_obrigacao IS
    'CVM FRE debt by type, guarantee and maturity band (fre_cia_aberta_obrigacao_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_grupo_economico_reestruturacao (
    cnpj_companhia     TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia    DATE    NOT NULL,
    versao             INT     NOT NULL CHECK (versao >= 1),
    id_documento       BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal            INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia     TEXT,
    data_operacao      DATE,
    descricao_operacao TEXT,
    evento_societario  TEXT,
    fetched_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_grupo_economico_reestruturacao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_grupo_economico_reestruturacao_ref
    ON cvm_fre_grupo_economico_reestruturacao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_grupo_economico_reestruturacao IS
    'CVM FRE corporate restructurings of the economic group (fre_cia_aberta_grupo_economico_reestruturacao_<year>.csv, 2010 to 2016), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_direito_acao (
    cnpj_companhia                                  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                                 DATE    NOT NULL,
    versao                                          INT     NOT NULL CHECK (versao >= 1),
    id_documento                                    BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                                         INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                                  TEXT,
    especie_acao                                    TEXT,
    classe_acao_preferencial                        TEXT,
    percentual_tag_along                            NUMERIC,
    direito_dividendo                               TEXT,
    direito_voto                                    TEXT,
    conversibilidade                                TEXT,
    descricao_voto_restrito                         TEXT,
    condicao_conversibilidade_efeito_capital_social TEXT,
    direito_reembolso_capital                       TEXT,
    restricao_circulacao                            TEXT,
    caracteristicas_reembolso_capital               TEXT,
    descricao_restricao_circulacao                  TEXT,
    resgatavel                                      TEXT,
    hipotese_resgate_formula_calculo                TEXT,
    condicao_alteracao_direitos                     TEXT,
    outras_caracteristicas_relevantes               TEXT,
    fetched_at                                      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_direito_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_direito_acao_ref
    ON cvm_fre_direito_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_direito_acao IS
    'CVM FRE rights of each share class: tag along, dividends, vote, conversion and redemption (fre_cia_aberta_direito_acao_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_endividamento (
    cnpj_companhia               TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia              DATE    NOT NULL,
    versao                       INT     NOT NULL CHECK (versao >= 1),
    id_documento                 BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                      INT     NOT NULL CHECK (ordinal >= 1),
    data_inicio_exercicio_social DATE,
    data_fim_exercicio_social    DATE,
    passivo                      NUMERIC,
    indice_endividamento         NUMERIC,
    tipo_indice                  TEXT,
    descricao_outro_indice       TEXT,
    fetched_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_endividamento UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_endividamento_ref
    ON cvm_fre_endividamento (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_endividamento IS
    'CVM FRE total liabilities and debt ratios per fiscal year (fre_cia_aberta_endividamento_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_politica_negociacao_cargo (
    cnpj_companhia         TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia        DATE    NOT NULL,
    versao                 INT     NOT NULL CHECK (versao >= 1),
    id_documento           BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia         TEXT,
    id_politica            BIGINT  CHECK (id_politica >= 1),
    cargo_pessoa_vinculada TEXT,
    fetched_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_politica_negociacao_cargo UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_politica_negociacao_cargo_ref
    ON cvm_fre_politica_negociacao_cargo (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_politica_negociacao_cargo IS
    'CVM FRE positions bound by each securities trading policy (fre_cia_aberta_politica_negociacao_cargo_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_historico_emissor (
    cnpj_companhia                  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                 DATE    NOT NULL,
    versao                          INT     NOT NULL CHECK (versao >= 1),
    id_documento                    BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                  TEXT,
    data_constituicao_emissor       DATE,
    forma_constituicao_emissor      TEXT,
    sigla_pais_constituicao_emissor TEXT,
    pais_constituicao_emissor       TEXT,
    prazo_duracao_emissor           DATE,
    data_registro_emissor           DATE,
    requisicao_registro_emissor     TEXT,
    fetched_at                      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_historico_emissor UNIQUE (cnpj_companhia, id_documento, versao)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_historico_emissor_ref
    ON cvm_fre_historico_emissor (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_historico_emissor IS
    'CVM FRE issuer history: incorporation, country, duration and registration (fre_cia_aberta_historico_emissor_<year>.csv, 2010 to 2023), as filed. One row per document version. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio (
    cnpj_companhia                TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia               DATE    NOT NULL,
    versao                        INT     NOT NULL CHECK (versao >= 1),
    id_documento                  BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                       INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                TEXT,
    valor_mobiliario              TEXT,
    especie_acao                  TEXT,
    tipo_classe_acao_preferencial TEXT,
    descricao_valor_mobiliario    TEXT,
    quantidade_valor_mobiliario   NUMERIC,
    valor_preco_medio             NUMERIC,
    data_aquisicao                DATE,
    percentual_circulacao         NUMERIC,
    escala_cotacao                TEXT,
    fetched_at                    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio_ref
    ON cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio IS
    'CVM FRE securities held in treasury at the last year end (fre_cia_aberta_valor_mobiliario_tesouraria_ultimo_exercicio_<year>.csv, 2010 to 2016), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_valor_mobiliario_tesouraria_movimentacao (
    cnpj_companhia                                    TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                                   DATE    NOT NULL,
    versao                                            INT     NOT NULL CHECK (versao >= 1),
    id_documento                                      BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                                           INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                                    TEXT,
    data_inicio_exercicio_social                      DATE,
    data_fim_exercicio_social                         DATE,
    valor_mobiliario                                  TEXT,
    especie_acao                                      TEXT,
    tipo_classe_acao_preferencial                     TEXT,
    descricao_valor_mobiliario                        TEXT,
    escala_cotacao                                    TEXT,
    quantidade_inicial                                NUMERIC,
    valor_total_inicial                               NUMERIC,
    valor_preco_medio_inicial                         NUMERIC,
    quantidade_adquirida                              NUMERIC,
    valor_total_adquirido                             NUMERIC,
    valor_preco_medio_adquirido                       NUMERIC,
    quantidade_alienada                               NUMERIC,
    valor_total_alienado                              NUMERIC,
    valor_preco_medio_alienado                        NUMERIC,
    quantidade_cancelada                              NUMERIC,
    valor_total_cancelado                             NUMERIC,
    valor_preco_medio_cancelado                       NUMERIC,
    quantidade_final                                  NUMERIC,
    valor_total_final                                 NUMERIC,
    valor_preco_medio_final                           NUMERIC,
    percentual_relacao_valores_mobiliarios_circulacao NUMERIC,
    fetched_at                                        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_valor_mobiliario_tesouraria_movimentacao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_valor_mobiliario_tesouraria_movimentacao_ref
    ON cvm_fre_valor_mobiliario_tesouraria_movimentacao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_valor_mobiliario_tesouraria_movimentacao IS
    'CVM FRE treasury securities: opening balance, purchases, sales, cancellations and closing balance (fre_cia_aberta_valor_mobiliario_tesouraria_movimentacao_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_politica_negociacao (
    cnpj_companhia                     TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                    DATE    NOT NULL,
    versao                             INT     NOT NULL CHECK (versao >= 1),
    id_documento                       BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                     TEXT,
    id_politica                        BIGINT  NOT NULL CHECK (id_politica >= 1),
    data_aprovacao                     DATE,
    orgao_aprovacao                    TEXT,
    principais_caracteristicas         TEXT,
    vedacao_procedimentos_fiscalizacao TEXT,
    fetched_at                         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_politica_negociacao UNIQUE (cnpj_companhia, id_documento, versao, id_politica)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_politica_negociacao_ref
    ON cvm_fre_politica_negociacao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_politica_negociacao IS
    'CVM FRE securities trading policies: approval, main features and blackout rules (fre_cia_aberta_politica_negociacao_<year>.csv, 2010 to 2023), as filed. Row key within the document version: id_politica. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_plano_recompra_classe_acao (
    cnpj_companhia                TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia               DATE    NOT NULL,
    versao                        INT     NOT NULL CHECK (versao >= 1),
    id_documento                  BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                       INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                TEXT,
    id_plano_recompra             BIGINT  CHECK (id_plano_recompra >= 1),
    especie_acao                  TEXT,
    tipo_classe_acao_preferencial TEXT,
    quantidade_adquirida          NUMERIC,
    escala_cotacao                TEXT,
    quantidade_prevista           NUMERIC,
    valor_preco_medio             NUMERIC,
    percentual_previsto           NUMERIC,
    percentual_adquirido          NUMERIC,
    fetched_at                    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_plano_recompra_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_plano_recompra_classe_acao_ref
    ON cvm_fre_plano_recompra_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_plano_recompra_classe_acao IS
    'CVM FRE share buyback plans per share class: planned and bought (fre_cia_aberta_plano_recompra_classe_acao_<year>.csv, 2010 to 2023), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_plano_recompra (
    cnpj_companhia                     TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                    DATE    NOT NULL,
    versao                             INT     NOT NULL CHECK (versao >= 1),
    id_documento                       BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                     TEXT,
    id_plano_recompra                  BIGINT  NOT NULL CHECK (id_plano_recompra >= 1),
    data_deliberacao                   DATE,
    data_inicio_recompra               DATE,
    data_fim_recompra                  DATE,
    valor_reserva_disponivel_recompra  NUMERIC,
    outras_caracteristicas_importantes TEXT,
    fetched_at                         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_plano_recompra UNIQUE (cnpj_companhia, id_documento, versao, id_plano_recompra)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_plano_recompra_ref
    ON cvm_fre_plano_recompra (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_plano_recompra IS
    'CVM FRE share buyback plans: decision, period and reserves available (fre_cia_aberta_plano_recompra_<year>.csv, 2010 to 2023), as filed. Row key within the document version: id_plano_recompra. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_desdobramento (
    cnpj_companhia                                  TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                                 DATE    NOT NULL,
    versao                                          INT     NOT NULL CHECK (versao >= 1),
    id_documento                                    BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                                  TEXT,
    id_capital_social_desdobramento                 BIGINT  NOT NULL CHECK (id_capital_social_desdobramento >= 1),
    data_aprovacao                                  DATE,
    tipo_evento                                     TEXT,
    quantidade_acoes_ordinarias_antes_aprovacao     NUMERIC,
    quantidade_acoes_preferenciais_antes_aprovacao  NUMERIC,
    quantidade_total_acoes_antes_aprovacao          NUMERIC,
    quantidade_acoes_ordinarias_depois_aprovacao    NUMERIC,
    quantidade_acoes_preferenciais_depois_aprovacao NUMERIC,
    quantidade_total_acoes_depois_aprovacao         NUMERIC,
    fetched_at                                      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_desdobramento UNIQUE (cnpj_companhia, id_documento, versao, id_capital_social_desdobramento)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_desdobramento_ref
    ON cvm_fre_capital_social_desdobramento (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_desdobramento IS
    'CVM FRE stock splits, reverse splits and bonus shares: share counts before and after (fre_cia_aberta_capital_social_desdobramento_<year>.csv, 2010 to 2023), as filed. Row key within the document version: id_capital_social_desdobramento. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_aumento_classe_acao (
    cnpj_companhia                TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia               DATE    NOT NULL,
    versao                        INT     NOT NULL CHECK (versao >= 1),
    id_documento                  BIGINT  NOT NULL CHECK (id_documento >= 1),
    ordinal                       INT     NOT NULL CHECK (ordinal >= 1),
    nome_companhia                TEXT,
    id_capital_social_aumento     BIGINT  CHECK (id_capital_social_aumento >= 1),
    tipo_classe_acao_preferencial TEXT,
    quantidade_acoes              NUMERIC,
    fetched_at                    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_aumento_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_aumento_classe_acao_ref
    ON cvm_fre_capital_social_aumento_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_aumento_classe_acao IS
    'CVM FRE capital increases per preferred share class (fre_cia_aberta_capital_social_aumento_classe_acao_<year>.csv, 2010 to 2022), as filed. No natural key: ordinal is the 1-based position of the row within its document version in source order, counted before any dropped row. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_reducao (
    cnpj_companhia                 TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                DATE    NOT NULL,
    versao                         INT     NOT NULL CHECK (versao >= 1),
    id_documento                   BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                 TEXT,
    id_capital_social_reducao      BIGINT  NOT NULL CHECK (id_capital_social_reducao >= 1),
    data_deliberacao               DATE,
    data_reducao                   DATE,
    valor_total_reducao            NUMERIC,
    quantidade_acoes_ordinarias    NUMERIC,
    quantidade_acoes_preferenciais NUMERIC,
    quantidade_total_acoes         NUMERIC,
    reducao_capital_anterior       NUMERIC,
    valor_restituido_por_acao      NUMERIC,
    forma_restituicao              TEXT,
    razao_reducao                  TEXT,
    fetched_at                     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_reducao UNIQUE (cnpj_companhia, id_documento, versao, id_capital_social_reducao)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_reducao_ref
    ON cvm_fre_capital_social_reducao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_reducao IS
    'CVM FRE capital reductions: date, amount, shares cancelled and reason (fre_cia_aberta_capital_social_reducao_<year>.csv, 2010 to 2023), as filed. Row key within the document version: id_capital_social_reducao. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_desdobramento_classe_acao (
    cnpj_companhia                    TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia                   DATE    NOT NULL,
    versao                            INT     NOT NULL CHECK (versao >= 1),
    id_documento                      BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                    TEXT,
    id_capital_social_desdobramento   BIGINT  NOT NULL CHECK (id_capital_social_desdobramento >= 1),
    tipo_classe_acao_preferencial     TEXT    NOT NULL,
    quantidade_acoes_antes_aprovacao  NUMERIC,
    quantidade_acoes_depois_aprovacao NUMERIC,
    fetched_at                        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_desdobramento_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, id_capital_social_desdobramento, tipo_classe_acao_preferencial)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_desdobramento_classe_acao_ref
    ON cvm_fre_capital_social_desdobramento_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_desdobramento_classe_acao IS
    'CVM FRE stock splits, reverse splits and bonus shares per preferred share class (fre_cia_aberta_capital_social_desdobramento_classe_acao_<year>.csv, 2010 to 2022), as filed. Row key within the document version: id_capital_social_desdobramento, tipo_classe_acao_preferencial. Landing table, no client grant.';

CREATE TABLE IF NOT EXISTS cvm_fre_capital_social_reducao_classe_acao (
    cnpj_companhia                TEXT    NOT NULL CHECK (cnpj_companhia ~ '^[0-9]{14}$'),
    data_referencia               DATE    NOT NULL,
    versao                        INT     NOT NULL CHECK (versao >= 1),
    id_documento                  BIGINT  NOT NULL CHECK (id_documento >= 1),
    nome_companhia                TEXT,
    id_capital_social_reducao     BIGINT  NOT NULL CHECK (id_capital_social_reducao >= 1),
    tipo_classe_acao_preferencial TEXT    NOT NULL,
    quantidade_acoes              NUMERIC,
    fetched_at                    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_cvm_fre_capital_social_reducao_classe_acao UNIQUE (cnpj_companhia, id_documento, versao, id_capital_social_reducao, tipo_classe_acao_preferencial)
);
CREATE INDEX IF NOT EXISTS idx_cvm_fre_capital_social_reducao_classe_acao_ref
    ON cvm_fre_capital_social_reducao_classe_acao (data_referencia, cnpj_companhia, id_documento, versao);
COMMENT ON TABLE cvm_fre_capital_social_reducao_classe_acao IS
    'CVM FRE capital reductions per preferred share class (fre_cia_aberta_capital_social_reducao_classe_acao_<year>.csv, 2010 to 2022), as filed. Row key within the document version: id_capital_social_reducao, tipo_classe_acao_preferencial. Landing table, no client grant.';

ALTER TABLE cvm_fre_participacao_sociedade_valorizacao_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_ativo_intangivel ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_informacao_financeira ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_ativo_imobilizado ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_volume_valor_mobiliario ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_distribuicao_dividendos_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_aumento ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_auditor_responsavel ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_distribuicao_dividendos ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_obrigacao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_grupo_economico_reestruturacao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_direito_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_endividamento ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_politica_negociacao_cargo ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_historico_emissor ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_valor_mobiliario_tesouraria_movimentacao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_politica_negociacao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_plano_recompra_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_plano_recompra ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_desdobramento ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_aumento_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_reducao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_desdobramento_classe_acao ENABLE ROW LEVEL SECURITY;
ALTER TABLE cvm_fre_capital_social_reducao_classe_acao ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON
    cvm_fre_participacao_sociedade_valorizacao_acao,
    cvm_fre_ativo_intangivel,
    cvm_fre_informacao_financeira,
    cvm_fre_ativo_imobilizado,
    cvm_fre_volume_valor_mobiliario,
    cvm_fre_distribuicao_dividendos_classe_acao,
    cvm_fre_capital_social_aumento,
    cvm_fre_auditor_responsavel,
    cvm_fre_distribuicao_dividendos,
    cvm_fre_obrigacao,
    cvm_fre_grupo_economico_reestruturacao,
    cvm_fre_direito_acao,
    cvm_fre_endividamento,
    cvm_fre_politica_negociacao_cargo,
    cvm_fre_historico_emissor,
    cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio,
    cvm_fre_valor_mobiliario_tesouraria_movimentacao,
    cvm_fre_politica_negociacao,
    cvm_fre_plano_recompra_classe_acao,
    cvm_fre_plano_recompra,
    cvm_fre_capital_social_desdobramento,
    cvm_fre_capital_social_aumento_classe_acao,
    cvm_fre_capital_social_reducao,
    cvm_fre_capital_social_desdobramento_classe_acao,
    cvm_fre_capital_social_reducao_classe_acao
    FROM PUBLIC;
DO $grants$
DECLARE
    role_name TEXT;
    tbl TEXT;
    tables CONSTANT TEXT[] := ARRAY[
        'cvm_fre_participacao_sociedade_valorizacao_acao',
        'cvm_fre_ativo_intangivel',
        'cvm_fre_informacao_financeira',
        'cvm_fre_ativo_imobilizado',
        'cvm_fre_volume_valor_mobiliario',
        'cvm_fre_distribuicao_dividendos_classe_acao',
        'cvm_fre_capital_social_aumento',
        'cvm_fre_auditor_responsavel',
        'cvm_fre_distribuicao_dividendos',
        'cvm_fre_obrigacao',
        'cvm_fre_grupo_economico_reestruturacao',
        'cvm_fre_direito_acao',
        'cvm_fre_endividamento',
        'cvm_fre_politica_negociacao_cargo',
        'cvm_fre_historico_emissor',
        'cvm_fre_valor_mobiliario_tesouraria_ultimo_exercicio',
        'cvm_fre_valor_mobiliario_tesouraria_movimentacao',
        'cvm_fre_politica_negociacao',
        'cvm_fre_plano_recompra_classe_acao',
        'cvm_fre_plano_recompra',
        'cvm_fre_capital_social_desdobramento',
        'cvm_fre_capital_social_aumento_classe_acao',
        'cvm_fre_capital_social_reducao',
        'cvm_fre_capital_social_desdobramento_classe_acao',
        'cvm_fre_capital_social_reducao_classe_acao'
    ];
BEGIN
    FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated', 'silo_api'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
            FOREACH tbl IN ARRAY tables LOOP
                EXECUTE format('REVOKE ALL ON %I FROM %I', tbl, role_name);
            END LOOP;
        END IF;
    END LOOP;
END
$grants$;
