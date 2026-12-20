"use client";

import { CalendarClock, CheckCircle2, Eye, KeyRound, Loader2, Mail, RotateCcw, Save, Send, ShoppingCart, SlidersHorizontal } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card, CardHeader, cx, ErrorNote, Skeleton } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import type { SettingField, SettingsResponse } from "@/lib/types";
import { useApi } from "@/lib/use-api";

type Value = string | number | boolean;

const SECTIONS = [
  { id: "email", title: "Email alerts", icon: Mail,
    description: "Gmail SMTP. Create an App Password at myaccount.google.com/apppasswords (needs 2-Step Verification)." },
  { id: "summary", title: "Daily summary", icon: CalendarClock,
    description: "One email a day listing what changed on every tracked product: drops, increases, unchanged prices and stock changes." },
  { id: "amazon", title: "Amazon data", icon: ShoppingCart,
    description: "Keepa provides every seller's offer for Amazon India. Without it, only the featured offer is tracked." },
  { id: "general", title: "General", icon: SlidersHorizontal, description: "" },
] as const;

const SOURCE = {
  app: { label: "Saved here", tone: "info" },
  env: { label: "From environment", tone: "neutral" },
  default: { label: "Default", tone: "neutral" },
} as const;

const inputCls = "h-9 w-full rounded-md border border-line-strong bg-surface-2 px-2 text-sm text-ink placeholder:text-ink-3 focus:border-[#338ced] focus:outline-none";

export default function SettingsPage() {
  const { data, error, loading, reload } = useApi<SettingsResponse>("/settings");
  const [edits, setEdits] = useState<Record<string, Value>>({});
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  const dirty = Object.keys(edits).length > 0;

  async function put(values: Record<string, Value | null>, okText: string) {
    setSaving(true);
    setMsg(null);
    try {
      await api.put<SettingsResponse>("/settings", { values });
      setEdits({});
      reload();
      setMsg({ tone: "ok", text: okText });
    } catch (err) {
      setMsg({ tone: "err", text: err instanceof ApiError ? err.message : String(err) });
    } finally {
      setSaving(false);
    }
  }

  function setValue(f: SettingField, v: Value) {
    setEdits((e) => {
      const next = { ...e };
      if (f.kind !== "secret" && v === (f.value ?? "")) delete next[f.name];
      else if (f.kind === "secret" && v === "") delete next[f.name];
      else next[f.name] = v;
      return next;
    });
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Settings</h1>
        <p className="mt-1 text-sm text-ink-3">
          Values saved here take effect immediately and override the environment (.env). Passwords and API keys are
          stored encrypted and are never shown again after saving.
        </p>
      </div>

      {error && <ErrorNote>{error.message}</ErrorNote>}
      {loading && !data && <div className="space-y-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-40" />)}</div>}

      {data && (
        <>
          <StatusStrip status={data.status} />
          {SECTIONS.map((sec) => {
            const fields = data.fields.filter((f) => f.section === sec.id);
            const Icon = sec.icon;
            return (
              <Card key={sec.id}>
                <CardHeader
                  title={<span className="flex items-center gap-2"><Icon className="size-4 text-ink-3" aria-hidden />{sec.title}</span>}
                  description={sec.description || undefined}
                />
                <div className="divide-y divide-line">
                  {fields.map((f) => (
                    <FieldRow key={f.name} field={f} edit={edits[f.name]} disabled={saving}
                      onChange={(v) => setValue(f, v)}
                      onReset={() => put({ [f.name]: null }, `${f.label} reset.`)} />
                  ))}
                </div>
                {sec.id === "email" && <TestEmail disabled={dirty} />}
                {sec.id === "email" && <EmailPreview />}
                {sec.id === "summary" && <SummaryActions disabled={dirty} />}
                {sec.id === "amazon" && <TestKeepa typedKey={typeof edits.keepa_api_key === "string" ? edits.keepa_api_key : ""} />}
              </Card>
            );
          })}

          <div className="sticky bottom-4 z-10 flex flex-wrap items-center justify-end gap-3 rounded-xl border border-line bg-surface/95 px-4 py-3 backdrop-blur">
            {msg && <p className={cx("mr-auto text-xs", msg.tone === "ok" ? "text-down" : "text-up")} role="status">{msg.text}</p>}
            {!msg && dirty && <p className="mr-auto text-xs text-ink-3">{Object.keys(edits).length} unsaved change(s)</p>}
            <Button variant="ghost" disabled={!dirty || saving} onClick={() => { setEdits({}); setMsg(null); }}>Discard</Button>
            <Button variant="primary" disabled={!dirty || saving} onClick={() => put(edits, "Settings saved and applied.")}>
              {saving ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Save className="size-4" aria-hidden />}
              Save changes
            </Button>
          </div>
        </>
      )}
    </div>
  );
}

