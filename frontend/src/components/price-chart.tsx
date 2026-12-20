"use client";

import { LineChart as LineIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { money, num } from "@/lib/format";
import type { History, HistorySeries, RangeKey } from "@/lib/types";
import { cx, EmptyState, Skeleton } from "./ui";

// Validated dark-surface categorical palette (fixed order; mirrors --color-series-* in globals.css)
const SERIES_COLORS = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"];
const MAX_SERIES = SERIES_COLORS.length;

const tickFmt: Record<RangeKey, Intl.DateTimeFormatOptions> = {
  "24h": { hour: "2-digit", minute: "2-digit" },
  "7d": { weekday: "short", hour: "2-digit" },
  "30d": { day: "numeric", month: "short" },
  "90d": { day: "numeric", month: "short" },
  all: { day: "numeric", month: "short", year: "2-digit" },
};

function compactInr(v: number) {
  if (v >= 100000) return `₹${(v / 100000).toFixed(v >= 1000000 ? 0 : 1)}L`;
  if (v >= 1000) return `₹${(v / 1000).toFixed(v >= 10000 ? 0 : 1)}k`;
  return `₹${Math.round(v)}`;
}

type Row = { t: number } & Record<string, number | null>;

export function PriceChart({ history, loading, range, emptyHint }: {
  history: History | null; loading: boolean; range: RangeKey; emptyHint?: string;
}) {
  const [hidden, setHidden] = useState<Set<string>>(new Set());

  const { rows, series, folded, totalPoints } = useMemo(() => {
    const all = (history?.series ?? []).filter((s) => s.points.length > 0);
    // Keep the series with the lowest latest price when there are more than the palette allows (never cycle colours).
    const latest = (s: HistorySeries) => {
      for (let i = s.points.length - 1; i >= 0; i--) { const n = num(s.points[i].price); if (n !== null) return n; }
      return Number.POSITIVE_INFINITY;
    };
    const shown = [...all].sort((a, b) => latest(a) - latest(b)).slice(0, MAX_SERIES)
      .sort((a, b) => a.key.localeCompare(b.key, undefined, { numeric: true })); // colour follows the entity, not its rank
    const byT = new Map<number, Row>();
    let total = 0;
    for (const s of shown) {
      for (const p of s.points) {
        const t = new Date(p.t).getTime();
        const row = byT.get(t) ?? ({ t } as Row);
        row[s.key] = num(p.price);
        byT.set(t, row);
        total++;
      }
    }
    return {
      rows: [...byT.values()].sort((a, b) => a.t - b.t),
      series: shown.map((s, i) => ({ ...s, color: SERIES_COLORS[i] })),
      folded: all.length - shown.length,
      totalPoints: total,
    };
  }, [history]);

  if (loading && !history) return <Skeleton className="h-72 w-full" />;
  if (!rows.length) {
    return (
      <EmptyState icon={<LineIcon className="size-6" />} title="No price history in this range">
        {emptyHint ?? "Observations appear here after each successful check. Try a longer range."}
      </EmptyState>
    );
  }

  const multi = series.length > 1;
  const span = rows[rows.length - 1].t - rows[0].t;
  const DAY = 86400000;
  const fmt = new Intl.DateTimeFormat(undefined,
    span <= 2 * DAY ? { hour: "2-digit", minute: "2-digit" } : span <= 10 * DAY ? { day: "numeric", month: "short", hour: "2-digit" } : tickFmt[range]);
  const full = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
  const showDots = rows.length <= 40;

  return (
    <div>
      {multi && (
        <div className="mb-3 flex flex-wrap gap-1.5" role="group" aria-label="Toggle series">
          {series.map((s) => {
            const off = hidden.has(s.key);
            return (
              <button key={s.key} aria-pressed={!off}
                onClick={() => setHidden((h) => { const n = new Set(h); if (n.has(s.key)) n.delete(s.key); else n.add(s.key); return n; })}
                className={cx("inline-flex max-w-[240px] items-center gap-1.5 rounded-md border px-2 py-1 text-xs transition-opacity",
                  off ? "border-line text-ink-3 opacity-60" : "border-line-strong bg-surface-2 text-ink-2")}>
                <span className="size-2 shrink-0 rounded-full" style={{ background: off ? "transparent" : s.color, border: `2px solid ${s.color}` }} aria-hidden />
                <span className="truncate">{s.label}</span>
              </button>
            );
          })}
        </div>
      )}
      <div className="h-72 w-full" role="img" aria-label={`Price history chart with ${series.length} series and ${totalPoints} observations. See the tables below for exact values.`}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={rows} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--color-line)" strokeDasharray="0" />
            <XAxis dataKey="t" type="number" scale="time" domain={["dataMin", "dataMax"]}
              tickFormatter={(t) => fmt.format(new Date(t))} tick={{ fill: "var(--color-ink-3)", fontSize: 11 }}
              axisLine={{ stroke: "var(--color-line)" }} tickLine={false} minTickGap={40} />
            <YAxis width={56} tickFormatter={compactInr} tick={{ fill: "var(--color-ink-3)", fontSize: 11 }}
              axisLine={false} tickLine={false} domain={["auto", "auto"]} allowDecimals={false} />
            <Tooltip
              cursor={{ stroke: "var(--color-line-strong)", strokeWidth: 1 }}
              isAnimationActive={false}
              content={({ active, payload, label }) => {
                if (!active || !payload?.length) return null;
                const row = payload[0].payload as Row;
                return (
                  <div className="min-w-[180px] rounded-lg border border-line-strong bg-surface-2/95 px-3 py-2 text-xs shadow-xl backdrop-blur">
                    <p className="mb-1.5 text-ink-3">{full.format(new Date(Number(label)))}</p>
                    <ul className="space-y-1">
                      {series.filter((s) => !hidden.has(s.key) && s.key in row).map((s) => (
                        <li key={s.key} className="flex items-center justify-between gap-4">
                          <span className="flex min-w-0 items-center gap-1.5 text-ink-2">
                            {multi && <span className="size-2 shrink-0 rounded-full" style={{ background: s.color }} aria-hidden />}
                            <span className="truncate">{s.label}</span>
                          </span>
                          <span className="tabular font-medium text-ink">{row[s.key] === null ? "Unavailable" : money(row[s.key])}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                );
              }}
            />
            {series.map((s) => (
              <Line key={s.key} dataKey={s.key} name={s.label} hide={hidden.has(s.key)} type="stepAfter"
                stroke={s.color} strokeWidth={2} connectNulls={false}
                dot={showDots ? { r: 2.5, fill: s.color, stroke: s.color } : false}
                activeDot={{ r: 4, stroke: "var(--color-surface)", strokeWidth: 2, fill: s.color }}
                isAnimationActive={false} />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
      <div className="mt-2 space-y-0.5 text-[11px] text-ink-3">
        {rows.length === 1 && <p>Only one observation so far — the line will appear after the next check.</p>}
        {folded > 0 && <p>{folded} more series not drawn (showing the {MAX_SERIES} cheapest). All offers are listed in the table below.</p>}
        {history?.downsample_note && <p>{history.downsample_note}</p>}
        <p>Gaps mean the offer had no purchasable price (e.g. out of stock). Failed checks are never plotted.</p>
      </div>
    </div>
  );
}
