/** Settings → SSL thresholds and monitoring integrations (Prometheus, Grafana, Uptime Kuma). Tokens are write-only. */
import { useEffect, useState } from "react";
import { resetIntegrationLinks } from "../components/monitoring";
import { Field, StatusIcon, useUi } from "../components/ui";
import { api } from "../lib/api";
import { useLoad } from "../lib/hooks";

interface SslCfg { thresholds: number[]; check_hours: number; history_days: number }
interface Integration {
  enabled: boolean; url: string; verify_tls: boolean; token_set: boolean;
  auth?: "none" | "bearer" | "basic"; username?: string; disk_mountpoint?: string;
  server_link_template?: string; client_link_template?: string;
}
type Kind = "prometheus" | "grafana" | "uptime_kuma";

export function MonitoringSettings() {
  const { data } = useLoad(() => api.get<Record<Kind, Integration>>("/integrations"));
  return (
    <>
      <h2 style={{ margin: "24px 0 12px" }}>Monitoring</h2>
      <div className="grid grid-2">
        <SslCard />
        {data && <IntegrationCard kind="prometheus" title="Prometheus" initial={data.prometheus}
          help="Live CPU, RAM, disk, network, load, uptime (node_exporter) and containers (cAdvisor). Each server needs its Prometheus instance label (edit the server)." />}
        {data && <IntegrationCard kind="grafana" title="Grafana" initial={data.grafana}
          help="Adds “Grafana” buttons on server and client pages. Templates may use {server}, {instance} (servers) and {client}, {code} (clients). A URL set on a server or client wins." />}
        {data && <IntegrationCard kind="uptime_kuma" title="Uptime Kuma" initial={data.uptime_kuma}
          help="Shows the monitors you already run in Uptime Kuma (read from its /metrics endpoint with an API key). Nothing is created in Uptime Kuma." />}
      </div>
    </>
  );
}

function SslCard() {
  const { toast } = useUi();
  const { data, reload } = useLoad(() => api.get<SslCfg>("/settings/ssl"));
  const [f, setF] = useState<{ thresholds: string; check_hours: number; history_days: number } | null>(null);
  useEffect(() => { if (data) setF({ thresholds: data.thresholds.join(", "), check_hours: data.check_hours, history_days: data.history_days }); }, [data]);
  if (!f) return null;
  const save = async () => {
    const thresholds = f.thresholds.split(/[,\s]+/).filter(Boolean).map(Number);
    await api.put("/settings/ssl", { thresholds, check_hours: f.check_hours, history_days: f.history_days })
      .then(() => (toast("SSL settings saved"), reload())).catch((e) => toast(e.message, true));
  };
  return (
    <div className="card card-pad">
      <h2>SSL certificates</h2>
      <p className="small muted">Every registered domain is checked automatically. A certificate turns <b>yellow</b> at the largest threshold; each threshold is an alert step (alerts arrive with email notifications).</p>
      <div className="form-grid">
        <Field label="Warning thresholds (days)"><input value={f.thresholds} onChange={(e) => setF({ ...f, thresholds: e.target.value })} placeholder="30, 15, 7, 3" /></Field>
        <Field label="Re-read certificates every (hours)"><input type="number" min={1} max={168} value={f.check_hours} onChange={(e) => setF({ ...f, check_hours: +e.target.value })} /></Field>
        <Field label="Keep SSL check history (days)"><input type="number" min={30} max={1825} value={f.history_days} onChange={(e) => setF({ ...f, history_days: +e.target.value })} /></Field>
      </div>
      <div className="row" style={{ marginTop: 10 }}><span className="spacer" /><button className="btn primary" onClick={save}>Save</button></div>
    </div>
  );
}

