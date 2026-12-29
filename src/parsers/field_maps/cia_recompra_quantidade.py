"""Authorised quantities of a buyback programme (#1526).

Grain: one line per ID_Programa, share type and share class. Quantities are
shares in the unit filed. Quantidade_Operacao is the authorised ceiling, never
an execution. Quantidade_Circulacao has no date in the source.
"""

TABLE = "cvm_cia_recompra_quantidade"

FIELD_MAP = {
    "programme_as_filed": (["ID_Programa"], "verbatim_text"),
    "tipo_acao": (["Tipo_Acao"], "verbatim_text"),
    "classe_acao": (["Classe_Acao"], "verbatim_text"),
    "quantidade_circulacao": (["Quantidade_Circulacao"], "verbatim_text"),
    "quantidade_operacao": (["Quantidade_Operacao"], "verbatim_text"),
}
