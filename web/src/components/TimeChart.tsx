"use client";
// Time series chart over lightweight-charts. Colors come from the CSS tokens,
// so the chart follows light and dark mode.
import { AreaSeries, ColorType, createChart, LineSeries, type IChartApi, type UTCTimestamp } from "lightweight-charts";
import { useEffect, useRef } from "react";

export interface Series {
  name: string;
  points: { time: string; value: number }[];
}

function token(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function toTs(iso: string): UTCTimestamp {
  return (Date.parse(`${iso.slice(0, 10)}T00:00:00Z`) / 1000) as UTCTimestamp;
}

export function TimeChart({
  series,
  height = 320,
  area = false,
  valueFormat,
}: {
  series: Series[];
  height?: number;
  area?: boolean;
  valueFormat?: (v: number) => string;
}) {
  const box = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);

  useEffect(() => {
    if (!box.current) return;
    const colors = [token("--line-1"), token("--line-2"), token("--line-3")];
    const chart = createChart(box.current, {
      height,
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: "transparent" },
        textColor: token("--ink-3"),
        fontFamily: token("--font-plex-mono") || "monospace",
        fontSize: 11,
        attributionLogo: true,
      },
      grid: { vertLines: { visible: false }, horzLines: { color: token("--rule") } },
      rightPriceScale: { borderVisible: false },
      timeScale: { borderVisible: false },
      crosshair: { horzLine: { labelBackgroundColor: token("--ink-2") }, vertLine: { labelBackgroundColor: token("--ink-2") } },
      localization: valueFormat ? { priceFormatter: valueFormat } : undefined,
    });
    chartRef.current = chart;
    series.forEach((s, i) => {
      const color = colors[i % colors.length];
      const data = s.points
        .filter((p) => Number.isFinite(p.value))
        .map((p) => ({ time: toTs(p.time), value: p.value }))
        .sort((a, b) => a.time - b.time)
        // lightweight-charts refuses duplicate times; keep the last one.
        .filter((p, j, arr) => j === arr.length - 1 || arr[j + 1].time !== p.time);
      const line =
        area && i === 0
          ? chart.addSeries(AreaSeries, {
              lineColor: color,
              topColor: `color-mix(in srgb, ${color} 22%, transparent)`,
              bottomColor: "transparent",
              lineWidth: 2,
              title: series.length > 1 ? s.name : "",
            })
          : chart.addSeries(LineSeries, { color, lineWidth: 2, title: series.length > 1 ? s.name : "" });
      line.setData(data);
    });
    chart.timeScale().fitContent();
    return () => {
      chart.remove();
      chartRef.current = null;
    };
  }, [series, height, area, valueFormat]);

  return <div ref={box} style={{ height }} className="w-full" />;
}
