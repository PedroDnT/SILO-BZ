"""CIA_ABERTA FRE títulos emitidos no exterior field map (#1472): securities issued abroad.

Source CSV: fre_cia_aberta_titulo_exterior_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2016 onward.
Target:     cvm_fre_titulo_exterior  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 113)

Header (identical in every archive 2016 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Valor_Mobiliario;Identificacao_Valor_Mobiliario;Data_Emissao;
    Data_Vencimento;Quantidade;Valor_Nominal;Saldo_Devedor;
    Restricao_Circulacao;Descricao_Restricao_Circulacao;Conversibilidade;
    Condicao_Conversibilidade;Possibilidade_Resgate;
    Hipotese_Calculo_Resgate;Caracteristicas_Divida;
    Condicao_Alteracao_Direitos;Outras_Caracteristicas

Notes
-----
* No row id: the key ends in ``ordinal``, the row's 1-based position within its
  document in source order, counted before any drop. Exact repeats are kept as
  filed.
* The source has no currency column: Valor_Nominal and Saldo_Devedor are in the
  currency the filer chose, which some name in the free text. Do not sum them.
"""

TABLE = "cvm_fre_titulo_exterior"
FIRST_YEAR = 2016  # no such member in the earlier archives
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = ("quantidade", "valor_nominal", "saldo_devedor")
DATES = ("data_emissao", "data_vencimento")
DOCUMENTS = ()

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "valor_mobiliario": (["Valor_Mobiliario"], "text"),
    "identificacao_valor_mobiliario": (["Identificacao_Valor_Mobiliario"], "text"),
    "data_emissao": (["Data_Emissao"], "verbatim_text"),
    "data_vencimento": (["Data_Vencimento"], "verbatim_text"),
    "quantidade": (["Quantidade"], "verbatim_text"),
    "valor_nominal": (["Valor_Nominal"], "verbatim_text"),
    "saldo_devedor": (["Saldo_Devedor"], "verbatim_text"),
    "restricao_circulacao": (["Restricao_Circulacao"], "text"),
    "descricao_restricao_circulacao": (["Descricao_Restricao_Circulacao"], "text"),
    "conversibilidade": (["Conversibilidade"], "text"),
    "condicao_conversibilidade": (["Condicao_Conversibilidade"], "text"),
    "possibilidade_resgate": (["Possibilidade_Resgate"], "text"),
    "hipotese_calculo_resgate": (["Hipotese_Calculo_Resgate"], "text"),
    "caracteristicas_divida": (["Caracteristicas_Divida"], "text"),
    "condicao_alteracao_direitos": (["Condicao_Alteracao_Direitos"], "text"),
    "outras_caracteristicas": (["Outras_Caracteristicas"], "text"),
}
