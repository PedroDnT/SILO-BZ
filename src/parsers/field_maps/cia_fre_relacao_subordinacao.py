"""CIA_ABERTA FRE relações de subordinação field map: ties to group companies (#1471).

Source CSV: fre_cia_aberta_relacao_subordinacao_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_relacao_subordinacao  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 112)

Header (identical in every archive 2010 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Data_Inicio_Exercicio_Social;Data_Fim_Exercicio_Social;
    Nome_Administrador;CPF_Administrador;Cargo_Administrador;
    Nome_Pessoa_Relacionada;Tipo_Pessoa_Relacionada;
    Documento_Pessoa_Relacionada;Cargo_Pessoa_Relacionada;
    Categoria_Pessoa_Relacionada;Tipo_Relacao;Observacao

Notes
-----
* No row id: the key ends in ``ordinal``, the row's 1-based position
  within its document in source order, counted before any drop. Exact
  repeats are kept as filed.
* CPF_Administrador is stored by owner decision (2026-12-18, #1470), only
  with 11 digits and valid check digits, punctuation stripped, never padded;
  any other value is NULL and counted by the ingest.
* Documento_Pessoa_Relacionada is split by Tipo_Pessoa_Relacionada, as in
  the F4 members: a PJ's valid 14-digit CNPJ goes to
  ``cnpj_pessoa_relacionada``, a PF's valid CPF to ``cpf_pessoa_relacionada``.
* Names, posts and Observacao are stored as filed (public in the FRE).
"""

TABLE = "cvm_fre_relacao_subordinacao"
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)

INTEGERS = ("id_documento",)
NUMBERS = ()
DATES = ("data_inicio_exercicio_social", "data_fim_exercicio_social")
# (document column read from the source, person-type column, stored CNPJ
# column, stored CPF column). Without a person-type column the cell is read
# as the one document it has a stored column for.
DOCUMENTS = (
    ("cpf_administrador_doc", None, None, "cpf_administrador"),
    ("documento_pessoa_relacionada_doc", "tipo_pessoa_relacionada", "cnpj_pessoa_relacionada",
     "cpf_pessoa_relacionada"),
)

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "data_inicio_exercicio_social": (["Data_Inicio_Exercicio_Social"], "verbatim_text"),
    "data_fim_exercicio_social": (["Data_Fim_Exercicio_Social"], "verbatim_text"),
    "nome_administrador": (["Nome_Administrador"], "text"),
    "cpf_administrador_doc": (["CPF_Administrador"], "verbatim_text"),
    "cargo_administrador": (["Cargo_Administrador"], "text"),
    "nome_pessoa_relacionada": (["Nome_Pessoa_Relacionada"], "text"),
    "tipo_pessoa_relacionada": (["Tipo_Pessoa_Relacionada"], "text"),
    "documento_pessoa_relacionada_doc": (["Documento_Pessoa_Relacionada"], "verbatim_text"),
    "cargo_pessoa_relacionada": (["Cargo_Pessoa_Relacionada"], "text"),
    "categoria_pessoa_relacionada": (["Categoria_Pessoa_Relacionada"], "text"),
    "tipo_relacao": (["Tipo_Relacao"], "text"),
    "observacao": (["Observacao"], "text"),
}
