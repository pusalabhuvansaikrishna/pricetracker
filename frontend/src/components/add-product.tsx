"use client";

import { AlertTriangle, ArrowRight, Info, Link2, Loader2, Mail, X } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, ApiError } from "@/lib/api";
import { availabilityLabel, coverageLabel, interval, INTERVAL_OPTIONS, money, parseEmails, percent } from "@/lib/format";
import type { Preview, Product } from "@/lib/types";
import { AvailabilityBadge, Badge, Button, Card, ErrorNote, MarketplaceBadge, ProductImage } from "./ui";

export function AddProduct({ onAdded }: { onAdded?: (p: Product) => void }) {
  const router = useRouter();
  const [url, setUrl] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [intervalSec, setIntervalSec] = useState(900);
  const [startNow, setStartNow] = useState(true);
  const [emailsText, setEmailsText] = useState("");
  const parsedEmails = parseEmails(emailsText);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!url.trim()) return;
    setLoading(true);
    setError(null);
    setPreview(null);
    try {
      setPreview(await api.post<Preview>("/products/preview", { url }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not fetch this product.");
    } finally {
      setLoading(false);
    }
  }

  async function confirm() {
    if (!preview) return;
    if (parsedEmails.invalid.length) {
      setError(`Invalid email address: ${parsedEmails.invalid.join(", ")}`);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const res = await api.post<{ created: boolean; product: Product }>("/products", {
        url: preview.canonical_url, interval_seconds: intervalSec, start_monitoring: startNow,
        alert_emails: parsedEmails.emails,
      });
      onAdded?.(res.product);
      router.push(`/products/${res.product.id}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not register this product.");
      setSaving(false);
    }
  }

  const variantsShown = preview?.variants.slice(0, 12) ?? [];

  return (
    <Card className="overflow-hidden">
      <form onSubmit={submit} className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center">
        <label htmlFor="product-url" className="sr-only">Product URL</label>
        <div className="relative flex-1">
          <Link2 className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-ink-3" aria-hidden />
          <input
            id="product-url"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="Paste a product link from Amazon.in, Myntra, Flipkart or another store"
            autoComplete="off"
            spellCheck={false}
            className="h-11 w-full rounded-lg border border-line-strong bg-surface-2 pl-9 pr-3 text-sm text-ink placeholder:text-ink-3 focus:border-[#338ced] focus:outline-none"
          />
        </div>
        <Button type="submit" variant="primary" className="h-11 px-5" disabled={loading || !url.trim()}>
          {loading ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <ArrowRight className="size-4" aria-hidden />}
          {loading ? "Fetching…" : "Track product"}
        </Button>
      </form>
      <p className="-mt-1 px-4 pb-3 text-xs text-ink-3">
        The store is detected from the link. Amazon India, Myntra, Flipkart and Decathlon are built in; most other online shops work too if their product pages publish standard price data. Quick-commerce apps (Blinkit, Zepto, Instamart) can&apos;t be tracked.
      </p>

      {error && <div className="px-4 pb-4"><ErrorNote>{error}</ErrorNote></div>}

      {preview && (
        <div className="animate-fade-in border-t border-line bg-surface-2/40 p-4">
          <div className="flex items-start justify-between gap-4">
            <div className="flex min-w-0 gap-4">
              <ProductImage src={preview.image_url} alt={preview.title} size={88} />
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <MarketplaceBadge code={preview.marketplace.code} name={preview.store_name || preview.marketplace.name} />
                  <span className="text-xs text-ink-3">ID {preview.external_id}</span>
                  <Badge tone={preview.capabilities.offer_coverage === "all_offers" ? "info" : "warn"}>
                    {coverageLabel(preview.capabilities.offer_coverage)}
                  </Badge>
                </div>
                <h3 className="mt-1 line-clamp-2 text-sm font-medium text-ink">{preview.title}</h3>
                <p className="text-xs text-ink-3">
                  {[preview.brand, preview.color].filter(Boolean).join(" · ")}
                </p>
                <div className="mt-2 flex flex-wrap items-baseline gap-3">
                  <span className="tabular text-2xl font-semibold tracking-tight">
                    {money(preview.lowest_eligible_price ?? preview.headline_price, "No price")}
                  </span>
                  {preview.headline_mrp && preview.headline_mrp !== preview.headline_price && (
                    <span className="tabular text-sm text-ink-3 line-through">{money(preview.headline_mrp)}</span>
                  )}
                  {preview.discount_percent && <Badge tone="down">{percent(preview.discount_percent, false)} off MRP</Badge>}
                  <AvailabilityBadge value={preview.availability} />
                </div>
                {preview.lowest_eligible_price && (
                  <p className="mt-1 text-xs text-ink-3">
                    Lowest eligible offer across {preview.offers.filter((o) => o.is_eligible).length} offer(s)
                    {preview.variants.length ? " and all sizes" : ""}.
                  </p>
                )}
              </div>
            </div>
            <button onClick={() => setPreview(null)} className="text-ink-3 hover:text-ink" aria-label="Dismiss preview">
              <X className="size-4" />
            </button>
          </div>

          {variantsShown.length > 0 && (
            <div className="mt-4">
              <p className="mb-1.5 text-xs font-medium text-ink-2">Sizes</p>
              <div className="flex flex-wrap gap-1.5">
                {variantsShown.map((v) => (
                  <span key={v.variant_key}
                    className="tabular rounded-md border border-line bg-surface px-2 py-1 text-xs"
                    title={v.is_available ? "Available" : "Unavailable"}>
                    <span className={v.is_available ? "text-ink" : "text-ink-3 line-through"}>{v.label}</span>
                    <span className="ml-1.5 text-ink-3">{v.lowest_price ? money(v.lowest_price) : availabilityLabel("out_of_stock")}</span>
                  </span>
                ))}
              </div>
            </div>
          )}

          <div className="mt-4 flex gap-2 rounded-lg border border-line bg-surface px-3 py-2 text-xs text-ink-2">
            <Info className="mt-0.5 size-3.5 shrink-0 text-ink-3" aria-hidden />
            <div>
              <p>{preview.capabilities.coverage_note}</p>
              <p className="mt-1 text-ink-3">{preview.capabilities.freshness_note}</p>
            </div>
          </div>
          {preview.warnings.map((w) => (
            <p key={w} className="mt-2 flex items-start gap-1.5 text-xs text-warn">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden /> {w}
            </p>
          ))}

          {!preview.existing_product_id && (
            <label className="mt-4 block text-xs text-ink-2">
              <span className="flex items-center gap-1.5"><Mail className="size-3.5 text-ink-3" aria-hidden /> Send alerts to (optional)</span>
              <input
                type="text"
                value={emailsText}
                onChange={(e) => setEmailsText(e.target.value)}
                placeholder="you@example.com, family@example.com"
                autoComplete="off"
                spellCheck={false}
                className="mt-1 h-9 w-full rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-ink placeholder:text-ink-3"
              />
              <span className={parsedEmails.invalid.length ? "mt-1 block text-warn" : "mt-1 block text-ink-3"}>
                {parsedEmails.invalid.length
                  ? `Not a valid address: ${parsedEmails.invalid.join(", ")}`
                  : "Separate addresses with commas. Leave empty to use the default recipients from Settings. You can change this and add alerts on the product page."}
              </span>
            </label>
          )}

          <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
            {preview.existing_product_id ? (
              <>
                <p className="text-sm text-ink-2">This product is already being tracked.</p>
                <Button variant="primary" onClick={() => router.push(`/products/${preview.existing_product_id}`)}>
                  Open product <ArrowRight className="size-4" aria-hidden />
                </Button>
              </>
            ) : (
              <>
                <div className="flex flex-wrap items-center gap-3 text-sm">
                  <label className="flex items-center gap-2 text-ink-2">
                    Check every
                    <select
                      value={intervalSec}
                      onChange={(e) => setIntervalSec(Number(e.target.value))}
                      className="h-8 rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-ink"
                    >
                      {INTERVAL_OPTIONS.map((s) => <option key={s} value={s}>{interval(s)}</option>)}
                    </select>
                  </label>
                  <label className="flex items-center gap-2 text-ink-2">
                    <input type="checkbox" checked={startNow} onChange={(e) => setStartNow(e.target.checked)}
                      className="size-4 accent-[#338ced]" />
                    Start monitoring now
                  </label>
                </div>
                <Button variant="primary" onClick={confirm} disabled={saving || parsedEmails.invalid.length > 0}>
                  {saving && <Loader2 className="size-4 animate-spin" aria-hidden />}
                  Confirm & track
                </Button>
              </>
            )}
          </div>
        </div>
      )}
    </Card>
  );
}
