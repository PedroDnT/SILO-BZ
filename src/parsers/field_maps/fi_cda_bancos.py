"""Monthly FI bank positions (#1523). Audit the grain before choosing a DB key.

Keep identifiers as filed until strict validation. Numeric cells stay verbatim
until Decimal conversion so that the audit never rounds money through float.
Rates are separate reported percentages, without annualisation or conversion.
"""

FIELD_MAP = {
    "fund_as_filed": (["CNPJ_FUNDO_CLASSE", "CNPJ_FUNDO"], "verbatim_text"),
    "tp_fundo": (["TP_FUNDO_CLASSE", "TP_FUNDO"], "text"),
    "denom_social": (["DENOM_SOCIAL"], "text"),
    "issuer_as_filed": (["CNPJ_EMISSOR"], "verbatim_text"),
    "emissor": (["EMISSOR"], "text"),
    "emissor_ligado": (["EMISSOR_LIGADO"], "text"),
    "tp_aplic": (["TP_APLIC"], "text"),
    "tp_ativo": (["TP_ATIVO"], "text"),
    "tp_negoc": (["TP_NEGOC"], "text"),
    "cd_ativo": (["CD_ATIVO"], "verbatim_text"),
    "cd_isin": (["CD_ISIN"], "verbatim_text"),
    "titulo_posfx": (["TITULO_POSFX"], "text"),
    "cd_indexador_posfx": (["CD_INDEXADOR_POSFX"], "verbatim_text"),
    "ds_indexador_posfx": (["DS_INDEXADOR_POSFX"], "text"),
    "risco_emissor": (["RISCO_EMISSOR"], "text"),
    "ag_risco": (["AG_RISCO"], "text"),
    "grau_risco": (["GRAU_RISCO"], "text"),
}

DATES = ("dt_comptc", "dt_venc", "dt_risco", "dt_confid_aplic")
NUMBERS = (
    "qt_pos_final", "vl_merc_pos_final", "vl_custo_pos_final",
    "qt_venda_negoc", "vl_venda_negoc", "qt_aquis_negoc", "vl_aquis_negoc",
    "pr_indexador_posfx", "pr_cupom_posfx", "pr_taxa_prefx",
)
FIELD_MAP.update({name: ([name.upper()], "verbatim_text") for name in DATES + NUMBERS})

REQUIRED = (
    "fund_as_filed", "dt_comptc", "tp_aplic", "tp_ativo", "issuer_as_filed",
    "emissor", "vl_merc_pos_final", "dt_confid_aplic", "dt_venc", "cd_indexador_posfx",
    "pr_indexador_posfx", "pr_cupom_posfx", "pr_taxa_prefx", "grau_risco",
)
