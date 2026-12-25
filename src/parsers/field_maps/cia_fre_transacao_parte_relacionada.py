"""CIA_ABERTA FRE transações com partes relacionadas field map (#1458).

Source CSV: fre_cia_aberta_transacao_parte_relacionada_{YYYY}.csv (one member
            of the yearly FRE ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_transacao_parte_relacionada  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 110)

Header (identical in every archive 2010 to 2026, checked 2026-12-18):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Parte_Relacionada;Tipo_Pessoa;Documento_Parte_Relacionada;
    Relacao_Emissor;Data_Transacao;Objeto_Contrato;Montante_Envolvido;
    Saldo_Existente;Montante_Interesse_Parte_Relacionada;Garantia_Seguro;
    Duracao_Transacao;Emprestimo_Divida;Rescisao;Natureza_Razao_Operacao;
    Taxa_Juros;Posicao_Contratual_Emissor;
    Especificacao_Posicao_Contratual_Emissor

Notes
-----
* No row id (592 repeats of party, date and object in 2010): the key ends in
  ``ordinal``, the row's 1-based position within its document in source
  order, counted before any drop.
* Montante_Envolvido is always a plain number: NUMERIC. Saldo_Existente,
  Montante_Interesse_Parte_Relacionada and Taxa_Juros are free text in most
  rows ("R$ 1.234,56", "100% CDI", "N/A"), so they are kept as filed, TEXT.
* Documento_Parte_Relacionada holds a CPF when Tipo_Pessoa is PF and a CNPJ
  when it is PJ. A PJ's CNPJ with valid check digits is stored in
  ``cnpj_parte_relacionada``, a PF's CPF with 11 digits and valid check
  digits in ``cpf_parte_relacionada`` (owner decision, 2026-12-18, #1470).
  Punctuation is stripped, nothing is padded; any other value is NULL and
  counted.
* Some rows have fewer fields than the header (about 25 over 2010-2026: a
  quote lost inside a free-text cell shifts the cells after it). The fetcher
  flags them (``flag_ragged``) and the ingest drops and counts them.
"""

TABLE = "cvm_fre_transacao_parte_relacionada"
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = ("montante_envolvido",)
DATES = ("data_transacao",)
# (document column read from the source, person-type column, stored CNPJ
# column, stored CPF column)
DOCUMENTS = (("documento_parte_relacionada_doc", "tipo_pessoa", "cnpj_parte_relacionada",
              "cpf_parte_relacionada"),)

FIELD_MAP = {
    "cnpj_companhia":     (["CNPJ_Companhia"],                       "cnpj"),
    "data_referencia":    (["Data_Referencia"],                      "verbatim_text"),
    "versao":             (["Versao"],                               "verbatim_text"),
    "id_documento":       (["ID_Documento"],                         "verbatim_text"),
    "nome_companhia":     (["Nome_Companhia"],                       "text"),
    "parte_relacionada":  (["Parte_Relacionada"],                    "text"),
    "tipo_pessoa":        (["Tipo_Pessoa"],                          "text"),
    "documento_parte_relacionada_doc": (["Documento_Parte_Relacionada"], "verbatim_text"),
    "relacao_emissor":    (["Relacao_Emissor"],                      "text"),
    "data_transacao":     (["Data_Transacao"],                       "verbatim_text"),
    "objeto_contrato":    (["Objeto_Contrato"],                      "text"),
    "montante_envolvido": (["Montante_Envolvido"],                   "verbatim_text"),
    "saldo_existente":    (["Saldo_Existente"],                      "text"),
    "montante_interesse_parte_relacionada": (["Montante_Interesse_Parte_Relacionada"], "text"),
    "garantia_seguro":    (["Garantia_Seguro"],                      "text"),
    "duracao_transacao":  (["Duracao_Transacao"],                    "text"),
    "emprestimo_divida":  (["Emprestimo_Divida"],                    "text"),
    "rescisao":           (["Rescisao"],                             "text"),
    "natureza_razao_operacao": (["Natureza_Razao_Operacao"],         "text"),
    "taxa_juros":         (["Taxa_Juros"],                           "text"),
    "posicao_contratual_emissor": (["Posicao_Contratual_Emissor"],   "text"),
    "especificacao_posicao_contratual": (["Especificacao_Posicao_Contratual_Emissor"], "text"),
}
