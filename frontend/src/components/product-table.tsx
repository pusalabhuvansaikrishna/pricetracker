"use client";

import { ArrowDown, ArrowUp, Pause, Play } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api";
import { interval, money, relative } from "@/lib/format";
import type { Product } from "@/lib/types";
import { AvailabilityBadge, Badge, Button, cx, MarketplaceBadge, PriceChange, ProductImage, StatusDot } from "./ui";

export type SortKey = "created" | "title" | "price" | "change" | "last_checked";

export function ProductTable({ products, onChanged, sort, order, onSort, compact = false }: {
  products: Product[];
  onChanged?: () => void;
  sort?: SortKey;
  order?: "asc" | "desc";
  onSort?: (key: SortKey) => void;
  compact?: boolean;
}) {
  const [busy, setBusy] = useState<number | null>(null);

  async function toggle(p: Product) {
    const status = p.monitoring?.status;
    const action = status === "active" ? "pause" : status === "paused" ? "resume" : "start";
    setBusy(p.id);
    try {
      await api.post(`/products/${p.id}/monitor/${action}`);
      onChanged?.();
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[760px] text-sm">
        <thead className="border-b border-line">
          <tr>
            <Th sort={sort} order={order} onSort={onSort} k="title">Product</Th>
            <Th sort={sort} order={order} onSort={onSort} k="price" className="text-right">Lowest price</Th>
            {!compact && <Th className="text-right">Previous</Th>}
            <Th sort={sort} order={order} onSort={onSort} k="change">Change</Th>
            <Th>Monitoring</Th>
            <Th sort={sort} order={order} onSort={onSort} k="last_checked">Last checked</Th>
            {!compact && <Th><span className="sr-only">Actions</span></Th>}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {products.map((p) => (
            <tr key={p.id} className="group transition-colors hover:bg-surface-2/60">
              <td className="max-w-[380px] px-4 py-3">
                <Link href={`/products/${p.id}`} className="flex items-center gap-3">
                  <ProductImage src={p.image_url} alt="" size={compact ? 36 : 44} />
                  <div className="min-w-0">
                    <p className="truncate font-medium text-ink group-hover:underline group-hover:decoration-line-strong group-hover:underline-offset-4">{p.title}</p>
                    <div className="mt-0.5 flex items-center gap-2">
                      <MarketplaceBadge code={p.marketplace.code} name={p.store_name || p.marketplace.name} />
                      {p.target_reached && <Badge tone="down">Target reached</Badge>}
                      {p.offer_coverage === "featured_offer_only" && !compact && <Badge tone="warn">Featured offer only</Badge>}
                    </div>
                  </div>
                </Link>
              </td>
              <td className="tabular px-4 py-3 text-right">
                {p.summary.current_price ? (
                  <span className="font-medium">{money(p.summary.current_price)}</span>
                ) : (
                  <AvailabilityBadge value={p.summary.availability} />
                )}
                {p.summary.cheapest_variant && <p className="text-[11px] text-ink-3">Size {p.summary.cheapest_variant}</p>}
              </td>
              {!compact && <td className="tabular px-4 py-3 text-right text-ink-3">{money(p.summary.previous_price)}</td>}
              <td className="px-4 py-3">
                <PriceChange direction={p.summary.direction} amount={p.summary.price_change} pct={p.summary.percent_change} compact />
              </td>
              <td className="px-4 py-3">
                <StatusDot status={p.monitoring?.status} />
                {p.monitoring && <p className="text-[11px] text-ink-3">every {interval(p.monitoring.interval_seconds)}</p>}
              </td>
              <td className="px-4 py-3 text-xs text-ink-2">
                {relative(p.summary.last_checked_at)}
                {p.monitoring?.last_status && p.monitoring.last_status !== "success" && (
                  <p className="text-[11px] text-up">Last check {p.monitoring.last_status}</p>
                )}
              </td>
              {!compact && (
                <td className="px-4 py-3 text-right">
                  <Button size="sm" variant="ghost" disabled={busy === p.id} onClick={() => toggle(p)}
                    aria-label={p.monitoring?.status === "active" ? `Pause monitoring ${p.title}` : `Start monitoring ${p.title}`}>
                    {p.monitoring?.status === "active" ? <Pause className="size-3.5" /> : <Play className="size-3.5" />}
                    {p.monitoring?.status === "active" ? "Pause" : p.monitoring?.status === "paused" ? "Resume" : "Start"}
                  </Button>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Th({ k, children, className, sort, order, onSort }: {
  k?: SortKey; children: React.ReactNode; className?: string; sort?: SortKey; order?: "asc" | "desc"; onSort?: (k: SortKey) => void;
}) {
  return (
    <th scope="col" className={cx("px-4 py-2.5 text-left text-[11px] font-medium uppercase tracking-wider text-ink-3", className)}
      aria-sort={k && sort === k ? (order === "asc" ? "ascending" : "descending") : undefined}>
      {k && onSort ? (
        <button onClick={() => onSort(k)} className="inline-flex items-center gap-1 uppercase hover:text-ink-2">
          {children}
          {sort === k && (order === "asc" ? <ArrowUp className="size-3" aria-hidden /> : <ArrowDown className="size-3" aria-hidden />)}
        </button>
      ) : children}
    </th>
  );
}