function StatusStrip({ status }: { status: SettingsResponse["status"] }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <div className="rounded-xl border border-line bg-surface px-4 py-3">
        <p className="text-[11px] uppercase tracking-wider text-ink-3">Email</p>
        <p className="mt-1 flex items-center gap-2 text-sm">
          {status.email_ready
            ? <><CheckCircle2 className="size-4 text-down" aria-hidden /> Ready to send</>
            : <><Mail className="size-4 text-warn" aria-hidden /> Not set up yet</>}
        </p>
        <p className="mt-0.5 truncate text-xs text-ink-3">
          Default recipients: {status.default_recipients.length ? status.default_recipients.join(", ") : "none (products need their own)"}
        </p>
      </div>
      <div className="rounded-xl border border-line bg-surface px-4 py-3">
        <p className="text-[11px] uppercase tracking-wider text-ink-3">Amazon source</p>
        <p className="mt-1 text-sm">{status.amazon_source === "keepa" ? "Keepa (all sellers)" : "Product page (featured offer only)"}</p>
      </div>
    </div>
  );
}

function FieldRow({ field: f, edit, disabled, onChange, onReset }: {
  field: SettingField; edit: Value | undefined; disabled: boolean; onChange: (v: Value) => void; onReset: () => void;
}) {
  const id = `setting-${f.name}`;
  const value = edit ?? (f.kind === "secret" ? "" : f.value ?? "");
  const source = SOURCE[f.source];
  return (
    <div className="grid gap-2 px-5 py-4 sm:grid-cols-[minmax(0,14rem)_1fr] sm:gap-6">
      <div>
        <label htmlFor={id} className="text-sm text-ink">{f.label}</label>
        <div className="mt-1 flex flex-wrap items-center gap-1.5">
          <Badge tone={source.tone}>{source.label}</Badge>
          {edit !== undefined && <Badge tone="warn">Unsaved</Badge>}
          {f.source === "app" && (
            <button type="button" onClick={onReset} disabled={disabled}
              className="inline-flex items-center gap-1 text-[11px] text-ink-3 hover:text-ink disabled:opacity-50"
              title={f.env_value_present ? "Remove the saved value and use the environment value" : "Remove the saved value and use the default"}>
              <RotateCcw className="size-3" aria-hidden /> Reset
            </button>
          )}
        </div>
      </div>
      <div>
        {f.kind === "bool" ? (
          <label className="flex h-9 items-center gap-2 text-sm text-ink-2">
            <input id={id} type="checkbox" checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)}
              className="size-4 accent-[#338ced]" />
            {value ? "On" : "Off"}
          </label>
        ) : f.kind === "choice" ? (
          <select id={id} value={String(value)} onChange={(e) => onChange(e.target.value)} className={inputCls}>
            {f.choices.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        ) : f.kind === "time" ? (
          <input id={id} type="time" value={String(value)} onChange={(e) => onChange(e.target.value)}
            className={cx(inputCls, "tabular w-36 [color-scheme:dark]")} />
        ) : f.kind === "timezone" ? (
          <>
            <input id={id} list={`${id}-list`} value={String(value)} onChange={(e) => onChange(e.target.value)}
              spellCheck={false} autoComplete="off" className={inputCls} />
            <datalist id={`${id}-list`}>
              {TIMEZONES.map((z) => <option key={z} value={z} />)}
            </datalist>
          </>
        ) : f.kind === "secret" ? (
          <div className="relative">
            <KeyRound className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-ink-3" aria-hidden />
            <input id={id} type="password" value={String(value)} onChange={(e) => onChange(e.target.value)}
              autoComplete="new-password" spellCheck={false}
              placeholder={f.is_set ? "•••••••• saved — type to replace" : "Not set"}
              className={cx(inputCls, "pl-8")} />
          </div>
        ) : (
          <input id={id} value={String(value)}
            type={f.kind === "int" ? "number" : "text"}
            inputMode={f.kind === "int" ? "numeric" : f.kind === "email" || f.kind === "emails" ? "email" : undefined}
            onChange={(e) => onChange(f.kind === "int" ? e.target.value === "" ? "" : Number(e.target.value) : e.target.value)}
            spellCheck={false} autoComplete="off" className={cx(inputCls, f.kind === "int" && "tabular w-32")} />
        )}
        {f.unreadable && (
          <p className="mt-1 text-[11px] text-warn">
            The saved value can’t be decrypted (the encryption key changed). Enter it again.
          </p>
        )}
        {f.help && <p className="mt-1 text-[11px] text-ink-3">{f.help}</p>}
      </div>
    </div>
  );
}

