"""CIA_ABERTA VLMO filing index field map (#1457).

Source CSV: vlmo_cia_aberta_{YYYY}.csv (one member of the yearly VLMO ZIP,
            latin-1, ; delimited). 2018 onward.
URL:        {base}/CIA_ABERTA/DOC/VLMO/DADOS/vlmo_cia_aberta_{YYYY}.zip
Target:     cvm_vlmo_filing  (UNIQUE on cnpj, data_referencia, versao —
            migration 109)

Header (identical in the 2018 and 2025 archives, checked 2026-12-17):
    CNPJ_Companhia;Nome_Companhia;Data_Referencia;Versao;Codigo_CVM;
    Categoria;Tipo;Data_Entrega;Tipo_Apresentacao;Motivo_Reapresentacao;
    Protocolo_Entrega;Link_Download

Notes
-----
* One row per monthly "Valores Mobiliários negociados e detidos" filing
  (art. 11 of the insider-trading rule) and version. Data_Referencia is the
  first day of the reference month, in the year of the file.
* (CNPJ, Data_Referencia, Versao) is not unique in the source: 9 keys in
  2018 and 13 in 2025 repeat, either byte-identical or with a different
  Protocolo_Entrega / Link_Download. The ingest keeps one row per key (the
  last in source order, which is what the upsert itself would keep) and
  stores every distinct protocol of the key in ``protocolos_entrega``.
* Every version of a reference month sits in the file of that month's year.
  ``is_current`` (newest versao of its cnpj and month) is set from the file,
  then settled from every stored version of the months the file carries
  (ingest_vlmo.refresh_vlmo_current), so exactly one version is current.
* Motivo_Reapresentacao is free text and can name a person. It never holds
  a CPF or a birth date as a column; a cell that carries a CPF-shaped number
  is stored as NULL and counted (ingest_vlmo).
* Every column is mapped; there is no ``raw`` column.
"""

TABLE = "cvm_vlmo_filing"
CONFLICT = ("cnpj", "data_referencia", "versao")

FIELD_MAP = {
    "cnpj":                  (["CNPJ_Companhia"],        "cnpj"),
    "nome_companhia":        (["Nome_Companhia"],        "text"),
    "data_referencia":       (["Data_Referencia"],       "iso_date"),
    "versao":                (["Versao"],                "text"),
    "cd_cvm":                (["Codigo_CVM"],            "cd_cvm"),
    "categoria":             (["Categoria"],             "text"),
    "tipo":                  (["Tipo"],                  "text"),
    # verbatim_text: a placeholder such as "-" or "N/A" reaches the strict
    # date parser and the row is dropped and counted; only an empty cell is NULL.
    "data_entrega":          (["Data_Entrega"],          "verbatim_text"),
    "tipo_apresentacao":     (["Tipo_Apresentacao"],     "text"),
    "motivo_reapresentacao": (["Motivo_Reapresentacao"], "text"),
    "protocolo_entrega":     (["Protocolo_Entrega"],     "text"),
    "link_download":         (["Link_Download"],         "text"),
}
