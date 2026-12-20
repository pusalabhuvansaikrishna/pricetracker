"use client";

import { ArrowDown, ArrowUp, Bell, Crown, ExternalLink, Loader2, Mail, Pause, Play, RefreshCw, Send, Square, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { api, ApiError } from "@/lib/api";
import {
  availabilityLabel, dateTime, FREQUENCY_LABEL, fulfilmentLabel, humanize, interval, INTERVAL_OPTIONS, money, num,
  parseEmails, percent, relative,
} from "@/lib/format";
import type { Alert, AlertFrequency, AlertType, Execution, Monitoring, Observation, OfferRow, Product, VariantRow } from "@/lib/types";
import { AvailabilityBadge, Badge, Button, cx, EmptyState, ErrorNote, PriceChange, StatusDot } from "./ui";

/* ----------------------------------------------------------------- seller comparison */
type OfferSort = "price_asc" | "price_desc" | "seller" | "availability";

export function OffersTable({ offers, coverage, eligibilityNote }: { offers: OfferRow[]; coverage: string; eligibilityNote: string }) {
  const [sort, setSort] = useState<OfferSort>("price_asc");
  const [showUnlisted, setShowUnlisted] = useState(false);

  const cheapestId = useMemo(() => {
    const eligible = offers.filter((o) => o.is_eligible && o.effective_price !== null);
    return eligible.sort((a, b) => num(a.effective_price)! - num(b.effective_price)!)[0]?.id;
  }, [offers]);

  const rows = useMemo(() => {
    const r = offers.filter((o) => showUnlisted || o.is_listed);
    const price = (o: OfferRow) => num(o.effective_price) ?? Number.POSITIVE_INFINITY;
    const availRank = (o: OfferRow) => (o.is_eligible ? 0 : o.availability === "in_stock" ? 1 : o.availability === "unknown" ? 2 : 3);
    return [...r].sort((a, b) => {
      if (sort === "price_asc") return price(a) - price(b);
      if (sort === "price_desc") return (num(b.effective_price) ?? -1) - (num(a.effective_price) ?? -1);
      if (sort === "seller") return (a.seller_name ?? "").localeCompare(b.seller_name ?? "");
      return availRank(a) - availRank(b) || price(a) - price(b);
    });
  }, [offers, sort, showUnlisted]);

  const unlisted = offers.filter((o) => !o.is_listed).length;
  if (!offers.length) return <EmptyState title="No offers recorded yet" />;

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3">
        <div className="flex flex-wrap items-center gap-1" role="group" aria-label="Sort offers">
          <span className="mr-1 text-xs text-ink-3">Sort</span>
          <SortBtn current={sort} onSort={setSort} k="price_asc">Lowest price</SortBtn>
          <SortBtn current={sort} onSort={setSort} k="price_desc">Highest price</SortBtn>
          <SortBtn current={sort} onSort={setSort} k="seller">Seller</SortBtn>
          <SortBtn current={sort} onSort={setSort} k="availability">Availability</SortBtn>
        </div>
        {unlisted > 0 && (
          <label className="flex items-center gap-2 text-xs text-ink-3">
            <input type="checkbox" checked={showUnlisted} onChange={(e) => setShowUnlisted(e.target.checked)} className="accent-[#338ced]" />
            Show {unlisted} offer(s) no longer listed (history kept)
          </label>
        )}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[900px] text-sm">
          <thead className="border-y border-line text-[11px] uppercase tracking-wider text-ink-3">
            <tr>
              <th scope="col" className="px-5 py-2 text-left font-medium">Seller</th>
              <th scope="col" className="px-3 py-2 text-right font-medium">Price</th>
              <th scope="col" className="px-3 py-2 text-right font-medium">Delivery</th>
              <th scope="col" className="px-3 py-2 text-right font-medium">Effective total</th>
              <th scope="col" className="px-3 py-2 text-left font-medium">Change</th>
              <th scope="col" className="px-3 py-2 text-left font-medium">Availability</th>
              <th scope="col" className="px-3 py-2 text-left font-medium">Fulfilment</th>
              <th scope="col" className="px-3 py-2 text-right font-medium">Min / Max seen</th>
              <th scope="col" className="px-5 py-2 text-left font-medium">Last checked</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {rows.map((o) => {
              const cheapest = o.id === cheapestId;
              return (
                <tr key={o.id} className={cx(cheapest && "bg-down-bg/60", !o.is_listed && "opacity-60")}>
                  <td className="px-5 py-3">
                    <div className="flex items-center gap-2">
                      <span className="max-w-[220px] truncate font-medium">{o.seller_name ?? o.seller_external_id ?? "Unknown seller"}</span>
                      {cheapest && <Badge tone="down"><Crown className="size-3" aria-hidden />Cheapest</Badge>}
                      {o.is_featured && <Badge tone="info">Buy Box</Badge>}
                    </div>
                    <div className="mt-0.5 flex gap-2 text-[11px] text-ink-3">
                      {o.variant_label && <span>Size {o.variant_label}</span>}
                      {o.condition && o.condition !== "new" && <span className="text-warn">{humanize(o.condition)} · excluded</span>}
                      {o.offer_url && (
                        <a href={o.offer_url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 hover:text-ink-2">
                          Offer <ExternalLink className="size-3" aria-hidden />
                        </a>
                      )}
                    </div>
                  </td>
                  <td className="tabular px-3 py-3 text-right">{money(o.price)}</td>
                  <td className="tabular px-3 py-3 text-right text-ink-2">
                    {o.delivery_known ? (num(o.delivery_charge) === 0 ? "Free" : money(o.delivery_charge)) : <span className="text-ink-3" title="The data source did not report delivery charges">Unknown</span>}
                  </td>
                  <td className={cx("tabular px-3 py-3 text-right font-medium", cheapest && "text-down")}>
                    {money(o.effective_price)}{!o.delivery_known && o.effective_price && <span className="text-ink-3">*</span>}
                  </td>
                  <td className="px-3 py-3">
                    {o.previous_price ? (
                      <PriceChange direction={num(o.price_change)! < 0 ? "down" : num(o.price_change)! > 0 ? "up" : "unchanged"}
                        amount={o.price_change} pct={o.percent_change} compact />
                    ) : <span className="text-xs text-ink-3">—</span>}
                  </td>
                  <td className="px-3 py-3"><AvailabilityBadge value={o.availability} /></td>
                  <td className="px-3 py-3 text-xs text-ink-2">{fulfilmentLabel(o.fulfilment)}</td>
                  <td className="tabular px-3 py-3 text-right text-xs">
                    <span className="text-down">{money(o.historical_min)}</span>
                    <span className="text-ink-3"> / </span>
                    <span className="text-up">{money(o.historical_max)}</span>
                    <p className="text-[11px] text-ink-3">{o.observation_count} obs.</p>
                  </td>
                  <td className="px-5 py-3 text-xs text-ink-2" title={o.last_checked_at ? dateTime(o.last_checked_at) : undefined}>
                    {relative(o.last_checked_at)}
                    {o.source_updated_at && o.source_updated_at !== o.last_checked_at && (
                      <p className="text-[11px] text-ink-3">source: {relative(o.source_updated_at)}</p>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="px-5 py-3 text-[11px] text-ink-3">
        {eligibilityNote} {offers.some((o) => !o.delivery_known) && "* Delivery unknown; total excludes delivery."}
        {coverage === "featured_offer_only" && " Only the featured offer is visible from this data source; other sellers are not tracked."}
      </p>
    </div>
  );
}

function SortBtn({ k, current, onSort, children }: { k: OfferSort; current: OfferSort; onSort: (k: OfferSort) => void; children: React.ReactNode }) {
  return (
    <button onClick={() => onSort(k)} aria-pressed={current === k}
      className={cx("rounded-md px-2 py-1 text-xs", current === k ? "bg-surface-3 text-ink" : "text-ink-3 hover:text-ink-2")}>{children}</button>
  );
}

/* ----------------------------------------------------------------- variants */
export function VariantsPanel({ variants, offers, selected, onSelect }: {
  variants: VariantRow[]; offers: OfferRow[]; selected: number | null; onSelect: (id: number | null) => void;
}) {
  const current = variants.find((v) => v.id === selected) ?? null;
  const sellers = current ? offers.filter((o) => o.variant_id === current.id) : [];
  return (
    <div className="p-5">
      <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="Select size">
        {variants.map((v) => {
          const active = v.id === selected;
          return (
            <button key={v.id} role="radio" aria-checked={active} onClick={() => onSelect(active ? null : v.id)}
              className={cx("min-w-14 rounded-lg border px-3 py-2 text-left transition-colors",
                active ? "border-[#338ced] bg-[rgb(51_140_237/0.1)]" : "border-line bg-surface-2 hover:border-line-strong",
                !v.is_listed && "opacity-50")}>
              <span className={cx("block text-sm font-medium", v.availability !== "in_stock" && "text-ink-3 line-through")}>{v.label}</span>
              <span className="tabular block text-[11px] text-ink-3">{v.current_price ? money(v.current_price) : availabilityLabel(v.is_listed ? v.availability : "not_listed")}</span>
            </button>
          );
        })}
      </div>

      {current ? (
        <div className="mt-5 animate-fade-in">
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <Metric label={`Size ${current.label} — lowest now`} value={money(current.current_price, availabilityLabel(current.availability))} />
            <Metric label="Highest / average now" value={`${money(current.current_highest)} / ${money(current.current_average)}`} sub={`${current.eligible_offers} eligible seller(s)`} />
            <Metric label="All-time low" value={money(current.historical_min)} tone="down" />
            <Metric label="All-time high" value={money(current.historical_max)} tone="up" sub={`avg ${money(current.historical_avg)} · ${current.observation_count} obs.`} />
          </div>
          {current.previous_price && (
            <p className="mt-3 text-xs text-ink-2">
              vs previous observation ({money(current.previous_price)}):{" "}
              <PriceChange direction={num(current.price_change)! < 0 ? "down" : num(current.price_change)! > 0 ? "up" : "unchanged"}
                amount={current.price_change} pct={current.percent_change} />
            </p>
          )}
          {sellers.length > 0 && (
            <table className="mt-4 w-full text-sm">
              <caption className="mb-2 text-left text-xs text-ink-3">Sellers offering size {current.label}</caption>
              <tbody className="divide-y divide-line border-y border-line">
                {sellers.map((s) => (
                  <tr key={s.id}>
                    <td className="py-2 pr-3">{s.seller_name ?? "Unknown seller"} {s.is_featured && <Badge tone="info">Default</Badge>}</td>
                    <td className="tabular py-2 pr-3 text-right">{money(s.price)}</td>
                    <td className="tabular py-2 pr-3 text-right text-ink-3 line-through">{s.mrp !== s.price ? money(s.mrp) : ""}</td>
                    <td className="py-2 text-right"><AvailabilityBadge value={s.availability} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      ) : (
        <p className="mt-4 text-xs text-ink-3">Select a size to see its own price, sellers and history. Prices of different sizes are never combined.</p>
      )}
    </div>
  );
}

function Metric({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: "down" | "up" }) {
  return (
    <div>
      <p className="text-[11px] text-ink-3">{label}</p>
      <p className={cx("tabular mt-0.5 text-lg font-semibold tracking-tight", tone === "down" && "text-down", tone === "up" && "text-up")}>{value}</p>
      {sub && <p className="text-[11px] text-ink-3">{sub}</p>}
    </div>
  );
}

/* ----------------------------------------------------------------- monitoring */
export function MonitoringPanel({ product, offers, variants, onChange }: {
  product: Product; offers: OfferRow[]; variants: VariantRow[]; onChange: () => void;
}) {
  const m = product.monitoring;
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checkResult, setCheckResult] = useState<string | null>(null);

  async function run(label: string, fn: () => Promise<unknown>) {
    setBusy(label);
    setError(null);
    try {
      await fn();
      onChange();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  const action = (a: "start" | "pause" | "resume" | "stop") => run(a, () => api.post<Monitoring>(`/products/${product.id}/monitor/${a}`));
  const sellers = Array.from(new Map(offers.filter((o) => o.seller_id).map((o) => [o.seller_id!, o.seller_name ?? o.seller_external_id ?? "Seller"])).entries());

  return (
    <div className="space-y-4 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <StatusDot status={m?.status} />
          {m?.is_running && <Badge tone="info"><Loader2 className="size-3 animate-spin" aria-hidden />Checking</Badge>}
        </div>
        <div className="flex flex-wrap gap-1.5">
          {m?.status === "active" && <Button size="sm" onClick={() => action("pause")} disabled={!!busy}><Pause className="size-3.5" aria-hidden />Pause</Button>}
          {m?.status === "paused" && <Button size="sm" onClick={() => action("resume")} disabled={!!busy}><Play className="size-3.5" aria-hidden />Resume</Button>}
          {(m?.status === "stopped" || !m) && <Button size="sm" onClick={() => action("start")} disabled={!!busy}><Play className="size-3.5" aria-hidden />Start</Button>}
          {m && m.status !== "stopped" && <Button size="sm" variant="ghost" onClick={() => action("stop")} disabled={!!busy}><Square className="size-3.5" aria-hidden />Stop</Button>}
          <Button size="sm" variant="ghost" disabled={!!busy || m?.is_running} onClick={() => run("check", async () => {
            const r = await api.post<{ status: string; error_message: string | null }>(`/products/${product.id}/check`);
            setCheckResult(r.status === "success" ? "Check succeeded" : `Check ${r.status}: ${r.error_message ?? ""}`);
          })}>
            <RefreshCw className={cx("size-3.5", busy === "check" && "animate-spin")} aria-hidden />Check now
          </Button>
        </div>
      </div>

      {m && (
        <>
          <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-xs">
            <Row label="Last successful check" value={relative(m.last_success_at)} title={dateTime(m.last_success_at)} />
            <Row label="Next scheduled check" value={m.status === "active" ? relative(m.next_run_at) : "—"} title={dateTime(m.next_run_at)} />
            <Row label="Last execution" value={m.last_status ? humanize(m.last_status) : "—"} tone={m.last_status === "failed" ? "up" : undefined} />
            <Row label="Successful observations" value={`${m.success_count}`} sub={m.failure_count ? `${m.failure_count} failed` : undefined} />
          </dl>
          {m.last_error && m.last_status !== "success" && (
            <ErrorNote>
              <span className="font-medium">Last check failed.</span> {m.last_error}
              {m.consecutive_failures > 1 && <span className="block text-xs opacity-80">{m.consecutive_failures} consecutive failures — retries back off automatically.</span>}
            </ErrorNote>
          )}

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="text-xs text-ink-2">
              Check interval
              <select value={m.interval_seconds} disabled={!!busy}
                onChange={(e) => run("interval", () => api.patch(`/products/${product.id}/monitor/config`, { interval_seconds: Number(e.target.value) }))}
                className="mt-1 h-9 w-full rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-ink">
                {[...new Set([...INTERVAL_OPTIONS, m.interval_seconds])].sort((a, b) => a - b).map((s) => <option key={s} value={s}>Every {interval(s)}</option>)}
              </select>
            </label>
            <label className="text-xs text-ink-2">
              Headline price tracks
              <select
                value={m.tracking_target === "seller" ? `seller:${m.target_seller_id}` : m.tracking_target === "variant" ? `variant:${m.target_variant_id}` : m.tracking_target}
                disabled={!!busy}
                onChange={(e) => {
                  const [target, id] = e.target.value.split(":");
                  run("target", () => api.patch(`/products/${product.id}/monitor/config`, {
                    tracking_target: target,
                    target_seller_id: target === "seller" ? Number(id) : null,
                    target_variant_id: target === "variant" ? Number(id) : null,
                  }));
                }}
                className="mt-1 h-9 w-full rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-ink">
                <option value="cheapest">Cheapest eligible offer</option>
                {product.marketplace.code === "amazon_in" && <option value="featured">Featured (Buy Box) offer</option>}
                {sellers.length > 0 && <optgroup label="A specific seller">{sellers.map(([id, name]) => <option key={id} value={`seller:${id}`}>{name}</option>)}</optgroup>}
                {variants.length > 0 && <optgroup label="A specific size">{variants.map((v) => <option key={v.id} value={`variant:${v.id}`}>Size {v.label}</option>)}</optgroup>}
              </select>
            </label>
          </div>
          <p className="text-[11px] text-ink-3">
            Minimum interval is {interval(m.min_interval_seconds)}. Monitoring runs on the server whether or not this page is open.
            A short interval does not make the data source refresh faster — compare the source time on each offer.
          </p>
        </>
      )}
      {checkResult && <p className="text-xs text-ink-2" role="status">{checkResult}</p>}
      {error && <ErrorNote>{error}</ErrorNote>}
    </div>
  );
}

function Row({ label, value, sub, title, tone }: { label: string; value: string; sub?: string; title?: string; tone?: "up" }) {
  return (
    <div>
      <dt className="text-ink-3">{label}</dt>
      <dd className={cx("mt-0.5 text-sm", tone === "up" ? "text-up" : "text-ink")} title={title}>{value}{sub && <span className="ml-1 text-xs text-ink-3">({sub})</span>}</dd>
    </div>
  );
}

/* ----------------------------------------------------------------- alerts */
const ALERT_LABEL: Record<AlertType, string> = {
  target_price: "Price falls to or below",
  percent_drop: "Price drops by",
  back_in_stock: "Back in stock",
  out_of_stock: "Goes out of stock",
  cheapest_seller_change: "Cheapest seller changes",
  seller_unavailable: "Seller's offer becomes unavailable",
  seller_available: "Seller's offer becomes available again",
};

export function AlertsPanel({ product, alerts, offers, variants, onChange }: {
  product: Product; alerts: Alert[]; offers: OfferRow[]; variants: VariantRow[]; onChange: () => void;
}) {
  const [type, setType] = useState<AlertType>("target_price");
  const [scope, setScope] = useState<string>("cheapest");
  const [value, setValue] = useState("");
  const [sellerId, setSellerId] = useState<string>("");
  const [frequency, setFrequency] = useState<AlertFrequency>("once");
  const [stockTarget, setStockTarget] = useState<"product" | "sizes">("product");
  const [sizeIds, setSizeIds] = useState<number[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const sellers = Array.from(new Map(offers.filter((o) => o.seller_id).map((o) => [o.seller_id!, o.seller_name ?? o.seller_external_id ?? "Seller"])).entries());
  const sellerAlert = type === "seller_available" || type === "seller_unavailable";
  const priceAlert = type === "target_price" || type === "percent_drop";
  const stockAlert = type === "back_in_stock" || type === "out_of_stock";
  const bySizes = stockAlert && stockTarget === "sizes" && variants.length > 0;
  const toggleSize = (id: number) => setSizeIds((ids) => ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    const [s, id] = scope.split(":");
    if (stockAlert) {
      if (bySizes && sizeIds.length === 0) {
        setError("Choose at least one size.");
        setSaving(false);
        return;
      }
      // One alert per size, so each size is tracked (and emailed) on its own.
      const targets: (number | null)[] = bySizes ? sizeIds : [null];
      const failed: string[] = [];
      for (const vid of targets) {
        try {
          await api.post(`/products/${product.id}/alerts`, {
            alert_type: type, scope: vid ? "variant" : "cheapest", variant_id: vid, frequency,
          });
        } catch (err) {
          const label = variants.find((v) => v.id === vid)?.label;
          failed.push(`${label ? `Size ${label}: ` : ""}${err instanceof ApiError ? err.message : String(err)}`);
        }
      }
      if (failed.length) setError(failed.join(" · "));
      setSizeIds([]);
      setSaving(false);
      onChange();
      return;
    }
    try {
      await api.post(`/products/${product.id}/alerts`, {
        alert_type: type,
        scope: sellerAlert ? "seller" : priceAlert ? s : "cheapest",
        seller_id: sellerAlert ? Number(sellerId) || null : s === "seller" ? Number(id) : null,
        variant_id: priceAlert && s === "variant" ? Number(id) : null,
        target_price: type === "target_price" ? value : null,
        drop_percent: type === "percent_drop" ? value : null,
        frequency: type === "cheapest_seller_change" ? "once" : frequency,
      });
      setValue("");
      onChange();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  async function toggle(a: Alert) { await api.patch(`/alerts/${a.id}`, { is_enabled: !a.is_enabled }); onChange(); }
  async function remove(a: Alert) { await api.del(`/alerts/${a.id}`); onChange(); }
  async function changeFrequency(a: Alert, f: AlertFrequency) {
    setError(null);
    try { await api.patch(`/alerts/${a.id}`, { frequency: f }); onChange(); }
    catch (err) { setError(err instanceof ApiError ? err.message : String(err)); }
  }

  return (
    <div className="p-5">
      <RecipientsEditor product={product} onChange={onChange} />
      {alerts.length ? (
        <ul className="mb-5 divide-y divide-line rounded-lg border border-line">
          {alerts.map((a) => (
            <li key={a.id} className="flex items-center gap-3 px-3 py-2.5">
              <Bell className={cx("size-4 shrink-0", a.is_enabled ? "text-ink-2" : "text-ink-3")} aria-hidden />
              <div className="min-w-0 flex-1 text-sm">
                <p className={cx(!a.is_enabled && "text-ink-3 line-through")}>
                  {ALERT_LABEL[a.alert_type]}{" "}
                  {a.alert_type === "target_price" && <span className="tabular font-medium">{money(a.target_price)}</span>}
                  {a.alert_type === "percent_drop" && <span className="tabular font-medium">{percent(a.drop_percent, false)}</span>}
                </p>
                <p className="text-[11px] text-ink-3">
                  {a.seller_name ? `Seller: ${a.seller_name}` : a.variant_label ? `Size ${a.variant_label}`
                    : a.alert_type === "back_in_stock" || a.alert_type === "out_of_stock"
                      ? (variants.length ? "Whole product (any size)" : "Product")
                      : humanize(a.scope) + " price"}
                  {(a.alert_type === "back_in_stock" || a.alert_type === "out_of_stock") && typeof a.state?.available === "boolean" &&
                    ` · now ${a.state.available ? "in stock" : "out of stock"}`}
                  {" · "}fired {a.trigger_count}×{a.last_triggered_at && `, last ${relative(a.last_triggered_at)}`}
                  {a.alert_type === "target_price" && a.state?.armed === false && (a.frequency === "once"
                    ? " · condition met (waiting for price to rise above target before re-arming)"
                    : " · condition met (reminders continue while it stays at or below target)")}
                  {a.last_notified_at && a.frequency !== "once" && ` · last email ${relative(a.last_notified_at)}`}
                </p>
              </div>
              {a.alert_type === "cheapest_seller_change" ? (
                <span className="text-[11px] text-ink-3" title="A seller change is a one-off event, so it is emailed once.">Once</span>
              ) : (
                <select aria-label="Alert frequency" value={a.frequency} onChange={(e) => changeFrequency(a, e.target.value as AlertFrequency)}
                  className="h-7 rounded-md border border-line-strong bg-surface-2 px-1.5 text-xs text-ink">
                  {Object.entries(FREQUENCY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              )}
              <Button size="sm" variant="ghost" onClick={() => toggle(a)}>{a.is_enabled ? "Disable" : "Enable"}</Button>
              <Button size="sm" variant="ghost" onClick={() => remove(a)} aria-label="Delete alert"><Trash2 className="size-3.5" /></Button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mb-4 text-xs text-ink-3">No alerts yet. An alert emails you when its condition becomes true; choose “every hour” or “every day” to keep getting reminders while it stays true.</p>
      )}

      <form onSubmit={create} className="grid gap-3 sm:grid-cols-2 sm:items-end">
        <label className="text-xs text-ink-2">Notify me when
          <select value={type} onChange={(e) => setType(e.target.value as AlertType)} className="mt-1 h-9 w-full rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-ink">
            {Object.entries(ALERT_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        {priceAlert && (
          <label className="text-xs text-ink-2">{type === "target_price" ? "Target (₹)" : "Drop (%)"}
            <input required inputMode="decimal" value={value} onChange={(e) => setValue(e.target.value)} placeholder={type === "target_price" ? "e.g. 999" : "e.g. 10"}
              className="tabular mt-1 h-9 w-full rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-ink" />
          </label>
        )}
        {priceAlert && (
          <label className="text-xs text-ink-2">Price of
            <select value={scope} onChange={(e) => setScope(e.target.value)} className="mt-1 h-9 w-full rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-ink">
              <option value="cheapest">Cheapest eligible offer</option>
              {product.marketplace.code === "amazon_in" && <option value="featured">Featured offer</option>}
              {sellers.map(([id, n]) => <option key={id} value={`seller:${id}`}>Seller: {n}</option>)}
              {variants.map((v) => <option key={v.id} value={`variant:${v.id}`}>Size {v.label}</option>)}
            </select>
          </label>
        )}
        {sellerAlert && (
          <label className="text-xs text-ink-2">Seller
            <select required value={sellerId} onChange={(e) => setSellerId(e.target.value)} className="mt-1 h-9 w-full rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-ink">
              <option value="">Choose a seller…</option>
              {sellers.map(([id, n]) => <option key={id} value={id}>{n}</option>)}
            </select>
          </label>
        )}

        {stockAlert && (
          <label className="text-xs text-ink-2">For
            <select value={variants.length ? stockTarget : "product"} disabled={!variants.length}
              onChange={(e) => setStockTarget(e.target.value as "product" | "sizes")}
              className="mt-1 h-9 w-full rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-ink disabled:opacity-60">
              <option value="product">{variants.length ? "Whole product (any size)" : "This product"}</option>
              {variants.length > 0 && <option value="sizes">Specific sizes…</option>}
            </select>
          </label>
        )}
        <label className="text-xs text-ink-2">Email
          <select value={type === "cheapest_seller_change" ? "once" : frequency} disabled={type === "cheapest_seller_change"}
            onChange={(e) => setFrequency(e.target.value as AlertFrequency)}
            className="mt-1 h-9 w-full rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-ink disabled:opacity-60">
            {Object.entries(FREQUENCY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        {bySizes && (
          <fieldset className="sm:col-span-2">
            <legend className="mb-1.5 text-xs text-ink-2">
              Sizes — {type === "back_in_stock" ? "pick the ones you want; sold-out sizes are struck through" : "pick the sizes to watch"}
            </legend>
            <div className="flex flex-wrap gap-1.5">
              {variants.map((v) => {
                const on = sizeIds.includes(v.id);
                const out = v.is_available === false;
                return (
                  <button key={v.id} type="button" onClick={() => toggleSize(v.id)} aria-pressed={on}
                    title={v.is_available === null ? "Availability unknown" : out ? "Out of stock now" : "In stock now"}
                    className={cx("tabular rounded-md border px-2.5 py-1 text-xs transition-colors",
                      on ? "border-[#338ced] bg-[rgb(51_140_237/0.15)] text-ink" : "border-line-strong bg-surface-2 text-ink-2 hover:text-ink")}>
                    <span className={cx(out && "line-through decoration-ink-3")}>{v.label}</span>
                    <span className={cx("ml-1.5 text-[10px]", out ? "text-up" : "text-down")}>{v.is_available === null ? "?" : out ? "out" : "in"}</span>
                  </button>
                );
              })}
            </div>
          </fieldset>
        )}
        <Button type="submit" variant="primary" disabled={saving} className="sm:col-span-2 sm:justify-self-end">
          {bySizes && sizeIds.length > 1 ? `Add ${sizeIds.length} alerts` : "Add alert"}
        </Button>
      </form>
      {stockAlert && (
        <p className="mt-2 text-[11px] text-ink-3">
          {type === "back_in_stock"
            ? "Emails you when the size (or, for the whole product, any size) can be bought again. If it is in stock now, you are alerted after it sells out and comes back."
            : "Emails you when the size (or, for the whole product, every size) sells out."}
          {product.offer_coverage === "featured_offer_only" && " Amazon without Keepa reports stock only for the featured offer."}
        </p>
      )}
      {frequency !== "once" && type !== "cheapest_seller_change" && (
        <p className="mt-2 text-[11px] text-ink-3">
          Reminders are sent on monitoring checks, so they can arrive no more often than the check interval
          {product.monitoring ? ` (currently ${interval(product.monitoring.interval_seconds)})` : ""}. They stop as soon as the condition is no longer true.
        </p>
      )}
      {sellerAlert && product.offer_coverage === "featured_offer_only" && (
        <p className="mt-2 text-[11px] text-warn">With featured-offer-only data, a seller losing the Buy Box is not treated as unavailable, so these alerts fire only on reported stock changes.</p>
      )}
      {error && <div className="mt-3"><ErrorNote>{error}</ErrorNote></div>}
    </div>
  );
}

function RecipientsEditor({ product, onChange }: { product: Product; onChange: () => void }) {
  const saved = product.alert_emails ?? [];
  const [text, setText] = useState(saved.join(", "));
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState<"save" | "test" | null>(null);
  const [msg, setMsg] = useState<{ tone: "ok" | "err"; text: string } | null>(null);
  const parsed = parseEmails(text);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (parsed.invalid.length) return;
    setBusy("save"); setMsg(null);
    try {
      await api.patch(`/products/${product.id}`, { alert_emails: parsed.emails });
      setEditing(false);
      onChange();
    } catch (err) {
      setMsg({ tone: "err", text: err instanceof ApiError ? err.message : String(err) });
    } finally { setBusy(null); }
  }

  async function test() {
    setBusy("test"); setMsg(null);
    try {
      const r = await api.post<{ recipients: string[] }>(`/products/${product.id}/test-email`, {});
      setMsg({ tone: "ok", text: `Test email sent to ${r.recipients.join(", ")}.` });
    } catch (err) {
      setMsg({ tone: "err", text: err instanceof ApiError ? err.message : String(err) });
    } finally { setBusy(null); }
  }

  return (
    <div className="mb-5 rounded-lg border border-line bg-surface-2/40 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 text-sm">
          <p className="flex items-center gap-1.5 text-xs font-medium text-ink-2"><Mail className="size-3.5 text-ink-3" aria-hidden /> Alert emails for this product</p>
          {!editing && (
            <p className="mt-1 break-words text-sm">
              {saved.length ? saved.join(", ") : <span className="text-ink-3">Default recipients (from Settings)</span>}
            </p>
          )}
        </div>
        {!editing && (
          <div className="flex gap-1.5">
            <Button size="sm" variant="ghost" onClick={() => { setText(saved.join(", ")); setEditing(true); setMsg(null); }}>Edit</Button>
            <Button size="sm" variant="ghost" onClick={test} disabled={busy !== null}>
              {busy === "test" ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <Send className="size-3.5" aria-hidden />} Send test
            </Button>
          </div>
        )}
      </div>
      {editing && (
        <form onSubmit={save} className="mt-2 flex flex-col gap-2 sm:flex-row sm:items-start">
          <div className="flex-1">
            <label htmlFor={`emails-${product.id}`} className="sr-only">Alert email addresses</label>
            <input id={`emails-${product.id}`} value={text} onChange={(e) => setText(e.target.value)} autoFocus
              placeholder="you@example.com, family@example.com" spellCheck={false} autoComplete="off"
              className="h-9 w-full rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-ink placeholder:text-ink-3" />
            <p className={cx("mt-1 text-[11px]", parsed.invalid.length ? "text-warn" : "text-ink-3")}>
              {parsed.invalid.length ? `Not a valid address: ${parsed.invalid.join(", ")}` : "Comma-separated, up to 10. Leave empty to use the default."}
            </p>
          </div>
          <div className="flex gap-1.5">
            <Button type="submit" size="sm" variant="primary" disabled={busy !== null || parsed.invalid.length > 0}>Save</Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => { setEditing(false); setMsg(null); }}>Cancel</Button>
          </div>
        </form>
      )}
      {msg && <p className={cx("mt-2 text-xs", msg.tone === "ok" ? "text-down" : "text-up")}>{msg.text}</p>}
    </div>
  );
}

/* ----------------------------------------------------------------- observations & execution log */
export function ObservationsTable({ rows }: { rows: Observation[] }) {
  if (!rows.length) return <EmptyState title="No observations yet" />;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[640px] text-sm">
        <caption className="sr-only">Recent product-level price observations</caption>
        <thead className="border-b border-line text-[11px] uppercase tracking-wider text-ink-3">
          <tr>
            <th scope="col" className="px-5 py-2 text-left font-medium">Observed</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">Lowest eligible</th>
            <th scope="col" className="px-3 py-2 text-left font-medium">Seller / size</th>
            <th scope="col" className="px-3 py-2 text-left font-medium">Availability</th>
            <th scope="col" className="px-5 py-2 text-right font-medium">Offers</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows.map((o, i) => {
            const prev = rows[i + 1];
            const d = prev && o.effective_price && prev.effective_price ? num(o.effective_price)! - num(prev.effective_price)! : null;
            return (
              <tr key={o.id}>
                <td className="px-5 py-2 text-xs text-ink-2">{dateTime(o.observed_at)}</td>
                <td className="tabular px-3 py-2 text-right">
                  {money(o.effective_price, "—")}
                  {d !== null && d !== 0 && (
                    <span className={cx("ml-1.5 inline-flex items-center text-[11px]", d < 0 ? "text-down" : "text-up")}>
                      {d < 0 ? <ArrowDown className="size-3" aria-label="down" /> : <ArrowUp className="size-3" aria-label="up" />}
                      {money(Math.abs(d))}
                    </span>
                  )}
                </td>
                <td className="px-3 py-2 text-xs text-ink-2">{[o.seller_name, o.variant_label && `Size ${o.variant_label}`].filter(Boolean).join(" · ") || "—"}</td>
                <td className="px-3 py-2"><AvailabilityBadge value={o.availability} /></td>
                <td className="tabular px-5 py-2 text-right text-xs text-ink-3">{o.eligible_count ?? "—"} / {o.offers_count ?? "—"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function ExecutionLog({ rows }: { rows: Execution[] }) {
  if (!rows.length) return <EmptyState title="No checks recorded yet" />;
  return (
    <ul className="divide-y divide-line text-xs">
      {rows.map((e) => (
        <li key={e.id} className="flex items-start gap-3 px-5 py-2.5">
          <Badge tone={e.status === "success" ? "down" : e.status === "deferred" ? "warn" : "up"}>{humanize(e.status)}</Badge>
          <div className="min-w-0 flex-1">
            <p className="text-ink-2">{dateTime(e.started_at)} <span className="text-ink-3">· {e.trigger} · {e.duration_ms ?? "—"} ms · {e.data_source}</span></p>
            {e.error_message && <p className="mt-0.5 text-up">{humanize(e.error_type)}: {e.error_message}</p>}
            {e.status === "success" && <p className="text-ink-3">{e.observations_count} observations · {e.offers_count} offers</p>}
          </div>
        </li>
      ))}
    </ul>
  );
}
