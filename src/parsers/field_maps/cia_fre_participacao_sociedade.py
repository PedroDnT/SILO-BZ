"""CIA_ABERTA FRE participação em sociedades field map (#1472): stakes in other companies.

Source CSV: fre_cia_aberta_participacao_sociedade_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_participacao_sociedade  (UNIQUE on cnpj_companhia,
            id_documento, versao, id_sociedade; migration 113)

Header (identical in every archive 2010 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    ID_Sociedade;Razao_Social;CNPJ;Tipo_Sociedade;Descricao_Atividades;
    Pais_Sede;UF_Sede;Municipio_Sede;Participacao_Emissor;
    Possui_Registro_CVM;Codigo_CVM;Razao_Aquisicao_Manutencao;
    Data_Valor_Mercado;Data_Valor_Contabil;Valor_Mercado;Valor_Contabil

Notes
-----
* ID_Sociedade is unique in every archive (no id repeats across 76,248 rows),
  so it is the row key.
* CNPJ is the invested company's and has no person type: only 14 digits with
  valid check digits are stored (``cnpj_sociedade``), never padded; any other
  value is NULL and counted by the ingest.
* Codigo_CVM is the invested company's CVM code, stored without leading zeros
  (``cd_cvm``), as in the other tables.
* From 2023 only the name, the CNPJ and the stake are filed; the other columns
  are empty, but for 42 rows of 2023.
"""

TABLE = "cvm_fre_participacao_sociedade"
ROW_KEY = "id_sociedade"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento", "id_sociedade")
NUMBERS = ("pct_participacao_emissor", "valor_mercado", "valor_contabil")
DATES = ("data_valor_mercado", "data_valor_contabil")
# (document column read from the source, person-type column, stored CNPJ
# column, stored CPF column). A column of CNPJs only has no CPF column.
DOCUMENTS = (("cnpj_sociedade_doc", None, "cnpj_sociedade", None),)

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "id_sociedade": (["ID_Sociedade"], "verbatim_text"),
    "razao_social": (["Razao_Social"], "text"),
    "cnpj_sociedade_doc": (["CNPJ"], "verbatim_text"),
    "tipo_sociedade": (["Tipo_Sociedade"], "text"),
    "descricao_atividades": (["Descricao_Atividades"], "text"),
    "pais_sede": (["Pais_Sede"], "text"),
    "uf_sede": (["UF_Sede"], "text"),
    "municipio_sede": (["Municipio_Sede"], "text"),
    "pct_participacao_emissor": (["Participacao_Emissor"], "verbatim_text"),
    "possui_registro_cvm": (["Possui_Registro_CVM"], "text"),
    "cd_cvm": (["Codigo_CVM"], "cd_cvm"),
    "razao_aquisicao_manutencao": (["Razao_Aquisicao_Manutencao"], "text"),
    "data_valor_mercado": (["Data_Valor_Mercado"], "verbatim_text"),
    "data_valor_contabil": (["Data_Valor_Contabil"], "verbatim_text"),
    "valor_mercado": (["Valor_Mercado"], "verbatim_text"),
    "valor_contabil": (["Valor_Contabil"], "verbatim_text"),
}
