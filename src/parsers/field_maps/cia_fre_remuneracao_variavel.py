"""CIA_ABERTA FRE remuneração variável field map: bonus and profit sharing (#1471).

Source CSV: fre_cia_aberta_remuneracao_variavel_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2023 onward.
Target:     cvm_fre_remuneracao_variavel  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 112)

Header (identical in every archive 2023 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Data_Inicio_Exercicio_Social;Data_Fim_Exercicio_Social;
    Orgao_Administracao;Quantidade_Total_Membros;
    Quantidade_Membros_Remunerados;Bonus_Valor_Minimo;Bonus_Valor_Maximo;
    Bonus_Valor_Metas_Atingidas;Bonus_Valor_Efetivo;
    Participacao_Valor_Minimo;Participacao_Valor_Maximo;
    Participacao_Valor_Metas_Atingidas;Participacao_Valor_Efetivo

Notes
-----
* No row id: the key ends in ``ordinal``, the row's 1-based position
  within its document in source order, counted before any drop. Exact
  repeats are kept as filed.
* One row per body and fiscal year. The member counts are annual averages
  with decimals: NUMERIC. ``participacao_*`` is profit sharing (participação
  nos resultados), not attendance.
"""

TABLE = "cvm_fre_remuneracao_variavel"
FIRST_YEAR = 2023  # no such member in the 2010 to 2022 archives
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = (
    "qt_total_membros", "qt_membros_remunerados", "bonus_valor_minimo",
    "bonus_valor_maximo", "bonus_valor_metas_atingidas", "bonus_valor_efetivo",
    "participacao_valor_minimo", "participacao_valor_maximo",
    "participacao_valor_metas_atingidas", "participacao_valor_efetivo",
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
    "bonus_valor_minimo": (["Bonus_Valor_Minimo"], "verbatim_text"),
    "bonus_valor_maximo": (["Bonus_Valor_Maximo"], "verbatim_text"),
    "bonus_valor_metas_atingidas": (["Bonus_Valor_Metas_Atingidas"], "verbatim_text"),
    "bonus_valor_efetivo": (["Bonus_Valor_Efetivo"], "verbatim_text"),
    "participacao_valor_minimo": (["Participacao_Valor_Minimo"], "verbatim_text"),
    "participacao_valor_maximo": (["Participacao_Valor_Maximo"], "verbatim_text"),
    "participacao_valor_metas_atingidas": (["Participacao_Valor_Metas_Atingidas"], "verbatim_text"),
    "participacao_valor_efetivo": (["Participacao_Valor_Efetivo"], "verbatim_text"),
}
