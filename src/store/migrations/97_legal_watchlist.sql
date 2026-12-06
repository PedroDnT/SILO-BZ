BEGIN;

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

COMMIT;
