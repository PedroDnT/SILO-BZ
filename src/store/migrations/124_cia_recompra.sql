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
