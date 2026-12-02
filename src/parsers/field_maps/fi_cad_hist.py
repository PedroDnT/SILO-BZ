"""Legacy FI registry history: the members of cad_fi_hist.zip (FI/CAD/DADOS).

Target table: cvm_fi_cad_hist (migration 92), one row per published attribute
value with its validity dates. Each member is one attribute; the long table
keeps them all, so a past month reads the class, benchmark, fees and status as
they were then (point in time), not today's snapshot in cvm_fund_registry.

Values stay as published text. The fee members are not percent-clean (CVM's
TAXA_ADM holds values up to 12,000 next to 0.05), so parsing and any cap happen
in the reader, never here (integrity rule 4: drop, never coerce into a guess).

Key, checked on the 2026-12-02 file: (cnpj, dt_reg, attribute, dt_ini, value,
detail, dt_fim). A fund can have two rows that differ only in dt_fim (one closed,
one open), and a re-registered CNPJ has a second DT_REG; both are as published.
Exact duplicate lines (about 500) collapse in the upsert's dedupe.

Columns per member (header of the 2026-12-02 file):
  classe        CLASSE;          DT_INI_CLASSE / DT_FIM_CLASSE
  sit           SIT;             DT_INI_SIT / DT_FIM_SIT
  fic           FUNDO_COTAS;     DT_INI_ST_COTAS / DT_FIM_ST_COTAS
  exclusivo     FUNDO_EXCLUSIVO; DT_INI_ST_EXCLUSIVO / DT_FIM_ST_EXCLUSIVO
  condom        CONDOM;          DT_INI_CONDOM / DT_FIM_CONDOM
  rentab        RENTAB_FUNDO;    DT_INI_RENTAB / DT_FIM_RENTAB
  publico_alvo  PUBLICO_ALVO;    DT_INI_PUBLICO_ALVO / DT_FIM_PUBLICO_ALVO
  denom_social  DENOM_SOCIAL;    DT_INI_DENOM_SOCIAL / DT_FIM_DENOM_SOCIAL
  gestor        GESTOR; CPF_CNPJ_GESTOR (detail, CPF or CNPJ, so text); PF_PJ_GESTOR to raw
  taxa_adm      TAXA_ADM; INF_TAXA_ADM (detail); DT_INI_TAXA_ADM, no end date
  taxa_perfm    VL_TAXA_PERFM; DS_TAXA_PERFM (detail); DT_INI_TAXA_PERFM, no end date
"""

from __future__ import annotations

TABLE = "cvm_fi_cad_hist"
CONFLICT = ("cnpj", "dt_reg", "attribute", "dt_ini", "value", "detail", "dt_fim")
# Each file is a full snapshot, so a load replaces, per fund and attribute, the
# rows that fund holds: when CVM closes an interval (fills DT_FIM), the old open
# row goes and the closed one stays. A fund absent from the file is untouched.
SCOPE = ("cnpj", "attribute")

# attribute -> (value column, detail column or None, start column, end column or None)
MEMBERS: dict[str, tuple[str, str | None, str, str | None]] = {
    "classe":       ("CLASSE",          None,              "DT_INI_CLASSE",       "DT_FIM_CLASSE"),
    "sit":          ("SIT",             None,              "DT_INI_SIT",          "DT_FIM_SIT"),
    "fic":          ("FUNDO_COTAS",     None,              "DT_INI_ST_COTAS",     "DT_FIM_ST_COTAS"),
    "exclusivo":    ("FUNDO_EXCLUSIVO", None,              "DT_INI_ST_EXCLUSIVO", "DT_FIM_ST_EXCLUSIVO"),
    "condom":       ("CONDOM",          None,              "DT_INI_CONDOM",       "DT_FIM_CONDOM"),
    "rentab":       ("RENTAB_FUNDO",    None,              "DT_INI_RENTAB",       "DT_FIM_RENTAB"),
    "publico_alvo": ("PUBLICO_ALVO",    None,              "DT_INI_PUBLICO_ALVO", "DT_FIM_PUBLICO_ALVO"),
    "denom_social": ("DENOM_SOCIAL",    None,              "DT_INI_DENOM_SOCIAL", "DT_FIM_DENOM_SOCIAL"),
    "gestor":       ("GESTOR",          "CPF_CNPJ_GESTOR", "DT_INI_GESTOR",       "DT_FIM_GESTOR"),
    "taxa_adm":     ("TAXA_ADM",        "INF_TAXA_ADM",    "DT_INI_TAXA_ADM",     None),
    "taxa_perfm":   ("VL_TAXA_PERFM",   "DS_TAXA_PERFM",   "DT_INI_TAXA_PERFM",   None),
}


def required_columns(attribute: str) -> tuple[str, ...]:
    """Every mapped column must be in the header: a renamed value or end-date
    column would otherwise land the slice with NULL values or open intervals."""
    return tuple(field_map(attribute))


def raw_date_columns(attribute: str) -> tuple[str, ...]:
    """Source date columns whose non-empty value must parse (else drop the row)."""
    _, _, ini, fim = MEMBERS[attribute]
    return ("DT_REG", ini) + ((fim,) if fim else ())


def field_map(attribute: str) -> dict[str, tuple[list[str], str]]:
    """FIELD_MAP for one member: CSV header -> column of cvm_fi_cad_hist."""
    value, detail, ini, fim = MEMBERS[attribute]
    fm: dict[str, tuple[list[str], str]] = {
        "cnpj":   (["CNPJ_FUNDO"], "cnpj"),
        "dt_reg": (["DT_REG"], "date"),
        "value":  ([value], "text"),
        "dt_ini": ([ini], "date"),
    }
    if detail:
        fm["detail"] = ([detail], "text")
    if fim:
        fm["dt_fim"] = ([fim], "date")
    return fm
