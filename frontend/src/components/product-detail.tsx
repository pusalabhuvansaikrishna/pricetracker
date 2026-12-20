"use client";

import { AlertTriangle, ArrowLeft, Download, ExternalLink, Info, Sparkles, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { PriceChart } from "@/components/price-chart";
import { AlertsPanel, ExecutionLog, MonitoringPanel, ObservationsTable, OffersTable, VariantsPanel } from "@/components/product-panels";
import {
  AvailabilityBadge, Badge, Button, Card, CardHeader, cx, ErrorNote, MarketplaceBadge, PriceChange, ProductImage, Segmented, Skeleton,
} from "@/components/ui";
import { api } from "@/lib/api";
import { coverageLabel, dateTime, money, percent, relative } from "@/lib/format";
import type { Alert, DealInsight, Execution, History, Observation, OfferRow, Product, RangeKey, Statistics, VariantRow } from "@/lib/types";
import { useApi } from "@/lib/use-api";

const RANGES: { value: RangeKey; label: string }[] = [
  { value: "24h", label: "24H" }, { value: "7d", label: "7D" }, { value: "30d", label: "30D" },
  { value: "90d", label: "90D" }, { value: "all", label: "All" },
];

function Figure({ label, value, sub, tone }: { label: string; value: string; sub?: React.ReactNode; tone?: "down" | "up" }) {
  return (
    <div className="px-5 py-4">
      <p className="text-[11px] text-ink-3">{label}</p>
      <p className={cx("tabular mt-1 text-lg font-semibold tracking-tight", tone === "down" && "text-down", tone === "up" && "text-up")}>{value}</p>
      {sub && <div className="mt-0.5 truncate text-[11px] text-ink-3">{sub}</div>}
    </div>
  );
}

const ID_LABEL: Record<string, string> = { amazon_in: "ASIN", myntra: "Style", flipkart: "ID", decathlon_in: "ID" };

const VERDICT_TONE: Record<DealInsight["verdict"], "down" | "up" | "warn" | "info" | "neutral"> = {
  lowest_seen: "down", near_low: "down", typical: "info", above_typical: "up",
  stable: "neutral", insufficient_data: "neutral", unavailable: "warn",
};
const VERDICT_LABEL: Record<DealInsight["verdict"], string> = {
  lowest_seen: "Lowest seen", near_low: "Good price", typical: "Typical price", above_typical: "Above usual",
  stable: "No change", insufficient_data: "Gathering data", unavailable: "Unavailable",
};

function DealInsightCard({ data }: { data: DealInsight }) {
  const judged = !["insufficient_data", "unavailable"].includes(data.verdict);
  return (
    <Card>
      <div className="flex flex-col gap-3 px-5 py-4 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex items-start gap-3">
          <Sparkles className="mt-0.5 size-4 shrink-0 text-ink-3" aria-hidden />
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium">Deal check</span>
              <Badge tone={VERDICT_TONE[data.verdict]}>{VERDICT_LABEL[data.verdict]}</Badge>
            </div>
            <p className="mt-0.5 text-xs text-ink-2">
              {data.message}
              {judged && data.vs_typical_percent !== null && Number(data.vs_typical_percent) !== 0 && (
                <> {Math.abs(Number(data.vs_typical_percent)).toFixed(1)}% {Number(data.vs_typical_percent) < 0 ? "below" : "above"} the typical price.</>
              )}
            </p>
            <p className="mt-0.5 text-[11px] text-ink-3">
              Based only on prices this app recorded ({data.days_with_data} day{data.days_with_data === 1 ? "" : "s"} in the last 90).
            </p>
          </div>
        </div>
        {judged && (
          <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-xs sm:grid-cols-4">
            {([["30-day low", data.low_30d], ["90-day low", data.low_90d], ["Typical (90d)", data.typical_90d], ["90-day high", data.high_90d]] as const).map(([k, v]) => (
              <div key={k}><dt className="text-[11px] text-ink-3">{k}</dt><dd className="tabular font-medium">{money(v)}</dd></div>
            ))}
          </dl>
        )}
      </div>
      {data.mrp_warning && (
        <p className="flex gap-2 border-t border-line px-5 py-2.5 text-xs text-warn">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden />{data.mrp_warning.message}
        </p>
      )}
    </Card>
  );
}

export function ProductDetail() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const [range, setRange] = useState<RangeKey>("30d");
  const [kind, setKind] = useState<"product" | "offers" | "variants">("product");
  const [variantId, setVariantId] = useState<number | null>(null);
  const [showLog, setShowLog] = useState(false);

  const product = useApi<Product>(`/products/${id}`, 15000);
  const stats = useApi<Statistics>(`/products/${id}/statistics`, 30000);
  const offers = useApi<{ offers: OfferRow[]; eligibility_note: string; offer_coverage: string }>(`/products/${id}/offers`, 30000);
  const variants = useApi<{ variants: VariantRow[] }>(`/products/${id}/variants`, 30000);
  const alerts = useApi<Alert[]>(`/products/${id}/alerts`);
  const insight = useApi<DealInsight>(`/products/${id}/insights`, 60000);
  const observations = useApi<Observation[]>(`/products/${id}/observations?limit=15`, 30000);
  const executions = useApi<Execution[]>(showLog ? `/products/${id}/executions?limit=30` : null, 30000);

  const historyPath = variantId !== null
    ? `/products/${id}/variants/${variantId}/history?range=${range}`
    : `/products/${id}/history?range=${range}&kind=${kind}`;
  const history = useApi<History>(historyPath, 60000);

  const p = product.data;
  const s = stats.data;
  const vs = variants.data?.variants ?? [];
  const os = offers.data?.offers ?? [];
  const isMyntra = p?.marketplace.code === "myntra";

  function refreshAll() {
    void product.reload(); void stats.reload(); void offers.reload(); void variants.reload();
    void alerts.reload(); void observations.reload(); void insight.reload(); void history.reload();
    if (showLog) void executions.reload();
  }

  async function remove() {
    if (!p || !confirm(`Delete "${p.title}" and all of its price history? This cannot be undone.`)) return;
    await api.del(`/products/${p.id}`);
    router.push("/products");
  }

  if (product.error?.status === 404) return <ErrorNote>Product not found. <Link href="/products" className="underline">Back to products</Link></ErrorNote>;
  if (!p) return <div className="space-y-4"><Skeleton className="h-28" /><Skeleton className="h-24" /><Skeleton className="h-80" /></div>;

  const kindOptions = [
    { value: "product" as const, label: "Overall" },
    ...(os.some((o) => o.seller_id) && !isMyntra ? [{ value: "offers" as const, label: "By seller" }] : []),
    ...(vs.length ? [{ value: "variants" as const, label: "By size" }] : []),
  ];

  return (
    <div className="space-y-6">
      <Link href="/products" className="inline-flex items-center gap-1 text-xs text-ink-3 hover:text-ink-2"><ArrowLeft className="size-3.5" aria-hidden />Products</Link>

      {/* header */}
      <div className="flex flex-col gap-5 sm:flex-row sm:items-start">
        <ProductImage src={p.image_url} alt={p.title} size={112} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <MarketplaceBadge code={p.marketplace.code} name={p.store_name || p.marketplace.name} />
            {ID_LABEL[p.marketplace.code] && <span className="text-xs text-ink-3">{ID_LABEL[p.marketplace.code]} {p.external_id}</span>}
            <Badge tone={p.offer_coverage === "all_offers" ? "info" : "warn"}>{coverageLabel(p.offer_coverage)}</Badge>
            <Badge>{p.data_source}</Badge>
          </div>
          <h1 className="mt-1.5 text-lg font-semibold leading-snug tracking-tight sm:text-xl">{p.title}</h1>
          <p className="text-sm text-ink-3">{[p.brand, p.color && `Colour: ${p.color}`].filter(Boolean).join(" · ")}</p>
          <div className="mt-3 flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <span className="tabular text-3xl font-semibold tracking-tight">{money(p.summary.current_price, "No price")}</span>
            {p.summary.mrp && p.summary.mrp !== p.summary.current_price && <span className="tabular text-sm text-ink-3 line-through">MRP {money(p.summary.mrp)}</span>}
            {p.summary.discount_percent && <Badge tone="down">{percent(p.summary.discount_percent, false)} off</Badge>}
            <AvailabilityBadge value={p.summary.availability} />
          </div>
          <p className="mt-1 text-xs text-ink-3">
            Lowest eligible price{p.summary.cheapest_seller && <> from <span className="text-ink-2">{p.summary.cheapest_seller}</span></>}
            {p.summary.cheapest_variant && <> (size {p.summary.cheapest_variant})</>} · observed {relative(p.summary.last_checked_at)}
            {p.summary.tracked_label && p.monitoring?.tracking_target !== "cheapest" && (
              <> · <span className="text-ink-2">{p.summary.tracked_label}: {money(p.summary.tracked_price, "unavailable")}</span></>
            )}
          </p>
        </div>
        <div className="flex gap-2 sm:flex-col sm:items-end">
          <a href={p.url} target="_blank" rel="noopener noreferrer"><Button size="sm"><ExternalLink className="size-3.5" aria-hidden />Open on {p.store_name || p.marketplace.name}</Button></a>
          <a href={`/api/products/${p.id}/history.csv`} download><Button size="sm"><Download className="size-3.5" aria-hidden />Export CSV</Button></a>
          <Button size="sm" variant="danger" onClick={remove}><Trash2 className="size-3.5" aria-hidden />Delete</Button>
        </div>
      </div>

      {p.coverage_note && (
        <div className="flex gap-2 rounded-lg border border-line bg-surface px-4 py-3 text-xs text-ink-2">
          <Info className="mt-0.5 size-3.5 shrink-0 text-ink-3" aria-hidden />
          <p>{p.coverage_note} {s?.series_note}</p>
        </div>
      )}

      {insight.data && <DealInsightCard data={insight.data} />}

      {/* statistics */}
      <Card>
        <div className="grid grid-cols-2 divide-line md:grid-cols-4 lg:grid-cols-6 [&>*]:border-line max-lg:[&>*]:border-b lg:divide-x">
          <Figure label="Current lowest" value={money(s?.current.lowest)} tone="down"
            sub={s?.current.cheapest_seller ?? (s ? `${s.current.eligible_offers} eligible of ${s.current.total_offers}` : undefined)} />
          <Figure label={isMyntra ? "Current highest (any size)" : "Current highest"} value={money(s?.current.highest)} tone="up" sub={s?.current.most_expensive_seller ?? undefined} />
          <Figure label={isMyntra ? "Price spread now" : "Average / spread now"}
            value={isMyntra ? money(s?.current.spread) : `${money(s?.current.average)}`}
            sub={isMyntra ? "Per-size averages are in the size panel" : `spread ${money(s?.current.spread)}`} />
          <Figure label="All-time low (lowest offer)" value={money(s?.historical.min)} tone="down" sub={s?.historical.min_at ? dateTime(s.historical.min_at) : undefined} />
          <Figure label="Highest lowest-offer price" value={money(s?.historical.max)} tone="up" sub={s?.historical.max_at ? dateTime(s.historical.max_at) : undefined} />
          <Figure label="Average lowest-offer price" value={money(s?.historical.avg)}
            sub={s ? <PriceChange direction={s.change.direction} amount={s.change.difference} pct={s.change.percent} /> : undefined} />
        </div>
        {s && (
          <p className="border-t border-line px-5 py-2.5 text-[11px] text-ink-3">
            {s.historical.count} successful observations. Since first tracked ({money(s.since_first.first_price)}):{" "}
            <PriceChange direction={!s.since_first.difference ? "unknown" : Number(s.since_first.difference) < 0 ? "down" : Number(s.since_first.difference) > 0 ? "up" : "unchanged"}
              amount={s.since_first.difference} pct={s.since_first.percent} />
            {" "}· Change shown under the average is vs. the previous observation.
          </p>
        )}
      </Card>

      {/* chart */}
      <Card>
        <CardHeader
          title="Price history"
          description={variantId !== null ? `Size ${vs.find((v) => v.id === variantId)?.label} — lowest eligible seller per check` :
            kind === "offers" ? "Effective price per seller offer" : kind === "variants" ? "Lowest eligible price per size" : "Lowest eligible price per check"}
          action={
            <div className="flex flex-wrap gap-2">
              {kindOptions.length > 1 && variantId === null && <Segmented label="Series" value={kind} onChange={setKind} options={kindOptions} />}
              {variantId !== null && <Button size="sm" variant="ghost" onClick={() => setVariantId(null)}>Show all</Button>}
              <Segmented label="Time range" value={range} onChange={setRange} options={RANGES} />
            </div>
          }
        />
        <div className="p-5">
          <PriceChart history={history.data} loading={history.loading} range={range} />
        </div>
      </Card>

      {/* sellers / variants */}
      {isMyntra && vs.length > 0 && (
        <Card>
          <CardHeader title="Sizes" description="Each size is priced and tracked independently" />
          <VariantsPanel variants={vs} offers={os} selected={variantId} onSelect={setVariantId} />
        </Card>
      )}
      {!isMyntra && (
        <Card>
          <CardHeader title="Seller comparison"
            description={p.offer_coverage === "all_offers" ? `${os.filter((o) => o.is_listed).length} current offer(s)` : "Only the featured offer is available from this data source"} />
          <OffersTable offers={os} coverage={p.offer_coverage} eligibilityNote={offers.data?.eligibility_note ?? ""} />
        </Card>
      )}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader title="Monitoring" description="Runs on the server, independent of this page" />
          <MonitoringPanel product={p} offers={os} variants={vs} onChange={refreshAll} />
        </Card>
        <Card>
          <CardHeader title="Alerts" description="Price, stock and seller alerts by email" />
          <AlertsPanel product={p} alerts={alerts.data ?? []} offers={os} variants={vs} onChange={() => { void alerts.reload(); void product.reload(); }} />
        </Card>
      </div>

      <Card>
        <CardHeader title={showLog ? "Execution log" : "Recent observations"}
          description={showLog ? "Every check, including failures (failures never create price data)" : "One row per successful check, including unchanged prices"}
          action={<Segmented label="Table" value={showLog ? "log" : "obs"} onChange={(v) => setShowLog(v === "log")}
            options={[{ value: "obs", label: "Observations" }, { value: "log", label: "Execution log" }]} />} />
        {showLog ? <ExecutionLog rows={executions.data ?? []} /> : <ObservationsTable rows={observations.data ?? []} />}
      </Card>
    </div>
  );
}
