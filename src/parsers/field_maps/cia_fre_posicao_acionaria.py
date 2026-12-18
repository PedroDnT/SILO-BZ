"""CIA_ABERTA FRE posição acionária field map: shareholder positions (#1458).

Source CSV: fre_cia_aberta_posicao_acionaria_{YYYY}.csv (one member of the
            yearly FRE ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_posicao_acionaria  (UNIQUE on cnpj_companhia,
            id_documento, versao, id_acionista; migration 110)

Header (identical in every archive 2010 to 2026, checked 2026-12-18):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    ID_Acionista;Acionista;Tipo_Pessoa_Acionista;CPF_CNPJ_Acionista;
    ID_Acionista_Relacionado;Acionista_Relacionado;
    Tipo_Pessoa_Acionista_Relacionado;CPF_CNPJ_Acionista_Relacionado;
    Quantidade_Acao_Ordinaria_Circulacao;Percentual_Acao_Ordinaria_Circulacao;
    Quantidade_Acao_Preferencial_Circulacao;
    Percentual_Acao_Preferencial_Circulacao;Quantidade_Total_Acoes_Circulacao;
    Percentual_Total_Acoes_Circulacao;Nacionalidade;Sigla_UF;
    Residente_Exterior;Representante_Legal;Tipo_Pessoa_Representante_Legal;
    CPF_CNPJ_Representante_legal;Data_Composicao_Capital_Social;
    Data_Ultima_Alteracao;Acionista_Controlador;Participante_Acordo_Acionistas

Notes
-----
* ID_Acionista is unique within a document (0 repeats in 2010 and 2025), so
  it is the row key. ID_Acionista_Relacionado points at the shareholder one
  level up the control chain, within the same document.
* The three CPF_CNPJ columns hold a CPF when the person is natural (PF) and a
  CNPJ when it is a legal entity (PJ). ingest_fre_governance splits each one
  (see the ``*_doc`` entries, which have no column of their own): a PJ's
  CNPJ with valid check digits goes to ``cnpj_*``, a PF's CPF with 11 digits
  and valid check digits to ``cpf_*`` (stored by owner decision, 2026-12-18,
  #1470). Punctuation is stripped, nothing is padded; any other value is
  NULL and counted.
* Names (Acionista, Representante_Legal) stay as filed: they are public in
  the FRE.
* Numbers and dates are read verbatim and parsed strictly by the ingest, so a
  placeholder ("-", "N/A") fails the row instead of becoming NULL.
"""

TABLE = "cvm_fre_posicao_acionaria"
ROW_KEY = "id_acionista"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

# Parsed by the ingest, in place: positive integers, plain decimals, ISO dates.
INTEGERS = ("id_documento", "id_acionista", "id_acionista_relacionado")
NUMBERS = (
    "qt_acao_ordinaria", "pct_acao_ordinaria", "qt_acao_preferencial",
    "pct_acao_preferencial", "qt_total_acoes", "pct_total_acoes",
)
DATES = ("data_composicao_capital_social", "data_ultima_alteracao")
# (document column read from the source, person-type column, stored CNPJ
# column, stored CPF column)
DOCUMENTS = (
    ("cpf_cnpj_acionista_doc", "tipo_pessoa_acionista", "cnpj_acionista", "cpf_acionista"),
    ("cpf_cnpj_acionista_relacionado_doc", "tipo_pessoa_acionista_relacionado",
     "cnpj_acionista_relacionado", "cpf_acionista_relacionado"),
    ("cpf_cnpj_representante_legal_doc", "tipo_pessoa_representante_legal",
     "cnpj_representante_legal", "cpf_representante_legal"),
)

FIELD_MAP = {
    "cnpj_companhia":     (["CNPJ_Companhia"],                          "cnpj"),
    "data_referencia":    (["Data_Referencia"],                         "verbatim_text"),
    "versao":             (["Versao"],                                  "verbatim_text"),
    "id_documento":       (["ID_Documento"],                            "verbatim_text"),
    "nome_companhia":     (["Nome_Companhia"],                          "text"),
    "id_acionista":       (["ID_Acionista"],                            "verbatim_text"),
    "acionista":          (["Acionista"],                               "text"),
    "tipo_pessoa_acionista": (["Tipo_Pessoa_Acionista"],                "text"),
    "cpf_cnpj_acionista_doc": (["CPF_CNPJ_Acionista"],                  "verbatim_text"),
    "id_acionista_relacionado": (["ID_Acionista_Relacionado"],          "verbatim_text"),
    "acionista_relacionado": (["Acionista_Relacionado"],                "text"),
    "tipo_pessoa_acionista_relacionado": (["Tipo_Pessoa_Acionista_Relacionado"], "text"),
    "cpf_cnpj_acionista_relacionado_doc": (["CPF_CNPJ_Acionista_Relacionado"], "verbatim_text"),
    "qt_acao_ordinaria":  (["Quantidade_Acao_Ordinaria_Circulacao"],    "verbatim_text"),
    "pct_acao_ordinaria": (["Percentual_Acao_Ordinaria_Circulacao"],    "verbatim_text"),
    "qt_acao_preferencial": (["Quantidade_Acao_Preferencial_Circulacao"], "verbatim_text"),
    "pct_acao_preferencial": (["Percentual_Acao_Preferencial_Circulacao"], "verbatim_text"),
    "qt_total_acoes":     (["Quantidade_Total_Acoes_Circulacao"],       "verbatim_text"),
    "pct_total_acoes":    (["Percentual_Total_Acoes_Circulacao"],       "verbatim_text"),
    "nacionalidade":      (["Nacionalidade"],                           "text"),
    "sigla_uf":           (["Sigla_UF"],                                "text"),
    "residente_exterior": (["Residente_Exterior"],                      "text"),
    "representante_legal": (["Representante_Legal"],                    "text"),
    "tipo_pessoa_representante_legal": (["Tipo_Pessoa_Representante_Legal"], "text"),
    "cpf_cnpj_representante_legal_doc": (["CPF_CNPJ_Representante_legal"], "verbatim_text"),
    "data_composicao_capital_social": (["Data_Composicao_Capital_Social"], "verbatim_text"),
    "data_ultima_alteracao": (["Data_Ultima_Alteracao"],                "verbatim_text"),
    "acionista_controlador": (["Acionista_Controlador"],                "text"),
    "participante_acordo_acionistas": (["Participante_Acordo_Acionistas"], "text"),
}
