"""CIA_ABERTA FRE títulos conversíveis em ações field map (#1472): convertible securities.

Source CSV: fre_cia_aberta_capital_social_titulo_conversivel_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_capital_social_titulo_conversivel  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 113)

Header (identical in every archive 2010 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    ID_Capital_Social;Titulo_Conversivel_Acao;Condicoes_Conversao

Notes
-----
* No row id: the key ends in ``ordinal``, the row's 1-based position within its
  document in source order, counted before any drop. Exact repeats are kept as
  filed.
* ID_Capital_Social points at the capital row of the same document in
  cia_fre_capital, which stores the id as text. One capital row can have
  several securities.
* Many filers write that there is none ("Não se aplica."): stored as filed. A
  bare "N/A" cell is NULL, as in every text column.
"""

TABLE = "cvm_fre_capital_social_titulo_conversivel"
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento", "id_capital_social")
NUMBERS = ()
DATES = ()
DOCUMENTS = ()

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "id_capital_social": (["ID_Capital_Social"], "verbatim_text"),
    "titulo_conversivel": (["Titulo_Conversivel_Acao"], "text"),
    "condicoes_conversao": (["Condicoes_Conversao"], "text"),
}
