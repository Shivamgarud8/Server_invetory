import { Radar, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { PageHead } from "../components/Layout";
import {
  ExtLink, LiveTag, MonitorIcon, SslBadge, StateIcon, UptimePct, fmtBytes, fmtDuration, fmtPct, grafanaServerUrl, monitorLabel,
  monitorState, useIntegrationLinks, type MonitorState,
} from "../components/monitoring";
import { ClientChip, ClientChips, Empty, EnvBadge, HealthBadge, Modal, StatusIcon, fmtDate, timeAgo, useUi } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useLoad } from "../lib/hooks";
import type { DowntimeEvent, KumaMonitor, LiveState, MonitoredDomain, Server, ServerMetricsRow, SslCheckRow } from "../lib/types";
import { MonitoringSettings } from "./SettingsMonitoring";
import { ipOf } from "./Servers";

interface MonitorCfg { enabled: boolean; interval_minutes: number; snapshot_hour: number; last_check_at: string | null; uptime_history_days: number }
interface DomainsResp { thresholds: number[]; check_hours: number; domains: MonitoredDomain[] }
type Tab = "monitors" | "incidents" | "ssl" | "settings";
type View = "domains" | "servers" | "metrics" | "kuma";
type ChipClient = { name: string; color: string } | null;
const ORDER: Record<string, number> = { critical: 0, offline: 1, warning: 2, unknown: 3, healthy: 4 };
const SSL_ORDER: Record<string, number> = { expired: 0, invalid: 1, expiring: 2, unknown: 3, valid: 4 };
const STATE_ORDER: Record<MonitorState, number> = { down: 0, warn: 1, unknown: 2, up: 3, paused: 4 };

export function Monitoring() {
  const { can } = useAuth();
  const mon = can("monitoring.view");
  const [params, setParams] = useSearchParams();
  const tabs: [Tab, string, boolean][] = [
    ["monitors", "Monitors", true], ["incidents", "Incidents", mon], ["ssl", "SSL Certificates", mon],
    ["settings", "Settings", can("monitoring.manage") || can("reports.manage")],
  ];
  const views: [View, string, boolean][] = [
    ["domains", "Domains", mon], ["servers", "Servers", true], ["metrics", "Server metrics", mon], ["kuma", "Uptime Kuma", mon],
  ];
  const okTabs = tabs.filter((t) => t[2]);
  const okViews = views.filter((v) => v[2]);
  const tab = okTabs.find((t) => t[0] === params.get("tab"))?.[0] || "monitors";
  const view = okViews.find((v) => v[0] === params.get("view"))?.[0] || okViews[0][0];
  const go = (t: Tab, v?: View) => {
    const next = new URLSearchParams();
    if (t !== "monitors") next.set("tab", t);
    if (v && v !== okViews[0][0]) next.set("view", v);
    setParams(next, { replace: true });
  };
  const { data: dom, reload: rd } = useLoad(() => (mon ? api.get<DomainsResp>("/monitoring/domains") : Promise.resolve(null)));
  return (
    <>
      <PageHead title="Monitoring" sub="Uptime, SSL and server checks from your existing tools. Nothing is installed on servers." />
      <div className="tabs" role="tablist">{okTabs.map(([k, label]) => <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "active" : ""} onClick={() => go(k)}>{label}</button>)}</div>
      {tab === "monitors" && (
        <>
          {okViews.length > 1 && (
            <div className="seg" style={{ marginBottom: 14 }}>
              {okViews.map(([k, label]) => <button key={k} className={view === k ? "on" : ""} onClick={() => go("monitors", k)}>{label}</button>)}
            </div>
          )}
          {view === "domains" && dom && <DomainMonitors data={dom} reload={rd} />}
          {view === "servers" && <Reachability onChecked={rd} />}
          {view === "metrics" && <ServerMetrics />}
          {view === "kuma" && <KumaTab />}
        </>
      )}
      {tab === "incidents" && <DowntimeTab />}
      {tab === "ssl" && dom && <SslTab data={dom} reload={rd} />}
      {tab === "settings" && (
        <>
          {can("reports.manage") && <AutoCheckSettings />}
          {can("monitoring.manage") && <MonitoringSettings />}
        </>
      )}
    </>
  );
}

// ---------------------------------------------------------------- domain monitors

