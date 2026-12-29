"""CVM URL templates and dataset configuration."""

import os
from enum import Enum
from typing import Dict, List

from src.parsers.field_maps.cia_fre_historical import MEMBERS as FRE_HISTORICAL_MEMBERS


class FetcherConfig:
    CVM_BASE_URL = os.getenv("CVM_BASE_URL", "https://dados.cvm.gov.br/dados")

    TEMP_DIR = os.path.join(os.getcwd(), "temp")
    CACHE_DIR = os.path.join(os.getcwd(), "cache")
    ENCODING = "latin-1"
    CSV_SEPARATOR = ";"

    REQUEST_TIMEOUT = int(os.getenv("CVM_REQUEST_TIMEOUT", "300"))
    MAX_RETRIES = int(os.getenv("CVM_MAX_RETRIES", "3"))
    RETRY_DELAY = int(os.getenv("CVM_RETRY_DELAY", "2"))

    CVM_DNS_NAMESERVERS = os.getenv("CVM_DNS_NAMESERVERS", "1.1.1.1,8.8.8.8,9.9.9.9")


class EntityType(str, Enum):
    FI = "fi"
    FIDC = "fidc"
    FIP = "fip"
    FIAGRO = "fiagro"
    FII = "fii"
    SECURIT = "securit"
    CIA_ABERTA = "cia_aberta"


