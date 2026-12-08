/** Shared monitoring pieces: SSL/uptime badges, live-vs-manual labels, Grafana links and time-series charts.
 *  Charts only ever plot data returned by a configured source; with no data they say so (no placeholder lines). */
import { ExternalLink, Signal } from "lucide-react";
import { Suspense, lazy, useEffect, useState, type ComponentProps } from "react";
import { api } from "../lib/api";
import type { IntegrationLinks, LiveState, MetricRange, MonitoredDomain, SslStatus } from "../lib/types";
import { StatusIcon, type Tone } from "./ui";

// ---------------------------------------------------------------- formatting

export const fmtPct = (v: number | null | undefined, digits = 1) => (v == null ? "—" : `${v.toFixed(digits)}%`);
export function fmtBytes(v: number | null | undefined, perSec = false) {
  if (v == null) return "—";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0, n = v;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(n >= 100 || i === 0 ? 0 : 1)} ${u[i]}${perSec ? "/s" : ""}`;
}
export function fmtDuration(s: number | null | undefined) {
  if (s == null) return "—";
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${Math.max(m, 0)}m`;
}

// ---------------------------------------------------------------- badges

const SSL_STYLE: Record<SslStatus, [Tone, string]> = {
  valid: ["ok", "Valid"], expiring: ["warn", "Expiring"], expired: ["danger", "Expired"],
  invalid: ["danger", "Invalid"], unknown: ["gray", "Unknown"], not_used: ["gray", "Not used"],
};

export function SslBadge({ status, days, title }: { status: SslStatus; days?: number | null; title?: string | null }) {
  const [tone, label] = SSL_STYLE[status] || SSL_STYLE.unknown;
  const extra = days == null || status === "unknown" || status === "not_used" ? "" : days < 0 ? ` · ${-days}d ago` : ` · ${days}d`;
  return <span className={`badge ${tone}`} title={title || undefined}><StatusIcon tone={tone} /> {label}{extra}</span>;
}

// ---------------------------------------------------------------- domain monitors

/** Colour of a monitor, from its latest real check only: green up, red down, yellow warning (SSL near expiry),
 *  grey no check yet, unknown or paused. */
export type MonitorState = "up" | "down" | "warn" | "unknown" | "paused";
const STATE_TEXT: Record<MonitorState, string> = { up: "Up", down: "Down", warn: "Warning", unknown: "Unknown", paused: "Paused" };

export function monitorState(d: MonitoredDomain): MonitorState {
  if (!d.monitor_enabled) return "paused";
  if (!d.checked_at || d.health_status === "unknown") return "unknown";
  if (d.down_since || d.health_status === "critical" || d.health_status === "offline") return "down";
  if (d.health_status === "warning" || d.ssl_threshold != null || ["expiring", "expired", "invalid"].includes(d.ssl_status)) return "warn";
  return "up";
}

export function monitorStateText(d: MonitoredDomain) {
  const st = monitorState(d);
  if (st === "unknown" && !d.checked_at) return "No data yet";
  if (st === "warn" && d.ssl_status !== "valid" && d.ssl_status !== "not_used") return `SSL ${d.ssl_status}${d.ssl_days_left != null ? ` (${d.ssl_days_left} days)` : ""}`;
  return STATE_TEXT[st];
}

export const monitorLabel = (d: { name: string; monitor_name: string | null }) => d.monitor_name || d.name;

export function StateIcon({ state, title, size = 18 }: { state: MonitorState; title?: string; size?: number }) {
  const text = title || STATE_TEXT[state];
  return <span className={`mon-ico ${state}`} role="img" aria-label={text} title={text}><Signal size={size} aria-hidden /></span>;
}

export function MonitorIcon({ d, size }: { d: MonitoredDomain; size?: number }) {
  return <StateIcon state={monitorState(d)} title={monitorStateText(d)} size={size} />;
}

