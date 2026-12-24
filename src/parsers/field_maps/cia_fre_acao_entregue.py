"""CIA_ABERTA FRE ações entregues field map: shares delivered to management (#1471).

Source CSV: fre_cia_aberta_acao_entregue_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2023 onward.
Target:     cvm_fre_acao_entregue  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 112)

Header (identical in every archive 2023 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Data_Inicio_Exercicio_Social;Data_Fim_Exercicio_Social;
    Orgao_Administracao;Quantidade_Total_Membros;
    Quantidade_Membros_Remunerados;Quantidade_Acoes;
    Preco_Medio_Ponderado_Aquisicao;Preco_Medio_Ponderado_Mercado;
    Valor_Diferenca_Aquisicao_Mercado

Notes
-----
* No row id: the key ends in ``ordinal``, the row's 1-based position
  within its document in source order, counted before any drop. Exact
  repeats are kept as filed.
* One row per body and fiscal year. The member counts are annual averages
  with decimals: NUMERIC.
"""

TABLE = "cvm_fre_acao_entregue"
FIRST_YEAR = 2023  # no such member in the 2010 to 2022 archives
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = (
    "qt_total_membros", "qt_membros_remunerados", "qt_acoes", "preco_medio_aquisicao",
    "preco_medio_mercado", "valor_diferenca_aquisicao_mercado",
)
DATES = ("data_inicio_exercicio_social", "data_fim_exercicio_social")
DOCUMENTS = ()

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "data_inicio_exercicio_social": (["Data_Inicio_Exercicio_Social"], "verbatim_text"),
    "data_fim_exercicio_social": (["Data_Fim_Exercicio_Social"], "verbatim_text"),
    "orgao_administracao": (["Orgao_Administracao"], "text"),
    "qt_total_membros": (["Quantidade_Total_Membros"], "verbatim_text"),
    "qt_membros_remunerados": (["Quantidade_Membros_Remunerados"], "verbatim_text"),
    "qt_acoes": (["Quantidade_Acoes"], "verbatim_text"),
    "preco_medio_aquisicao": (["Preco_Medio_Ponderado_Aquisicao"], "verbatim_text"),
    "preco_medio_mercado": (["Preco_Medio_Ponderado_Mercado"], "verbatim_text"),
    "valor_diferenca_aquisicao_mercado": (["Valor_Diferenca_Aquisicao_Mercado"], "verbatim_text"),
}
