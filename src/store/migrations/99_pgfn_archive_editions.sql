-- Separate archive edition provenance from per-root fiscal observations.
BEGIN;

ALTER TABLE public.pgfn_group_arrears ADD COLUMN IF NOT EXISTS is_complete BOOLEAN NOT NULL DEFAULT TRUE;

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

-- Keep already collected editions visible, using their earliest retained capture for chronology.
INSERT INTO public.pgfn_archive_editions
    (system, release_year, release_quarter, archive_sha256, source_url, source_rows, captured_at)
SELECT DISTINCT ON (a.system, a.release_year, a.release_quarter, a.archive_sha256)
       a.system, a.release_year, a.release_quarter, a.archive_sha256, a.source_url, a.source_rows, a.captured_at
FROM public.pgfn_group_arrears a
ORDER BY a.system, a.release_year, a.release_quarter, a.archive_sha256, a.captured_at, a.cnpj_root
ON CONFLICT (system, release_year, release_quarter, archive_sha256) DO NOTHING;

COMMIT;
