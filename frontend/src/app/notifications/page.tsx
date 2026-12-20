"use client";

import { BellOff, ChevronDown } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Badge, Card, EmptyState, ErrorNote, Segmented, Skeleton } from "@/components/ui";
import { dateTime, money, percent, signedMoney } from "@/lib/format";
import type { Notification } from "@/lib/types";
import { useApi } from "@/lib/use-api";

const TYPE_LABEL: Record<string, string> = {
  target_price: "Target price",
  percent_drop: "Percentage drop",
  cheapest_seller_change: "Cheapest seller changed",
  seller_unavailable: "Seller unavailable",
  seller_available: "Seller available again",
  back_in_stock: "Back in stock",
  daily_summary: "Daily summary",
  out_of_stock: "Out of stock",
};

const STATUS_TONE = { sent: "down", failed: "up", pending: "neutral", not_configured: "warn" } as const;
const STATUS_LABEL = { sent: "Email sent", failed: "Email failed", pending: "Sending", not_configured: "Email not configured" };

/** Renders a stored email. sandbox="" blocks scripts, forms and navigation inside the frame. */
function EmailFrame({ html, title }: { html: string; title: string }) {
  return (
    <iframe title={title} srcDoc={html} sandbox="" referrerPolicy="no-referrer"
      className="h-[720px] w-full rounded-lg border border-line bg-bg" />
  );
}

export default function NotificationsPage() {
  const [showText, setShowText] = useState(false);
  const [status, setStatus] = useState<"" | "sent" | "failed" | "not_configured">("");
  const [open, setOpen] = useState<number | null>(null);
  const { data, error, loading } = useApi<Notification[]>(`/notifications${status ? `?status=${status}` : ""}`, 20000);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Notifications</h1>
        <p className="mt-1 text-sm text-ink-3">Every alert that fired, plus reminders for alerts set to repeat while their condition holds.</p>
      </div>
      <Segmented label="Delivery status" value={status} onChange={setStatus}
        options={[{ value: "", label: "All" }, { value: "sent", label: "Sent" }, { value: "failed", label: "Failed" }, { value: "not_configured", label: "Not sent" }]} />
      {error && <ErrorNote>{error.message}</ErrorNote>}
      <Card>
        {loading && !data ? (
          <div className="space-y-2 p-5">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-12" />)}</div>
        ) : !data?.length ? (
          <EmptyState icon={<BellOff className="size-6" />} title="No notifications yet">
            Create alerts on a product page; they appear here when their condition is met.
          </EmptyState>
        ) : (
          <ul className="divide-y divide-line">
            {data.map((n) => {
              const down = Number(n.price_difference) < 0;
              return (
                <li key={n.id}>
                  <button className="flex w-full items-start gap-4 px-5 py-4 text-left transition-colors hover:bg-surface-2/60"
                    onClick={() => setOpen(open === n.id ? null : n.id)} aria-expanded={open === n.id}>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge>{TYPE_LABEL[n.alert_type] ?? n.alert_type}</Badge>
                        <Badge tone={STATUS_TONE[n.status]}>{STATUS_LABEL[n.status]}</Badge>
                        {n.is_reminder && <Badge>Reminder</Badge>}
                        <span className="text-xs text-ink-3">{dateTime(n.event_at)}</span>
                      </div>
                      <p className="mt-1.5 truncate text-sm font-medium">{n.product_title}</p>
                      <p className="text-xs text-ink-3">
                        {n.marketplace}{n.seller_name ? ` · ${n.seller_name}` : ""}{n.variant_label ? ` · Size ${n.variant_label}` : ""}
                      </p>
                      {n.recipients && <p className="truncate text-xs text-ink-3">To: {n.recipients}</p>}
                    </div>
                    <div className="tabular text-right text-sm">
                      <p><span className="text-ink-3 line-through">{money(n.previous_price)}</span> <span className="font-medium">{money(n.new_price)}</span></p>
                      {n.price_difference && (
                        <p className={down ? "text-xs text-down" : "text-xs text-up"}>
                          {down ? "▼" : "▲"} {signedMoney(n.price_difference)} ({percent(n.percent_change)})
                        </p>
                      )}
                    </div>
                    <ChevronDown className={`mt-1 size-4 text-ink-3 transition-transform ${open === n.id ? "rotate-180" : ""}`} aria-hidden />
                  </button>
                  {open === n.id && (
                    <div className="animate-fade-in px-5 pb-4">
                      {n.body_html && !showText
                        ? <EmailFrame html={n.body_html} title={n.subject} />
                        : <pre className="overflow-x-auto whitespace-pre-wrap rounded-lg border border-line bg-surface-2 p-3 font-mono text-xs text-ink-2">{n.body}</pre>}
                      {n.body_html && (
                        <button onClick={() => setShowText((v) => !v)} className="mt-2 mr-4 text-xs text-ink-3 hover:text-ink">
                          {showText ? "Show email" : "Show plain text"}
                        </button>
                      )}
                      {n.error && <p className="mt-2 text-xs text-up">{n.error}</p>}
                      {n.product_id && <Link href={`/products/${n.product_id}`} className="mt-2 inline-block text-xs text-ink-2 hover:text-ink">Open product →</Link>}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </Card>
    </div>
  );
}
