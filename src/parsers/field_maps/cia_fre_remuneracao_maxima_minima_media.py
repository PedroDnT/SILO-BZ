"""CIA_ABERTA FRE remuneração máxima, mínima e média field map: pay range per body (#1471).

Source CSV: fre_cia_aberta_remuneracao_maxima_minima_media_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_remuneracao_maxima_minima_media  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 112)

Header (identical in every archive 2010 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Data_Inicio_Exercicio_Social;Data_Fim_Exercicio_Social;
    Orgao_Administracao;Numero_Membros;Numero_Membros_Remunerados;
    Valor_Maior_Remuneracao;Valor_Menor_Remuneracao;Valor_Medio_Remuneracao;
    Observacao

Notes
-----
* No row id: the key ends in ``ordinal``, the row's 1-based position
  within its document in source order, counted before any drop. Exact
  repeats are kept as filed.
* One row per body and fiscal year. The member counts are annual averages
  with decimals: NUMERIC.
"""

TABLE = "cvm_fre_remuneracao_maxima_minima_media"
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = (
    "numero_membros", "numero_membros_remunerados", "valor_maior_remuneracao",
    "valor_menor_remuneracao", "valor_medio_remuneracao",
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
    "numero_membros": (["Numero_Membros"], "verbatim_text"),
    "numero_membros_remunerados": (["Numero_Membros_Remunerados"], "verbatim_text"),
    "valor_maior_remuneracao": (["Valor_Maior_Remuneracao"], "verbatim_text"),
    "valor_menor_remuneracao": (["Valor_Menor_Remuneracao"], "verbatim_text"),
    "valor_medio_remuneracao": (["Valor_Medio_Remuneracao"], "verbatim_text"),
    "observacao": (["Observacao"], "text"),
}
