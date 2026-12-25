"""CIA_ABERTA FRE distribuição do capital por classe field map (#1472): free float per share class.

Source CSV: fre_cia_aberta_distribuicao_capital_classe_acao_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_distribuicao_capital_classe_acao  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 113)

Header (identical in every archive 2010 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Sigla_Classe_Acoes_Preferenciais;Classe_Acoes_Preferenciais;
    Quantidade_Acoes_Preferenciais_Circulacao;
    Percentual_Acoes_Preferenciais_Circulacao

Notes
-----
* No row id: the key ends in ``ordinal``, the row's 1-based position within its
  document in source order, counted before any drop. Exact repeats are kept as
  filed.
* The source names the columns after preferred shares, but ordinary classes
  (ONA) are filed here too.
"""

TABLE = "cvm_fre_distribuicao_capital_classe_acao"
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = ("qt_acoes_circulacao", "pct_acoes_circulacao")
DATES = ()
DOCUMENTS = ()

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "sigla_classe_acao": (["Sigla_Classe_Acoes_Preferenciais"], "text"),
    "classe_acao": (["Classe_Acoes_Preferenciais"], "text"),
    "qt_acoes_circulacao": (["Quantidade_Acoes_Preferenciais_Circulacao"], "verbatim_text"),
    "pct_acoes_circulacao": (["Percentual_Acoes_Preferenciais_Circulacao"], "verbatim_text"),
}
