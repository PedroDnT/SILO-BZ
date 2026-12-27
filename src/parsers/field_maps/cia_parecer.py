"""CIA_ABERTA parecer field map (#1512): auditor's report and statements.

Source CSV: dfp_cia_aberta_parecer_{YYYY}.csv (DFP, 2010 on) and
            itr_cia_aberta_parecer_{YYYY}.csv (ITR, 2011 on), one member of
            the yearly ZIP, latin-1, ; delimited.
Target:     cia_parecer  (UNIQUE on cnpj_cia, doc_type, dt_refer, versao,
            ordinal; migration 115)

Header (verified in every archive, DFP 2010 to 2026 and ITR 2011 to 2026,
checked 2026-12-27):
    CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;TP_RELAT_AUD (ITR: TP_RELAT_ESP);
    TP_PARECER_DECL;NUM_ITEM_PARECER_DECL;TXT_PARECER_DECL

Notes
-----
* The source does not quote its fields, and a text can start with a literal
  '"'. Read with quote_none: default quoting keeps the record count and
  silently removes those characters (111 records in the 33 archives).
* No row id. (document, TP_RELAT, TP_PARECER_DECL, NUM_ITEM) repeats (a
  company files its individual and consolidated texts under one item), so the
  key ends in ``ordinal``, the row's 1-based position within its document in
  source order, counted before any drop.
* The text is one item of at most 8,000 characters, without line breaks. A
  longer report continues in the next NUM_ITEM. Stored as published.
* doc_type (itr | dfp) is not a CSV column; the ingest sets it from the slice.
"""

TABLE = "cia_parecer"
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_cia", "doc_type", "dt_refer", "versao", ROW_KEY)

FIELD_MAP = {
    "cnpj_cia":          (["CNPJ_CIA"],                     "cnpj"),
    "dt_refer":          (["DT_REFER"],                     "verbatim_text"),
    "versao":            (["VERSAO"],                       "verbatim_text"),
    "denom_cia":         (["DENOM_CIA"],                    "verbatim_text"),
    "tp_relat":          (["TP_RELAT_AUD", "TP_RELAT_ESP"], "verbatim_text"),
    "tp_parecer_decl":   (["TP_PARECER_DECL"],              "verbatim_text"),
    "num_item":          (["NUM_ITEM_PARECER_DECL"],        "verbatim_text"),
    "txt_parecer_decl":  (["TXT_PARECER_DECL"],             "verbatim_text"),
}
