"""Share buyback and disposal programmes of listed companies (#1526).

Grain: one line per ID_Programa. The source publishes no version, no
publication date and no executed quantity. Its dictionary leaves every
description but the company's blank, so values stay as filed.
"""

TABLE = "cvm_cia_recompra_programa"

FIELD_MAP = {
    "programme_as_filed": (["ID_Programa"], "verbatim_text"),
    "company_as_filed": (["CNPJ_Companhia"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "verbatim_text"),
    "data_deliberacao": (["Data_Deliberacao"], "verbatim_text"),
    "data_final_prazo": (["Data_Final_Prazo"], "verbatim_text"),
    "situacao": (["Situacao"], "verbatim_text"),
    "tipo_operacao": (["Tipo_Operacao"], "verbatim_text"),
    "motivo": (["Motivo"], "verbatim_text"),
    "finalidade_compra": (["Finalidade_Compra"], "verbatim_text"),
    "quantidade_acoes_ordinarias": (["Quantidade_Acoes_Ordinarias"], "verbatim_text"),
    "quantidade_acoes_preferenciais": (["Quantidade_Acoes_Preferenciais"], "verbatim_text"),
}
