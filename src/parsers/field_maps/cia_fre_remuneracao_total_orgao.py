"""CIA_ABERTA FRE remuneração total por órgão field map: pay per body (#1458).

Source CSV: fre_cia_aberta_remuneracao_total_orgao_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_remuneracao_orgao  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 110)

Header (identical in every archive 2010 to 2026, checked 2026-12-18):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Data_Inicio_Exercicio_Social;Data_Fim_Exercicio_Social;Total_Remuneracao;
    Orgao_Administracao;Numero_Membros;Total_Remuneracao_Orgao;
    Numero_Membros_Remunerados;Salario;Beneficios_Diretos_Indiretos;
    Participacoes_Comites;Outros_Valores_Fixos;
    Descricao_Outros_Remuneracoes_Fixas;Bonus;Participacao_Resultados;
    Participacao_Reunioes;Outros_Valores_Variaveis;Comissoes;
    Descricao_Outros_Remuneracoes_Variaveis;Pos_emprego;Cessacao_Cargo;
    Baseada_Acoes;Observacao

Notes
-----
* One row per body (Conselho de Administração, Diretoria Estatutária,
  Conselho Fiscal) and fiscal year; a document carries the last three years
  and the current one. Total_Remuneracao repeats the company total on every
  row of a year.
* No row id: (body, fiscal year) repeats within a document (33 groups in
  2025, most of them exact copies), so the key ends in ``ordinal``, the
  1-based position of the row within its document in source order, counted
  before any drop. Exact repeats are kept as filed.
* Numero_Membros is an annual average with decimals (36.67): NUMERIC.
"""

TABLE = "cvm_fre_remuneracao_orgao"
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = (
    "total_remuneracao", "numero_membros", "total_remuneracao_orgao",
    "numero_membros_remunerados", "salario", "beneficios_diretos_indiretos",
    "participacoes_comites", "outros_valores_fixos", "bonus",
    "participacao_resultados", "participacao_reunioes",
    "outros_valores_variaveis", "comissoes", "pos_emprego", "cessacao_cargo",
    "baseada_acoes",
)
DATES = ("data_inicio_exercicio_social", "data_fim_exercicio_social")
DOCUMENTS = ()

FIELD_MAP = {
    "cnpj_companhia":     (["CNPJ_Companhia"],                     "cnpj"),
    "data_referencia":    (["Data_Referencia"],                    "verbatim_text"),
    "versao":             (["Versao"],                             "verbatim_text"),
    "id_documento":       (["ID_Documento"],                       "verbatim_text"),
    "nome_companhia":     (["Nome_Companhia"],                     "text"),
    "data_inicio_exercicio_social": (["Data_Inicio_Exercicio_Social"], "verbatim_text"),
    "data_fim_exercicio_social": (["Data_Fim_Exercicio_Social"],   "verbatim_text"),
    "total_remuneracao":  (["Total_Remuneracao"],                  "verbatim_text"),
    "orgao_administracao": (["Orgao_Administracao"],               "text"),
    "numero_membros":     (["Numero_Membros"],                     "verbatim_text"),
    "total_remuneracao_orgao": (["Total_Remuneracao_Orgao"],       "verbatim_text"),
    "numero_membros_remunerados": (["Numero_Membros_Remunerados"], "verbatim_text"),
    "salario":            (["Salario"],                            "verbatim_text"),
    "beneficios_diretos_indiretos": (["Beneficios_Diretos_Indiretos"], "verbatim_text"),
    "participacoes_comites": (["Participacoes_Comites"],           "verbatim_text"),
    "outros_valores_fixos": (["Outros_Valores_Fixos"],             "verbatim_text"),
    "descricao_outros_fixos": (["Descricao_Outros_Remuneracoes_Fixas"], "text"),
    "bonus":              (["Bonus"],                              "verbatim_text"),
    "participacao_resultados": (["Participacao_Resultados"],       "verbatim_text"),
    "participacao_reunioes": (["Participacao_Reunioes"],           "verbatim_text"),
    "outros_valores_variaveis": (["Outros_Valores_Variaveis"],     "verbatim_text"),
    "comissoes":          (["Comissoes"],                          "verbatim_text"),
    "descricao_outros_variaveis": (["Descricao_Outros_Remuneracoes_Variaveis"], "text"),
    "pos_emprego":        (["Pos_emprego"],                        "verbatim_text"),
    "cessacao_cargo":     (["Cessacao_Cargo"],                     "verbatim_text"),
    "baseada_acoes":      (["Baseada_Acoes"],                      "verbatim_text"),
    "observacao":         (["Observacao"],                         "text"),
}