export function UptimePct({ value }: { value: number | null | undefined }) {
  if (value == null) return <span className="muted">—</span>;
  const cls = value >= 99.5 ? "ok" : value >= 95 ? "warn" : "danger";
  return <span className={`badge ${cls}`}>{value.toFixed(value === 100 ? 0 : 2)}%</span>;
}

const LIVE_TEXT: Record<LiveState, [string, string]> = {
  live: ["live", "Live from Prometheus"], no_data: ["off", "Prometheus returned no data for this instance label"],
  no_instance: ["off", "No Prometheus instance label set on this server"],
  not_configured: ["off", "Prometheus is not configured (Monitoring → Settings)"], error: ["off", "Prometheus query failed"],
};
export function LiveTag({ state }: { state: LiveState | "manual" }) {
  if (state === "manual") return <span className="live-tag manual" title="Typed in by hand, not measured">manual</span>;
  const [cls, title] = LIVE_TEXT[state];
  const text = { live: "live", no_data: "no data", no_instance: "not linked", not_configured: "not configured", error: "unavailable" }[state];
  return <span className={`live-tag ${cls}`} title={title}>{text}</span>;
}

// ---------------------------------------------------------------- integration links

let linksCache: Promise<IntegrationLinks | null> | null = null;
export function useIntegrationLinks() {
  const [links, setLinks] = useState<IntegrationLinks | null>(null);
  useEffect(() => {
    linksCache = linksCache || api.get<IntegrationLinks>("/integrations/links").catch(() => null);
    linksCache.then(setLinks);
  }, []);
  return links;
}
export const resetIntegrationLinks = () => { linksCache = null; };

function fill(tpl: string, vals: Record<string, string>) {
  return tpl.replace(/\{(\w+)\}/g, (_, k) => encodeURIComponent(vals[k] ?? ""));
}
export function grafanaServerUrl(links: IntegrationLinks | null, s: { name: string; grafana_url: string | null; prometheus_instance: string | null }) {
  if (s.grafana_url) return s.grafana_url;
  const g = links?.grafana;
  if (!g?.enabled || !g.server_link_template) return null;
  if (g.server_link_template.includes("{instance}") && !s.prometheus_instance) return null;
  return fill(g.server_link_template, { server: s.name, instance: s.prometheus_instance || "" });
}
export function grafanaClientUrl(links: IntegrationLinks | null, c: { name: string; code?: string | null; grafana_url: string | null }) {
  if (c.grafana_url) return c.grafana_url;
  const g = links?.grafana;
  if (!g?.enabled || !g.client_link_template) return null;
  return fill(g.client_link_template, { client: c.name, code: c.code || c.name });
}
export function ExtLink({ href, children }: { href: string | null; children: React.ReactNode }) {
  if (!href) return null;
  return <a className="btn sm" href={href} target="_blank" rel="noopener noreferrer">{children} <ExternalLink /></a>;
}

// ---------------------------------------------------------------- charts

export const RANGES: MetricRange[] = ["1h", "6h", "24h", "7d", "30d"];
export function RangePicker({ value, onChange, options = RANGES }: { value: MetricRange; onChange: (r: MetricRange) => void; options?: MetricRange[] }) {
  return (
    <span className="range-pick" role="group" aria-label="Time range">
      {options.map((r) => <button key={r} type="button" className={r === value ? "on" : ""} onClick={() => onChange(r)}>{r}</button>)}
    </span>
  );
}

// Recharts is loaded only when a chart is shown (keeps it out of the main bundle)
const LazyChart = lazy(() => import("./TimeChart").then((m) => ({ default: m.TimeChart })));
export type { SeriesDef } from "./TimeChart";
export function TimeChart(props: ComponentProps<typeof LazyChart>) {
  return <Suspense fallback={<div className="card chart-card"><div className="empty small">Loading chart…</div></div>}><LazyChart {...props} /></Suspense>;
}
