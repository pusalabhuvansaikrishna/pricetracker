import type { Availability, Money } from "./types";

const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 0, maximumFractionDigits: 2 });

export function num(v: Money | number | undefined): number | null {
  if (v === null || v === undefined) return null;
  const n = typeof v === "number" ? v : Number(v);
  return Number.isFinite(n) ? n : null;
}

export function money(v: Money | number | undefined, fallback = "—"): string {
  const n = num(v);
  return n === null ? fallback : inr.format(n);
}

export function signedMoney(v: Money | number | undefined): string {
  const n = num(v);
  if (n === null) return "—";
  if (n === 0) return inr.format(0);
  return `${n > 0 ? "+" : "−"}${inr.format(Math.abs(n))}`;
}

export function percent(v: Money | number | undefined, signed = true): string {
  const n = num(v);
  if (n === null) return "—";
  const s = Math.abs(n).toFixed(Math.abs(n) >= 10 ? 1 : 2).replace(/\.?0+$/, "");
  return signed ? `${n > 0 ? "+" : n < 0 ? "−" : ""}${s}%` : `${s}%`;
}

// Timestamps are stored in UTC; display in the browser's local time zone.
const dtf = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
export function dateTime(iso: string | null | undefined): string {
  return iso ? dtf.format(new Date(iso)) : "—";
}

export function relative(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "—";
  const diff = (new Date(iso).getTime() - now) / 1000;
  const abs = Math.abs(diff);
  const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  if (abs < 45) return diff >= 0 ? "in a few seconds" : "just now";
  if (abs < 3600) return rtf.format(Math.round(diff / 60), "minute");
  if (abs < 86400) return rtf.format(Math.round(diff / 3600), "hour");
  return rtf.format(Math.round(diff / 86400), "day");
}

export function interval(seconds: number): string {
  if (seconds % 86400 === 0) return `${seconds / 86400} d`;
  if (seconds % 3600 === 0) return `${seconds / 3600} h`;
  if (seconds % 60 === 0) return `${seconds / 60} min`;
  return `${seconds} s`;
}

export const INTERVAL_OPTIONS = [60, 120, 300, 600, 900, 1800, 3600, 7200, 21600, 43200, 86400];

export function availabilityLabel(a: Availability | string): string {
  return { in_stock: "In stock", out_of_stock: "Out of stock", unknown: "Unknown", not_listed: "No longer listed" }[a] ?? a;
}

export function marketplaceShort(code: string): string {
  return { amazon_in: "Amazon.in", myntra: "Myntra", flipkart: "Flipkart", decathlon_in: "Decathlon", web: "Other store" }[code] ?? code;
}

export function humanize(s: string | null | undefined): string {
  if (!s) return "—";
  return s.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

export function fulfilmentLabel(f: string | null): string {
  return { fba: "Fulfilled by Amazon", amazon_retail: "Sold & shipped by Amazon", merchant: "Seller fulfilled", myntra: "Myntra" }[f ?? ""] ?? "—";
}

export function coverageLabel(c: string): string {
  return { all_offers: "All seller offers", featured_offer_only: "Featured offer only", product_price_only: "Product price only" }[c] ?? c;
}

// Mirrors the backend check (single address, header-safe). The backend remains the authority.
const EMAIL_RE = /^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$/;

/** Split a free-text list (commas, semicolons, spaces or new lines) into addresses. */
export function parseEmails(text: string): { emails: string[]; invalid: string[] } {
  const parts = text.split(/[\s,;]+/).map((p) => p.trim()).filter(Boolean);
  const emails: string[] = [];
  const invalid: string[] = [];
  const seen = new Set<string>();
  for (const p of parts) {
    if (!EMAIL_RE.test(p)) invalid.push(p);
    else if (!seen.has(p.toLowerCase())) { seen.add(p.toLowerCase()); emails.push(p); }
  }
  return { emails, invalid };
}

export const FREQUENCY_LABEL: Record<string, string> = {
  once: "Once",
  hourly: "Every hour while true",
  daily: "Every day while true",
};
