-- The restatement denominator includes original filings as well as revisions.
-- Project ids through the date window, then resolve only the surviving labels.
CREATE INDEX IF NOT EXISTS idx_fnet_screen_window
    ON public.fnet_document (delivered_at DESC, fnet_id DESC)
    INCLUDE (versao, modalidade);
CREATE INDEX IF NOT EXISTS idx_fnet_screen_fund
    ON public.fnet_document_filter (fnet_id) INCLUDE (filter_value)
    WHERE filter_name = 'cnpjFundo';

-- Match vw_fi_extrato_latest exactly. Filtering by class before choosing
-- the latest filing would bring back funds that changed class.
CREATE INDEX IF NOT EXISTS idx_fi_extrato_latest_class
    ON public.cvm_fi_extrato (cnpj, dt_comptc DESC, fetched_at DESC, id DESC)
    INCLUDE (classe_anbima, fundo_cotas);

-- Sector totals group only the exchange's total rows, one position per
-- date, ticker, ISIN and company before the sector roll-up.
CREATE INDEX IF NOT EXISTS idx_lending_sector_positions
    ON public.b3_lending_open_position (trade_date DESC, codneg, isin, empresa)
    INCLUDE (saldo_quantidade, saldo_brl, tipo_emprestimo)
    WHERE is_total;
