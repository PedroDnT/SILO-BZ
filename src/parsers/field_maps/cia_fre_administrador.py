"""CIA_ABERTA FRE administradores e conselho fiscal field map (#1458).

Source CSV: fre_cia_aberta_administrador_membro_conselho_fiscal_{YYYY}.csv
            (one member of the yearly FRE ZIP, latin-1, ; delimited). 2010
            onward.
Target:     cvm_fre_administrador  (UNIQUE on cnpj_companhia, id_documento,
            versao, ordinal; migration 110)

Header (identical in every archive 2010 to 2026, checked 2026-12-18):
    CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Companhia;
    Orgao_Administracao;Nome;CPF;Profissao;Cargo_Eletivo_Ocupado;
    Complemento_Cargo_Eletivo_Ocupado;Data_Eleicao;Data_Posse;
    Data_Inicio_Primeiro_Mandato;Prazo_Mandato;Eleito_Controlador;
    Outro_Cargo_Funcao;Experiencia_Profissional;Data_Nascimento;
    Numero_Mandatos_Consecutivos;Percentual_Participacao_Reunioes

Notes
-----
* CPF is stored, by owner decision (2026-12-18, #1470), in ``cpf``: only 11
  digits with valid check digits, punctuation stripped, never padded; any
  other value is NULL and counted by the ingest. Data_Nascimento (birth
  date) is NOT mapped: it never reaches a row and the table has no column
  for it. ``EXCLUDED`` names it so a test can prove it.
* No row id: the CPF is blank on some rows (247 in 2025), a person holds
  more than one position in a document (486 document and CPF pairs repeat
  in 2025), and name plus position repeats (138 in 2025). The key ends in
  ``ordinal``, the row's 1-based position within its document in source
  order, counted before any drop.
* Nome and the free-text cells (Experiencia_Profissional above all) are
  stored as filed (public in the FRE).
"""

TABLE = "cvm_fre_administrador"
ROW_KEY = "ordinal"
CONFLICT = ("cnpj_companhia", "id_documento", "versao", ROW_KEY)
EXCLUDED = ("Data_Nascimento",)

INTEGERS = ("id_documento",)
NUMBERS = ("numero_mandatos_consecutivos", "pct_participacao_reunioes")
DATES = ("data_eleicao", "data_posse", "data_inicio_primeiro_mandato")
# (document column read from the source, person-type column, stored CNPJ
# column, stored CPF column). No person-type column: every member is a
# natural person, so the cell is read as a CPF only.
DOCUMENTS = (("cpf_doc", None, None, "cpf"),)

FIELD_MAP = {
    "cnpj_companhia":     (["CNPJ_Companhia"],                     "cnpj"),
    "data_referencia":    (["Data_Referencia"],                    "verbatim_text"),
    "versao":             (["Versao"],                             "verbatim_text"),
    "id_documento":       (["ID_Documento"],                       "verbatim_text"),
    "nome_companhia":     (["Nome_Companhia"],                     "text"),
    "orgao_administracao": (["Orgao_Administracao"],               "text"),
    "nome":               (["Nome"],                               "text"),
    "cpf_doc":            (["CPF"],                                "verbatim_text"),
    "profissao":          (["Profissao"],                          "text"),
    "cargo_eletivo_ocupado": (["Cargo_Eletivo_Ocupado"],           "text"),
    "complemento_cargo":  (["Complemento_Cargo_Eletivo_Ocupado"],  "text"),
    "data_eleicao":       (["Data_Eleicao"],                       "verbatim_text"),
    "data_posse":         (["Data_Posse"],                         "verbatim_text"),
    "data_inicio_primeiro_mandato": (["Data_Inicio_Primeiro_Mandato"], "verbatim_text"),
    "prazo_mandato":      (["Prazo_Mandato"],                      "text"),
    "eleito_controlador": (["Eleito_Controlador"],                 "text"),
    "outro_cargo_funcao": (["Outro_Cargo_Funcao"],                 "text"),
    "experiencia_profissional": (["Experiencia_Profissional"],     "text"),
    "numero_mandatos_consecutivos": (["Numero_Mandatos_Consecutivos"], "verbatim_text"),
    "pct_participacao_reunioes": (["Percentual_Participacao_Reunioes"], "verbatim_text"),
}
