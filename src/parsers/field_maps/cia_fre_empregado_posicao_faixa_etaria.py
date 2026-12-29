"""CIA_ABERTA FRE empregado_posicao_faixa_etaria field map (#1512, group B).

Empregados por faixa etária e posição: employees by age band, leadership or not.

Source CSV: fre_cia_aberta_empregado_posicao_faixa_etaria_{YYYY}.csv (one member of the yearly FRE
            ZIP, latin-1, ; delimited). 2023 onward.
Target:     cvm_fre_empregado_posicao_faixa_etaria
            (UNIQUE on cnpj_companhia, id_documento, versao, ordinal;
            migration 122)

Header (identical in every archive 2023 to 2026, checked 2026-12-29):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Posicao;Quantidade_Ate30Anos;Quantidade_30a50Anos;
    Quantidade_Acima50Anos

Notes
-----
* One row per position. No row id: the key ends in ``ordinal``, the row's 1-based
  position within its document in source order, counted before any drop.
* Counts only, no personal data. An empty count stays NULL.
"""

TABLE = "cvm_fre_empregado_posicao_faixa_etaria"
FIRST_YEAR = 2023  # no such member in the 2022 archive
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = (
    "qt_ate_30_anos",
    "qt_30_a_50_anos",
    "qt_acima_50_anos",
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
    "qt_ate_30_anos": (["Quantidade_Ate30Anos"], "verbatim_text"),
    "qt_30_a_50_anos": (["Quantidade_30a50Anos"], "verbatim_text"),
    "qt_acima_50_anos": (["Quantidade_Acima50Anos"], "verbatim_text"),
}
