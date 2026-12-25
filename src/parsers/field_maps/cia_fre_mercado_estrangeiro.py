"""CIA_ABERTA FRE negociação em mercados estrangeiros field map (#1472): securities traded abroad.

Source CSV: fre_cia_aberta_mercado_estrangeiro_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2019 onward.
Target:     cvm_fre_mercado_estrangeiro  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 113)

Header (identical in every archive 2019 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Valor_Mobiliario;Identificacao_Valor_Mobiliario;Pais_Negociacao;
    Mercado;Administradora;Data_Emissao;Data_Inicio_Listagem;
    Percentual;Descricao_Segmento;Descricao_Proporcao_Certificado;
    Descricao_Banco_Depositario;Descricao_Instituicao_Custodiante

Notes
-----
* No row id: the key ends in ``ordinal``, the row's 1-based position within its
  document in source order, counted before any drop. Exact repeats are kept as
  filed.
* Percentual is stored as filed; some filers write a quantity in it (up to
  3,090,000).
"""

TABLE = "cvm_fre_mercado_estrangeiro"
FIRST_YEAR = 2019  # no such member in the earlier archives
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = ("percentual",)
DATES = ("data_emissao", "data_inicio_listagem")
DOCUMENTS = ()

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "valor_mobiliario": (["Valor_Mobiliario"], "text"),
    "identificacao_valor_mobiliario": (["Identificacao_Valor_Mobiliario"], "text"),
    "pais_negociacao": (["Pais_Negociacao"], "text"),
    "mercado": (["Mercado"], "text"),
    "administradora": (["Administradora"], "text"),
    "data_emissao": (["Data_Emissao"], "verbatim_text"),
    "data_inicio_listagem": (["Data_Inicio_Listagem"], "verbatim_text"),
    "percentual": (["Percentual"], "verbatim_text"),
    "descricao_segmento": (["Descricao_Segmento"], "text"),
    "descricao_proporcao_certificado": (["Descricao_Proporcao_Certificado"], "text"),
    "descricao_banco_depositario": (["Descricao_Banco_Depositario"], "text"),
    "descricao_instituicao_custodiante": (["Descricao_Instituicao_Custodiante"], "text"),
}
