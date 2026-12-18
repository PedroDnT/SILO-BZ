"""CIA_ABERTA VLMO consolidated movements field map (#1457).

Source CSV: vlmo_cia_aberta_con_{YYYY}.csv (one member of the yearly VLMO
            ZIP, latin-1, ; delimited). 2018 onward.
URL:        {base}/CIA_ABERTA/DOC/VLMO/DADOS/vlmo_cia_aberta_{YYYY}.zip
Target:     cvm_vlmo_movement  (UNIQUE on cnpj, data_referencia, versao,
            ordinal — migration 109)

Header (identical in the 2018 and 2025 archives, checked 2026-12-17):
    CNPJ_Companhia;Nome_Companhia;Data_Referencia;Versao;Tipo_Empresa;
    Empresa;Tipo_Cargo;Tipo_Movimentacao;Descricao_Movimentacao;
    Tipo_Operacao;Tipo_Ativo;Caracteristica_Valor_Mobiliario;Intermediario;
    Data_Movimentacao;Quantidade;Preco_Unitario;Volume

Notes
-----
* Positions and trades are consolidated by group (controller, board,
  executive board, fiscal council, other statutory body, each "ou
  Vinculado"); the file holds no person name column and no CPF.
* The file has no row id, and exact repeats are real (2,041 in 2025: two
  identical trades on one day). The key is the filing key plus ``ordinal``:
  the 1-based position of the row among the rows of its filing (cnpj,
  data_referencia, versao) in source order. It is counted over every source
  row, before any drop, so a dropped row never shifts the others.
* Every version of a filing is in the file; rows of one filing are
  contiguous.
* Quantidade can be negative as filed (2,424 "Saldo Inicial" rows in 2025,
  e.g. a lent position); values are stored as filed, never sign-flipped.
* Data_Movimentacao is empty on balance rows (Saldo Inicial / Final): NULL.
* Descricao_Movimentacao is free text and can name a person; a cell that
  carries a CPF-shaped number is stored as NULL and counted (ingest_vlmo).
* Every column is mapped; there is no ``raw`` column.
"""

TABLE = "cvm_vlmo_movement"
CONFLICT = ("cnpj", "data_referencia", "versao", "ordinal")

FIELD_MAP = {
    "cnpj":                    (["CNPJ_Companhia"],                  "cnpj"),
    "nome_companhia":          (["Nome_Companhia"],                  "text"),
    "data_referencia":         (["Data_Referencia"],                 "iso_date"),
    "versao":                  (["Versao"],                          "text"),
    "tipo_empresa":            (["Tipo_Empresa"],                    "text"),
    "empresa":                 (["Empresa"],                         "text"),
    "tipo_cargo":              (["Tipo_Cargo"],                      "text"),
    "tipo_movimentacao":       (["Tipo_Movimentacao"],               "text"),
    "descricao_movimentacao":  (["Descricao_Movimentacao"],          "text"),
    "tipo_operacao":           (["Tipo_Operacao"],                   "text"),
    "tipo_ativo":              (["Tipo_Ativo"],                      "text"),
    "caracteristica_valor_mobiliario": (["Caracteristica_Valor_Mobiliario"], "text"),
    "intermediario":           (["Intermediario"],                   "text"),
    # verbatim_text, not text: the generic text coercion turns "-", "N/A",
    # "NA", "NULL" and "NÃO INFORMADO" into NULL before validation. Kept
    # verbatim, such a cell fails the strict date / number parser and the row
    # is dropped and counted; only an empty cell is NULL.
    "data_movimentacao":       (["Data_Movimentacao"],               "verbatim_text"),
    "quantidade":              (["Quantidade"],                      "verbatim_text"),
    "preco_unitario":          (["Preco_Unitario"],                  "verbatim_text"),
    "volume":                  (["Volume"],                          "verbatim_text"),
}
