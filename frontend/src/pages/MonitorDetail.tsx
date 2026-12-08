/** One domain monitor: current status, response time, uptime, incidents, SSL expiry and the related client and server.
 *  Only real checks are shown: "No data yet" until the first check has run. */
import { ArrowLeft, Check, ExternalLink, History, Pause, Pencil, Play, Radar, X } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { MonitorIcon, RangePicker, SslBadge, TimeChart, UptimePct, monitorLabel, monitorState, monitorStateText } from "../components/monitoring";
import { ClientChip, Empty, EnvBadge, fmtDate, timeAgo, useUi } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useLoad } from "../lib/hooks";
import type { DowntimeEvent, MetricRange, MonitorOne, UptimeHistory } from "../lib/types";
import { DowntimeTable, SslHistory, useRecheck } from "./Monitoring";

type ChipClient = { name: string; color: string } | null;

export function MonitorDetail() {
  const { id } = useParams();
  const { can } = useAuth();
  const { toast } = useUi();
  const { data, error, reload } = useLoad(() => api.get<MonitorOne>(`/monitoring/domains/${id}`), [id]);
  const [range, setRange] = useState<MetricRange>("24h");
  const { data: hist, reload: reloadHist } = useLoad(() => api.get<UptimeHistory>(`/monitoring/domains/${id}/uptime?range=${range}`), [id, range]);
  const { data: events, reload: reloadEvents } = useLoad(() => api.get<DowntimeEvent[]>(`/monitoring/downtime?domain_id=${id}&days=90`), [id]);
  const { busy, run } = useRecheck(() => { reload(); reloadHist(); reloadEvents(); });
  const [name, setName] = useState<string | null>(null); // null = not renaming
  const [saving, setSaving] = useState(false);
  const [sslHist, setSslHist] = useState(false);

  const back = <div className="row" style={{ marginBottom: 12 }}><Link to="/monitoring" className="btn"><ArrowLeft /> Monitoring</Link></div>;
  if (error) return <>{back}<div className="alert danger">{error}</div></>;
  if (!data) return <>{back}<Empty>Loading…</Empty></>;
  const d = data.domain;
  const manage = can("monitoring.manage") || can("clients.update");
  const state = monitorState(d);
  const url = `${d.scheme}://${d.name}`;
  const pts = hist?.points || [];

  const update = async (body: { monitor_name?: string; monitor_enabled?: boolean }, done: string) => {
    setSaving(true);
    try {
      await api.put(`/monitoring/domains/${d.id}`, body);
      toast(done);
      setName(null);
      reload();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      {back}
      <div className="page-head mon-head">
        <MonitorIcon d={d} size={26} />
        <div>
          {name === null ? <h1>{monitorLabel(d)}</h1> : (
            <form className="row" onSubmit={(e) => { e.preventDefault(); update({ monitor_name: name.trim() }, "Monitor renamed"); }}>
              <input autoFocus value={name} maxLength={128} onChange={(e) => setName(e.target.value)} aria-label="Monitor name"
                placeholder="Empty = next number (Domain 1, Domain 2…)" style={{ minWidth: 300 }} />
              <button className="btn primary sm" disabled={saving}><Check /> Save</button>
              <button type="button" className="btn sm" onClick={() => setName(null)}><X /> Cancel</button>
            </form>
          )}
          <p className="row wrap" style={{ gap: 8, margin: "4px 0 0" }}>
            <a className="mono" href={url} target="_blank" rel="noopener noreferrer">{url} <ExternalLink size={13} /></a>
            <span className="muted">·</span><b className={`mon-text ${state}`}>{monitorStateText(d)}</b>
            {d.down_since && <span className="small muted">since {fmtDate(d.down_since, true)}</span>}
          </p>
        </div>
        <span className="spacer" />
        {manage && name === null && <button className="btn" onClick={() => setName(d.monitor_name || "")}><Pencil /> Rename</button>}
        {manage && (
          <button className="btn" disabled={saving} onClick={() => update({ monitor_enabled: !d.monitor_enabled }, d.monitor_enabled ? "Monitor paused" : "Monitor resumed")}>
            {d.monitor_enabled ? <><Pause /> Pause</> : <><Play /> Resume</>}
          </button>
        )}
        {can("monitoring.check") && d.monitor_enabled && (
          <button className="btn primary" disabled={busy === d.id} onClick={() => run(d)}><Radar /> {busy === d.id ? "Checking…" : "Check now"}</button>
        )}
      </div>

      <div className="grid grid-4" style={{ marginBottom: 16 }}>
        <div className="card stat">
          <div className="label">Current status</div>
          <div className="value" style={{ fontSize: 22 }}>{monitorStateText(d)}</div>
          <div className="sub">{d.checked_at ? <>{d.health_detail || "—"} · {timeAgo(d.checked_at)}</> : "No check has run yet"}</div>
        </div>
        <div className="card stat">
          <div className="label">Response time</div>
          <div className="value" style={{ fontSize: 22 }}>{d.latency_ms != null ? `${d.latency_ms} ms` : "No data"}</div>
          <div className="sub">{d.avg_latency_24h != null ? `average ${d.avg_latency_24h} ms (24 h)` : "No checks in the last 24 h"}</div>
        </div>
        <div className="card stat">
          <div className="label">Uptime</div>
          <div className="row wrap" style={{ gap: 10, marginTop: 8 }}>
            <span className="small">24 h <UptimePct value={d.uptime["24h"]} /></span>
            <span className="small">7 d <UptimePct value={d.uptime["7d"]} /></span>
            <span className="small">30 d <UptimePct value={d.uptime["30d"]} /></span>
          </div>
        </div>
        <div className="card stat">
          <div className="label">SSL certificate</div>
          {d.scheme === "http" ? (
            <><div className="value" style={{ fontSize: 22 }}>Not used</div><div className="sub">This domain is checked over http</div></>
          ) : (
            <>
              <div style={{ marginTop: 8 }}><SslBadge status={d.ssl_status} days={d.ssl_days_left} title={d.ssl_error} /></div>
              <div className="sub" style={{ marginTop: 6 }}>{d.ssl_expires_at ? `Expires ${fmtDate(d.ssl_expires_at)}` : "No data yet"}</div>
            </>
          )}
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-head"><h2>Response time</h2><span className="spacer" />
          <span className="small muted">{hist && hist.checks ? `${hist.checks} check${hist.checks === 1 ? "" : "s"} · uptime ` : ""}</span>
          {hist && hist.checks > 0 && <UptimePct value={hist.uptime_pct} />}
          <RangePicker value={range} onChange={setRange} />
        </div>
        <div className="card-pad">
          {pts.length ? (
            <TimeChart title="Response time" format={(v) => `${Math.round(v)} ms`}
              series={[{ key: "lat", label: "Response time", slot: 1, points: pts.map((p) => [new Date(p.t).getTime() / 1000, p.latency_ms]) }]} />
          ) : <Empty>{hist ? "No data yet for this range." : "Loading…"}</Empty>}
          {hist && Object.keys(hist.status_codes).length > 0 && (
            <div className="small" style={{ marginTop: 10 }}>HTTP status codes: {Object.entries(hist.status_codes).map(([k, v]) => <span key={k} className="badge gray" style={{ marginRight: 4 }}>{k === "none" ? "no answer" : k}: {v}</span>)}</div>
          )}
        </div>
      </div>

      <div className="grid grid-2">
        <div className="card">
          <div className="card-head"><h2>Recent events</h2><span className="spacer" /><span className="small muted">last 90 days</span></div>
          <div className="card-pad">{events ? <DowntimeTable events={events} hideDomain /> : <Empty>Loading…</Empty>}</div>
        </div>
        <div className="card card-pad">
          <h2>Details</h2>
          <dl className="kv">
            <dt>Client</dt><dd>{d.client ? <Link to={`/clients/${d.client.id}`}><ClientChip client={d.client as ChipClient} /></Link> : <span className="muted">—</span>}</dd>
            <dt>Server</dt><dd>{d.server ? <Link to={`/servers/${d.server.id}`}>{d.server.name}</Link> : <span className="muted">—</span>}</dd>
            <dt>Environment</dt><dd>{d.environment ? <EnvBadge env={d.environment as { name: string; color: string }} /> : <span className="muted">—</span>}</dd>
            <dt>Protocol</dt><dd className="mono">{d.scheme}</dd>
            <dt>Check every</dt><dd>{d.check_interval_min} min{d.monitor_enabled ? (d.next_check_at ? ` · next ${fmtDate(d.next_check_at, true)}` : " · next scheduler run") : " · paused"}</dd>
            <dt>DNS</dt><dd>{d.dns_ok == null ? <span className="muted">No data yet</span> : d.dns_ok ? <span className="mono">{d.resolved_ip}</span> : <span style={{ color: "var(--danger)" }}>does not resolve</span>}</dd>
            <dt>Last OK</dt><dd>{d.last_ok_at ? fmtDate(d.last_ok_at, true) : <span className="muted">—</span>}</dd>
            <dt>Last failure</dt><dd>{d.last_fail_at ? fmtDate(d.last_fail_at, true) : <span className="muted">—</span>}</dd>
            {d.scheme === "https" && <>
              <dt>SSL issuer</dt><dd>{d.ssl_issuer || <span className="muted">—</span>}</dd>
              <dt>SSL valid</dt><dd>{d.ssl_valid_from || d.ssl_expires_at ? `${fmtDate(d.ssl_valid_from)} → ${fmtDate(d.ssl_expires_at)}` : <span className="muted">No data yet</span>}{d.ssl_source === "manual" && <span className="small muted"> (typed in by hand)</span>}</dd>
              <dt>SSL checked</dt><dd>{d.ssl_checked_at ? timeAgo(d.ssl_checked_at) : <span className="muted">not yet</span>}{d.ssl_error && <div className="small" style={{ color: "var(--danger)" }}>{d.ssl_error}</div>}</dd>
            </>}
          </dl>
          {d.scheme === "https" && <div className="row" style={{ marginTop: 12 }}><button className="btn sm" onClick={() => setSslHist(true)}><History /> SSL history</button></div>}
        </div>
      </div>
      {sslHist && <SslHistory d={d} onClose={() => setSslHist(false)} />}
    </>
  );
}
