"""CIA_ABERTA FRE relações familiares field map: family ties of management (#1471).

Source CSV: fre_cia_aberta_relacao_familiar_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_relacao_familiar  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 112)

Header (identical in every archive 2010 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Nome_Administrador;CPF_Administrador;Nome_Emissor;CNPJ_Emissor;
    Cargo_Administrador;Nome_Pessoa_Relacionada;CPF_Pessoa_Relacionada;
    Nome_Emissor_Pessoa_Relacionada;CNPJ_Emissor_Pessoa_Relacionada;
    Cargo_Pessoa_Relacionada;Tipo_Parentesco;Observacao

Notes
-----
* No row id: the key ends in ``ordinal``, the row's 1-based position
  within its document in source order, counted before any drop. Exact
  repeats are kept as filed.
* The two CPF columns are stored by owner decision (2026-12-18, #1470), only
  with 11 digits and valid check digits, punctuation stripped, never padded;
  any other value is NULL and counted by the ingest.
* The two CNPJ_Emissor columns are the companies where each person holds the
  post, not always the filer. A cell is stored only with 14 digits and valid
  check digits, never padded; any other value is NULL and counted.
* Names, posts and Observacao are stored as filed (public in the FRE).
"""

TABLE = "cvm_fre_relacao_familiar"
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = ()
DATES = ()
# (document column read from the source, person-type column, stored CNPJ
# column, stored CPF column). Without a person-type column the cell is read
# as the one document it has a stored column for.
DOCUMENTS = (
    ("cpf_administrador_doc", None, None, "cpf_administrador"),
    ("cnpj_emissor_doc", None, "cnpj_emissor", None),
    ("cpf_pessoa_relacionada_doc", None, None, "cpf_pessoa_relacionada"),
    ("cnpj_emissor_pessoa_relacionada_doc", None, "cnpj_emissor_pessoa_relacionada", None),
)

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "nome_administrador": (["Nome_Administrador"], "text"),
    "cpf_administrador_doc": (["CPF_Administrador"], "verbatim_text"),
    "nome_emissor": (["Nome_Emissor"], "text"),
    "cnpj_emissor_doc": (["CNPJ_Emissor"], "verbatim_text"),
    "cargo_administrador": (["Cargo_Administrador"], "text"),
    "nome_pessoa_relacionada": (["Nome_Pessoa_Relacionada"], "text"),
    "cpf_pessoa_relacionada_doc": (["CPF_Pessoa_Relacionada"], "verbatim_text"),
    "nome_emissor_pessoa_relacionada": (["Nome_Emissor_Pessoa_Relacionada"], "text"),
    "cnpj_emissor_pessoa_relacionada_doc": (["CNPJ_Emissor_Pessoa_Relacionada"], "verbatim_text"),
    "cargo_pessoa_relacionada": (["Cargo_Pessoa_Relacionada"], "text"),
    "tipo_parentesco": (["Tipo_Parentesco"], "text"),
    "observacao": (["Observacao"], "text"),
}
