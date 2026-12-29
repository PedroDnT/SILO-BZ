"""CIA_ABERTA FRE administrador_PCD field map (#1512, group B).

Administradores com deficiência: people with disabilities per management body.

Source CSV: fre_cia_aberta_administrador_PCD_{YYYY}.csv (one member of the yearly FRE
            ZIP, latin-1, ; delimited). 2023 onward.
Target:     cvm_fre_administrador_pcd
            (UNIQUE on cnpj_companhia, id_documento, versao, ordinal;
            migration 122)

Header (identical in every archive 2023 to 2026, checked 2026-12-29):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Orgao_Administracao;Quantidade_PCD;Quantidade_Nao_PCD;
    Quantidade_Sem_Resposta;Nao_Aplicavel

Notes
-----
* One row per management body. No row id: the key ends in ``ordinal``, the row's 1-based
  position within its document in source order, counted before any drop.
* Counts only, no personal data. An empty count stays NULL.
"""

TABLE = "cvm_fre_administrador_pcd"
FIRST_YEAR = 2023  # no such member in the 2022 archive
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = (
    "qt_pcd",
    "qt_nao_pcd",
    "qt_sem_resposta",
)
DATES = ()
DOCUMENTS = ()

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "orgao_administracao": (["Orgao_Administracao"], "text"),
    "qt_pcd": (["Quantidade_PCD"], "verbatim_text"),
    "qt_nao_pcd": (["Quantidade_Nao_PCD"], "verbatim_text"),
    "qt_sem_resposta": (["Quantidade_Sem_Resposta"], "verbatim_text"),
    "nao_aplicavel": (["Nao_Aplicavel"], "text"),
}
