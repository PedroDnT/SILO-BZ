"""CIA_ABERTA FRE membros de comitês field map: committee members (#1471).

Source CSV: fre_cia_aberta_membro_comite_{YYYY}.csv (one member of
            the yearly FRE ZIP, latin-1, ; delimited). 2010 onward.
Target:     cvm_fre_membro_comite  (UNIQUE on cnpj_companhia,
            id_documento, versao, ordinal; migration 112)

Header (identical in every archive 2010 to 2026, checked 2026-12-24):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Nome;CPF;Profissao;Tipo_Comite;Descricao_Outros_Comites;
    Cargo_Ocupado;Descricao_Outro_Cargo_Ocupado;Data_Eleicao;Data_Posse;
    Data_Inicio_Primeiro_Mandato;Prazo_Mandato;Outro_Cargo_Funcao;
    Experiencia_Profissional;Data_Nascimento;Numero_Mandatos_Consecutivos;
    Percentual_Participacao_Reunioes

Notes
-----
* No row id (one person sits on several committees): the key ends in
  ``ordinal``, the row's 1-based position within its document in source
  order, counted before any drop. Exact repeats are kept as filed.
* CPF is stored by owner decision (2026-12-18, #1470), only with 11 digits
  and valid check digits, punctuation stripped, never padded; any other
  value is NULL and counted by the ingest.
* Data_Nascimento (birth date) is NOT mapped: it never reaches a row and the
  table has no column for it. ``EXCLUDED`` names it so a test can prove it.
* Nome and the free-text cells are stored as filed (public in the FRE).
"""

TABLE = "cvm_fre_membro_comite"
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)
EXCLUDED = ("Data_Nascimento",)

INTEGERS = ("id_documento",)
NUMBERS = ("numero_mandatos_consecutivos", "pct_participacao_reunioes")
DATES = ("data_eleicao", "data_posse", "data_inicio_primeiro_mandato")
# (document column read from the source, person-type column, stored CNPJ
# column, stored CPF column). Without a person-type column the cell is read
# as the one document it has a stored column for.
DOCUMENTS = (("cpf_doc", None, None, "cpf"),)

FIELD_MAP = {
    "cnpj_companhia": (["CNPJ_Companhia"], "cnpj"),
    "data_referencia": (["Data_Referencia"], "verbatim_text"),
    "versao": (["Versao"], "verbatim_text"),
    "id_documento": (["ID_Documento"], "verbatim_text"),
    "nome_companhia": (["Nome_Companhia"], "text"),
    "nome": (["Nome"], "text"),
    "cpf_doc": (["CPF"], "verbatim_text"),
    "profissao": (["Profissao"], "text"),
    "tipo_comite": (["Tipo_Comite"], "text"),
    "descricao_outros_comites": (["Descricao_Outros_Comites"], "text"),
    "cargo_ocupado": (["Cargo_Ocupado"], "text"),
    "descricao_outro_cargo_ocupado": (["Descricao_Outro_Cargo_Ocupado"], "text"),
    "data_eleicao": (["Data_Eleicao"], "verbatim_text"),
    "data_posse": (["Data_Posse"], "verbatim_text"),
    "data_inicio_primeiro_mandato": (["Data_Inicio_Primeiro_Mandato"], "verbatim_text"),
    "prazo_mandato": (["Prazo_Mandato"], "text"),
    "outro_cargo_funcao": (["Outro_Cargo_Funcao"], "text"),
    "experiencia_profissional": (["Experiencia_Profissional"], "text"),
    "numero_mandatos_consecutivos": (["Numero_Mandatos_Consecutivos"], "verbatim_text"),
    "pct_participacao_reunioes": (["Percentual_Participacao_Reunioes"], "verbatim_text"),
}
