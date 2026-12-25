"""CIA_ABERTA FRE posição acionária por classe field map (#1472): shareholder positions per share class.

Source CSV: fre_cia_aberta_posicao_acionaria_classe_acao_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_posicao_acionaria_classe_acao  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 113)

Header (identical in every archive 2010 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    ID_Acionista;Tipo_Classe_Acao_Preferencial;Quantidade_Acoes;
    Percentual_Acoes

Notes
-----
* No row id: the key ends in ``ordinal``, the row's 1-based position within its
  document in source order, counted before any drop. Exact repeats are kept as
  filed. A shareholder and class pair does repeat, also with other quantities,
  so it is no key.
* ID_Acionista names the shareholder of the same document in
  cvm_fre_posicao_acionaria. In 5% of the rows (2,700 of 54,070) the source has
  no such shareholder row; they are kept.
* Four rows in five have no class, most of them with a zero quantity.
"""

TABLE = "cvm_fre_posicao_acionaria_classe_acao"
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento", "id_acionista")
NUMBERS = ("qt_acoes", "pct_acoes")
DATES = ()
DOCUMENTS = ()

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "id_acionista": (["ID_Acionista"], "verbatim_text"),
    "tipo_classe_acao": (["Tipo_Classe_Acao_Preferencial"], "text"),
    "qt_acoes": (["Quantidade_Acoes"], "verbatim_text"),
    "pct_acoes": (["Percentual_Acoes"], "verbatim_text"),
}
