"""FII INF_TRIMESTRAL, tenant sectors of finished rental properties (#1525).

Grain: one reported line per fund or class, reference date, filing version and
property name. The source has no line or property id, and identical lines are
legitimate, so nothing here is a key. The published dictionary gives no
description for the last four columns: both percentages are fractions as filed,
and only their names state the denominator (revenue of the property, revenue of
the fund). A sector is not a tenant.
"""

TABLE = "cvm_fii_inquilino_setor"

FIELD_MAP = {
    "fund_as_filed": (["CNPJ_Fundo_Classe", "CNPJ_Fundo"], "verbatim_text"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "nome_imovel": (["Nome_Imovel"], "verbatim_text"),
    "setor_atuacao": (["Setor_Atuacao"], "verbatim_text"),
    "pr_receita_imovel": (["Percentual_Receita_Imovel"], "verbatim_text"),
    "pr_receitas_fii": (["Percentual_Receitas_FII"], "verbatim_text"),
}