function DomainMonitors({ data, reload }: { data: DomainsResp; reload: () => void }) {
  const { can } = useAuth();
  const { busy, run } = useRecheck(reload);
  const [q, setQ] = useState("");
  const needle = q.trim().toLowerCase();
  const all = data.domains;
  const rows = all
    .filter((d) => !needle || [d.name, d.monitor_name, d.client?.name, d.server?.name].some((x) => x?.toLowerCase().includes(needle)))
    .sort((a, b) => STATE_ORDER[monitorState(a)] - STATE_ORDER[monitorState(b)]
      || monitorLabel(a).localeCompare(monitorLabel(b), undefined, { numeric: true }));
  const count = (...st: MonitorState[]) => all.filter((d) => st.includes(monitorState(d))).length;
  return (
    <>
      <div className="grid grid-4" style={{ marginBottom: 16 }}>
        <div className="card stat"><div className="label"><StateIcon state="up" size={14} /> Up</div><div className="value">{count("up")}</div></div>
        <div className="card stat danger"><div className="label"><StateIcon state="down" size={14} /> Down</div><div className="value">{count("down")}</div></div>
        <div className="card stat warn"><div className="label"><StateIcon state="warn" size={14} /> Warning</div><div className="value">{count("warn")}</div></div>
        <div className="card stat"><div className="label"><StateIcon state="unknown" title="No data or paused" size={14} /> No data / paused</div><div className="value">{count("unknown", "paused")}</div></div>
      </div>
      <div className="card">
        <div className="card-head"><h2>Domain monitors</h2><span className="spacer" />
          <span className="small muted">Every domain is checked automatically; one retry before it counts as down</span></div>
        <div className="filters"><input type="search" placeholder="Search monitor, domain, client, server…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search monitors" /></div>
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th style={{ width: 46 }}><span className="sr-only">Status</span></th><th>Monitor</th><th>Client</th><th>Server</th><th>Response</th><th>Uptime 24h</th><th>SSL</th><th>Last check</th><th /></tr></thead>
            <tbody>{rows.map((d) => (
              <tr key={d.id}>
                <td><MonitorIcon d={d} /></td>
                <td><Link to={`/monitoring/domains/${d.id}`}><b>{monitorLabel(d)}</b></Link><div className="small muted mono">{d.scheme}://{d.name}</div></td>
                <td><ClientChip client={d.client as ChipClient} /></td>
                <td>{d.server ? <Link to={`/servers/${d.server.id}`}>{d.server.name}</Link> : <span className="muted">—</span>}</td>
                <td className="small">{d.latency_ms != null ? `${d.latency_ms} ms` : <span className="muted">—</span>}</td>
                <td><UptimePct value={d.uptime["24h"]} /></td>
                <td><SslBadge status={d.ssl_status} days={d.ssl_days_left} title={d.ssl_error} /></td>
                <td className="small muted">{!d.monitor_enabled ? "Paused" : d.checked_at ? timeAgo(d.checked_at) : "No data yet"}</td>
                <td className="right">{can("monitoring.check") && d.monitor_enabled && <button className="btn sm" disabled={busy === d.id} onClick={() => run(d)}>{busy === d.id ? "…" : "Check"}</button>}</td>
              </tr>
            ))}</tbody>
          </table>
          {!all.length && <Empty>No domains yet. Add one under Domains: it is monitored automatically.</Empty>}
          {!!all.length && !rows.length && <Empty>No monitor matches the search.</Empty>}
        </div>
      </div>
    </>
  );
}

// ---------------------------------------------------------------- reachability (TCP) + automatic check settings

