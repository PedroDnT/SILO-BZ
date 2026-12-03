"use client";
// A yield curve: rate against maturity in years. lightweight-charts needs a
// time axis, so curves get this small SVG chart instead.
import { useMemo, useState } from "react";

export interface Curve {
  name: string;
  points: { years: number; rate: number }[];
}

const W = 1100;
const H = 340;
const PAD = { l: 44, r: 16, t: 12, b: 28 };
const COLORS = ["var(--line-1)", "var(--line-2)", "var(--line-3)"];

export function CurveChart({ curves, unit = "%" }: { curves: Curve[]; unit?: string }) {
  const [hover, setHover] = useState<{ c: number; i: number } | null>(null);
  const { xs, ys, x, y } = useMemo(() => {
    const all = curves.flatMap((c) => c.points);
    const xMax = Math.max(0.25, ...all.map((p) => p.years));
    const yMin = Math.min(...all.map((p) => p.rate));
    const yMax = Math.max(...all.map((p) => p.rate));
    const span = yMax - yMin || 1;
    const raw = span / 5;
    const mag = 10 ** Math.floor(Math.log10(raw));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((v) => v >= raw) ?? raw;
    const lo = Math.floor(yMin / step) * step;
    const hi = Math.ceil(yMax / step) * step;
    const x = (v: number) => PAD.l + (v / xMax) * (W - PAD.l - PAD.r);
    const y = (v: number) => PAD.t + (1 - (v - lo) / (hi - lo || 1)) * (H - PAD.t - PAD.b);
    const ys: number[] = [];
    for (let v = lo; v <= hi + step / 2; v += step) ys.push(Number(v.toFixed(4)));
    // Short curves (anonymous visitors see the short end) get month ticks.
    const xs =
      xMax <= 2
        ? [0, 0.25, 0.5, 0.75, 1, 1.5, 2].filter((v) => v <= xMax + 1e-9)
        : [0, 1, 2, 3, 5, 10, 15, 20, 30].filter((v) => v <= xMax + 1e-9);
    return { xs, ys, x, y };
  }, [curves]);

  if (curves.every((c) => c.points.length === 0)) return null;
  const hp = hover ? curves[hover.c]?.points[hover.i] : null;

  return (
    <figure>
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label="Yield curve by maturity">
        {ys.map((v) => (
          <g key={v}>
            <line x1={PAD.l} x2={W - PAD.r} y1={y(v)} y2={y(v)} stroke="var(--rule)" />
            <text x={PAD.l - 8} y={y(v) + 4} textAnchor="end" fontSize="11" fill="var(--ink-3)" fontFamily="var(--font-plex-mono)">
              {v.toLocaleString("pt-BR")}
            </text>
          </g>
        ))}
        {xs.map((v) => (
          <text key={v} x={x(v)} y={H - 8} textAnchor="middle" fontSize="11" fill="var(--ink-3)" fontFamily="var(--font-plex-mono)">
            {v === 0 ? "0" : v < 1 || !Number.isInteger(v) ? `${Math.round(v * 12)}m` : `${v}y`}
          </text>
        ))}
        {curves.map((c, ci) => (
          <g key={c.name}>
            <polyline
              fill="none"
              stroke={COLORS[ci % COLORS.length]}
              strokeWidth={ci === 0 ? 2.25 : 1.5}
              strokeDasharray={ci === 0 ? undefined : "4 3"}
              points={c.points.map((p) => `${x(p.years)},${y(p.rate)}`).join(" ")}
            />
            {c.points.map((p, i) => (
              <circle
                key={i}
                cx={x(p.years)}
                cy={y(p.rate)}
                r={hover && hover.c === ci && hover.i === i ? 4 : 8}
                fill={hover && hover.c === ci && hover.i === i ? COLORS[ci % COLORS.length] : "transparent"}
                onMouseEnter={() => setHover({ c: ci, i })}
                onMouseLeave={() => setHover(null)}
              />
            ))}
          </g>
        ))}
      </svg>
      <figcaption className="mt-1 flex flex-wrap gap-x-5 gap-y-1 font-mono text-[11px] text-ink-2">
        {curves.map((c, ci) => (
          <span key={c.name} className="flex items-center gap-1.5">
            <svg width="18" height="6" aria-hidden>
              <line x1="0" x2="18" y1="3" y2="3" stroke={COLORS[ci % COLORS.length]} strokeWidth="2" strokeDasharray={ci === 0 ? undefined : "4 3"} />
            </svg>
            {c.name}
          </span>
        ))}
        <span className="ml-auto text-ink-3" aria-live="polite">
          {hp ? `${hp.years.toLocaleString("pt-BR", { maximumFractionDigits: 2 })} years: ${hp.rate.toLocaleString("pt-BR", { maximumFractionDigits: 2 })}${unit}` : "Point at a vertex to read it"}
        </span>
      </figcaption>
    </figure>
  );
}
