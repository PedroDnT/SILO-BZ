// Number and date formatting. Brazilian conventions for values shown to the
// reader (1.234,56); dates stay ISO, as the API returns them.
const nf = (digits: number) =>
  new Intl.NumberFormat("pt-BR", { minimumFractionDigits: digits, maximumFractionDigits: digits });

export function num(v: unknown, digits = 2): string {
  if (v === null || v === undefined || v === "") return "–";
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? nf(digits).format(n) : String(v);
}

/** Large values in R$ with a scale word: 1,2 bi, 345,6 mi. */
export function brl(v: unknown): string {
  if (v === null || v === undefined || v === "") return "–";
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  const a = Math.abs(n);
  if (a >= 1e9) return `R$ ${nf(1).format(n / 1e9)} bi`;
  if (a >= 1e6) return `R$ ${nf(1).format(n / 1e6)} mi`;
  if (a >= 1e3) return `R$ ${nf(1).format(n / 1e3)} mil`;
  return `R$ ${nf(2).format(n)}`;
}

export function pct(v: unknown, digits = 2, signed = false): string {
  if (v === null || v === undefined || v === "") return "–";
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  const s = nf(digits).format(n);
  return `${signed && n > 0 ? "+" : ""}${s}%`;
}

export function toneOf(v: unknown): string {
  const n = Number(v);
  if (!Number.isFinite(n) || n === 0) return "";
  return n > 0 ? "text-up" : "text-down";
}

export function isoDate(d: Date): string {
  return d.toISOString().slice(0, 10);
}

export function monthsAgo(n: number, from = new Date()): string {
  const d = new Date(from);
  d.setMonth(d.getMonth() - n);
  return isoDate(d);
}
