"""CIA_ABERTA FRE responsáveis field map (#1473): who signed the form.

Source CSV: fre_cia_aberta_responsavel_{YYYY}.csv (one member of the yearly
            FRE ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_responsavel  (UNIQUE on cnpj_companhia, id_documento,
            versao, ordinal; migration 114)

Header (identical in every archive 2010 to 2026, checked 2026-12-25):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Nome_Responsavel;Cargo_Responsavel

Notes
-----
* No row id: the key ends in ``ordinal``, the row's 1-based position within
  its document in source order, counted before any drop.
* The source has no CPF or other personal document.
"""

TABLE = "cvm_fre_responsavel"
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = ()
DATES = ()
DOCUMENTS = ()

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "nome_responsavel": (["Nome_Responsavel"], "text"),
    "cargo_responsavel": (["Cargo_Responsavel"], "text"),
}