class DatasetConfig:
    """Only endpoints that actually exist on dados.cvm.gov.br are listed here.
    Endpoints that returned 404 (FIDC/FIP/FIAGRO cadastral / trimestral / anual,
    FIP dfin, SECURIT lca/lci) were intentionally removed."""

    FI_DATASETS: Dict[str, Dict] = {
        # Historical formats (HIST/ directory) — yearly ZIPs, single CSV inside.
        # inf_diario HIST covers 2000-2020; monthly format works from 2021+.
        # cda        HIST covers 2005-2022; monthly format works from 2023+.
        # The HIST archives are NOT "one CSV inside": inf_diario_fi_{year}.zip holds
        # 12 monthly members (inf_diario_fi_{year}{MM}.csv) and cda_fi_{year}.zip holds
        # the same BLC_1..8/PL/fiim split as the monthly CDA archive. Both patterns
        # used to name a member that does not exist, so the fetcher's old
        # first-CSV-in-the-archive fallback silently took January (hist_inf_diario)
        # and the FI-Imobiliário file (hist_cda). Verified against the real archives
        # for 2020 and 2022 on 2026-08-13.
        "hist_inf_diario": {
            "url_pattern": "{base_url}/FI/DOC/INF_DIARIO/DADOS/HIST/inf_diario_fi_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_diario_fi_{year}{month:02d}.csv",
            "description": (
                "FI daily snapshots historical (2000-2020) — yearly HIST/ ZIP with 12 "
                "monthly CSVs inside. {month} selects the member (the URL has no month)."
            ),
        },
        "hist_cda": {
            "url_pattern": "{base_url}/FI/DOC/CDA/DADOS/HIST/cda_fi_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "cda_fi_BLC_1_{year}.csv",
            "description": (
                "FI portfolio composition historical (2005-2022) — yearly HIST/ ZIP. "
                "Targets BLC_1, the same block the monthly `cda` dataset ingests."
            ),
        },
        # Blocks 4 and 2 of the SAME yearly archive hist_cda downloads. The
        # fetcher caches the zip on disk, so naming a second and third member
        # costs one download, not three. Verified against the real 2005, 2015
        # and 2022 archives: BLC_2 and BLC_4 are present in all of them, with
        # headers byte-identical across the twenty years.
        "hist_cda_acoes": {
            "url_pattern": "{base_url}/FI/DOC/CDA/DADOS/HIST/cda_fi_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "cda_fi_BLC_4_{year}.csv",
            "description": (
                "FI equity holdings historical (2005-2022) — yearly HIST/ ZIP, block 4. "
                "One CSV for the whole year; each row carries its own DT_COMPTC."
            ),
        },
        "hist_cda_cotas": {
            "url_pattern": "{base_url}/FI/DOC/CDA/DADOS/HIST/cda_fi_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "cda_fi_BLC_2_{year}.csv",
            "description": (
                "FI fund-of-fund holdings historical (2005-2022) — yearly HIST/ ZIP, "
                "block 2. Uses the older CNPJ_FUNDO_COTA column name; the field map "
                "carries the fallback."
            ),
        },
        "hist_cda_debentures": {
            "url_pattern": "{base_url}/FI/DOC/CDA/DADOS/HIST/cda_fi_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "cda_fi_BLC_6_{year}.csv",
            "description": (
                "FI debenture holdings historical (2005-2022) — yearly HIST/ ZIP, "
                "block 6. Carries CPF_CNPJ_EMISSOR, the issuer's own CNPJ, which is "
                "the fund -> corporate-credit edge."
            ),
        },
        "cad": {
            "url_pattern": "{base_url}/FI/CAD/DADOS/cad_fi.csv",
            "is_zip": False,
            "description": "FI fund registry — DENOM_SOCIAL, SIT, DT_REG, DT_CANCEL (static file, no year/month)",
        },
        # Legacy FI registry history (cad_fi_hist.zip): one CSV per attribute,
        # each row an attribute value with its validity dates (DT_INI_*, DT_FIM_*).
        # The members read by the fund performance method (#1287) are listed in
        # src/parsers/field_maps/fi_cad_hist.py; one doc_type per member, all from
        # one download (the on-disk cache serves the zip after the first member).
        **{
            f"cad_hist_{attr}": {
                "url_pattern": "{base_url}/FI/CAD/DADOS/cad_fi_hist.zip",
                "is_zip": True,
                "csv_name_pattern": f"cad_fi_hist_{member}.csv",
                # The file never quotes a field, but values hold literal '"'
                # (12,662 name, 6,561 and 309 fee rows on 2026-12-02 were lost
                # to default quoting). See CVMFetcher._parse_csv.
                "quote_none": True,
                "description": f"FI registry history, {attr}: value with DT_INI/DT_FIM validity dates (legacy funds)",
            }
            for attr, member in (
                ("classe", "classe"), ("sit", "sit"), ("fic", "fic"),
                ("exclusivo", "exclusivo"), ("condom", "condom"), ("rentab", "rentab"),
                ("publico_alvo", "publico_alvo"), ("denom_social", "denom_social"),
                ("gestor", "gestor"), ("taxa_adm", "taxa_adm"), ("taxa_perfm", "taxa_perfm"),
            )
        },
        # CVM-175 unified registry (registro_fundo_classe.zip): the post-2023
        # active universe across ALL fund families (FIF/FII/FIDC/FIP/FIAGRO/…).
        # cad_fi.csv is now ~99% cancelled legacy funds, so these supply the
        # clean names + current status. Same zip, two CSV members.
        "registro_classe": {
            "url_pattern": "{base_url}/FI/CAD/DADOS/registro_fundo_classe.zip",
            "is_zip": True,
            "csv_name_pattern": "registro_classe.csv",
            "description": "CVM-175 class registry (CNPJ_Classe) — matches inf_diario CNPJ_FUNDO_CLASSE (2023+)",
        },
        "registro_fundo": {
            "url_pattern": "{base_url}/FI/CAD/DADOS/registro_fundo_classe.zip",
            "is_zip": True,
            "csv_name_pattern": "registro_fundo.csv",
            "description": "CVM-175 fund registry (CNPJ_Fundo) — fund-level name/status/cancel date",
        },
        # Third member of the same zip (the 24 h on-disk cache serves it from the
        # download the two above already made). It has no CNPJ column: a subclass
        # is keyed by (ID_Registro_Classe, ID_Subclasse). Columns per CVM's
        # novidades page (2024-10-07, 2025-08-20, 2026-01-26); see
        # src/parsers/field_maps/registro_subclasse.py.
        "registro_subclasse": {
            "url_pattern": "{base_url}/FI/CAD/DADOS/registro_fundo_classe.zip",
            "is_zip": True,
            "csv_name_pattern": "registro_subclasse.csv",
            "description": "CVM-175 subclass registry (ID_Subclasse, no CNPJ) — links to its class by ID_Registro_Classe",
        },
        "inf_diario": {
            "url_pattern": "{base_url}/FI/DOC/INF_DIARIO/DADOS/inf_diario_fi_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_diario_fi_{year}{month:02d}.csv",
            "description": "Daily fund snapshot (quota price, NAV, flows, quotaholders) — monthly ZIP",
        },
        "cda": {
            "url_pattern": "{base_url}/FI/DOC/CDA/DADOS/cda_fi_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "cda_fi_BLC_1_{year}{month:02d}.csv",
            "description": "Portfolio composition by asset class — monthly ZIP",
        },
        # Same archive as `cda`, different member. BLC_1 is 5.1% of it by size;
        # these two are the holdings themselves. Measured on cda_fi_202606.zip:
        # BLC_4 22.9%, BLC_2 13.2% of 190 MB uncompressed.
        "cda_acoes": {
            "url_pattern": "{base_url}/FI/DOC/CDA/DADOS/cda_fi_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "cda_fi_BLC_4_{year}{month:02d}.csv",
            "description": "Equity holdings per fund (CDA block 4) — carries CD_ATIVO, the B3 ticker",
        },
        "cda_cotas": {
            "url_pattern": "{base_url}/FI/DOC/CDA/DADOS/cda_fi_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "cda_fi_BLC_2_{year}{month:02d}.csv",
            "description": "Fund-of-fund holdings per fund (CDA block 2) — carries the held fund's CNPJ",
        },
        # Explicit single-month rehearsal only (#1523). No automatic or HIST loads.
        "cda_bancos": {
            "url_pattern": "{base_url}/FI/DOC/CDA/DADOS/cda_fi_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "cda_fi_BLC_5_{year}{month:02d}.csv",
            "description": "Bank deposits and other bank securities (CDA block 5)",
        },
        "cda_debentures": {
            "url_pattern": "{base_url}/FI/DOC/CDA/DADOS/cda_fi_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "cda_fi_BLC_6_{year}{month:02d}.csv",
            "description": "Debenture holdings per fund (CDA block 6) — carries the issuer CNPJ and the rate structure",
        },
        "perfil_mensal": {
            "url_pattern": "{base_url}/FI/DOC/PERFIL_MENSAL/DADOS/perfil_mensal_fi_{year}{month:02d}.csv",
            "is_zip": False,
            "description": "Monthly investor profile (type, concentration) — monthly CSV",
        },
        # The lamina (fi-doc-lamina): the summary sheet each fund files with its
        # fees, redemption terms and minimums. One zip a month, four members; only
        # the main one (one row per fund or class and optional subclass) holds
        # fees. The others (lamina_fi_carteira_, _rentab_ano_, _rentab_mes_) are
        # not ingested. Probed 2026-10-03 (run 37084697408): 2019-01 onward as
        # monthly files, header identical in 202409 and 202608.
        "lamina": {
            "url_pattern": "{base_url}/FI/DOC/LAMINA/DADOS/lamina_fi_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "lamina_fi_{year}{month:02d}.csv",
            "description": "Fund lamina (fees, redemption terms, minimums) - monthly ZIP, main member only",
        },
        # The Extrato das Informacoes (fi-doc-extrato): the terms and fees each fund
        # or class files (TAXA_ADM, TAXA_PERFM, entry and exit fees, redemption
        # terms, CLASSE_ANBIMA). Two plain CSVs, latin-1, ';', 117 columns, no zip.
        # `extrato` is the current file, a snapshot: the latest version of every
        # fund or class, one row per CNPJ, refreshed daily (34,155,539 bytes and
        # 38,796 rows on 2026-10-03). It has no year or month, like `cad`.
        # `extrato_ano` is one calendar year of versions (extrato_fi_2021.csv ..),
        # refreshed weekly with re-filings: several rows per CNPJ, one per
        # DT_COMPTC. Both probed 2026-10-03 (issue #524, run 37090491647); the
        # header is identical in the current file and the 2020..2026 yearly files.
        "extrato": {
            "url_pattern": "{base_url}/FI/DOC/EXTRATO/DADOS/extrato_fi.csv",
            "is_zip": False,
            "description": "Fund extrato (fees, terms) - current snapshot, one row per CNPJ (static file, no year/month)",
        },
        "extrato_ano": {
            "url_pattern": "{base_url}/FI/DOC/EXTRATO/DADOS/extrato_fi_{year}.csv",
            "is_zip": False,
            "description": "Fund extrato (fees, terms) - yearly file of every version filed that year",
        },
        "balancete": {
            "url_pattern": "{base_url}/FI/DOC/BALANCETE/DADOS/balancete_fi_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "balancete_fi_{year}{month:02d}.csv",
            "description": "Monthly balance sheet — monthly ZIP",
        },
    }

    FII_DATASETS: Dict[str, Dict] = {
        # NOTE: "cad" (FII/CAD/DADOS/cad_fii.csv) was removed — CVM retired the
        # entire FII/CAD/ tree and the path now 404s. FII registry rows come from
        # the CVM-175 registro_fundo dataset, which carries all 2,250 FIIs with
        # Denominacao_Social; see ingest_fund_registry_cvm175.
        "mensal_geral": {
            "url_pattern": "{base_url}/FII/DOC/INF_MENSAL/DADOS/inf_mensal_fii_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fii_geral_{year}.csv",
            "description": "Monthly general summary for FII funds — yearly ZIP",
        },
        "mensal_ativo_passivo": {
            "url_pattern": "{base_url}/FII/DOC/INF_MENSAL/DADOS/inf_mensal_fii_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fii_ativo_passivo_{year}.csv",
            "description": "Monthly assets and liabilities for FII funds — yearly ZIP",
        },
        "mensal_complemento": {
            "url_pattern": "{base_url}/FII/DOC/INF_MENSAL/DADOS/inf_mensal_fii_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fii_complemento_{year}.csv",
            "description": "Monthly complementary summary for FII funds — contains Patrimonio_Liquido — yearly ZIP",
        },
        # ---------------------------------------------------------------------
        # INF_TRIMESTRAL is a MULTI-TABLE archive, not one quarterly file.
        # inf_trimestral_fii_{year}.zip holds 16 members at three different
        # grains (verified against the real 2025 archive on 2026-08-13):
        #     _geral_          fund header, 1 row per fund per quarter
        #     _complemento_    maturity/indexer/liquidity, 1 row per fund per quarter
        #     _ativo_          asset detail
        #     _imovel_         PROPERTY REGISTER, many rows per fund per quarter
        #     _imovel_desempenho_, _imovel_renda_acabado_contrato_/_inquilino_,
        #     _terreno_, _direito_, _rentabilidade_efetiva_,
        #     _resultado_contabil_financeiro_, _ativo_garantia_rentabilidade_,
        #     _aquisicao_imovel_/_terreno_, _alienacao_imovel_/_terreno_
        # `inf_trimestral_fii_{year}.csv` (the member the old single "trimestral"
        # doc_type asked for) has NEVER existed, so the fetcher's first-CSV
        # fallback silently ingested _alienacao_imovel_ — property SALES — into
        # rows labelled doc_type='trimestral'. Each analytically useful member now
        # gets its own doc_type and its own field map.
        # ---------------------------------------------------------------------
        "trimestral_geral": {
            "url_pattern": "{base_url}/FII/DOC/INF_TRIMESTRAL/DADOS/inf_trimestral_fii_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_trimestral_fii_geral_{year}.csv",
            "description": "FII quarterly report — GERAL member (fund header, 1 row per fund per quarter)",
        },
        "trimestral_complemento": {
            "url_pattern": "{base_url}/FII/DOC/INF_TRIMESTRAL/DADOS/inf_trimestral_fii_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_trimestral_fii_complemento_{year}.csv",
            "description": (
                "FII quarterly report — COMPLEMENTO member (receivable maturity ladder, "
                "inflation indexers, liquidity buckets) — 1 row per fund per quarter"
            ),
        },
        "trimestral_imovel": {
            "url_pattern": "{base_url}/FII/DOC/INF_TRIMESTRAL/DADOS/inf_trimestral_fii_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_trimestral_fii_imovel_{year}.csv",
            "description": (
                "FII quarterly report — IMOVEL member: the property register "
                "(vacancy, delinquency, share of revenue per property). MANY rows per "
                "fund per quarter, so it lands in its own table cvm_fii_imovel."
            ),
        },
        # Explicit archive-year rehearsal only (#1525). No daily or backfill load.
        "trimestral_inquilino": {
            "url_pattern": "{base_url}/FII/DOC/INF_TRIMESTRAL/DADOS/inf_trimestral_fii_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_trimestral_fii_imovel_renda_acabado_inquilino_{year}.csv",
            "description": "FII quarterly report: tenant sectors per finished rental property",
        },
        "trimestral_contrato": {
            "url_pattern": "{base_url}/FII/DOC/INF_TRIMESTRAL/DADOS/inf_trimestral_fii_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_trimestral_fii_imovel_renda_acabado_contrato_{year}.csv",
            "description": "FII quarterly report: contract characteristics per finished rental property",
        },
        # INF_ANUAL is multi-member too (12 members in the real 2025 archive:
        # _geral_, _complemento_, _ativo_adquirido_, _ativo_transacao_,
        # _ativo_valor_contabil_, _distribuicao_cotistas_, _diretor_responsavel_,
        # _experiencia_profissional_, _prestador_servico_, _processo_,
        # _processo_semelhante_, _representante_cotista_). `inf_anual_fii_{year}.csv`
        # does not exist — the fallback was serving _ativo_adquirido_ under
        # doc_type='anual'. Target the fund-level header member explicitly.
        "anual": {
            "url_pattern": "{base_url}/FII/DOC/INF_ANUAL/DADOS/inf_anual_fii_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_anual_fii_geral_{year}.csv",
            "description": "Annual report for FII funds — GERAL member of the yearly ZIP",
        },
        "dfin": {
            "url_pattern": "{base_url}/FII/DOC/DFIN/DADOS/dfin_fii_{year}.csv",
            "is_zip": False,
            "description": "FII financial statements — yearly CSV",
        },
    }

    FIDC_DATASETS: Dict[str, Dict] = {
        # ---------------------------------------------------------------------------
        # Historical format (2013–2024): yearly ZIP in HIST/, monthly CSVs inside.
        # URL uses {year} only; {month} selects the CSV inside the ZIP.
        # tab_IV = PL as filed (TAB_IV_A_VL_PL), the same member the 2025+
        # "mensal" key reads; tab_II = asset/portfolio composition (vl_total).
        # tab_IV is in every HIST month 2013-01..2024-12 with the 2025+ header,
        # except that the key column is CNPJ_FUNDO through 2020 (map fallback).
        # `tab_IV_` cannot match tab_I/tab_II/tab_III/tab_IX members.
        # ---------------------------------------------------------------------------
        "hist_mensal_tab_iv": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/HIST/inf_mensal_fidc_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_IV_{year}{month:02d}.csv",
            "description": "FIDC historical PL (tab IV, 2013-2024) — yearly HIST/ ZIP, monthly CSV inside",
        },
        "hist_mensal_tab_ii": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/HIST/inf_mensal_fidc_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_II_{year}{month:02d}.csv",
            "description": "FIDC historical assets (tab II, 2013-2024) — yearly HIST/ ZIP, monthly CSV inside",
        },
        # Tabs I, II, VIII and X ship with the same header in both eras (HIST
        # 2013-2024 and monthly 2025+; verified column-for-column on the
        # 2024-12 and 2026-07 files), so one field map serves both and only
        # the archive differs. The period suffix follows the tab id directly,
        # which is what keeps `tab_I_` from matching `tab_II_`/`tab_III_`/
        # `tab_IX_`, `tab_X_` from `tab_X_1_`, and `tab_VII_` from `tab_VIII_`
        # in _select_zip_member.
        "hist_mensal_tab_i": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/HIST/inf_mensal_fidc_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_I_{year}{month:02d}.csv",
            "description": "FIDC historical tab I (2013-2024) — named cedente concentration",
        },
        "hist_mensal_tab_viii": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/HIST/inf_mensal_fidc_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_VIII_{year}{month:02d}.csv",
            "description": "FIDC historical tab VIII (2013-2024) — 25 largest sacados, anonymized",
        },
        "hist_mensal_tab_x": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/HIST/inf_mensal_fidc_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_X_{year}{month:02d}.csv",
            "description": "FIDC historical tab X (2013-2024) — SCR risk-rating ladder",
        },
        # tab_X_7 exists from 2019-11 (every HIST archive 2013-2024 opened;
        # 2013-01..2019-10 ship tab_X_1..X_6 only). `tab_X_7_` cannot match
        # `tab_X_` members or any other tab_X_n member in _select_zip_member.
        "hist_mensal_tab_x7": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/HIST/inf_mensal_fidc_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_X_7_{year}{month:02d}.csv",
            "description": "FIDC historical tab X_7 (2019-11..2024) — collateral backing the receivables",
        },
        # Tabs VI, X_2, X_3, X_4 and X_6 are in every HIST archive from 2013-01,
        # twelve months each, with the same value columns as the monthly era
        # (probe_cvm_headers.yml, runs 37217592901 and 37218127539, issue #556).
        # Only the fund id changes: CNPJ_FUNDO until 2020-10 in tab VI and
        # until 2023-09 in X_2..X_6, then TP_FUNDO_CLASSE + CNPJ_FUNDO_CLASSE.
        # The field maps take both. `tab_VI_` cannot match tab_VII/tab_VIII,
        # and `tab_X_2_` cannot match tab_X_ or any other tab_X_n member.
        "hist_mensal_tab_vi": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/HIST/inf_mensal_fidc_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_VI_{year}{month:02d}.csv",
            "description": "FIDC historical tab VI (2013-2024): maturity aging and delinquency buckets",
        },
        "hist_mensal_tab_x2": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/HIST/inf_mensal_fidc_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_X_2_{year}{month:02d}.csv",
            "description": "FIDC historical tab X_2 (2013-2024): quota quantity and price per tranche",
        },
        "hist_mensal_tab_x3": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/HIST/inf_mensal_fidc_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_X_3_{year}{month:02d}.csv",
            "description": "FIDC historical tab X_3 (2013-2024): monthly return % per tranche",
        },
        "hist_mensal_tab_x4": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/HIST/inf_mensal_fidc_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_X_4_{year}{month:02d}.csv",
            "description": "FIDC historical tab X_4 (2013-2024): subscriptions and redemptions per tranche",
        },
        "hist_mensal_tab_x6": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/HIST/inf_mensal_fidc_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_X_6_{year}{month:02d}.csv",
            "description": "FIDC historical tab X_6 (2013-2024): expected vs actual performance % per tranche",
        },
        "mensal": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_IV_{year}{month:02d}.csv",
            "description": "Monthly information for FIDC funds — targets tab_IV (NAV/PL)",
        },
        "mensal_tab_i": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_I_{year}{month:02d}.csv",
            "description": "FIDC tab_I — the nine largest cedentes by CPF/CNPJ and share, per risk block",
        },
        "mensal_tab_ii": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_II_{year}{month:02d}.csv",
            "description": "FIDC tab_II — receivables portfolio total and breakdown by sector",
        },
        "mensal_tab_viii": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_VIII_{year}{month:02d}.csv",
            "description": "FIDC tab_VIII — the 25 largest sacados, anonymized and ranked",
        },
        "mensal_tab_x": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_X_{year}{month:02d}.csv",
            "description": "FIDC tab_X — SCR risk-rating ladder AA..H by debtor and by operation",
        },
        "mensal_tab_vi": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_VI_{year}{month:02d}.csv",
            "description": "FIDC tab_VI — credits without risk, maturity aging + delinquency buckets",
        },
        "mensal_tab_x2": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_X_2_{year}{month:02d}.csv",
            "description": "FIDC tab_X_2 — quota quantity and price per tranche/series",
        },
        "mensal_tab_x3": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_X_3_{year}{month:02d}.csv",
            "description": "FIDC tab_X_3 — monthly return % per tranche/series",
        },
        "mensal_tab_x4": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_X_4_{year}{month:02d}.csv",
            "description": "FIDC tab_X_4 — monthly flows (captações/resgates) per tranche/series",
        },
        "mensal_tab_x6": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_X_6_{year}{month:02d}.csv",
            "description": "FIDC tab_X_6 — expected vs actual performance % per tranche/series",
        },
        "mensal_tab_x7": {
            "url_pattern": "{base_url}/FIDC/DOC/INF_MENSAL/DADOS/inf_mensal_fidc_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fidc_tab_X_7_{year}{month:02d}.csv",
            "description": "FIDC tab_X_7 — collateral backing the receivables, value and % as filed",
        },
    }

    FIP_DATASETS: Dict[str, Dict] = {
        "inf_quadrimestral": {
            "url_pattern": "{base_url}/FIP/DOC/INF_QUADRIMESTRAL/DADOS/inf_quadrimestral_fip_{year}.csv",
            "is_zip": False,
            "description": "Four-month period information for FIP funds — yearly CSV (2024+)",
        },
        "inf_trimestral": {
            "url_pattern": "{base_url}/FIP/DOC/INF_TRIMESTRAL/DADOS/inf_trimestral_fip_{year}.csv",
            "is_zip": False,
            "description": "Quarterly information for FIP funds — yearly CSV (2010–2023)",
        },
    }

    FIAGRO_DATASETS: Dict[str, Dict] = {
        "mensal": {
            "url_pattern": "{base_url}/FIAGRO/DOC/INF_MENSAL/DADOS/inf_mensal_fiagro_{year}{month:02d}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_fiagro_{year}{month:02d}.csv",
            "description": "Monthly information for FIAGRO funds (available from May 2025)",
        },
    }

    # ---------------------------------------------------------------------------
    # CIA_ABERTA — Listed companies (Domain B, W5 scaffold)
    #
    # URL patterns verified against dados.cvm.gov.br (2026-05-29):
    #   CAD  — single static CSV (no year/month)
    #   IPE  — yearly ZIP, single CSV inside (ipe_cia_aberta_{YYYY}.csv)
    #   ITR  — yearly ZIP, 19 CSV members:
    #              8 statement types x 2 scopes (con/ind) +
    #              itr_cia_aberta_{YYYY}.csv (general header),
    #              composicao_capital, parecer
    #   DFP  — same structure as ITR (19 members, prefix dfp_)
    #
    # For ITR/DFP the multi-CSV nature is handled by CIAFetcher.fetch_zip_members()
    # in src/fetchers/cia_fetcher.py — not by the standard CVMFetcher.fetch().
    # ---------------------------------------------------------------------------
    CIA_ABERTA_DATASETS: Dict[str, Dict] = {
        "cad": {
            "url_pattern": "{base_url}/CIA_ABERTA/CAD/DADOS/cad_cia_aberta.csv",
            "is_zip": False,
            "multi_csv": False,
            "description": "Listed-company registry — CNPJ, DENOM_CIA, setor, segmento, situacao (static file, no year)",
        },
        "ipe": {
            "url_pattern": "{base_url}/CIA_ABERTA/DOC/IPE/DADOS/ipe_cia_aberta_{year}.zip",
            "is_zip": True,
            "multi_csv": False,
            "csv_name_pattern": "ipe_cia_aberta_{year}.csv",
            "description": "Eventual press events (IPE) — single CSV per yearly ZIP",
        },
        # FCA (Formulário Cadastral) yearly ZIP holds ~10 member CSVs; only the
        # valores-mobiliários member is ingested: it is CVM's PUBLISHED
        # company↔ticker mapping (CNPJ_Companhia ↔ Codigo_Negociacao, with the
        # security type, market, listing segment and listing dates). This is
        # what lets api.lookup return tickers for a company without any name
        # matching. Header verified live 2026-08-27 against
        # fca_cia_aberta_2026.zip.
        "fca_valor_mobiliario": {
            "url_pattern": "{base_url}/CIA_ABERTA/DOC/FCA/DADOS/fca_cia_aberta_{year}.zip",
            "is_zip": True,
            "multi_csv": False,
            "csv_name_pattern": "fca_cia_aberta_valor_mobiliario_{year}.csv",
            "description": "FCA valores mobiliários — the published CNPJ↔ticker map, one CSV member of the yearly FCA ZIP",
        },
        # Share counts (#1161). composicao_capital is one member of the ITR / DFP
        # yearly ZIP: issued and treasury shares per company, ON / PN / total,
        # per filed quarter or year. CVM publishes it from 2020 (checked
        # 2026-11-16: the 2011, 2013, 2016 and 2019 ITR ZIPs and the 2019 DFP
        # ZIP have no such member). The rows are read through csv_name_pattern,
        # like FCA, so the multi-member statement reader is not involved.
        "itr_composicao_capital": {
            "url_pattern": "{base_url}/CIA_ABERTA/DOC/ITR/DADOS/itr_cia_aberta_{year}.zip",
            "is_zip": True,
            "multi_csv": False,
            "csv_name_pattern": "itr_cia_aberta_composicao_capital_{year}.csv",
            "description": "ITR composição do capital — issued and treasury share counts per company and quarter (2020 on)",
        },
        "dfp_composicao_capital": {
            "url_pattern": "{base_url}/CIA_ABERTA/DOC/DFP/DADOS/dfp_cia_aberta_{year}.zip",
            "is_zip": True,
            "multi_csv": False,
            "csv_name_pattern": "dfp_cia_aberta_composicao_capital_{year}.csv",
            "description": "DFP composição do capital — issued and treasury share counts per company and year (2020 on)",
        },
        # Auditor's report and statements (#1512). parecer is one member of the
        # DFP (2010 on) and ITR (2011 on) yearly ZIPs, one row per text item.
        # quote_none: the source does not quote its fields and a text can hold
        # a literal '"' (checked 2026-12-27 on every archive: default quoting
        # keeps the record count but removes the quotes of 111 records).
        **{
            f"{doc}_parecer": {
                "url_pattern": f"{{base_url}}/CIA_ABERTA/DOC/{doc.upper()}/DADOS/{doc}_cia_aberta_{{year}}.zip",
                "is_zip": True,
                "multi_csv": False,
                "csv_name_pattern": f"{doc}_cia_aberta_parecer_{{year}}.csv",
                "quote_none": True,
                "description": f"{doc.upper()} parecer — auditor's report and statements, one row per text item",
            }
            for doc in ("itr", "dfp")
        },
        # FRE (Formulário de Referência), yearly ZIP since 2010 (#1161). Two of
        # its ~60 members: capital_social (the share count per capital type:
        # emitido, subscrito, integralizado, autorizado) and distribuicao_capital
        # (shares in circulation, the free float, ON / PN / total and percent,
        # with the shareholder counts). Headers verified live 2026-11-16 against
        # fre_cia_aberta_2010.zip and fre_cia_aberta_2025.zip.
        "fre_capital_social": {
            "url_pattern": "{base_url}/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_{year}.zip",
            "is_zip": True,
            "multi_csv": False,
            "csv_name_pattern": "fre_cia_aberta_capital_social_{year}.csv",
            "description": "FRE capital social — share counts per capital type, ON / PN / total (2010 on)",
        },
        "fre_distribuicao_capital": {
            "url_pattern": "{base_url}/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_{year}.zip",
            "is_zip": True,
            "multi_csv": False,
            "csv_name_pattern": "fre_cia_aberta_distribuicao_capital_{year}.csv",
            "description": "FRE distribuição do capital — shares in circulation (free float), ON / PN / total and percent (2010 on)",
        },
        # The FRE yearly ZIPs held 61 different member CSVs between 2010 and 2026
        # (36 to 56 per year), and each of them has an entry here. This is the
        # "outros valores mobiliários" member: the debt issues
        # (debentures, commercial notes, CRI) of listed companies with issue
        # date, maturity, quantity, value and outstanding balance (#1164).
        # Header identical in the 2010, 2016, 2025 and 2026 archives.
        "fre_outro_valor_mobiliario": {
            "url_pattern": "{base_url}/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_{year}.zip",
            "is_zip": True,
            "multi_csv": False,
            "csv_name_pattern": "fre_cia_aberta_outro_valor_mobiliario_{year}.csv",
            # A text that opens with a lone quote swallowed the rows after it
            # (#1510). Not quote_none: the file also wraps cells in quotes on
            # purpose, and reading those literally changes their row_hash.
            "literal_fallback": True,
            "description": "FRE outros valores mobiliários — debt issues of listed companies, one CSV member of the yearly FRE ZIP",
        },
        # FRE governance members (#1458): shareholder positions, pay per body,
        # related-party transactions, directors and fiscal council. Headers
        # identical in every archive 2010 to 2026 (checked 2026-12-18).
        # The three ordinal members use literal quotes (#1486). Otherwise a
        # leading quote in a text field can consume the following records.
        # Keep the existing shareholder dialect and flag genuine width errors.
        **{
            f"fre_{member}": {
                "url_pattern": "{base_url}/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_{year}.zip",
                "is_zip": True,
                "multi_csv": False,
                "csv_name_pattern": f"fre_cia_aberta_{member}_{{year}}.csv",
                "quote_none": member in (
                    "remuneracao_total_orgao",
                    "transacao_parte_relacionada",
                    "administrador_membro_conselho_fiscal",
                ),
                "flag_ragged": True,
                "description": f"FRE {label} (2010 on)",
            }
            for member, label in (
                ("posicao_acionaria", "posição acionária — shareholders and their positions"),
                ("remuneracao_total_orgao", "remuneração total por órgão — pay per management body"),
                ("transacao_parte_relacionada", "transações com partes relacionadas"),
                ("administrador_membro_conselho_fiscal",
                 "administradores e membros do conselho fiscal — directors, CPF stored, no birth date"),
            )
        },
        # More FRE governance members (#1471): committees, pay range, variable
        # and share-based pay, shares delivered, family and subordination ties.
        # Headers identical in every archive from the member's first year to
        # 2026 (checked 2026-12-24). quote_none: the source does not quote its
        # fields, and a cell that opens with a lone quote would swallow the
        # rows after it (relacao_familiar 2022: 896 rows read of 1,382). With
        # it, every row of every archive has the header's field count.
        **{
            f"fre_{member}": {
                "url_pattern": "{base_url}/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_{year}.zip",
                "is_zip": True,
                "multi_csv": False,
                "csv_name_pattern": f"fre_cia_aberta_{member}_{{year}}.csv",
                "quote_none": True,
                "flag_ragged": True,
                "description": f"FRE {label} ({first_year} on)",
            }
            for member, first_year, label in (
                ("membro_comite", 2010, "membros de comitês — committee members, CPF stored, no birth date"),
                ("remuneracao_maxima_minima_media", 2010,
                 "remuneração máxima, mínima e média — pay range per management body"),
                ("remuneracao_variavel", 2023, "remuneração variável — bonus and profit sharing"),
                ("remuneracao_acao", 2023, "remuneração baseada em ações — option prices and dilution"),
                ("acao_entregue", 2023, "ações entregues — shares delivered to management"),
                ("relacao_familiar", 2010, "relações familiares — family ties of management, CPF stored"),
                ("relacao_subordinacao", 2010,
                 "relações de subordinação, prestação de serviço ou controle — CPF stored"),
            )
        },
        # FRE capital and holdings members (#1472): stakes in other companies,
        # share classes, convertible securities, securities issued and traded
        # abroad, number of holders. Headers identical in every archive from
        # the member's first year to 2026 (checked 2026-12-24). quote_none for
        # the same reason: under default quoting participacao_sociedade 2019
        # reads 3,695 rows of 3,767. With it, every row of every archive has
        # the header's field count.
        **{
            f"fre_{member}": {
                "url_pattern": "{base_url}/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_{year}.zip",
                "is_zip": True,
                "multi_csv": False,
                "csv_name_pattern": f"fre_cia_aberta_{member}_{{year}}.csv",
                "quote_none": True,
                "flag_ragged": True,
                "description": f"FRE {label} ({first_year} on)",
            }
            for member, first_year, label in (
                ("participacao_sociedade", 2010, "participação em sociedades: stakes in other companies"),
                ("posicao_acionaria_classe_acao", 2010,
                 "posição acionária por classe de ação: shareholder positions per share class"),
                ("capital_social_classe_acao", 2010,
                 "capital social por classe de ação: share capital per share class"),
                ("capital_social_titulo_conversivel", 2010,
                 "títulos conversíveis em ações: convertible securities and their terms"),
                ("distribuicao_capital_classe_acao", 2010,
                 "distribuição do capital por classe de ação: free float per share class"),
                ("titulo_exterior", 2016, "títulos emitidos no exterior: securities issued abroad"),
                ("mercado_estrangeiro", 2019,
                 "negociação em mercados estrangeiros: securities traded abroad"),
                ("titular_valor_mobiliario", 2018,
                 "titulares de valores mobiliários: number of holders per security type"),
            )
        },
        # FRE filing index, auditors and signatories (#1473). Headers identical
        # in every archive 2010 to 2026 (checked 2026-12-25). quote_none as
        # above: auditor cells open with a quote, and no cell holds a ";" or a
        # line break. The index member has no suffix in its name.
        **{
            f"fre_{key}": {
                "url_pattern": "{base_url}/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_{year}.zip",
                "is_zip": True,
                "multi_csv": False,
                "csv_name_pattern": f"fre_cia_aberta{member}_{{year}}.csv",
                "quote_none": True,
                "flag_ragged": True,
                "description": f"FRE {label} (2010 on)",
            }
            for key, member, label in (
                ("documento", "", "filing index: every version, with reference and receipt dates"),
                ("auditor", "_auditor", "auditores: the independent auditors, CPF stored"),
                ("responsavel", "_responsavel", "responsáveis: who signed the form"),
            )
        },
        # FRE workforce and management diversity members (#1512, group B):
        # counts by gender, race, age band, region and disability. Headers
        # identical in every archive 2023 to 2026, no quote character in any
        # of them, and every line has the header's field count (checked
        # 2026-12-29). quote_none as for the other unquoted FRE members. The
        # two PCD files spell it in capitals.
        **{
            f"fre_{member.lower()}": {
                "url_pattern": "{base_url}/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_{year}.zip",
                "is_zip": True,
                "multi_csv": False,
                "csv_name_pattern": f"fre_cia_aberta_{member}_{{year}}.csv",
                "quote_none": True,
                "flag_ragged": True,
                "description": f"FRE {label} (2023 on)",
            }
            for member, label in (
                ("administrador_declaracao_genero", "management bodies by self-declared gender"),
                ("administrador_declaracao_raca", "management bodies by self-declared race"),
                ("administrador_PCD", "management members with disabilities"),
                ("empregado_local_declaracao_genero", "employees by gender and region"),
                ("empregado_local_declaracao_raca", "employees by race and region"),
                ("empregado_local_faixa_etaria", "employees by age band and region"),
                ("empregado_posicao_declaracao_genero", "employees by gender and leadership"),
                ("empregado_posicao_declaracao_raca", "employees by race and leadership"),
                ("empregado_posicao_faixa_etaria", "employees by age band and leadership"),
                ("empregado_posicao_local", "employees by region and leadership"),
                ("empregado_PCD", "employees with disabilities"),
            )
        },
        # FRE historical members (#1512, group A): 25 members that the source
        # stopped publishing in 2016, 2022 or 2023, so backfill only. Headers and
        # keys: cia_fre_historical. quote_none: under default quoting
        # ativo_intangivel, politica_negociacao_cargo and plano_recompra lose 507
        # rows (2010 to 2022). With it, every line of every archive is one row
        # with the header's field count (checked 2026-12-29).
        **{
            doc_type: {
                "url_pattern": "{base_url}/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_{year}.zip",
                "is_zip": True,
                "multi_csv": False,
                "csv_name_pattern": f"fre_cia_aberta_{fm.name}_{{year}}.csv",
                "quote_none": True,
                "flag_ragged": True,
                "description": f"FRE {fm.label} (2010 to {fm.LAST_YEAR})",
            }
            for doc_type, fm in FRE_HISTORICAL_MEMBERS.items()
        },
        # VLMO (#1457): monthly insider positions and trades, yearly ZIP since
        # 2018 with two members, the filing index and the consolidated
        # movements. Headers verified live 2026-12-17 against
        # vlmo_cia_aberta_2018.zip and vlmo_cia_aberta_2025.zip.
        "vlmo": {
            "url_pattern": "{base_url}/CIA_ABERTA/DOC/VLMO/DADOS/vlmo_cia_aberta_{year}.zip",
            "is_zip": True,
            "multi_csv": False,
            "csv_name_pattern": "vlmo_cia_aberta_{year}.csv",
            "description": "VLMO filing index — one row per monthly insider-holdings filing and version (2018 on)",
        },
        "vlmo_con": {
            "url_pattern": "{base_url}/CIA_ABERTA/DOC/VLMO/DADOS/vlmo_cia_aberta_{year}.zip",
            "is_zip": True,
            "multi_csv": False,
            "csv_name_pattern": "vlmo_cia_aberta_con_{year}.csv",
            "description": "VLMO consolidated movements — insider positions and trades by group, per filing (2018 on)",
        },
        # Share buybacks (#1526): one file with every programme since 1997, rewritten
        # each night. No year in the URL. Explicit rehearsal only, on no schedule.
        "recompra_programa": {
            "url_pattern": "{base_url}/CIA_ABERTA/EVENTOS/RECOMPRA_ACOES/DADOS/cia_aberta_recompra_acoes.zip",
            "is_zip": True,
            "multi_csv": False,
            "csv_name_pattern": "cia_aberta_recompra_acoes.csv",
            "description": "Buyback programmes: decision date, deadline, status and purpose, one row per programme",
        },
        "recompra_quantidade": {
            "url_pattern": "{base_url}/CIA_ABERTA/EVENTOS/RECOMPRA_ACOES/DADOS/cia_aberta_recompra_acoes.zip",
            "is_zip": True,
            "multi_csv": False,
            "csv_name_pattern": "cia_aberta_recompra_acoes_quantidades.csv",
            "description": "Buyback programmes: authorised quantity per share type and class",
        },
        "recompra_intermediario": {
            "url_pattern": "{base_url}/CIA_ABERTA/EVENTOS/RECOMPRA_ACOES/DADOS/cia_aberta_recompra_acoes.zip",
            "is_zip": True,
            "multi_csv": False,
            "csv_name_pattern": "cia_aberta_recompra_acoes_intermediarios.csv",
            "description": "Buyback programmes: brokers named by each programme",
        },
        "itr": {
            "url_pattern": "{base_url}/CIA_ABERTA/DOC/ITR/DADOS/itr_cia_aberta_{year}.zip",
            "is_zip": True,
            "multi_csv": True,
            "csv_member_prefix": "itr_cia_aberta_",
            "statement_types": [
                "BPA_con", "BPA_ind",
                "BPP_con", "BPP_ind",
                "DFC_MD_con", "DFC_MD_ind",
                "DFC_MI_con", "DFC_MI_ind",
                "DMPL_con", "DMPL_ind",
                "DRA_con", "DRA_ind",
                "DRE_con", "DRE_ind",
                "DVA_con", "DVA_ind",
                "composicao_capital",
                "parecer",
            ],
            "description": (
                "Quarterly ITR financial statements — yearly ZIP with ~19 CSVs "
                "(8 statement types x con/ind scopes + composicao_capital + parecer). "
                "Use CIAFetcher.fetch_zip_members() to enumerate."
            ),
        },
        "dfp": {
            "url_pattern": "{base_url}/CIA_ABERTA/DOC/DFP/DADOS/dfp_cia_aberta_{year}.zip",
            "is_zip": True,
            "multi_csv": True,
            "csv_member_prefix": "dfp_cia_aberta_",
            "statement_types": [
                "BPA_con", "BPA_ind",
                "BPP_con", "BPP_ind",
                "DFC_MD_con", "DFC_MD_ind",
                "DFC_MI_con", "DFC_MI_ind",
                "DMPL_con", "DMPL_ind",
                "DRA_con", "DRA_ind",
                "DRE_con", "DRE_ind",
                "DVA_con", "DVA_ind",
                "composicao_capital",
                "parecer",
            ],
            "description": (
                "Annual DFP financial statements — yearly ZIP with ~19 CSVs "
                "(8 statement types x con/ind scopes + composicao_capital + parecer). "
                "Use CIAFetcher.fetch_zip_members() to enumerate."
            ),
        },
    }

    SECURIT_DATASETS: Dict[str, Dict] = {
        **{
            f"{kind}_cedente_devedor": {
                "url_pattern": f"{{base_url}}/SECURIT/DOC/INF_MENSAL_{kind.upper()}/DADOS/inf_mensal_{kind}_{{year}}.zip",
                "is_zip": True,
                "csv_name_pattern": f"inf_mensal_{kind}_cedente_devedor_{{year}}.csv",
                "description": f"{kind.upper()} disclosed cedente and debtor identities",
            }
            for kind in ("cri", "cra", "ots")
        },
        "cra_mensal": {
            "url_pattern": "{base_url}/SECURIT/DOC/INF_MENSAL_CRA/DADOS/inf_mensal_cra_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_cra_ativo_passivo_{year}.csv",
            "description": "Monthly CRA securitization data — yearly ZIP",
        },
        "cri_mensal": {
            "url_pattern": "{base_url}/SECURIT/DOC/INF_MENSAL_CRI/DADOS/inf_mensal_cri_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_cri_ativo_passivo_{year}.csv",
            "description": "Monthly CRI securitization data — yearly ZIP",
        },
        "ots_mensal": {
            "url_pattern": "{base_url}/SECURIT/DOC/INF_MENSAL_OTS/DADOS/inf_mensal_ots_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_ots_ativo_passivo_{year}.csv",
            "description": "Monthly securitization data for other titles — yearly ZIP",
        },
        "cra_classe": {
            "url_pattern": "{base_url}/SECURIT/DOC/INF_MENSAL_CRA/DADOS/inf_mensal_cra_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_cra_classe_{year}.csv",
            "description": "CRA per-series data (rating, situacao, yield, subordination) — yearly ZIP",
        },
        "cra_fluxo": {
            "url_pattern": "{base_url}/SECURIT/DOC/INF_MENSAL_CRA/DADOS/inf_mensal_cra_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_cra_fluxo_caixa_{year}.csv",
            "description": "CRA monthly cash flows by tranche class — yearly ZIP",
        },
        "cri_classe": {
            "url_pattern": "{base_url}/SECURIT/DOC/INF_MENSAL_CRI/DADOS/inf_mensal_cri_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_cri_classe_{year}.csv",
            "description": "CRI per-series data (rating, situacao, yield, subordination) — yearly ZIP",
        },
        "cri_fluxo": {
            "url_pattern": "{base_url}/SECURIT/DOC/INF_MENSAL_CRI/DADOS/inf_mensal_cri_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_cri_fluxo_caixa_{year}.csv",
            "description": "CRI monthly cash flows by tranche class — yearly ZIP",
        },
        "ots_classe": {
            "url_pattern": "{base_url}/SECURIT/DOC/INF_MENSAL_OTS/DADOS/inf_mensal_ots_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_ots_classe_{year}.csv",
            "description": "OTS per-series data (rating, situacao, yield, subordination) — yearly ZIP",
        },
        "ots_fluxo": {
            "url_pattern": "{base_url}/SECURIT/DOC/INF_MENSAL_OTS/DADOS/inf_mensal_ots_{year}.zip",
            "is_zip": True,
            "csv_name_pattern": "inf_mensal_ots_fluxo_caixa_{year}.csv",
            "description": "OTS monthly cash flows by tranche class — yearly ZIP",
        },
        "dfin_cra": {
            "url_pattern": "{base_url}/SECURIT/DOC/DFIN_CRA/DADOS/dfin_cra_{year}.csv",
            "is_zip": False,
            "description": "CRA financial statements — yearly CSV (2019+)",
        },
        "dfin_cri": {
            "url_pattern": "{base_url}/SECURIT/DOC/DFIN_CRI/DADOS/dfin_cri_{year}.csv",
            "is_zip": False,
            "description": "CRI financial statements — yearly CSV (2018+)",
        },
    }

    # Public offerings (OFERTA/DISTRIB): one zip, refreshed daily, two members
    # (#1005, read 2026-10-21). Both are whole-file snapshots with no year.
    OFERTA_DATASETS: Dict[str, Dict] = {
        "distrib_160": {
            "url_pattern": "{base_url}/OFERTA/DISTRIB/DADOS/oferta_distribuicao.zip",
            "is_zip": True,
            "csv_name_pattern": "oferta_resolucao_160.csv",
            "description": "Resolução CVM 160 offerings (2023+), one row per Numero_Requerimento",
        },
        "distrib": {
            "url_pattern": "{base_url}/OFERTA/DISTRIB/DADOS/oferta_distribuicao.zip",
            "is_zip": True,
            "csv_name_pattern": "oferta_distribuicao.csv",
            "description": "Legacy ICVM 400/476 offerings (1989-2025); only registered ICVM 400 debentures are loaded",
        },
    }

    @classmethod
    def get_dataset_config(cls, entity: str, doc_type: str) -> Dict:
        entity_map = {
            "fi": cls.FI_DATASETS,
            "fidc": cls.FIDC_DATASETS,
            "fip": cls.FIP_DATASETS,
            "fiagro": cls.FIAGRO_DATASETS,
            "fii": cls.FII_DATASETS,
            "securit": cls.SECURIT_DATASETS,
            "cia_aberta": cls.CIA_ABERTA_DATASETS,
            "oferta": cls.OFERTA_DATASETS,
        }
        datasets = entity_map.get(entity.lower())
        if not datasets:
            raise ValueError(f"Unknown entity type: {entity}")
        cfg = datasets.get(doc_type.lower())
        if not cfg:
            raise ValueError(
                f"Unknown document type '{doc_type}' for entity '{entity}'. "
                f"Available: {', '.join(datasets.keys())}"
            )
        return cfg

    @classmethod
    def get_available_doc_types(cls, entity: str) -> List[str]:
        entity_map = {
            "fi": list(cls.FI_DATASETS.keys()),
            "fidc": list(cls.FIDC_DATASETS.keys()),
            "fip": list(cls.FIP_DATASETS.keys()),
            "fiagro": list(cls.FIAGRO_DATASETS.keys()),
            "fii": list(cls.FII_DATASETS.keys()),
            "securit": list(cls.SECURIT_DATASETS.keys()),
            "cia_aberta": list(cls.CIA_ABERTA_DATASETS.keys()),
            "oferta": list(cls.OFERTA_DATASETS.keys()),
        }
        return entity_map.get(entity.lower(), [])


config = FetcherConfig()
dataset_config = DatasetConfig()
