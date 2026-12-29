"""FII INF_TRIMESTRAL, contracts of finished rental properties (#1525).

Grain: one reported line per fund or class, reference date, filing version and
property name or address. The source publishes free text only: no start or end
date, area, amount or weight. A line is one description, not one lease.
"""

TABLE = "cvm_fii_contrato_locacao"

FIELD_MAP = {
    "fund_as_filed": (["CNPJ_Fundo_Classe", "CNPJ_Fundo"], "verbatim_text"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "nome_endereco_imovel": (["Nome_Endereco_Imovel"], "verbatim_text"),
    "caracteristicas_contratuais": (["Caracteristicas_Contratuais"], "verbatim_text"),
}
