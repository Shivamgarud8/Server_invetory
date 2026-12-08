import { ArrowLeft, FileJson } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { PageHead } from "../components/Layout";
import { SecretCell } from "../components/SecretCell";
import { ClientChip, ClientChips, Empty, EnvBadge, HealthBadge, RoleChips, SharedBadge, StatusBadge, StatusIcon, TagChips, fmtDate, timeAgo, useUi } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useLoad } from "../lib/hooks";
import { ExtLink, LiveTag, RangePicker, TimeChart, fmtBytes, fmtDuration, fmtPct, grafanaServerUrl, useIntegrationLinks } from "../components/monitoring";
import type { AuditEntry, Credential, Deployment, MetricRange, Server, ServerMetricHistory } from "../lib/types";
import { IP_TYPE_LABEL, ServerForm, useRoleNames } from "./Servers";

export function ServerDetail() {
  const { id } = useParams();
  const nav = useNavigate();
  const { can } = useAuth();
  const { toast, confirm } = useUi();
  const { data: s, error, reload } = useLoad(() => api.get<Server>(`/servers/${id}`), [id]);
  const { data: creds } = useLoad(() => (can("credentials.view") ? api.get<Credential[]>("/credentials", { server_id: id }) : Promise.resolve([])), [id]);
  const { data: deps } = useLoad(() => (can("versions.view") ? api.get<Deployment[]>("/deployments", { server_id: id }) : Promise.resolve([])), [id]);
  const { data: history } = useLoad(
    () => (can("audit.view") ? api.get<{ items: AuditEntry[] }>("/audit-logs", { entity_type: "server", entity_id: id, page_size: 20 }).then((r) => r.items) : Promise.resolve([])),
    [id],
  );
  const [editing, setEditing] = useState(false);
  const roleNames = useRoleNames();
  const links = useIntegrationLinks();

  if (error) return <div className="card card-pad empty">{error}</div>;
  if (!s) return null;

  const remove = async () => {
    if (!(await confirm(`Delete server ${s.name}?`, <p>Linked credentials and deployments are kept but unlinked from this server.</p>))) return;
    try {
      await api.del(`/servers/${s.id}`);
      toast("Server deleted");
      nav("/servers");
    } catch (e) {
      toast((e as Error).message, true);
    }
  };

  const spec = s.spec;
  return (
    <>
      <PageHead title={s.name} sub={<span className="row wrap"><ClientChips clients={s.clients} /><SharedBadge shared={s.shared} count={s.clients.length} /><EnvBadge env={s.environment} /> <StatusBadge status={s.status} /> <HealthBadge status={s.health_status} detail={s.health_detail} at={s.health_checked_at} /> <RoleChips roles={s.roles} names={roleNames} /> <span>{s.server_type}</span> <TagChips tags={s.tags} /></span>}>
        <Link to="/servers" className="btn"><ArrowLeft /> Servers</Link>
        <ExtLink href={grafanaServerUrl(links, s)}>Grafana</ExtLink>
        <button className="btn" onClick={() => {
          const { id: _id, created_at: _c, updated_at: _u, credential_count: _cc, deployment_count: _dc, health_status: _h, health_detail: _hd, health_checked_at: _hc, ...rest } = s;
          const blob = new Blob([JSON.stringify({ ...rest, environment: s.environment.name, clients: s.clients.map((c) => c.name), tags: s.tags.map((t) => t.name) }, null, 2)], { type: "application/json" });
          const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = `${s.name}.json`; a.click();
        }}><FileJson /> Export JSON</button>
        {can("servers.delete") && <button className="btn danger" onClick={remove}>Delete</button>}
        {can("servers.update") && <button className="btn primary" onClick={() => setEditing(true)}>Edit</button>}
      </PageHead>

      <div className="row" style={{ marginBottom: 6 }}><span className="small muted">Inventory sizing</span> <LiveTag state="manual" /></div>
      <div className="grid grid-3" style={{ marginBottom: 16 }}>
        <div className="card stat"><div className="label">CPU</div><div className="value">{spec?.cpu_cores ?? "–"}</div><div className="sub">cores</div></div>
        <div className="card stat"><div className="label">RAM</div><div className="value">{spec?.ram_gb != null ? +spec.ram_gb : "–"}</div><div className="sub">GB</div></div>
        <div className="card stat">
          <div className="label">Disk</div><div className="value">{spec?.disk_gb != null ? +spec.disk_gb : "–"}</div>
          <div className="sub">GB{spec?.disk_usage_pct != null && ` · ${+spec.disk_usage_pct}% used`}</div>
          {spec?.disk_usage_pct != null && <div className="bar" style={{ marginTop: 6 }}><div style={{ width: `${spec.disk_usage_pct}%`, background: +spec.disk_usage_pct > 85 ? "var(--danger)" : +spec.disk_usage_pct > 70 ? "var(--warn)" : "var(--ok)" }} /></div>}
        </div>
      </div>

      {can("monitoring.view") && <ServerMetricsPanel server={s} />}

      <div className="grid grid-2">
        <div className="card card-pad">
          <h2>Server information</h2>
          <dl className="kv">
            <dt>Hostname</dt><dd className="mono">{s.hostname || "—"}</dd>
            <dt>IP addresses</dt>
            <dd>{s.networks.length ? s.networks.map((n) => (
              <div key={n.id} className="row" style={{ gap: 6 }}>
                <span className="mono">{n.ip_address.split("/")[0]}</span>
                <span className="small muted">{IP_TYPE_LABEL[n.ip_type] || n.ip_type}{n.label ? ` · ${n.label}` : ""}</span>
                {n.is_primary && <span className="badge ok">primary</span>}
              </div>
            )) : <span className="muted">None recorded</span>}</dd>
            <dt>SSH</dt><dd className="mono">{s.ssh_user ? `${s.ssh_user}@ port ${s.ssh_port || 22}` : "—"}{s.ssh_auth_method ? ` · ${s.ssh_auth_method}` : ""}</dd>
            <dt>Key reference</dt><dd>{s.ssh_key_ref || "—"}</dd>
            <dt>Provider</dt><dd>{s.provider || "—"}</dd>
            <dt>Location</dt><dd>{s.location || "—"}</dd>
            <dt>Owner</dt><dd>{s.owner || "—"}</dd>
            <dt>Prometheus</dt><dd className="mono small">{[s.prometheus_instance && `node ${s.prometheus_instance}`, s.cadvisor_instance && `cAdvisor ${s.cadvisor_instance}`].filter(Boolean).join(" · ") || "—"}</dd>
            <dt>Description</dt><dd>{s.purpose || "—"}</dd>
            <dt>Notes</dt><dd style={{ whiteSpace: "pre-wrap" }}>{s.notes || "—"}</dd>
          </dl>
        </div>
        <div className="card card-pad">
          <h2>Operating system & runtime</h2>
          <dl className="kv">
            <dt>OS</dt><dd>{[s.os_name, s.os_version].filter(Boolean).join(" ") || "—"}</dd>
            <dt>Kernel</dt><dd className="mono">{s.kernel_version || "—"}</dd>
            <dt>Architecture</dt><dd>{s.architecture || "—"}</dd>
            <dt>Docker</dt><dd className="mono">{s.docker_version || "—"}</dd>
            <dt>Docker Compose</dt><dd className="mono">{s.compose_version || "—"}</dd>
            <dt>Exposed ports</dt><dd className="mono small" style={{ whiteSpace: "pre-wrap" }}>{s.exposed_ports || "—"}</dd>
            <dt>Firewall</dt><dd className="small" style={{ whiteSpace: "pre-wrap" }}>{s.firewall_notes || "—"}</dd>
            <dt>Mounts</dt><dd className="mono small" style={{ whiteSpace: "pre-wrap" }}>{s.mount_points || "—"}</dd>
            <dt>Backup</dt><dd className="small" style={{ whiteSpace: "pre-wrap" }}>{s.backup_policy || "—"}</dd>
            <dt>Recovery</dt><dd className="small" style={{ whiteSpace: "pre-wrap" }}>{s.recovery_instructions || "—"}</dd>
            <dt>Added</dt><dd>{fmtDate(s.created_at, true)}</dd>
            <dt>Last updated</dt><dd>{fmtDate(s.updated_at, true)}</dd>
          </dl>
        </div>

        <HostedClients serverId={s.id} />

        {can("credentials.view") && (
          <div className="card" style={{ gridColumn: "1 / -1" }}>
            <div className="card-head"><h2>Credentials on this server</h2><span className="spacer" /><Link to={`/credentials`} className="small">All credentials</Link></div>
            <div className="table-wrap">
              <table className="tbl">
                <thead><tr><th>Name</th><th>Type</th><th>Username</th><th>Port</th><th>Password</th><th>Changed</th></tr></thead>
                <tbody>{creds?.map((c) => (
                  <tr key={c.id}><td><b>{c.name}</b></td><td><span className="badge gray">{c.credential_type.name}</span></td><td className="mono">{c.username}</td><td className="mono">{c.port}</td>
                    <td><SecretCell credentialId={c.id} hasSecret={c.has_secret} /></td><td className="small muted">{timeAgo(c.password_changed_at)}</td></tr>
                ))}</tbody>
              </table>
              {creds && !creds.length && <Empty>No credentials linked to this server.</Empty>}
            </div>
          </div>
        )}

        {can("versions.view") && (
          <div className="card" style={{ gridColumn: "1 / -1" }}>
            <div className="card-head"><h2>Deployed applications</h2><span className="spacer" /><Link to="/versions" className="small">Version management</Link></div>
            <div className="table-wrap">
              <table className="tbl">
                <thead><tr><th>Application</th><th>Component</th><th>Version</th><th>Previous</th><th>Image</th><th>Deployed</th><th>By</th></tr></thead>
                <tbody>{deps?.map((d) => (
                  <tr key={d.id}><td><b>{d.application.name}</b></td><td>{d.component}</td><td className="mono"><b>{d.current_version}</b></td>
                    <td className="mono muted">{d.previous_version || "—"}</td><td className="mono small">{d.image || "—"}</td><td className="small">{fmtDate(d.deployed_at)}</td><td className="small">{d.updated_by_name}</td></tr>
                ))}</tbody>
              </table>
              {deps && !deps.length && <Empty>No applications tracked on this server.</Empty>}
            </div>
          </div>
        )}

        {can("audit.view") && history && history.length > 0 && (
          <div className="card" style={{ gridColumn: "1 / -1" }}>
            <div className="card-head"><h2>Change history</h2></div>
            <ul className="feed">
              {history.map((a) => (
                <li key={a.id}>
                  <span className="badge gray">{a.action}</span><b>{a.username}</b>
                  <span className="muted small" style={{ flex: 1 }}>{a.details && a.action === "SERVER_UPDATED" ? Object.keys(a.details).join(", ") : ""}</span>
                  <span className="muted small">{fmtDate(a.created_at, true)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
      {editing && <ServerForm initial={s} onClose={() => setEditing(false)} onSaved={() => { setEditing(false); reload(); }} />}
    </>
  );
}

interface Hosted {
  server: { id: number; name: string; roles: string[]; shared: boolean; primary_ip: string | null };
  clients: {
    client: { id: number; name: string; color: string } | null;
    linked: boolean;
    instances: { id: number; application: string; component: string; service_type: string; container_name: string | null; port: number | null; version: string; environment: string; deployed_at: string; domain: string | null; databases: { id: number; name: string; server: string; engine: string }[] }[];
    databases: { id: number; name: string; engine: string; port: number | null; used_by: string[] }[];
    domains: { name: string; path: string | null; port: number | null; via: string | null }[];
  }[];
}

/** Server-to-client mapping: what each client runs on this server. */
function HostedClients({ serverId }: { serverId: number }) {
  const { data } = useLoad(() => api.get<Hosted>(`/servers/${serverId}/hosted`), [serverId]);
  if (!data) return null;
  const real = data.clients.filter((g) => g.client);
  return (
    <div className="card" style={{ gridColumn: "1 / -1" }}>
      <div className="card-head">
        <h2>Clients on this server</h2>
        <span className="badge gray">{real.length}</span>
        <span className="spacer" />
        <SharedBadge shared={data.server.shared} count={real.length} />
      </div>
      {!data.clients.length && <Empty>No client uses this server yet. Link clients in the server form or from a client's page.</Empty>}
      <div className="table-wrap">
        <table className="tbl">
          <thead><tr><th>Client</th><th>Application</th><th>Container</th><th>Port</th><th>Database</th><th>Domain</th><th>Version</th><th>Deployed</th></tr></thead>
          <tbody>
            {data.clients.flatMap((g) => {
              const rows = g.instances.length ? g.instances : [null];
              return rows.map((i, idx) => (
                <tr key={`${g.client?.id ?? 0}-${i?.id ?? "none"}`}>
                  {idx === 0 && <td rowSpan={rows.length}>{g.client ? <Link to={`/clients/${g.client.id}`}><ClientChip client={g.client} /></Link> : <span className="muted">Shared / no client</span>}</td>}
                  {i ? <>
                    <td><b>{i.application}</b> <span className="muted">/ {i.component}</span></td>
                    <td className="mono small">{i.container_name || "—"}</td>
                    <td className="mono">{i.port ?? "—"}</td>
                    <td className="small">{i.databases.map((d) => <div key={d.id}><span className="mono">{d.name}</span> <span className="muted">@ {d.server}</span></div>)}{!i.databases.length && "—"}</td>
                    <td className="small mono">{i.domain || g.domains.map((d) => d.name).join(", ") || "—"}</td>
                    <td className="mono"><b>{i.version}</b></td>
                    <td className="small">{fmtDate(i.deployed_at)}</td>
                  </> : <td colSpan={7} className="small muted">
                    {g.databases.length ? <>Databases: {g.databases.map((d) => <span key={d.id} className="mono" style={{ marginRight: 8 }}>{d.name}{d.used_by.length ? ` (used by ${d.used_by.join(", ")})` : ""}</span>)}</> : null}
                    {g.domains.length ? <> Domains: {g.domains.map((d) => d.name).join(", ")}</> : null}
                    {!g.databases.length && !g.domains.length && "Linked — no application recorded on this server yet"}
                  </td>}
                </tr>
              ));
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** Live metrics from Prometheus (node_exporter + cAdvisor). Says why when there is nothing to show. */
function ServerMetricsPanel({ server }: { server: Server }) {
  const [range, setRange] = useState<MetricRange>("1h");
  const { data, loading } = useLoad(() => api.get<ServerMetricHistory>(`/servers/${server.id}/metrics`, { range }), [server.id, range]);
  const ser = (k: keyof ServerMetricHistory["series"]) => data?.series[k] || [];
  const last = (k: keyof ServerMetricHistory["series"]) => [...ser(k)].reverse().find(([, v]) => v != null)?.[1] ?? null;
  const why: Record<string, string> = {
    no_instance: "Set the Prometheus instance label (and cAdvisor, if used) on this server to show live metrics.",
    not_configured: "Prometheus is not configured. An admin can add it under Settings → Integrations.",
    no_data: "Prometheus answered but has no data for this instance label. Check that the label matches the target exactly.",
    error: `Prometheus could not be queried${data?.error ? `: ${data.error}` : ""}.`,
  };
  return (
    <div className="card card-pad" style={{ marginBottom: 16 }}>
      <div className="row wrap" style={{ marginBottom: 10, gap: 10 }}>
        <h2 style={{ margin: 0 }}>Live metrics</h2>
        {data && <LiveTag state={data.state} />}
        <span className="spacer" />
        {data?.state === "live" && <RangePicker value={range} onChange={setRange} />}
      </div>
      {!data ? <Empty>{loading ? "Loading…" : "Could not load metrics."}</Empty> : data.state !== "live" ? <div className="small muted">{why[data.state]}</div> : (
        <>
          <div className="grid grid-4" style={{ marginBottom: 12 }}>
            <div className="card stat"><div className="label">Status</div><div className="value">{last("up") == null ? "—" : last("up")! >= 1 ? "up" : "down"}</div></div>
            <div className="card stat"><div className="label">Uptime</div><div className="value">{fmtDuration(last("uptime_s"))}</div></div>
            <div className="card stat"><div className="label">Load (1m)</div><div className="value">{last("load1")?.toFixed(2) ?? "—"}</div></div>
            <div className="card stat"><div className="label">Containers running</div><div className="value">{last("containers") ?? "—"}</div></div>
          </div>
          <div className="grid grid-2">
            {ser("cpu_pct").length > 0 && <TimeChart title="CPU usage" format={(v) => fmtPct(v, 0)} domain={[0, 100]} series={[{ key: "cpu", label: "CPU", slot: 1, points: ser("cpu_pct") }]} />}
            {ser("ram_pct").length > 0 && <TimeChart title="RAM usage" format={(v) => fmtPct(v, 0)} domain={[0, 100]} series={[{ key: "ram", label: "RAM", slot: 1, points: ser("ram_pct") }]} />}
            {ser("disk_pct").length > 0 && <TimeChart title="Disk usage" format={(v) => fmtPct(v, 0)} domain={[0, 100]} series={[{ key: "disk", label: "Disk", slot: 1, points: ser("disk_pct") }]} />}
            {ser("load1").length > 0 && <TimeChart title="Load average (1m)" format={(v) => v.toFixed(1)} series={[{ key: "load", label: "Load", slot: 1, points: ser("load1") }]} />}
            {(ser("net_in_bps").length > 0 || ser("net_out_bps").length > 0) && (
              <TimeChart title="Network traffic" format={(v) => fmtBytes(v, true)} series={[
                { key: "in", label: "In", slot: 1, points: ser("net_in_bps") },
                { key: "out", label: "Out", slot: 2, dashed: true, points: ser("net_out_bps") },
              ]} />
            )}
            {ser("containers").length > 0 && <TimeChart title="Running containers" format={(v) => String(Math.round(v))} series={[{ key: "c", label: "Containers", slot: 1, points: ser("containers") }]} />}
          </div>
          {data.containers.length > 0 && (
            <div className="table-wrap" style={{ marginTop: 12 }}>
              <table className="tbl">
                <thead><tr><th>Container</th><th>CPU</th><th>Memory</th><th>Last seen</th></tr></thead>
                <tbody>{data.containers.map((c) => (
                  <tr key={c.name}><td className="mono">{c.name}</td><td>{fmtPct(c.cpu_pct)}</td><td>{fmtBytes(c.mem_bytes)}</td>
                    <td className="small">{c.last_seen_s == null ? "—" : c.last_seen_s < 120 ? <span className="badge ok"><StatusIcon tone="ok" /> running</span> : <span className="badge warn"><StatusIcon tone="warn" /> {fmtDuration(c.last_seen_s)} ago</span>}</td></tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  );
}
