"""CIA_ABERTA FRE administrador_declaracao_raca field map (#1512, group B).

Diversidade racial da administração: self-declared race per management body.

Source CSV: fre_cia_aberta_administrador_declaracao_raca_{YYYY}.csv (one member of the yearly FRE
            ZIP, latin-1, ; delimited). 2023 onward.
Target:     cvm_fre_administrador_declaracao_raca
            (UNIQUE on cnpj_companhia, id_documento, versao, ordinal;
            migration 122)

Header (identical in every archive 2023 to 2026, checked 2026-12-29):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Orgao_Administracao;Quantidade_Amarelo;Quantidade_Branco;
    Quantidade_Preto;Quantidade_Pardo;Quantidade_Indigena;
    Quantidade_Outros;Quantidade_Sem_Resposta;Nao_Aplicavel

Notes
-----
* One row per management body. No row id: the key ends in ``ordinal``, the row's 1-based
  position within its document in source order, counted before any drop.
* Counts only, no personal data. An empty count stays NULL.
"""

TABLE = "cvm_fre_administrador_declaracao_raca"
FIRST_YEAR = 2023  # no such member in the 2022 archive
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = (
    "qt_amarelo",
    "qt_branco",
    "qt_preto",
    "qt_pardo",
    "qt_indigena",
    "qt_outros",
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
    "qt_amarelo": (["Quantidade_Amarelo"], "verbatim_text"),
    "qt_branco": (["Quantidade_Branco"], "verbatim_text"),
    "qt_preto": (["Quantidade_Preto"], "verbatim_text"),
    "qt_pardo": (["Quantidade_Pardo"], "verbatim_text"),
    "qt_indigena": (["Quantidade_Indigena"], "verbatim_text"),
    "qt_outros": (["Quantidade_Outros"], "verbatim_text"),
    "qt_sem_resposta": (["Quantidade_Sem_Resposta"], "verbatim_text"),
    "nao_aplicavel": (["Nao_Aplicavel"], "text"),
}