function Reachability({ onChecked }: { onChecked: () => void }) {
  const { toast } = useUi();
  const { data: servers, reload: rs } = useLoad(() => api.get<Server[]>("/servers"));
  const { data: cfg, reload: rc } = useLoad(() => api.get<MonitorCfg>("/monitoring/settings"));
  const [busy, setBusy] = useState(false);

  const checkAll = async () => {
    setBusy(true);
    try {
      const r = await api.post<{ servers: number; domains: number }>("/monitoring/check", {});
      toast(`Checked ${r.servers} servers and ${r.domains} domains`);
      rs(); rc(); onChecked();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };
  const counts = (servers || []).reduce<Record<string, number>>((a, s) => ({ ...a, [s.health_status]: (a[s.health_status] || 0) + 1 }), {});
  const sorted = [...(servers || [])].sort((a, b) => (ORDER[a.health_status] ?? 9) - (ORDER[b.health_status] ?? 9) || a.name.localeCompare(b.name));

  return (
    <>
      <div className="row wrap" style={{ marginBottom: 12 }}>
        <span className="spacer" />
        <button className="btn primary" disabled={busy} onClick={checkAll}>{busy ? "Checking…" : <><Radar /> Check everything now</>}</button>
      </div>
      <div className="grid grid-4" style={{ marginBottom: 16 }}>
        {(["healthy", "warning", "critical", "unknown"] as const).map((k) => (
          <div key={k} className={`card stat ${k === "critical" ? "danger" : k === "warning" ? "warn" : ""}`}>
            <div className="label">{k}</div><div className="value">{(counts[k] || 0) + (k === "critical" ? counts.offline || 0 : 0)}</div>
          </div>
        ))}
      </div>
      <div className="alert info" style={{ marginBottom: 16 }}>
        <b>How to read this:</b> servers are checked by opening a TCP connection to their SSH port (primary IP first).
        <b> unknown</b> = no answer (firewall, VPN or really down — not proof of an outage). <b>warning</b> = host answers but the port is closed.
        CPU, RAM and containers come from Prometheus under <i>Server metrics</i> when it is configured.
      </div>
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-head"><h2>Servers</h2><span className="spacer" /><span className="small muted">{cfg?.last_check_at ? `Last automatic check ${timeAgo(cfg.last_check_at)}` : "Not checked yet"}</span></div>
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>Status</th><th>Server</th><th>Client</th><th>Env</th><th>Checked address</th><th>Detail</th><th>Checked</th></tr></thead>
            <tbody>{sorted.map((s) => (
              <tr key={s.id}>
                <td><HealthBadge status={s.health_status} /></td>
                <td><Link to={`/servers/${s.id}`}><b>{s.name}</b></Link><div className="small muted">{s.roles.join(", ")}</div></td>
                <td><ClientChips clients={s.clients} /></td>
                <td><EnvBadge env={s.environment} /></td>
                <td className="mono small">{(s.primary_ip || ipOf(s, "private") || ipOf(s, "vpn") || ipOf(s, "public") || s.hostname || "—").split(",")[0]}:{s.ssh_port || 22}</td>
                <td className="small">{s.health_detail || "—"}</td>
                <td className="small muted">{timeAgo(s.health_checked_at)}</td>
              </tr>
            ))}</tbody>
          </table>
          {servers && !servers.length && <Empty>No servers.</Empty>}
        </div>
      </div>
    </>
  );
}

// ---------------------------------------------------------------- Settings tab: automatic checks

function AutoCheckSettings() {
  const { toast } = useUi();
  const { data: cfg, reload } = useLoad(() => api.get<MonitorCfg>("/monitoring/settings"));
  const [f, setF] = useState<MonitorCfg | null>(null);
  useEffect(() => setF(cfg), [cfg]);
  if (!f) return null;
  const save = async () => {
    await api.put("/monitoring/settings", { enabled: f.enabled, interval_minutes: f.interval_minutes, snapshot_hour: f.snapshot_hour, uptime_history_days: f.uptime_history_days })
      .then(() => (toast("Monitoring settings saved"), reload())).catch((e) => toast(e.message, true));
  };
  return (
    <div className="card card-pad row wrap" style={{ gap: 18, marginBottom: 16 }}>
      <b>Automatic checks</b>
      <label className="check"><input type="checkbox" checked={f.enabled} onChange={(e) => setF({ ...f, enabled: e.target.checked })} /> enabled</label>
      <label className="check">servers every <input type="number" min={1} max={1440} value={f.interval_minutes} onChange={(e) => setF({ ...f, interval_minutes: +e.target.value })} style={{ width: 80 }} /> minutes</label>
      <label className="check">daily config snapshot at <input type="number" min={0} max={23} value={f.snapshot_hour} onChange={(e) => setF({ ...f, snapshot_hour: +e.target.value })} style={{ width: 70 }} />:00</label>
      <label className="check">keep uptime history <input type="number" min={7} max={730} value={f.uptime_history_days} onChange={(e) => setF({ ...f, uptime_history_days: +e.target.value })} style={{ width: 80 }} /> days</label>
      <span className="spacer" />
      <button className="btn" onClick={save}>Save</button>
      <div className="small muted" style={{ flexBasis: "100%" }}>Each domain has its own check interval (edit the domain). SSL certificates are re-read every few hours (SSL certificates card below).</div>
    </div>
  );
}

// ---------------------------------------------------------------- server metrics (Prometheus)

function ServerMetrics() {
  const links = useIntegrationLinks();
  const { data, reload, loading } = useLoad(() => api.get<{ prometheus: string; error: string | null; servers: ServerMetricsRow[] }>("/monitoring/servers"));
  if (!data) return <Empty>{loading ? "Loading…" : "Could not load metrics."}</Empty>;
  const cell = (r: ServerMetricsRow, v: number | null | undefined, fmt: (x: number) => string) =>
    r.live_state === "live" && v != null ? fmt(v) : <span className="muted">—</span>;
  return (
    <>
      {data.prometheus === "not_configured" && <div className="alert info" style={{ marginBottom: 12 }}>Prometheus is <b>not configured</b>. Add its URL under Monitoring → Settings to see live CPU, RAM, disk, network and containers. Values marked <i>manual</i> were typed into the inventory.</div>}
      {data.error && <div className="alert danger" style={{ marginBottom: 12 }}>Prometheus query failed: {data.error}. No values are shown rather than stale or invented ones.</div>}
      <div className="card">
        <div className="card-head"><h2>Servers</h2><span className="spacer" /><button className="btn sm" onClick={reload}><RefreshCw /> Refresh</button></div>
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>Server</th><th>Source</th><th>Up</th><th>CPU</th><th>RAM</th><th>Disk</th><th>Load</th><th>Net in / out</th><th>Containers</th><th>Uptime</th><th /></tr></thead>
            <tbody>{data.servers.map((r) => {
              const l = r.live || {};
              return (
                <tr key={r.id}>
                  <td><Link to={`/servers/${r.id}`}><b>{r.name}</b></Link><div className="small muted">{r.environment?.name} · <span className="mono">{r.prometheus_instance || "no instance label"}</span></div></td>
                  <td><LiveTag state={r.live_state as LiveState} /></td>
                  <td>{r.live_state === "live" && l.up != null ? (l.up >= 1 ? <span className="badge ok"><StatusIcon tone="ok" /> up</span> : <span className="badge danger"><StatusIcon tone="danger" /> down</span>) : <span className="muted">—</span>}</td>
                  <td>{cell(r, l.cpu_pct, (v) => fmtPct(v))}{r.manual?.cpu_cores ? <div className="small muted">{r.manual.cpu_cores} cores <LiveTag state="manual" /></div> : null}</td>
                  <td>{cell(r, l.ram_pct, (v) => fmtPct(v))}{r.manual?.ram_gb ? <div className="small muted">{r.manual.ram_gb} GB <LiveTag state="manual" /></div> : null}</td>
                  <td>{cell(r, l.disk_pct, (v) => fmtPct(v))}{r.manual?.disk_gb ? <div className="small muted">{r.manual.disk_gb} GB <LiveTag state="manual" /></div> : null}</td>
                  <td>{cell(r, l.load1, (v) => v.toFixed(2))}</td>
                  <td className="small">{r.live_state === "live" ? `${fmtBytes(l.net_in_bps, true)} / ${fmtBytes(l.net_out_bps, true)}` : <span className="muted">—</span>}</td>
                  <td>{r.cadvisor_instance ? cell(r, l.containers, (v) => String(v)) : <span className="muted small">no cAdvisor</span>}</td>
                  <td className="small">{cell(r, l.uptime_s, fmtDuration)}</td>
                  <td><ExtLink href={grafanaServerUrl(links, r)}>Grafana</ExtLink></td>
                </tr>
              );
            })}</tbody>
          </table>
          {!data.servers.length && <Empty>No servers.</Empty>}
        </div>
      </div>
    </>
  );
}

// ---------------------------------------------------------------- SSL

export function useRecheck(reload: () => void) {
  const { toast } = useUi();
  const [busy, setBusy] = useState<number | null>(null);
  const run = async (d: MonitoredDomain) => {
    setBusy(d.id);
    try {
      const r = await api.post<{ ssl_status: string; health_status: string; detail: string }>(`/monitoring/domains/${d.id}/recheck`, {});
      toast(`${monitorLabel(d)}: ${r.detail || r.health_status}${r.ssl_status === "not_used" ? "" : `, SSL ${r.ssl_status}`}`);
      reload();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(null);
    }
  };
  return { busy, run };
}

function SslTab({ data, reload }: { data: DomainsResp; reload: () => void }) {
  const { can } = useAuth();
  const { busy, run } = useRecheck(reload);
  const [hist, setHist] = useState<MonitoredDomain | null>(null);
  const https = data.domains.filter((d) => d.scheme === "https");
  const plain = data.domains.length - https.length;
  const rows = [...https].sort((a, b) => (SSL_ORDER[a.ssl_status] ?? 9) - (SSL_ORDER[b.ssl_status] ?? 9) || (a.ssl_days_left ?? 1e9) - (b.ssl_days_left ?? 1e9));
  const count = (s: string) => https.filter((d) => d.ssl_status === s).length;
  return (
    <>
      <div className="grid grid-4" style={{ marginBottom: 16 }}>
        <div className="card stat"><div className="label"><StatusIcon tone="ok" /> valid</div><div className="value">{count("valid")}</div></div>
        <div className="card stat warn"><div className="label"><StatusIcon tone="warn" /> expiring (≤ {Math.max(...data.thresholds)}d)</div><div className="value">{count("expiring")}</div></div>
        <div className="card stat danger"><div className="label"><StatusIcon tone="danger" /> expired / invalid</div><div className="value">{count("expired") + count("invalid")}</div></div>
        <div className="card stat"><div className="label"><StatusIcon tone="gray" /> unknown</div><div className="value">{count("unknown")}</div></div>
      </div>
      <div className="card">
        <div className="card-head"><h2>Certificates</h2><span className="spacer" /><span className="small muted">Thresholds {data.thresholds.join(" / ")} days · re-read every {data.check_hours}h</span></div>
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>Status</th><th>Monitor</th><th>Client</th><th>Issuer</th><th>Valid from</th><th>Expires</th><th>HTTPS</th><th>Checked</th><th /></tr></thead>
            <tbody>{rows.map((d) => (
              <tr key={d.id}>
                <td><SslBadge status={d.ssl_status} days={d.ssl_days_left} title={d.ssl_error} />{d.ssl_threshold ? <div className="small muted">within {d.ssl_threshold}-day alert</div> : null}</td>
                <td><Link to={`/monitoring/domains/${d.id}`}><b>{monitorLabel(d)}</b></Link><div className="small muted mono">{d.name}</div>{!d.monitor_enabled && <div className="small muted">paused</div>}</td>
                <td><ClientChip client={d.client as ChipClient} /></td>
                <td className="small">{d.ssl_issuer || <span className="muted">—</span>}</td>
                <td className="small">{fmtDate(d.ssl_valid_from)}</td>
                <td className="small">{fmtDate(d.ssl_expires_at)}{d.ssl_source === "manual" && <> <span className="live-tag manual" title="Typed in by hand; replaced by the certificate's date after the first successful check">manual</span></>}</td>
                <td>{d.https_ok == null ? <span className="muted">—</span> : d.https_ok ? <span className="badge ok"><StatusIcon tone="ok" /> OK</span> : <span className="badge danger" title={d.ssl_error || ""}><StatusIcon tone="danger" /> Fail</span>}</td>
                <td className="small muted">{timeAgo(d.ssl_checked_at)}{d.ssl_error && <div className="small" style={{ color: "var(--danger)" }}>{d.ssl_error}</div>}
                  <div>next: {d.monitor_enabled ? (d.ssl_next_check_at ? fmtDate(d.ssl_next_check_at, true) : "next scheduler run") : "paused"}</div></td>
                <td><div className="row" style={{ gap: 4 }}>
                  {can("monitoring.check") && <button className="btn sm" disabled={busy === d.id} onClick={() => run(d)}>{busy === d.id ? "…" : "Recheck"}</button>}
                  <button className="btn sm ghost" onClick={() => setHist(d)}>History</button>
                </div></td>
              </tr>
            ))}</tbody>
          </table>
          {!rows.length && <Empty>No https domains yet. Every https domain added under Domains is checked automatically.</Empty>}
        </div>
        {plain > 0 && <div className="card-pad small muted">{plain} http domain{plain === 1 ? "" : "s"} not listed: SSL is not used for http.</div>}
      </div>
      {hist && <SslHistory d={hist} onClose={() => setHist(null)} />}
    </>
  );
}

export function SslHistory({ d, onClose }: { d: MonitoredDomain; onClose: () => void }) {
  const { data } = useLoad(() => api.get<SslCheckRow[]>(`/monitoring/domains/${d.id}/ssl-checks`), [d.id]);
  return (
    <Modal title={`SSL history · ${monitorLabel(d)}`} onClose={onClose} wide>
      <div className="table-wrap">
        <table className="tbl">
          <thead><tr><th>Checked</th><th>Status</th><th>Issuer</th><th>Valid to</th><th>Days left</th><th>Error</th><th>By</th></tr></thead>
          <tbody>{(data || []).map((r, i) => (
            <tr key={i}><td className="small">{fmtDate(r.checked_at, true)}</td><td><SslBadge status={r.status} /></td><td className="small">{r.issuer || "—"}</td>
              <td className="small">{fmtDate(r.valid_to)}</td><td>{r.days_left ?? "—"}</td><td className="small">{r.error || "—"}</td><td className="small muted">{r.triggered_by}</td></tr>
          ))}</tbody>
        </table>
        {data && !data.length && <Empty>Not checked yet.</Empty>}
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------- incidents (downtime)

export function DowntimeTable({ events, hideDomain }: { events: DowntimeEvent[]; hideDomain?: boolean }) {
  if (!events.length) return <Empty>No downtime recorded.</Empty>;
  return (
    <div className="table-wrap">
      <table className="tbl">
        <thead><tr>{!hideDomain && <><th>Monitor</th><th>Client</th></>}<th>Started</th><th>Ended</th><th>Duration</th><th>Cause</th></tr></thead>
        <tbody>{events.map((e) => (
          <tr key={e.id}>
            {!hideDomain && <>
              <td>{e.domain ? <><Link to={`/monitoring/domains/${e.domain.id}`}><b>{monitorLabel(e.domain)}</b></Link><div className="small muted mono">{e.domain.name}</div></> : "—"}</td>
              <td><ClientChip client={e.client as ChipClient} /></td>
            </>}
            <td className="small">{fmtDate(e.started_at, true)}</td>
            <td className="small">{e.ended_at ? fmtDate(e.ended_at, true) : <span className="badge danger"><StatusIcon tone="danger" /> ongoing</span>}</td>
            <td>{fmtDuration(e.duration_s)}</td>
            <td className="small">{e.cause || "—"}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function DowntimeTab() {
  const [days, setDays] = useState(30);
  const { data } = useLoad(() => api.get<DowntimeEvent[]>(`/monitoring/downtime?days=${days}`), [days]);
  return (
    <div className="card">
      <div className="card-head"><h2>Incidents</h2><span className="spacer" />
        <select value={days} onChange={(e) => setDays(+e.target.value)} style={{ width: "auto" }} aria-label="Period">{[1, 7, 30, 90].map((d) => <option key={d} value={d}>last {d} days</option>)}</select>
      </div>
      <div className="card-pad"><DowntimeTable events={data || []} /></div>
    </div>
  );
}

// ---------------------------------------------------------------- Uptime Kuma

const KUMA_STYLE: Record<string, string> = { up: "ok", down: "danger", pending: "warn", maintenance: "gray", unknown: "gray" };

function KumaTab() {
  const links = useIntegrationLinks();
  const { data, reload } = useLoad(() => api.get<{ state: string; error?: string; monitors: KumaMonitor[] }>("/monitoring/uptime-kuma"));
  if (!data) return <Empty>Loading…</Empty>;
  if (data.state === "not_configured") return <div className="alert info">Uptime Kuma is <b>not configured</b>. Add its URL and API key under Monitoring → Settings to show its monitors here.</div>;
  if (data.state === "error") return <div className="alert danger">Uptime Kuma could not be reached: {data.error}</div>;
  return (
    <div className="card">
      <div className="card-head"><h2>Uptime Kuma monitors</h2><span className="spacer" />
        {links?.uptime_kuma.url && <ExtLink href={links.uptime_kuma.url}>Open Uptime Kuma</ExtLink>}
        <button className="btn sm" onClick={reload}><RefreshCw /> Refresh</button></div>
      <div className="table-wrap">
        <table className="tbl">
          <thead><tr><th>Status</th><th>Monitor</th><th>Type</th><th>Target</th><th>Response</th><th>In CloudOps</th></tr></thead>
          <tbody>{data.monitors.map((m, i) => (
            <tr key={i}>
              <td>{m.status ? <span className={`badge ${KUMA_STYLE[m.status] || "gray"}`}>{m.status}</span> : <span className="muted">—</span>}</td>
              <td><b>{m.name}</b></td><td className="small">{m.type}</td>
              <td className="mono small">{m.url || m.hostname || "—"}</td>
              <td className="small">{m.response_time_ms != null ? `${m.response_time_ms} ms` : "—"}</td>
              <td className="small">{m.domain_id ? <span className="badge ok"><StatusIcon tone="ok" /> registered domain</span> : <span className="muted">not a registered domain</span>}</td>
            </tr>
          ))}</tbody>
        </table>
        {!data.monitors.length && <Empty>Uptime Kuma returned no monitors.</Empty>}
      </div>
    </div>
  );
}
