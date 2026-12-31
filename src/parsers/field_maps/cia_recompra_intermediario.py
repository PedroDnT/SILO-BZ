"""Brokers named by a buyback programme (#1526).

Grain: one line per ID_Programa and intermediary. No quantity is attributed to
an intermediary, so this member never meets the quantities before both are
reduced to the programme.
"""

TABLE = "cvm_cia_recompra_intermediario"

FIELD_MAP = {
    "programme_as_filed": (["ID_Programa"], "verbatim_text"),
    "intermediary_as_filed": (["CNPJ_Intermediario"], "verbatim_text"),
    "intermediario": (["Intermediario"], "verbatim_text"),
}
