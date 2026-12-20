"use client";

import { CheckCircle2, ChevronDown, ListPlus, Loader2, XCircle } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { api, ApiError } from "@/lib/api";
import { interval, INTERVAL_OPTIONS } from "@/lib/format";
import type { Product } from "@/lib/types";
import { Button, Card, cx } from "./ui";

// The backend allows 20 store fetches per minute; adding is sequential so one batch never trips it.
const MAX_LINKS = 15;

type Row = { url: string; state: "pending" | "working" | "added" | "existing" | "failed"; message?: string; product?: Product };

function parseLinks(text: string): string[] {
  const seen = new Set<string>();
  for (const part of text.split(/[\s,]+/)) {
    const v = part.trim();
    if (/^https?:\/\//i.test(v)) seen.add(v);
  }
  return [...seen];
}

export function BulkAdd({ onAdded }: { onAdded?: () => void }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [intervalSec, setIntervalSec] = useState(900);
  const [rows, setRows] = useState<Row[]>([]);
  const [running, setRunning] = useState(false);
  const links = parseLinks(text);
  const tooMany = links.length > MAX_LINKS;

  async function run() {
    const batch = links.slice(0, MAX_LINKS);
    const next: Row[] = batch.map((url) => ({ url, state: "pending" }));
    setRows(next);
    setRunning(true);
    for (let i = 0; i < batch.length; i++) {
      next[i] = { ...next[i], state: "working" };
      setRows([...next]);
      try {
        const res = await api.post<{ created: boolean; product: Product }>("/products", {
          url: batch[i], interval_seconds: intervalSec, start_monitoring: true,
        });
        next[i] = { ...next[i], state: res.created ? "added" : "existing", product: res.product };
      } catch (err) {
        next[i] = { ...next[i], state: "failed", message: err instanceof ApiError ? err.message : "Could not add this link." };
      }
      setRows([...next]);
    }
    setRunning(false);
    onAdded?.();
  }

  return (
    <Card className="overflow-hidden">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
        className="flex w-full items-center justify-between px-4 py-3 text-left text-sm text-ink-2 hover:text-ink">
        <span className="inline-flex items-center gap-2"><ListPlus className="size-4 text-ink-3" aria-hidden />Add several links at once</span>
        <ChevronDown className={cx("size-4 text-ink-3 transition-transform", open && "rotate-180")} aria-hidden />
      </button>
      {open && (
        <div className="space-y-3 border-t border-line p-4">
          <label htmlFor="bulk-links" className="text-xs text-ink-3">
            One product link per line (up to {MAX_LINKS} per batch). Each is fetched once and monitoring starts right away.
          </label>
          <textarea id="bulk-links" value={text} onChange={(e) => setText(e.target.value)} rows={5} spellCheck={false}
            placeholder={"https://www.amazon.in/dp/…\nhttps://www.myntra.com/…/buy\nhttps://www.flipkart.com/…/p/itm…"}
            className="w-full rounded-lg border border-line-strong bg-surface-2 p-3 font-mono text-xs text-ink placeholder:text-ink-3 focus:border-[#338ced] focus:outline-none" />
          <div className="flex flex-wrap items-center justify-between gap-3">
            <label className="flex items-center gap-2 text-xs text-ink-3">
              Check every
              <select value={intervalSec} onChange={(e) => setIntervalSec(Number(e.target.value))}
                className="h-8 rounded-md border border-line bg-surface-2 px-2 text-xs text-ink">
                {INTERVAL_OPTIONS.map((s) => <option key={s} value={s}>{interval(s)}</option>)}
              </select>
            </label>
            <div className="flex items-center gap-3">
              <span className={cx("text-xs", tooMany ? "text-warn" : "text-ink-3")}>
                {links.length} link{links.length === 1 ? "" : "s"}{tooMany && ` - only the first ${MAX_LINKS} will be added`}
              </span>
              <Button variant="primary" size="sm" disabled={running || !links.length} onClick={run}>
                {running ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <ListPlus className="size-3.5" aria-hidden />}
                {running ? "Adding…" : `Add ${Math.min(links.length, MAX_LINKS) || ""} product${links.length === 1 ? "" : "s"}`}
              </Button>
            </div>
          </div>
          {rows.length > 0 && (
            <ul className="divide-y divide-line rounded-lg border border-line text-xs" aria-live="polite">
              {rows.map((r) => (
                <li key={r.url} className="flex items-start gap-2 px-3 py-2">
                  {r.state === "working" || r.state === "pending"
                    ? <Loader2 className={cx("mt-0.5 size-3.5 shrink-0 text-ink-3", r.state === "working" && "animate-spin")} aria-hidden />
                    : r.state === "failed"
                      ? <XCircle className="mt-0.5 size-3.5 shrink-0 text-up" aria-hidden />
                      : <CheckCircle2 className="mt-0.5 size-3.5 shrink-0 text-down" aria-hidden />}
                  <div className="min-w-0">
                    {r.product
                      ? <Link href={`/products/${r.product.id}`} className="block truncate text-ink hover:underline">{r.product.title}</Link>
                      : <p className="truncate text-ink-2">{r.url}</p>}
                    <p className="text-ink-3">
                      {{ pending: "Waiting", working: "Fetching…", added: "Added", existing: "Already tracked", failed: r.message }[r.state]}
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Card>
  );
}
