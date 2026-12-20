import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react";
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { availabilityLabel, percent, signedMoney } from "@/lib/format";
import type { Availability, Direction, Money } from "@/lib/types";

export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ");
}

export function Card({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <section className={cx("rounded-xl border border-line bg-surface shadow-[0_1px_0_0_rgb(255_255_255/0.03)_inset,0_8px_24px_-12px_rgb(0_0_0/0.6)]", className)}>
      {children}
    </section>
  );
}

export function CardHeader({ title, description, action }: { title: ReactNode; description?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-5 py-4">
      <div className="min-w-0">
        <h2 className="text-sm font-medium text-ink">{title}</h2>
        {description && <p className="mt-0.5 text-xs text-ink-3">{description}</p>}
      </div>
      {action}
    </div>
  );
}

type Variant = "primary" | "secondary" | "ghost" | "danger";
export function Button({ variant = "secondary", size = "md", className, ...props }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: "sm" | "md" }) {
  return (
    <button
      {...props}
      className={cx(
        "inline-flex items-center justify-center gap-1.5 rounded-lg font-medium transition-colors disabled:pointer-events-none disabled:opacity-50",
        size === "sm" ? "h-8 px-2.5 text-xs" : "h-9 px-3.5 text-sm",
        variant === "primary" && "bg-ink text-bg hover:bg-white",
        variant === "secondary" && "border border-line-strong bg-surface-2 text-ink hover:bg-surface-3",
        variant === "ghost" && "text-ink-2 hover:bg-surface-2 hover:text-ink",
        variant === "danger" && "border border-line-strong bg-surface-2 text-up hover:bg-up-bg",
        className,
      )}
    />
  );
}

export function Badge({ children, tone = "neutral", className }: {
  children: ReactNode; tone?: "neutral" | "down" | "up" | "warn" | "info"; className?: string;
}) {
  return (
    <span className={cx(
      "inline-flex items-center gap-1 whitespace-nowrap rounded-md px-1.5 py-0.5 text-[11px] font-medium",
      tone === "neutral" && "bg-surface-3 text-ink-2",
      tone === "down" && "bg-down-bg text-down",
      tone === "up" && "bg-up-bg text-up",
      tone === "warn" && "bg-warn-bg text-warn",
      tone === "info" && "bg-[rgb(51_140_237/0.12)] text-[#7ab4f5]",
      className,
    )}>{children}</span>
  );
}

/** Price movement: colour + arrow icon + text, so meaning never relies on colour alone. */
export function PriceChange({ direction, amount, pct, compact = false }: {
  direction: Direction; amount?: Money; pct?: Money; compact?: boolean;
}) {
  if (direction === "unknown") return <span className="text-xs text-ink-3">No change data</span>;
  if (direction === "unchanged")
    return (
      <span className="inline-flex items-center gap-1 text-xs text-flat">
        <Minus className="size-3.5" aria-hidden /> {compact ? "No change" : "Unchanged"}
      </span>
    );
  const down = direction === "down";
  const Icon = down ? ArrowDownRight : ArrowUpRight;
  return (
    <span className={cx("tabular inline-flex items-center gap-1 text-xs font-medium", down ? "text-down" : "text-up")}>
      <Icon className="size-3.5" aria-hidden />
      <span className="sr-only">{down ? "Price dropped" : "Price increased"}</span>
      {amount !== undefined && <span>{signedMoney(amount)}</span>}
      {pct !== undefined && pct !== null && <span className="opacity-80">({percent(pct)})</span>}
    </span>
  );
}

export function AvailabilityBadge({ value }: { value: Availability | string }) {
  const tone = value === "in_stock" ? "down" : value === "out_of_stock" ? "up" : "neutral";
  return <Badge tone={tone}>{availabilityLabel(value)}</Badge>;
}

export function StatusDot({ status }: { status: string | undefined }) {
  const color = status === "active" ? "bg-down" : status === "paused" ? "bg-warn" : "bg-ink-3";
  return (
    <span className="inline-flex items-center gap-1.5 text-xs capitalize text-ink-2">
      <span className={cx("relative size-1.5 rounded-full", color)}>
        {status === "active" && <span className="absolute inset-0 animate-ping rounded-full bg-down opacity-50" />}
      </span>
      {status ?? "not configured"}
    </span>
  );
}

export function EmptyState({ icon, title, children }: { icon?: ReactNode; title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
      {icon && <div className="mb-3 text-ink-3">{icon}</div>}
      <p className="text-sm font-medium text-ink-2">{title}</p>
      {children && <div className="mt-1 max-w-md text-xs text-ink-3">{children}</div>}
    </div>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={cx("animate-pulse rounded-md bg-surface-3/60", className)} />;
}

export function Segmented<T extends string>({ value, options, onChange, label }: {
  value: T; options: { value: T; label: string }[]; onChange: (v: T) => void; label: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-lg border border-line bg-surface-2 p-0.5">
      {options.map((o) => (
        <button
          key={o.value}
          role="radio"
          aria-checked={value === o.value}
          onClick={() => onChange(o.value)}
          className={cx(
            "h-7 rounded-md px-2.5 text-xs font-medium transition-colors",
            value === o.value ? "bg-surface-3 text-ink shadow-sm" : "text-ink-3 hover:text-ink-2",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function ErrorNote({ children }: { children: ReactNode }) {
  return <div role="alert" className="rounded-lg border border-up/30 bg-up-bg px-3 py-2 text-sm text-up">{children}</div>;
}

export function ProductImage({ src, alt, size = 48 }: { src: string | null; alt: string; size?: number }) {
  return (
    <div className="shrink-0 overflow-hidden rounded-lg border border-line bg-white" style={{ width: size, height: size }}>
      {src ? (
        // eslint-disable-next-line @next/next/no-img-element -- remote marketplace images, no optimisation needed
        <img src={src} alt={alt} loading="lazy" referrerPolicy="no-referrer" className="size-full object-contain" />
      ) : (
        <div className="size-full bg-surface-3" aria-hidden />
      )}
    </div>
  );
}

const MARKET_DOT: Record<string, string> = {
  amazon_in: "bg-series-4",
  myntra: "bg-series-5",
  flipkart: "bg-series-1",
  decathlon_in: "bg-series-2",
};

export function MarketplaceBadge({ code, name }: { code: string; name: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-ink-2">
      <span className={cx("size-1.5 rounded-full", MARKET_DOT[code] ?? "bg-ink-3")} aria-hidden />
      {name}
    </span>
  );
}
