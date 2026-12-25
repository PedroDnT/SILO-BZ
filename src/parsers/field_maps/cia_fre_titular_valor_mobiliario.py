"""CIA_ABERTA FRE titulares de valores mobiliários field map (#1472): number of holders per security type.

Source CSV: fre_cia_aberta_titular_valor_mobiliario_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2018 onward.
Target:     cvm_fre_titular_valor_mobiliario  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 113)

Header (identical in every archive 2018 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Valor_Mobiliario;Quantidade_Pessoa_Fisica;Quantidade_Pessoa_Juridica;
    Quantidade_Investidor

Notes
-----
* No row id: the key ends in ``ordinal``, the row's 1-based position within its
  document in source order, counted before any drop. Exact repeats are kept as
  filed.
* Counts only: the member names no holder. The source dictionary does not
  describe Quantidade_Investidor; it is not the sum of the other two. The 2018
  archive has one row.
"""

TABLE = "cvm_fre_titular_valor_mobiliario"
FIRST_YEAR = 2018  # no such member in the earlier archives
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = ("qt_pessoa_fisica", "qt_pessoa_juridica", "qt_investidor")
DATES = ()
DOCUMENTS = ()

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "valor_mobiliario": (["Valor_Mobiliario"], "text"),
    "qt_pessoa_fisica": (["Quantidade_Pessoa_Fisica"], "verbatim_text"),
    "qt_pessoa_juridica": (["Quantidade_Pessoa_Juridica"], "verbatim_text"),
    "qt_investidor": (["Quantidade_Investidor"], "verbatim_text"),
}
