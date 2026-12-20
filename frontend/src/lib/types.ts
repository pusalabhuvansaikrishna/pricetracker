// Money values arrive as exact decimal strings (e.g. "1299.00") or null.
export type Money = string | null;
export type Availability = "in_stock" | "out_of_stock" | "unknown" | "not_listed";
export type Direction = "up" | "down" | "unchanged" | "unknown";
export type MonitorStatus = "active" | "paused" | "stopped";

export interface Marketplace { code: string; name: string }

export interface Capabilities {
  data_source: string;
  offer_coverage: "all_offers" | "featured_offer_only" | "product_price_only";
  supports_multiple_sellers: boolean;
  supports_variants: boolean;
  coverage_note: string;
  freshness_note: string;
}

export interface Monitoring {
  status: MonitorStatus;
  interval_seconds: number;
  tracking_target: "cheapest" | "featured" | "seller" | "variant";
  target_seller_id: number | null;
  target_variant_id: number | null;
  next_run_at: string | null;
  last_run_at: string | null;
  last_success_at: string | null;
  last_status: string | null;
  last_error: string | null;
  consecutive_failures: number;
  success_count: number;
  failure_count: number;
  is_running: boolean;
  min_interval_seconds: number;
}

export interface PriceSummary {
  current_price: Money;
  previous_price: Money;
  price_change: Money;
  percent_change: Money;
  direction: Direction;
  availability: Availability;
  mrp: Money;
  discount_percent: Money;
  cheapest_seller: string | null;
  cheapest_variant: string | null;
  tracked_price: Money;
  tracked_label: string | null;
  historical_min: Money;
  historical_max: Money;
  last_checked_at: string | null;
  source_updated_at: string | null;
  offers_count: number;
  eligible_count: number;
}

export interface Product {
  id: number;
  marketplace: Marketplace;
  store_name: string;
  external_id: string;
  title: string;
  brand: string | null;
  image_url: string | null;
  url: string;
  color: string | null;
  currency: string;
  data_source: string;
  offer_coverage: Capabilities["offer_coverage"];
  coverage_note: string | null;
  alert_emails: string[];
  attributes: Record<string, unknown>;
  created_at: string;
  monitoring: Monitoring | null;
  summary: PriceSummary;
  alerts_count: number;
  target_reached: boolean;
  has_variants: boolean;
}

export interface OfferPreview {
  offer_key: string;
  seller_name: string | null;
  variant_label: string | null;
  price: Money;
  mrp: Money;
  delivery_charge: Money;
  effective_price: Money;
  availability: Availability;
  condition: string | null;
  fulfilment: string | null;
  is_featured: boolean;
  is_eligible: boolean;
}

export interface Preview {
  marketplace: Marketplace;
  store_name: string;
  external_id: string;
  canonical_url: string;
  title: string;
  brand: string | null;
  image_url: string | null;
  color: string | null;
  headline_price: Money;
  headline_mrp: Money;
  discount_percent: Money;
  availability: Availability;
  lowest_eligible_price: Money;
  capabilities: Capabilities;
  offers: OfferPreview[];
  variants: { variant_key: string; label: string; is_available: boolean | null; lowest_price: Money }[];
  warnings: string[];
  fetched_at: string;
  existing_product_id: number | null;
}

export interface OfferRow {
  id: number;
  offer_key: string;
  seller_id: number | null;
  seller_name: string | null;
  seller_external_id: string | null;
  variant_id: number | null;
  variant_label: string | null;
  condition: string | null;
  fulfilment: string | null;
  offer_url: string | null;
  is_featured: boolean;
  is_listed: boolean;
  price: Money;
  mrp: Money;
  delivery_charge: Money;
  delivery_known: boolean;
  effective_price: Money;
  availability: Availability;
  is_eligible: boolean;
  last_checked_at: string | null;
  source_updated_at: string | null;
  previous_price: Money;
  price_change: Money;
  percent_change: Money;
  historical_min: Money;
  historical_max: Money;
  historical_avg: Money;
  observation_count: number;
}

export interface VariantRow {
  id: number;
  external_id: string;
  label: string;
  size: string | null;
  color: string | null;
  is_available: boolean | null;
  is_listed: boolean;
  current_price: Money;
  mrp: Money;
  availability: Availability;
  cheapest_seller: string | null;
  current_lowest: Money;
  current_highest: Money;
  current_average: Money;
  eligible_offers: number;
  previous_price: Money;
  price_change: Money;
  percent_change: Money;
  historical_min: Money;
  historical_max: Money;
  historical_avg: Money;
  observation_count: number;
  last_checked_at: string | null;
}

