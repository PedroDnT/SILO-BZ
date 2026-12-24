"""CIA_ABERTA FRE capital social por classe de ação field map (#1472): share capital per share class.

Source CSV: fre_cia_aberta_capital_social_classe_acao_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_capital_social_classe_acao  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 113)

Header (identical in every archive 2010 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    ID_Capital_Social;Tipo_Classe_Acao_Preferencial;Quantidade_Acoes

Notes
-----
* No row id: the key ends in ``ordinal``, the row's 1-based position within its
  document in source order, counted before any drop. Exact repeats are kept as
  filed.
* ID_Capital_Social points at the capital row (issued, subscribed, paid in,
  authorised) of the same document in cia_fre_capital, which stores the id as
  text.
"""

TABLE = "cvm_fre_capital_social_classe_acao"
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento", "id_capital_social")
NUMBERS = ("qt_acoes",)
DATES = ()
DOCUMENTS = ()

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "id_capital_social": (["ID_Capital_Social"], "verbatim_text"),
    "tipo_classe_acao": (["Tipo_Classe_Acao_Preferencial"], "text"),
    "qt_acoes": (["Quantidade_Acoes"], "verbatim_text"),
}
