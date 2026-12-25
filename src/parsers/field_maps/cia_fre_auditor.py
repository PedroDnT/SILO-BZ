"""CIA_ABERTA FRE auditores field map (#1473): the independent auditors.

Source CSV: fre_cia_aberta_auditor_{YYYY}.csv (one member of the yearly FRE
            ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_auditor  (UNIQUE on cnpj_companhia, id_documento, versao,
            id_auditor; migration 114)

Header (identical in every archive 2010 to 2026, checked 2026-12-25):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    ID_Auditor;Auditor;CPF_Auditor;CNPJ_Auditor;Codigo_CVM_Auditor;
    Tipo_Origem_Auditor;Data_Inicio_Contratacao;Data_Fim_Contratacao;
    Data_Inicio_Prestacao_Servico;Servico_Contratado;Remuneracao_Auditor;
    Justificativa_Substituicao;Razao_Apresentada

Notes
-----
* ``id_auditor`` is the row key: a positive integer on every row, never
  repeated within a document version (all archives, 2026-12-25).
* CPF is stored (owner decision, 2026-12-18, #1470) in ``cpf_auditor``: 59
  rows of 2010 to 2026 are natural persons. ``CNPJ_Auditor`` goes to
  ``cnpj_auditor``. Both only with valid check digits, never padded.
* Remuneracao_Auditor is free text in the source, not an amount.
"""

TABLE = "cvm_fre_auditor"
ROW_KEY = "id_auditor"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento", "id_auditor")
NUMBERS = ()
DATES = ("data_inicio_contratacao", "data_fim_contratacao", "data_inicio_prestacao_servico")
# (document column read from the source, person-type column, stored CNPJ
# column, stored CPF column). The source has one column per kind.
DOCUMENTS = (
    ("cpf_doc", None, None, "cpf_auditor"),
    ("cnpj_doc", None, "cnpj_auditor", None),
)

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "id_auditor": (["ID_Auditor"], "verbatim_text"),
    "auditor": (["Auditor"], "text"),
    "cpf_doc": (["CPF_Auditor"], "verbatim_text"),
    "cnpj_doc": (["CNPJ_Auditor"], "verbatim_text"),
    "codigo_cvm_auditor": (["Codigo_CVM_Auditor"], "text"),
    "tipo_origem_auditor": (["Tipo_Origem_Auditor"], "text"),
    "data_inicio_contratacao": (["Data_Inicio_Contratacao"], "verbatim_text"),
    "data_fim_contratacao": (["Data_Fim_Contratacao"], "verbatim_text"),
    "data_inicio_prestacao_servico": (["Data_Inicio_Prestacao_Servico"], "verbatim_text"),
    "servico_contratado": (["Servico_Contratado"], "text"),
    "remuneracao_auditor": (["Remuneracao_Auditor"], "text"),
    "justificativa_substituicao": (["Justificativa_Substituicao"], "text"),
    "razao_apresentada": (["Razao_Apresentada"], "text"),
}
