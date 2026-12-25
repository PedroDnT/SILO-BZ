"""CIA_ABERTA FRE filing index field map (#1473): every version of every filing.

Source CSV: fre_cia_aberta_{YYYY}.csv (the index member of the yearly FRE ZIP,
            latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_documento  (UNIQUE on cnpj_companhia, id_documento,
            versao; migration 114)

Header (identical in every archive 2010 to 2026, checked 2026-12-25):
    CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;CATEG_DOC;ID_DOC;DT_RECEB;LINK_DOC

Notes
-----
* ``data_referencia`` (DT_REFER) is the date the form refers to.
  ``data_recebimento`` (DT_RECEB) is the day CVM received that version: the
  documented availability date. They are different dates. An empty DT_RECEB
  stays NULL, which means availability is unknown, never "available".
* The index lists every version. The other members of the ZIP hold only the
  newest one, so the content of a superseded version is there only when an
  earlier read stored it (``src/pipeline/fre_filings.py``).
* The member name carries no suffix, so its config key is ``fre_documento``.
"""

TABLE = "cvm_fre_documento"
# The index has one row per document version: the document id is the row key.
ROW_KEY = "id_documento"
CONFLICT = ("cnpj_companhia", "id_documento", "versao")

INTEGERS = ("id_documento",)
NUMBERS = ()
DATES = ("data_recebimento",)
DOCUMENTS = ()

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_CIA"], "cnpj"),
    "data_referencia": (["DT_REFER"], "verbatim_text"),
    "versao": (["VERSAO"], "verbatim_text"),
    "nome_companhia": (["DENOM_CIA"], "text"),
    "cd_cvm": (["CD_CVM"], "cd_cvm"),
    "categoria_documento": (["CATEG_DOC"], "text"),
    "id_documento": (["ID_DOC"], "verbatim_text"),
    "data_recebimento": (["DT_RECEB"], "verbatim_text"),
    "link_documento": (["LINK_DOC"], "text"),
}
