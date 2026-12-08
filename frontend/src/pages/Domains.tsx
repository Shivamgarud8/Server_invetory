import { Globe, Pencil, Plus, Radar, Route as RouteIcon, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { DraftsButton, FormModal, useDraftParam, type Draft } from "../components/form";
import { PageHead } from "../components/Layout";
import { SslBadge } from "../components/monitoring";
import { ClientChip, Empty, EnvBadge, Field, HealthBadge, Modal, fmtDate, useUi } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useDebounced, useLoad, useLookups } from "../lib/hooks";
import type { Client, Deployment, Domain, Route, Server } from "../lib/types";

export function Domains() {
  return (
    <>
      <PageHead title="Domains & DNS" sub="Which domain points where — mapped to clients and servers" />
      <DomainsTable />
    </>
  );
}

export function DomainsTable({ clientId }: { clientId?: number }) {
  const { can } = useAuth();
  const { toast, confirm } = useUi();
  const [q, setQ] = useState("");
  const dq = useDebounced(q);
  const { data, reload } = useLoad(() => api.get<Domain[]>("/domains", { client_id: clientId, q: dq }), [clientId, dq]);
  const [editing, setEditing] = useState<Domain | "new" | null>(null);
  const [routing, setRouting] = useState<Domain | null>(null);
  const [draft, setDraft] = useState<Draft<DomainF> | undefined>();
  const resume = (d: Draft<DomainF>) => {
    if (!d.editId) { setDraft(d); setEditing("new"); return; }
    api.get<Domain[]>("/domains").then((all) => {
      const x = all.find((y) => y.id === d.editId);
      if (x) { setDraft(d); setEditing(x); } else toast("That domain no longer exists", true);
    }).catch((e) => toast(e.message, true));
  };
  useDraftParam<DomainF>("domain", resume);
  const closeForm = () => { setEditing(null); setDraft(undefined); };

  const remove = async (d: Domain) => {
    if (!(await confirm(`Delete domain ${d.name}?`))) return;
    await api.del(`/domains/${d.id}`).then(reload).catch((e) => toast(e.message, true));
  };
  const check = async () => {
    await api.post("/monitoring/check", { server_ids: [], domain_ids: (data || []).map((d) => d.id) }).then(() => (toast("Domains checked"), reload())).catch((e) => toast(e.message, true));
  };

  return (
    <div className="card">
      <div className="filters">
        <input type="search" placeholder="Search domains…" value={q} onChange={(e) => setQ(e.target.value)} />
        <span className="spacer" />
        {can("monitoring.check") && <button className="btn" onClick={check} disabled={!data?.length}><Radar /> Check SSL & uptime now</button>}
        <DraftsButton kind="domain" onResume={(d) => resume(d as Draft<DomainF>)} />
        {can("clients.create") && <button className="btn primary" onClick={() => setEditing("new")}><Plus /> Add domain</button>}
      </div>
      <div className="table-wrap">
        <table className="tbl">
          <thead><tr><th>Domain</th>{!clientId && <th>Client</th>}<th>Record</th><th>Entry server (Nginx)</th><th>Routes to</th><th>Env</th><th>DNS / SSL</th><th>SSL</th><th>Status</th><th /></tr></thead>
          <tbody>{data?.map((d) => (
            <tr key={d.id}>
              <td><b className="nowrap"><Globe /> {d.scheme === "http" && <span className="muted mono">http://</span>}{d.name}</b>
                {d.monitor_name && <div className="small muted">{can("monitoring.view") ? <Link to={`/monitoring/domains/${d.id}`}>{d.monitor_name}</Link> : d.monitor_name}</div>}
                {d.purpose && <div className="small muted">{d.purpose}</div>}</td>
              {!clientId && <td><ClientChip client={d.client} /></td>}
              <td className="mono small">{d.record_type} → {d.target || "—"}</td>
              <td>{d.server?.name || "—"}</td>
              <td className="small">{d.routes.map((r) => <div key={r.id} className="mono">{r.path} → {r.upstream_instance_label || r.upstream_server?.name || "?"}{r.upstream_port ? ` :${r.upstream_port}` : ""}</div>)}{!d.routes.length && <span className="muted">—</span>}</td>
              <td>{d.environment ? <EnvBadge env={d.environment} /> : "—"}</td>
              <td className="small">{d.dns_provider || "—"} / {d.ssl_provider || "—"}{d.ssl_expires_at && <div className="muted">SSL until {fmtDate(d.ssl_expires_at)}</div>}</td>
              <td><SslBadge status={d.scheme === "http" ? "not_used" : d.ssl_status} title={d.ssl_issuer} />{!d.monitor_enabled && <div className="small muted">not monitored</div>}</td>
              <td><HealthBadge status={d.health_status} detail={d.health_detail} at={d.health_checked_at} /></td>
              <td className="right nowrap">
                {can("clients.update") && <button className="icon-btn" title="Nginx routes" aria-label="Nginx routes" onClick={() => setRouting(d)}><RouteIcon /></button>}
                {can("clients.update") && <button className="icon-btn" title="Edit" aria-label="Edit" onClick={() => setEditing(d)}><Pencil /></button>}
                {can("clients.delete") && <button className="icon-btn" title="Delete" aria-label="Delete" onClick={() => remove(d)}><Trash2 /></button>}
              </td>
            </tr>
          ))}</tbody>
        </table>
        {data && !data.length && <Empty>No domains recorded.</Empty>}
      </div>
      {routing && <RoutesModal domain={routing} onClose={() => { setRouting(null); reload(); }} />}
      {editing && <DomainForm initial={editing === "new" ? null : editing} draft={draft} clientId={clientId} onClose={closeForm} onSaved={() => { closeForm(); reload(); }} />}
    </div>
  );
}

type DomainF = {
  name: string; scheme: "http" | "https"; monitor_name: string; client_id: string; environment_id: string; server_id: string; record_type: string; target: string;
  dns_provider: string; ssl_provider: string; ssl_expires_at: string; purpose: string; notes: string; monitor_enabled: boolean; check_interval_min: string;
};

function DomainForm({ initial, draft, clientId, onClose, onSaved }: { initial: Domain | null; draft?: Draft<DomainF>; clientId?: number; onClose: () => void; onSaved: () => void }) {
  const { toast } = useUi();
  const lk = useLookups();
  const { data: clients } = useLoad(() => api.get<Client[]>("/clients"));
  const { data: servers } = useLoad(() => api.get<Server[]>("/servers"));
  const [busy, setBusy] = useState(false);
  const [f, setF] = useState<DomainF>(() => ({
    name: initial?.name || "", scheme: initial?.scheme || "https", monitor_name: initial?.monitor_name || "", client_id: String(initial?.client?.id || clientId || ""), environment_id: String(initial?.environment?.id || ""),
    server_id: String(initial?.server?.id || ""), record_type: initial?.record_type || "A", target: initial?.target || "",
    dns_provider: initial?.dns_provider || "", ssl_provider: initial?.ssl_provider || "", ssl_expires_at: initial?.ssl_expires_at || "",
    purpose: initial?.purpose || "", notes: initial?.notes || "",
    monitor_enabled: initial ? initial.monitor_enabled : true, check_interval_min: String(initial?.check_interval_min ?? 10),
    ...(draft?.data || {}),
  }));
  const set = (k: keyof typeof f, v: string | boolean) => setF((p) => ({ ...p, [k]: v }));
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const body = { ...f, client_id: f.client_id ? +f.client_id : null, environment_id: f.environment_id ? +f.environment_id : null,
      server_id: f.server_id ? +f.server_id : null, ssl_expires_at: f.ssl_expires_at || null, check_interval_min: +f.check_interval_min || 10,
      monitor_name: f.monitor_name.trim() || null };
    setBusy(true);
    try {
      if (initial) await api.put(`/domains/${initial.id}`, body);
      else await api.post("/domains", body);
      toast("Domain saved");
      onSaved();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };
  const visible = servers?.filter((s) => !f.client_id || !s.clients.length || s.clients.some((c) => c.id === +f.client_id)) || [];
  return (
    <FormModal wide title={initial ? `Edit ${initial.name}` : "Add domain"} onClose={onClose} formId="df" saving={busy} value={f}
      draft={{ kind: "domain", title: f.name || initial?.name || "", editId: initial?.id ?? null, draftId: draft?.id }}>
      <form id="df" className="form-grid" onSubmit={submit}>
        <Field label="Domain" required full>
          <div className="row" style={{ gap: 6 }}>
            <div className="seg mono" role="group" aria-label="Protocol">
              {(["https", "http"] as const).map((x) => <button key={x} type="button" aria-pressed={f.scheme === x} className={f.scheme === x ? "on" : ""} onClick={() => set("scheme", x)}>{x}://</button>)}
            </div>
            <input required className="mono" value={f.name} onChange={(e) => set("name", e.target.value.replace(/^https?:\/\//i, "").replace(/\/+$/, ""))} placeholder="shop.snitch.com" />
          </div>
          <span className="small muted">Uptime is checked on this address{f.scheme === "https" ? " and its SSL certificate is tracked" : " (no SSL check for http)"} automatically.</span>
        </Field>
        <Field label="Monitor name"><input value={f.monitor_name} onChange={(e) => set("monitor_name", e.target.value)} placeholder="Empty = next number (Domain 1, Domain 2…)" /></Field>
        <Field label="Client"><select value={f.client_id} onChange={(e) => set("client_id", e.target.value)}><option value="">—</option>{clients?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
        <Field label="Entry server (Nginx / proxy)"><select value={f.server_id} onChange={(e) => set("server_id", e.target.value)}><option value="">—</option>{visible.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.environment.name})</option>)}</select></Field>
        <Field label="Record type"><select value={f.record_type} onChange={(e) => set("record_type", e.target.value)}>{["A", "AAAA", "CNAME", "ALIAS", "MX", "TXT", "NS", "SRV", "OTHER"].map((r) => <option key={r}>{r}</option>)}</select></Field>
        <Field label="Target (IP / host)"><input className="mono" value={f.target} onChange={(e) => set("target", e.target.value)} placeholder="auto from server's public IP" /></Field>
        <Field label="Environment"><select value={f.environment_id} onChange={(e) => set("environment_id", e.target.value)}><option value="">auto from server</option>{lk.environments.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></Field>
        <Field label="DNS provider"><input value={f.dns_provider} onChange={(e) => set("dns_provider", e.target.value)} placeholder="Cloudflare, Route53, GoDaddy…" /></Field>
        <Field label="SSL provider"><input value={f.ssl_provider} onChange={(e) => set("ssl_provider", e.target.value)} placeholder="Let's Encrypt, Cloudflare…" /></Field>
        <Field label="SSL expires (until first check)"><input type="date" value={f.ssl_expires_at} onChange={(e) => set("ssl_expires_at", e.target.value)} disabled={!!initial?.ssl_checked_at && !!initial?.ssl_issuer} title="Filled from the real certificate once it has been checked" /></Field>
        <Field label="Monitoring"><label className="check"><input type="checkbox" checked={f.monitor_enabled} onChange={(e) => set("monitor_enabled", e.target.checked)} /> check SSL &amp; uptime automatically</label></Field>
        <Field label="Check every (minutes)"><input type="number" min={1} max={1440} value={f.check_interval_min} onChange={(e) => set("check_interval_min", e.target.value)} disabled={!f.monitor_enabled} /></Field>
        <Field label="Purpose" full><input value={f.purpose} onChange={(e) => set("purpose", e.target.value)} placeholder="Customer storefront / admin panel / API" /></Field>
        <Field label="Notes" full><textarea value={f.notes} onChange={(e) => set("notes", e.target.value)} /></Field>
      </form>
    </FormModal>
  );
}

/** Shared Nginx: the domain's entry server sends each path to an upstream application/server and port. */
function RoutesModal({ domain, onClose }: { domain: Domain; onClose: () => void }) {
  const { toast } = useUi();
  const { data: list, reload } = useLoad(() => api.get<Domain[]>("/domains", { q: domain.name }).then((ds) => ds.find((x) => x.id === domain.id)?.routes || []), [domain.id]);
  const { data: instances } = useLoad(() => api.get<Deployment[]>("/deployments").catch(() => [] as Deployment[]));
  const { data: servers } = useLoad(() => api.get<Server[]>("/servers"));
  const blank = { path: "/", upstream_instance_id: "", upstream_server_id: "", upstream_port: "", notes: "" };
  const [f, setF] = useState(blank);
  const [editId, setEditId] = useState<number | null>(null);
  const label = (d: Deployment) => `${d.application.name} / ${d.component}${d.client ? ` [${d.client.name}]` : ""}${d.server ? ` @ ${d.server.name}` : ""}${d.port ? ` :${d.port}` : ""}`;
  const save = async () => {
    const body = { path: f.path || "/", upstream_instance_id: f.upstream_instance_id ? +f.upstream_instance_id : null,
      upstream_server_id: f.upstream_server_id ? +f.upstream_server_id : null, upstream_port: f.upstream_port ? +f.upstream_port : null, notes: f.notes || null };
    try {
      if (editId) await api.put(`/domain-routes/${editId}`, body);
      else await api.post(`/domains/${domain.id}/routes`, body);
      setF(blank); setEditId(null); reload();
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  const edit = (r: Route) => {
    setEditId(r.id);
    setF({ path: r.path, upstream_instance_id: r.upstream_instance_id ? String(r.upstream_instance_id) : "", upstream_server_id: r.upstream_server ? String(r.upstream_server.id) : "", upstream_port: r.upstream_port ? String(r.upstream_port) : "", notes: r.notes || "" });
  };
  const del = (id: number) => api.del(`/domain-routes/${id}`).then(reload).catch((e) => toast(e.message, true));
  return (
    <Modal wide title={<><RouteIcon /> Routing — {domain.name}</>} onClose={onClose}>
      <p className="small muted" style={{ marginTop: 0 }}>Entry server: <b>{domain.server?.name || "not set"}</b>. Each route says where Nginx sends a path: an application container (its server and port fill in) or a server and port.</p>
      <table className="tbl">
        <thead><tr><th>Path</th><th>Upstream</th><th>Port</th><th>Notes</th><th /></tr></thead>
        <tbody>{list?.map((r) => (
          <tr key={r.id}><td className="mono">{r.path}</td><td>{r.upstream_instance_label || r.upstream_server?.name || "—"}</td><td className="mono">{r.upstream_port ?? "—"}</td><td className="small">{r.notes}</td>
            <td className="right nowrap"><button className="icon-btn" title="Edit" aria-label="Edit route" onClick={() => edit(r)}><Pencil /></button><button className="icon-btn" title="Delete" aria-label="Delete route" onClick={() => del(r.id)}><Trash2 /></button></td></tr>
        ))}</tbody>
      </table>
      {list && !list.length && <Empty>No routes yet.</Empty>}
      <div className="form-grid" style={{ marginTop: 12 }}>
        <Field label="Path"><input className="mono" value={f.path} onChange={(e) => setF({ ...f, path: e.target.value })} placeholder="/ or /api" /></Field>
        <Field label="Upstream application"><select value={f.upstream_instance_id} onChange={(e) => setF({ ...f, upstream_instance_id: e.target.value })}><option value="">—</option>{instances?.map((d) => <option key={d.id} value={d.id}>{label(d)}</option>)}</select></Field>
        <Field label="…or upstream server"><select value={f.upstream_server_id} onChange={(e) => setF({ ...f, upstream_server_id: e.target.value })}><option value="">—</option>{servers?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
        <Field label="Backend port"><input type="number" min={1} max={65535} value={f.upstream_port} onChange={(e) => setF({ ...f, upstream_port: e.target.value })} placeholder="from the application" /></Field>
        <Field label="Notes" full><input value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} /></Field>
        <div className="full row"><span className="spacer" />{editId && <button className="btn" onClick={() => { setEditId(null); setF(blank); }}>Cancel edit</button>}<button className="btn primary" onClick={save}>{editId ? "Save route" : "+ Add route"}</button></div>
      </div>
    </Modal>
  );
}
