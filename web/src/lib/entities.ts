// Where a search hit leads. Shares open the stock page by ticker; funds,
// FIDC and FII open the fund page by CNPJ.
export interface SearchHit {
  id: string;
  id_type: string;
  asset_class: string;
  name: string;
  isin: string | null;
  cnpj: string | null;
  tickers: string[] | null;
}

const LABELS: Record<string, string> = {
  cia: "Company",
  fi: "Fund",
  fidc: "FIDC",
  fii: "FII",
  fip: "FIP",
  fiagro: "Fiagro",
  etf: "ETF",
  equity: "Share",
  fund: "Fund",
};

export function labelFor(h: SearchHit): string {
  return LABELS[h.asset_class] ?? h.asset_class;
}

export function hrefFor(h: SearchHit): string | null {
  if (h.tickers && h.tickers.length > 0) return `/stock/${encodeURIComponent(h.tickers[h.tickers.length - 1])}`;
  if (h.id_type === "ticker") return `/stock/${encodeURIComponent(h.id)}`;
  if (h.cnpj && h.asset_class !== "cia") return `/fund/${h.cnpj}`;
  return null;
}