function TestEmail({ disabled }: { disabled: boolean }) {
  const [to, setTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  async function send() {
    setBusy(true);
    setMsg(null);
    try {
      const r = await api.post<{ recipients: string[] }>("/settings/test-email", { to: to.trim() || null });
      setMsg({ tone: "ok", text: `Test email sent to ${r.recipients.join(", ")}. Check the inbox (and spam).` });
    } catch (err) {
      setMsg({ tone: "err", text: err instanceof ApiError ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="border-t border-line bg-surface-2/40 px-5 py-4">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <label htmlFor="test-email-to" className="sr-only">Send test email to</label>
        <input id="test-email-to" value={to} onChange={(e) => setTo(e.target.value)} placeholder="Send test to… (default recipients if empty)"
          spellCheck={false} autoComplete="off" className={cx(inputCls, "sm:flex-1")} />
        <Button onClick={send} disabled={busy || disabled} title={disabled ? "Save your changes first" : undefined}>
          {busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Send className="size-4" aria-hidden />}
          Send test email
        </Button>
      </div>
      {disabled && <p className="mt-1.5 text-[11px] text-ink-3">Save your changes first; the test uses the saved settings.</p>}
      {msg && <p className={cx("mt-1.5 text-xs", msg.tone === "ok" ? "text-down" : "text-up")} role="status">{msg.text}</p>}
    </div>
  );
}

const TIMEZONES = ["Asia/Kolkata", "UTC", "Asia/Dubai", "Asia/Singapore", "Europe/London", "Europe/Berlin",
  "America/New_York", "America/Chicago", "America/Los_Angeles", "Australia/Sydney"];

function SummaryActions({ disabled }: { disabled: boolean }) {
  const [open, setOpen] = useState(false);
  const [nonce, setNonce] = useState(0);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  async function sendNow() {
    setBusy(true);
    setMsg(null);
    try {
      const r = await api.post<{ recipients: string[] }>("/settings/send-summary", {});
      setMsg({ tone: "ok", text: `Summary for the last 24 hours sent to ${r.recipients.join(", ")}.` });
    } catch (err) {
      setMsg({ tone: "err", text: err instanceof ApiError ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="border-t border-line bg-surface-2/40 px-5 py-4">
      <div className="flex flex-wrap gap-2">
        <Button onClick={sendNow} disabled={busy || disabled} title={disabled ? "Save your changes first" : undefined}>
          {busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Send className="size-4" aria-hidden />}
          Send summary now
        </Button>
        <Button variant="ghost" onClick={() => { setOpen((o) => !o); setNonce((n) => n + 1); }}>
          <Eye className="size-4" aria-hidden /> {open ? "Hide preview" : "Preview summary"}
        </Button>
      </div>
      <p className="mt-1.5 text-[11px] text-ink-3">
        Sent once a day at the chosen time. If the app is off then, it is sent as soon as it is running again that day.
      </p>
      {msg && <p className={cx("mt-1.5 text-xs", msg.tone === "ok" ? "text-down" : "text-up")} role="status">{msg.text}</p>}
      {open && (
        <iframe key={nonce} title="Daily summary preview" src="/api/settings/summary-preview" sandbox="" referrerPolicy="no-referrer"
          className="mt-3 h-[760px] w-full rounded-lg border border-line bg-bg" />
      )}
    </div>
  );
}

function EmailPreview() {
  const [open, setOpen] = useState(false);
  const [nonce, setNonce] = useState(0);
  return (
    <div className="border-t border-line px-5 py-4">
      <Button variant="ghost" size="sm" onClick={() => { setOpen((o) => !o); setNonce((n) => n + 1); }}>
        <Eye className="size-3.5" aria-hidden /> {open ? "Hide email preview" : "Preview the email design"}
      </Button>
      {open && (
        <iframe key={nonce} title="Email preview" src="/api/settings/email-preview" sandbox="" referrerPolicy="no-referrer"
          className="mt-3 h-[760px] w-full rounded-lg border border-line bg-bg" />
      )}
    </div>
  );
}

function TestKeepa({ typedKey }: { typedKey: string }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  async function test() {
    setBusy(true);
    setMsg(null);
    try {
      const r = await api.post<{ tokens_left: number | null; refill_rate_per_minute: number | null }>(
        "/settings/test-keepa", { api_key: typedKey || null });
      setMsg({ tone: "ok", text: `Key works. Tokens left: ${r.tokens_left ?? "?"}, refill ${r.refill_rate_per_minute ?? "?"}/min.` });
    } catch (err) {
      setMsg({ tone: "err", text: err instanceof ApiError ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="border-t border-line bg-surface-2/40 px-5 py-4">
      <Button onClick={test} disabled={busy}>
        {busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <KeyRound className="size-4" aria-hidden />}
        {typedKey ? "Test the key you typed" : "Test saved Keepa key"}
      </Button>
      <span className="ml-3 text-[11px] text-ink-3">Checking a key uses no Keepa tokens.</span>
      {msg && <p className={cx("mt-1.5 text-xs", msg.tone === "ok" ? "text-down" : "text-up")} role="status">{msg.text}</p>}
    </div>
  );
}