function IntegrationCard({ kind, title, help, initial }: { kind: Kind; title: string; help: string; initial: Integration }) {
  const { toast } = useUi();
  const [f, setF] = useState(initial);
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const set = <K extends keyof Integration>(k: K, v: Integration[K]) => setF((p) => ({ ...p, [k]: v }));
  const tokenLabel = kind === "uptime_kuma" ? "API key" : kind === "prometheus" && f.auth === "basic" ? "Password" : "API token";
  const showToken = kind !== "prometheus" || f.auth !== "none";

  const save = async (clearToken = false) => {
    const { token_set: _t, ...rest } = f;
    const body = { ...rest, token: clearToken ? "" : token || null };
    try {
      const r = await api.put<Integration>(`/integrations/${kind}`, body);
      setF(r); setToken(""); resetIntegrationLinks();
      toast(`${title} settings saved`);
      return true;
    } catch (e) {
      toast((e as Error).message, true);
      return false;
    }
  };
  const test = async () => {
    setBusy(true);
    try {
      if (!(await save())) return;
      const r = await api.post<{ detail: string }>(`/integrations/${kind}/test`, {});
      toast(r.detail);
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="card card-pad">
      <div className="row"><h2 style={{ margin: 0 }}>{title}</h2><span className="spacer" />
        <span className={`badge ${f.enabled && f.url ? "ok" : "gray"}`}>{f.enabled && f.url ? <><StatusIcon tone="ok" /> enabled</> : "not configured"}</span></div>
      <p className="small muted">{help}</p>
      <div className="form-grid">
        <label className="check full"><input type="checkbox" checked={f.enabled} onChange={(e) => set("enabled", e.target.checked)} /> Enabled</label>
        <Field label="URL" full><input value={f.url} onChange={(e) => set("url", e.target.value)} placeholder={kind === "grafana" ? "https://grafana.your-company.example" : kind === "prometheus" ? "https://prometheus.internal:9090" : "https://status.your-company.example"} /></Field>
        {kind === "prometheus" && <>
          <Field label="Authentication"><select value={f.auth} onChange={(e) => set("auth", e.target.value as Integration["auth"])}><option value="none">None</option><option value="bearer">Bearer token</option><option value="basic">Basic (user + password)</option></select></Field>
          {f.auth === "basic" && <Field label="Username"><input value={f.username || ""} onChange={(e) => set("username", e.target.value)} /></Field>}
          <Field label="Disk mount point"><input className="mono" value={f.disk_mountpoint || "/"} onChange={(e) => set("disk_mountpoint", e.target.value)} /></Field>
        </>}
        {kind === "grafana" && <>
          <Field label="Server link template" full><input className="mono small" value={f.server_link_template || ""} onChange={(e) => set("server_link_template", e.target.value)} placeholder="https://grafana…/d/<uid>/node-exporter?var-instance={instance}" /></Field>
          <Field label="Client link template" full><input className="mono small" value={f.client_link_template || ""} onChange={(e) => set("client_link_template", e.target.value)} placeholder="https://grafana…/d/<uid>/client?var-client={code}" /></Field>
        </>}
        {showToken && <Field label={`${tokenLabel}${f.token_set ? " (saved — leave empty to keep)" : kind === "grafana" ? " (optional)" : ""}`} full>
          <div className="row"><input type="password" autoComplete="new-password" value={token} onChange={(e) => setToken(e.target.value)} placeholder={f.token_set ? "••••••••" : ""} style={{ flex: 1 }} />
            {f.token_set && <button type="button" className="btn sm" onClick={() => save(true)}>Clear</button>}</div>
        </Field>}
        <label className="check full"><input type="checkbox" checked={f.verify_tls} onChange={(e) => set("verify_tls", e.target.checked)} /> Verify TLS certificate</label>
      </div>
      <div className="row" style={{ marginTop: 10 }}><span className="spacer" />
        <button className="btn" disabled={busy || !f.enabled} onClick={test}>{busy ? "Testing…" : "Save & test"}</button>
        <button className="btn primary" onClick={() => save()}>Save</button></div>
    </div>
  );
}
