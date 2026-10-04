"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

import { niceTicks } from "@/lib/analytics";

export interface BarSeries {
  key: string;
  label: string;
  color: string;
}

export interface BarDatum {
  label: string; // x-axis label (date)
  values: Record<string, number>;
}

const HEIGHT = 200;
const PAD_TOP = 12;
const PAD_RIGHT = 8;
const PAD_BOTTOM = 24;
const GAP = 2; // surface gap between stacked segments
const RADIUS = 4; // rounded data end

function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(640);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(240, Math.floor(entry?.contentRect.width ?? 640))));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

/** Top-rounded rectangle path (4px data end), square at the baseline. */
function barPath(x: number, y: number, w: number, h: number, rounded: boolean): string {
  const r = rounded ? Math.min(RADIUS, w / 2, h) : 0;
  return (
    "M" + x + "," + (y + h) +
    "V" + (y + r) +
    (r ? "Q" + x + "," + y + " " + (x + r) + "," + y : "") +
    "H" + (x + w - r) +
    (r ? "Q" + (x + w) + "," + y + " " + (x + w) + "," + (y + r) : "") +
    "V" + (y + h) + "Z"
  );
}

/**
 * Stacked (or single-series) vertical bars with a hover tooltip per bar, a
 * legend for two or more series, recessive grid lines, and a table view.
 */
export function BarChart({
  data,
  series,
  formatValue,
  title,
  emptyText,
}: {
  data: BarDatum[];
  series: BarSeries[];
  formatValue: (value: number) => string;
  title: string;
  emptyText: string;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const totals = data.map((d) => series.reduce((sum, s) => sum + (d.values[s.key] ?? 0), 0));
  const max = Math.max(0, ...totals);
  const ticks = niceTicks(max);
  const top = ticks[ticks.length - 1] ?? 1;
  // Room for the widest axis label (about 6 px per character at 10 px).
  const PAD = {
    top: PAD_TOP,
    right: PAD_RIGHT,
    bottom: PAD_BOTTOM,
    left: 12 + 6 * Math.max(...ticks.map((t) => formatValue(t).length)),
  };
  const plotW = width - PAD.left - PAD.right;
  const plotH = HEIGHT - PAD.top - PAD.bottom;
  const band = plotW / Math.max(1, data.length);
  const barW = Math.max(2, Math.min(28, band * 0.62));
  const y = (v: number) => PAD.top + plotH - (v / top) * plotH;
  const labelEvery = Math.max(1, Math.ceil(data.length / Math.max(1, Math.floor(plotW / 56))));

  let tooltip: ReactNode = null;
  if (hover !== null && data[hover]) {
    const d = data[hover];
    const left = PAD.left + band * hover + band / 2;
    tooltip = (
      <div
        role="status"
        className="pointer-events-none absolute z-10 min-w-36 -translate-x-1/2 rounded-md border border-border bg-surface px-3 py-2 text-[12px] shadow-card"
        style={{ left: Math.min(Math.max(left, 80), width - 80), top: 0 }}
      >
        <div className="mb-1 font-medium text-text">{d.label}</div>
        {series.map((s) => (
          <div key={s.key} className="flex items-center justify-between gap-3 text-muted">
            <span className="flex items-center gap-1.5">
              <span aria-hidden className="inline-block size-2 rounded-[2px]" style={{ background: s.color }} />
              {s.label}
            </span>
            <span className="tabular-nums text-text">{formatValue(d.values[s.key] ?? 0)}</span>
          </div>
        ))}
      </div>
    );
  }

  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1">
        {series.length > 1
          ? series.map((s) => (
              <span key={s.key} className="flex items-center gap-1.5 text-[12px] text-muted">
                <span aria-hidden className="inline-block size-2.5 rounded-[2px]" style={{ background: s.color }} />
                {s.label}
              </span>
            ))
          : null}
        <button
          type="button"
          className="ml-auto text-[12px] text-muted underline-offset-2 hover:text-text hover:underline"
          aria-pressed={table}
          onClick={() => setTable((v) => !v)}
        >
          {table ? "Show chart" : "Show table"}
        </button>
      </div>
      {table ? (
        <div className="max-h-64 overflow-y-auto">
          <table className="w-full text-[12px]">
            <caption className="sr-only">{title}</caption>
            <thead>
              <tr className="text-left text-subtle">
                <th className="py-1 font-medium">Day</th>
                {series.map((s) => (
                  <th key={s.key} className="py-1 text-right font-medium">
                    {s.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.map((d) => (
                <tr key={d.label} className="border-t border-border">
                  <td className="py-1">{d.label}</td>
                  {series.map((s) => (
                    <td key={s.key} className="py-1 text-right tabular-nums">
                      {formatValue(d.values[s.key] ?? 0)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div ref={ref} className="relative" onMouseLeave={() => setHover(null)}>
          {tooltip}
          <svg width={width} height={HEIGHT} role="img" aria-label={title} className="block">
            {ticks.map((t) => (
              <g key={t}>
                <line
                  x1={PAD.left}
                  x2={width - PAD.right}
                  y1={y(t)}
                  y2={y(t)}
                  stroke="var(--border)"
                  strokeWidth={1}
                  strokeDasharray={t === 0 ? undefined : "2 3"}
                />
                <text x={PAD.left - 6} y={y(t)} dy="0.32em" textAnchor="end" className="fill-subtle text-[10px]">
                  {formatValue(t)}
                </text>
              </g>
            ))}
            {data.map((d, i) => {
              const x = PAD.left + band * i + (band - barW) / 2;
              let base = y(0);
              const present = series.filter((s) => (d.values[s.key] ?? 0) > 0);
              return (
                <g key={d.label} opacity={hover === null || hover === i ? 1 : 0.55}>
                  {present.map((s, index) => {
                    const value = d.values[s.key] ?? 0;
                    const h = Math.max(1, y(0) - y(value) - (index > 0 ? GAP : 0));
                    const top = base - h - (index > 0 ? GAP : 0);
                    const path = barPath(x, top, barW, h, index === present.length - 1);
                    base = top;
                    return <path key={s.key} d={path} fill={s.color} />;
                  })}
                  {i % labelEvery === 0 ? (
                    <text x={x + barW / 2} y={HEIGHT - 6} textAnchor="middle" className="fill-subtle text-[10px]">
                      {d.label}
                    </text>
                  ) : null}
                  <rect
                    x={PAD.left + band * i}
                    y={PAD.top}
                    width={band}
                    height={plotH}
                    fill="transparent"
                    onMouseEnter={() => setHover(i)}
                    onFocus={() => setHover(i)}
                    onBlur={() => setHover(null)}
                    tabIndex={0}
                    aria-label={d.label + ": " + series.map((s) => s.label + " " + formatValue(d.values[s.key] ?? 0)).join(", ")}
                  />
                </g>
              );
            })}
          </svg>
          {max === 0 ? (
            <p className="absolute inset-0 grid place-items-center text-[13px] text-muted">{emptyText}</p>
          ) : null}
        </div>
      )}
    </div>
  );
}
