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
