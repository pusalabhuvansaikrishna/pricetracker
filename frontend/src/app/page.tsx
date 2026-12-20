"use client";

import { Activity, AlertTriangle, Mail, PackageSearch, Target, TrendingDown } from "lucide-react";
import Link from "next/link";
import { AddProduct } from "@/components/add-product";
import { ProductTable } from "@/components/product-table";
import { Card, CardHeader, EmptyState, ErrorNote, PriceChange, ProductImage, Skeleton } from "@/components/ui";
import { money, relative } from "@/lib/format";
import type { Dashboard, Product } from "@/lib/types";
import { useApi } from "@/lib/use-api";

function Stat({ label, value, hint, icon: Icon }: { label: string; value: number | string; hint?: string; icon: typeof Activity }) {
  return (
    <div className="px-5 py-4">
      <div className="flex items-center gap-1.5 text-xs text-ink-3">
        <Icon className="size-3.5" aria-hidden /> {label}
      </div>
      <p className="tabular mt-1.5 text-2xl font-semibold tracking-tight">{value}</p>
      {hint && <p className="mt-0.5 text-[11px] text-ink-3">{hint}</p>}
    </div>
  );
}

function MiniList({ items, empty }: { items: Product[]; empty: string }) {
  if (!items.length) return <EmptyState title={empty} />;
  return (
    <ul className="divide-y divide-line">
      {items.map((p) => (
        <li key={p.id}>
          <Link href={`/products/${p.id}`} className="flex items-center gap-3 px-5 py-3 transition-colors hover:bg-surface-2/60">
            <ProductImage src={p.image_url} alt="" size={36} />
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm">{p.title}</p>
              <p className="text-[11px] text-ink-3">{p.store_name || p.marketplace.name} · {relative(p.summary.last_checked_at)}</p>
            </div>
            <div className="text-right">
              <p className="tabular text-sm font-medium">{money(p.summary.current_price)}</p>
              <PriceChange direction={p.summary.direction} pct={p.summary.percent_change} compact />
            </div>
          </Link>
        </li>
      ))}
    </ul>
  );
}

export default function DashboardPage() {
  const { data, error, loading, reload } = useApi<Dashboard>("/dashboard", 15000);
  const products = useApi<Product[]>("/products?sort=last_checked", 15000);
  const t = data?.totals;
  const totalMp = data?.marketplaces.reduce((s, m) => s + m.count, 0) ?? 0;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Dashboard</h1>
        <p className="mt-1 text-sm text-ink-3">Paste a product link to start tracking its price history.</p>
      </div>

      <AddProduct onAdded={() => { void reload(); void products.reload(); }} />

      {error && <ErrorNote>{error.message}</ErrorNote>}

      <Card>
        <div className="grid grid-cols-2 divide-line max-md:[&>*:nth-child(n+3)]:border-t md:grid-cols-4 md:divide-x [&>*]:border-line">
          {loading && !t ? (
            Array.from({ length: 4 }).map((_, i) => <div key={i} className="px-5 py-4"><Skeleton className="h-4 w-24" /><Skeleton className="mt-2 h-7 w-12" /></div>)
          ) : (
            <>
              <Stat icon={PackageSearch} label="Tracked products" value={t?.products ?? 0} hint={`${t?.checks_24h ?? 0} checks in 24 h`} />
              <Stat icon={Activity} label="Active monitors" value={t?.active_monitors ?? 0}
                hint={`${t?.paused_monitors ?? 0} paused · ${t?.stopped_monitors ?? 0} stopped`} />
              <Stat icon={TrendingDown} label="Recent price drops" value={t?.price_drops ?? 0} hint="vs. previous different price" />
              <Stat icon={Target} label="Targets reached" value={t?.targets_reached ?? 0} hint={`${t?.notifications_7d ?? 0} alerts in 7 days`} />
            </>
          )}
        </div>
      </Card>

      {data && (t?.failures_24h ?? 0) > 0 && (
        <p className="flex items-center gap-2 text-xs text-warn">
          <AlertTriangle className="size-3.5" aria-hidden />
          {t?.failures_24h} failed check(s) in the last 24 hours — open a product to see the error details.
        </p>
      )}
      {data && !data.email_configured && (
        <p className="flex items-center gap-2 text-xs text-ink-3">
          <Mail className="size-3.5" aria-hidden />
          Email alerts are not set up yet.{" "}
          <Link href="/settings" className="text-ink-2 underline underline-offset-2 hover:text-ink">Open Settings</Link>
          {" "}to add your Gmail App Password.
        </p>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-1">
          <CardHeader title="Recent price drops" description="Lowest eligible price fell" />
          <MiniList items={data?.price_drops ?? []} empty="No price drops yet" />
        </Card>
        <Card className="lg:col-span-1">
          <CardHeader title="Targets reached" description="Target-price alerts currently met" />
          <MiniList items={data?.targets_reached ?? []} empty="No targets reached" />
        </Card>
        <Card className="lg:col-span-1">
          <CardHeader title="Marketplaces" description="Distribution of tracked products" />
          {data?.marketplaces.length ? (
            <ul className="space-y-4 px-5 py-4">
              {data.marketplaces.map((m, i) => (
                <li key={m.code}>
                  <div className="flex justify-between text-sm">
                    <span>{m.name}</span>
                    <span className="tabular text-ink-2">{m.count} · {Math.round((m.count / totalMp) * 100)}%</span>
                  </div>
                  <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-surface-3">
                    <div className="h-full rounded-full" style={{ width: `${(m.count / totalMp) * 100}%`, background: `var(--color-series-${i + 1})` }} />
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState title="Nothing tracked yet" />
          )}
        </Card>
      </div>

      <Card>
        <CardHeader title="Recently updated" description="Quick access to your tracked products"
          action={<Link href="/products" className="text-xs text-ink-2 hover:text-ink">View all →</Link>} />
        {products.data?.length ? (
          <ProductTable products={products.data.slice(0, 8)} compact />
        ) : products.loading ? (
          <div className="space-y-2 p-5">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-10" />)}</div>
        ) : (
          <EmptyState icon={<PackageSearch className="size-6" />} title="No products yet">
            Paste an Amazon.in or Myntra product URL above to start tracking.
          </EmptyState>
        )}
      </Card>
    </div>
  );
}
