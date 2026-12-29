"""CIA_ABERTA FRE empregado_posicao_local field map (#1512, group B).

Empregados por região e posição: employees by region, leadership or not.

Source CSV: fre_cia_aberta_empregado_posicao_local_{YYYY}.csv (one member of the yearly FRE
            ZIP, latin-1, ; delimited). 2023 onward.
Target:     cvm_fre_empregado_posicao_local
            (UNIQUE on cnpj_companhia, id_documento, versao, ordinal;
            migration 122)

Header (identical in every archive 2023 to 2026, checked 2026-12-29):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Posicao;Quantidade_Norte;Quantidade_Nordeste;Quantidade_Centro_Oeste;
    Quantidade_Sudeste;Quantidade_Sul;Quantidade_Exterior

Notes
-----
* One row per position. No row id: the key ends in ``ordinal``, the row's 1-based
  position within its document in source order, counted before any drop.
* Counts only, no personal data. An empty count stays NULL.
"""

TABLE = "cvm_fre_empregado_posicao_local"
FIRST_YEAR = 2023  # no such member in the 2022 archive
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = (
    "qt_norte",
    "qt_nordeste",
    "qt_centro_oeste",
    "qt_sudeste",
    "qt_sul",
    "qt_exterior",
)
DATES = ()
DOCUMENTS = ()

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "posicao": (["Posicao"], "text"),
    "qt_norte": (["Quantidade_Norte"], "verbatim_text"),
    "qt_nordeste": (["Quantidade_Nordeste"], "verbatim_text"),
    "qt_centro_oeste": (["Quantidade_Centro_Oeste"], "verbatim_text"),
    "qt_sudeste": (["Quantidade_Sudeste"], "verbatim_text"),
    "qt_sul": (["Quantidade_Sul"], "verbatim_text"),
    "qt_exterior": (["Quantidade_Exterior"], "verbatim_text"),
}