export interface Statistics {
  product_id: number;
  offer_coverage: string;
  coverage_note: string | null;
  eligibility_note: string;
  series_note: string;
  current: {
    lowest: Money; highest: Money; average: Money; spread: Money;
    cheapest_seller: string | null; most_expensive_seller: string | null;
    cheapest_variant?: string | null; most_expensive_variant?: string | null;
    eligible_offers: number; total_offers: number; featured_price: Money;
    availability: Availability; observed_at: string | null;
  };
  historical: { min: Money; max: Money; avg: Money; count: number; min_at: string | null; max_at: string | null;
    first_observed_at: string | null; last_observed_at: string | null };
  change: { current: Money; previous: Money; difference: Money; percent: Money; direction: Direction };
  since_first: { first_price: Money; difference: Money; percent: Money };
}

export type RangeKey = "24h" | "7d" | "30d" | "90d" | "all";

export interface HistoryPoint { t: string; price: Money; item_price: Money; delivery: Money; availability: Availability }
export interface HistorySeries { key: string; label: string; kind: string; points: HistoryPoint[]; min: Money; max: Money }
export interface History {
  product_id: number; range: RangeKey; kind: string; currency: string;
  downsampled: boolean; downsample_note: string | null; series: HistorySeries[];
}

export interface Execution {
  id: number; trigger: string; status: "success" | "failed" | "deferred"; started_at: string; finished_at: string | null;
  duration_ms: number | null; data_source: string | null; error_type: string | null; error_message: string | null;
  observations_count: number; offers_count: number; source_updated_at: string | null; warnings: string[];
}

export interface Observation {
  id: number; observed_at: string; source_updated_at: string | null; price: Money; effective_price: Money; mrp: Money;
  delivery_charge: Money; availability: Availability; data_source: string; seller_name: string | null;
  variant_label: string | null; offers_count: number | null; eligible_count: number | null;
}

export type AlertType = "target_price" | "percent_drop" | "cheapest_seller_change" | "seller_unavailable" | "seller_available"
  | "back_in_stock" | "out_of_stock";
export type AlertFrequency = "once" | "hourly" | "daily";
export interface Alert {
  id: number; product_id: number; alert_type: AlertType; scope: "cheapest" | "featured" | "seller" | "variant";
  seller_id: number | null; seller_name: string | null; variant_id: number | null; variant_label: string | null;
  target_price: Money; drop_percent: Money; is_enabled: boolean; frequency: AlertFrequency; trigger_count: number;
  last_triggered_at: string | null; last_notified_at: string | null; created_at: string; state: Record<string, unknown>;
}

export interface Notification {
  id: number; product_id: number | null; alert_id: number | null; alert_type: AlertType; channel: string;
  status: "pending" | "sent" | "failed" | "not_configured"; recipients: string | null; is_reminder: boolean;
  product_title: string; marketplace: string;
  seller_name: string | null; variant_label: string | null; previous_price: Money; new_price: Money;
  price_difference: Money; percent_change: Money; product_url: string | null; subject: string; body: string;
  body_html: string | null;
  error: string | null; event_at: string; created_at: string; sent_at: string | null;
}

export interface Dashboard {
  totals: {
    products: number; active_monitors: number; paused_monitors: number; stopped_monitors: number;
    price_drops: number; targets_reached: number; checks_24h: number; failures_24h: number; notifications_7d: number;
  };
  marketplaces: { code: string; name: string; count: number }[];
  price_drops: Product[];
  targets_reached: Product[];
  recent_updates: Product[];
  scheduler: { running: boolean; tick_seconds: number; next_dispatch_at: string | null };
  email_configured: boolean;
  default_recipient_configured: boolean;
}

export interface SettingField {
  name: string;
  section: "email" | "summary" | "amazon" | "general";
  label: string;
  kind: "text" | "email" | "emails" | "int" | "bool" | "choice" | "url" | "secret" | "time" | "timezone";
  help: string;
  choices: string[];
  source: "app" | "env" | "default";
  env_value_present: boolean;
  unreadable: boolean;
  is_set: boolean;
  value: string | number | boolean | null;
}

export interface SettingsResponse {
  fields: SettingField[];
  status: { email_ready: boolean; default_recipients: string[]; amazon_source: "keepa" | "page" };
}

export interface DealInsight {
  verdict: "unavailable" | "insufficient_data" | "lowest_seen" | "near_low" | "typical" | "above_typical" | "stable";
  message: string;
  current_price: string | null;
  low_30d: string | null;
  low_90d: string | null;
  high_90d: string | null;
  typical_90d: string | null;
  all_time_low: string | null;
  vs_typical_percent: string | null;
  days_with_data: number;
  tracking_since: string | null;
  mrp_warning: { previous_mrp: string; current_mrp: string; changed_after: string; message: string } | null;
}
