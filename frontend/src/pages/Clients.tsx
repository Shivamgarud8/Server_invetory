import {
  ArrowLeft, Boxes, CornerDownRight, Database as DatabaseIcon, Globe, Lock, Network, Package, Pencil, Plus,
  Server as ServerIcon, Sparkles, Star, Unlink, type LucideIcon,
} from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ArchitectureEditor, SERVICE_STYLE, serviceIcon } from "../components/Architecture";
import { TemplateWizard } from "../components/TemplateWizard";
import { DraftsButton, FormModal, useDraftParam, type Draft } from "../components/form";
import { PageHead } from "../components/Layout";
import { ExtLink, grafanaClientUrl, useIntegrationLinks } from "../components/monitoring";
import { ChipPicker, Empty, EnvBadge, Field, HealthBadge, RoleChips, SharedBadge, fmtDate, useUi } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useDebounced, useLoad, useLookups } from "../lib/hooks";
import type { Client, Database, Deployment, Server } from "../lib/types";
import { Credentials } from "./Credentials";
import { DomainsTable } from "./Domains";
import { IP_TYPE_LABEL, Servers, useRoleNames } from "./Servers";

export const ARCH_LABEL: Record<string, string> = {
  single: "Single server", two_tier: "2-tier", multi_server: "Multi-server", three_tier: "3-tier", shared_db: "Shared database",
  shared_nginx: "Shared Nginx", shared_app: "Shared app server", custom: "Custom",
};

// ---------------------------------------------------------------- list

export function Clients() {
  const { can } = useAuth();
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const dq = useDebounced(q);
  const { data, reload } = useLoad(() => api.get<Client[]>("/clients", { q: dq }), [dq]);
  const [editing, setEditing] = useState<Client | "new" | null>(null);
  const [draft, setDraft] = useState<Draft<ClientF> | undefined>();
  const { toast } = useUi();
  const resume = (d: Draft<ClientF>) => {
    if (!d.editId) { setDraft(d); setEditing("new"); return; }
    api.get<Client>(`/clients/${d.editId}`).then((c) => { setDraft(d); setEditing(c); }).catch((e) => toast(e.message, true));
  };
  useDraftParam<ClientF>("client", resume);
  const closeForm = () => { setEditing(null); setDraft(undefined); };

  return (
    <>
      <PageHead title="Clients & Architecture" sub="One workspace per client: servers, services, domains, credentials and a live architecture diagram">
        <DraftsButton kind="client" onResume={(d) => resume(d as Draft<ClientF>)} />
        {can("clients.create") && <button className="btn primary" onClick={() => setEditing("new")}><Plus /> Add client</button>}
      </PageHead>
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="filters"><input type="search" placeholder="Search clients…" value={q} onChange={(e) => setQ(e.target.value)} /></div>
      </div>
      <div className="grid grid-3">
        {data?.map((c) => (
          <button key={c.id} className="card card-pad client-card" onClick={() => nav(`/clients/${c.id}`)} style={{ borderTop: `4px solid ${c.color}` }}>
            <div className="row">
              <h2 style={{ margin: 0 }}>{c.name}</h2>
              {c.code && <span className="badge gray">{c.code}</span>}
              <span className="spacer" />
              <span className="badge primary">{ARCH_LABEL[c.architecture_type]}</span>
            </div>
            {c.description && <p className="muted small" style={{ margin: "6px 0 0" }}>{c.description}</p>}
            <div className="row wrap" style={{ marginTop: 12, gap: 14 }}>
              <span><ServerIcon /> <b>{c.server_count}</b> servers{c.shared_server_count ? <span className="muted"> ({c.shared_server_count} shared)</span> : null}</span>
              <span><DatabaseIcon /> <b>{c.database_count}</b> DBs</span>
              <span><Package /> <b>{c.service_count}</b> services</span>
              <span><Globe /> <b>{c.domain_count}</b> domains</span>
              <span title="Credentials"><Lock /> <b>{c.credential_count}</b></span>
            </div>
            <div className="row wrap" style={{ marginTop: 10, gap: 6 }}>
              {c.environments.map((e) => <span key={e} className="badge gray">{e}</span>)}
              <span className="spacer" />
              {Object.entries(c.health).map(([k, v]) => <HealthBadge key={k} status={k} detail={`${v} server(s)`} />)}
            </div>
          </button>
        ))}
      </div>
      {data && !data.length && <div className="card"><Empty>No clients yet. Add your first client (e.g. Snitch) to start mapping its infrastructure.</Empty></div>}
      {editing && <ClientForm initial={editing === "new" ? null : editing} draft={draft} onClose={closeForm} onSaved={(c) => { closeForm(); reload(); nav(`/clients/${c.id}?tab=${editing === "new" ? "template" : "overview"}`); }} />}
    </>
  );
}

type ClientF = { name: string; code: string; description: string; environment_id: string; architecture_type: string; color: string };

export function ClientForm({ initial, draft, onClose, onSaved }: { initial: Client | null; draft?: Draft<ClientF>; onClose: () => void; onSaved: (c: Client) => void }) {
  const { toast } = useUi();
  const [busy, setBusy] = useState(false);
  const [f, setF] = useState<ClientF>(() => ({
    name: initial?.name || "", code: initial?.code || "", description: initial?.description || "",
    environment_id: initial?.environment ? String(initial.environment.id) : "",
    architecture_type: initial?.architecture_type || "three_tier", color: initial?.color || "#52525b",
    ...(draft?.data || {}),
  }));
  // Contact, notes, runbook, backup, recovery plan and Grafana URL are no longer edited here,
  // but are sent back unchanged so existing values are kept.
  const kept = {
    contact: initial?.contact || "", notes: initial?.notes || "", runbook: initial?.runbook || "",
    backup_policy: initial?.backup_policy || "", recovery_plan: initial?.recovery_plan || "", grafana_url: initial?.grafana_url || "",
  };
  const lk = useLookups();
  const set = (k: keyof typeof f, v: string) => setF((p) => ({ ...p, [k]: v }));
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const body = { ...kept, ...f, environment_id: f.environment_id ? +f.environment_id : null };
    setBusy(true);
    try {
      const c = initial ? await api.put<Client>(`/clients/${initial.id}`, body) : await api.post<Client>("/clients", body);
      toast(initial ? "Client updated" : "Client created");
      onSaved(c);
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <FormModal wide title={initial ? `Edit ${initial.name}` : "Add client"} onClose={onClose} formId="cf" saving={busy} value={f}
      draft={{ kind: "client", title: f.name || initial?.name || "", editId: initial?.id ?? null, draftId: draft?.id }}>
      <form id="cf" className="form-grid" onSubmit={submit}>
        <Field label="Client name" required><input required value={f.name} onChange={(e) => set("name", e.target.value)} placeholder="Snitch" /></Field>
        <Field label="Short code"><input value={f.code} onChange={(e) => set("code", e.target.value)} placeholder="SNT" /></Field>
        <Field label="Architecture type">
          <select value={f.architecture_type} onChange={(e) => set("architecture_type", e.target.value)}>
            {Object.entries(ARCH_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </Field>
        <Field label="Main environment">
          <select value={f.environment_id} onChange={(e) => set("environment_id", e.target.value)}>
            <option value="">— Several / not set —</option>{lk.environments.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
          </select>
        </Field>
        <Field label="Colour"><input type="color" value={f.color} onChange={(e) => set("color", e.target.value)} style={{ height: 38, padding: 2 }} /></Field>
        <Field label="Description" full><input value={f.description} onChange={(e) => set("description", e.target.value)} placeholder="E-commerce platform, 3-tier on AWS" /></Field>
      </form>
    </FormModal>
  );
}

// ---------------------------------------------------------------- workspace

type Tab = "overview" | "architecture" | "servers" | "services" | "domains" | "credentials" | "template";

export function ClientWorkspace() {
  const { id } = useParams();
  const cid = Number(id);
  const { can } = useAuth();
  const links = useIntegrationLinks();
  const nav = useNavigate();
  const { toast, confirm } = useUi();
  const [sp, setSp] = useSearchParams();
  const tab = (sp.get("tab") as Tab) || "architecture";
  const setTab = (t: Tab) => setSp({ tab: t });
  const { data: c, reload } = useLoad(() => api.get<Client>(`/clients/${cid}`), [cid]);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Draft<ClientF> | undefined>();
  useDraftParam<ClientF>("client", (d) => { if (d.editId === cid) { setDraft(d); setEditing(true); } });
  const closeForm = () => { setEditing(false); setDraft(undefined); };

  if (!c) return null;
  const remove = async () => {
    if (!(await confirm(`Delete client ${c.name}?`, <p>Servers, domains and credentials are kept but unlinked from this client.</p>))) return;
    await api.del(`/clients/${c.id}`).then(() => (toast("Client deleted"), nav("/clients"))).catch((e) => toast(e.message, true));
  };

  const tabs: [Tab, string, boolean, LucideIcon][] = [
    ["architecture", "Architecture", true, Network], ["overview", "Infrastructure", true, Boxes], ["servers", `Servers (${c.server_count})`, can("servers.view"), ServerIcon],
    ["services", `Services (${c.service_count})`, can("versions.view"), Package], ["domains", `Domains (${c.domain_count})`, true, Globe],
    ["credentials", `Credentials (${c.credential_count})`, can("credentials.view"), Lock],
    ["template", "Template wizard", can("clients.update") && can("servers.create"), Sparkles],
  ];

  return (
    <>
      <PageHead title={c.name} sub={<span className="row wrap"><span className="badge primary">{ARCH_LABEL[c.architecture_type]}</span>{c.environment && <EnvBadge env={c.environment} />}{c.environments.map((e) => <span key={e} className="badge gray">{e}</span>)}<span>{c.description}</span></span>}>
        <Link to="/clients" className="btn"><ArrowLeft /> Clients</Link>
        <ExtLink href={grafanaClientUrl(links, c)}>Grafana</ExtLink>
        {can("clients.delete") && <button className="btn danger" onClick={remove}>Delete</button>}
        {can("clients.update") && <button className="btn primary" onClick={() => setEditing(true)}>Edit client</button>}
      </PageHead>
      <div className="tabs">{tabs.filter((t) => t[2]).map(([k, label, , Icon]) => <button key={k} className={tab === k ? "active" : ""} onClick={() => setTab(k)}><Icon />{label}</button>)}</div>

      {tab === "architecture" && (c.server_count || c.domain_count ? <ArchitectureEditor clientId={c.id} clientName={c.name} /> : (
        <div className="card"><Empty>No servers yet for {c.name}. {can("servers.create") ? <>Use the <a href="#" onClick={(e) => { e.preventDefault(); setTab("template"); }}>template wizard</a> or add servers to generate the diagram.</> : null}</Empty></div>
      ))}
      {tab === "overview" && <Infrastructure c={c} onChange={reload} />}
      {tab === "servers" && <Servers clientId={c.id} embedded />}
      {tab === "services" && <ClientServices clientId={c.id} />}
      {tab === "domains" && <DomainsTable clientId={c.id} />}
      {tab === "credentials" && <Credentials clientId={c.id} embedded />}
      {tab === "template" && <TemplateWizard client={c} onDone={() => { reload(); setTab("architecture"); }} />}
      {editing && <ClientForm initial={c} draft={draft} onClose={closeForm} onSaved={() => { closeForm(); reload(); }} />}
    </>
  );
}

interface Infra {
  servers: { id: number; name: string; roles: string[]; environment: string; env_color: string; primary_ip: string | null; ips: { type: string; ip: string; label: string | null; primary: boolean }[]; health_status: string; shared: boolean; usage: "dedicated" | "shared" | null; clients: string[]; linked: boolean; used_for: string[] }[];
  instances: { id: number; application: string; component: string; service_type: string; container_name: string | null; port: number | null; version: string; environment: string; server: string | null; domain: string | null; databases: { id: number; name: string; server: string }[]; deployed_at: string }[];
  databases: { id: number; name: string; engine: string; port: number | null; server: string; server_id: number; owned: boolean; used_by: string[] }[];
  domains: { id: number; name: string; entry_server: string | null; ssl_expires_at: string | null; health_status: string; routes: { path: string; upstream: string | null; port: number | null }[] }[];
}

const USED_FOR: Record<string, string> = { linked: "linked", application: "apps", database: "database", nginx: "Nginx entry", upstream: "upstream" };

/** Client-wise infrastructure: every server (dedicated or shared), app instance, database and domain route. */
function Infrastructure({ c, onChange }: { c: Client; onChange: () => void }) {
  const { can } = useAuth();
  const { toast, confirm } = useUi();
  const roleNames = useRoleNames();
  const { data, reload } = useLoad(() => api.get<Infra>(`/clients/${c.id}/infrastructure`), [c.id]);
  const { data: allServers } = useLoad(() => (can("clients.update") ? api.get<Server[]>("/servers") : Promise.resolve([] as Server[])), [c.id]);
  const [pick, setPick] = useState("");
  const [dbEdit, setDbEdit] = useState<Database | "new" | null>(null);
  const refresh = () => { reload(); onChange(); };

  const link = async () => {
    if (!pick) return;
    await api.post(`/clients/${c.id}/servers`, { server_id: +pick }).then(() => { setPick(""); toast("Server linked"); refresh(); }).catch((e) => toast(e.message, true));
  };
  const unlink = async (id: number, name: string) => {
    if (!(await confirm(`Unlink ${name} from ${c.name}?`, <p>The server itself is kept. Its application instances keep their client.</p>))) return;
    await api.del(`/clients/${c.id}/servers/${id}`).then(() => { toast("Unlinked"); refresh(); }).catch((e) => toast(e.message, true));
  };
  const editDb = async (id: number) => {
    const all = await api.get<Database[]>("/databases", { client_id: c.id }).catch(() => [] as Database[]);
    const d = all.find((x) => x.id === id) || (await api.get<Database[]>("/databases")).find((x) => x.id === id);
    if (d) setDbEdit(d);
  };

  if (!data) return null;
  const linkedIds = new Set(data.servers.filter((s) => s.linked).map((s) => s.id));
  return (
    <div className="grid" style={{ gap: 16 }}>
      <div className="card">
        <div className="card-head">
          <h2>Servers</h2><span className="badge gray">{data.servers.length}</span>
          <span className="spacer" />
          {can("clients.update") && (
            <span className="row">
              <select value={pick} onChange={(e) => setPick(e.target.value)} style={{ maxWidth: 260 }}>
                <option value="">Link an existing server…</option>
                {allServers?.filter((s) => !linkedIds.has(s.id)).map((s) => <option key={s.id} value={s.id}>{s.name} ({s.environment.name}){s.clients.length ? ` · ${s.clients.length} client(s)` : ""}</option>)}
              </select>
              <button className="btn sm primary" disabled={!pick} onClick={link}>Link</button>
            </span>
          )}
        </div>
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>Server</th><th>Roles</th><th>Used for</th><th>IP addresses</th><th>Env</th><th>Usage</th><th>Status</th><th /></tr></thead>
            <tbody>{data.servers.map((s) => (
              <tr key={s.id}>
                <td><Link to={`/servers/${s.id}`}><b>{s.name}</b></Link></td>
                <td className="small"><RoleChips roles={s.roles} names={roleNames} /></td>
                <td className="small">{s.used_for.map((u) => <span key={u} className="badge gray" style={{ marginRight: 4 }}>{USED_FOR[u] || u}</span>)}</td>
                <td className="mono small">{s.ips.map((ip) => <div key={ip.ip} title={IP_TYPE_LABEL[ip.type as keyof typeof IP_TYPE_LABEL]}>{ip.ip} <span className="muted">{ip.type}{ip.primary && <> <Star size={12} aria-label="primary" /></>}</span></div>)}{!s.ips.length && "—"}</td>
                <td><span className="badge env" style={{ background: s.env_color }}>{s.environment}</span></td>
                <td>
                  <SharedBadge shared={s.shared} count={s.clients.length} />{s.usage && <span className="small muted"> (set by hand)</span>}
                  {s.shared && <div className="small muted" title={s.clients.join(", ")}>{s.clients.filter((x) => x !== c.name).slice(0, 3).join(", ")}{s.clients.length > 4 ? "…" : ""}</div>}
                  {can("clients.update") && s.linked && s.roles.includes("proxy") && (
                    <select className="sm" value={s.usage || ""} aria-label="Nginx usage" style={{ marginTop: 4, width: 130 }}
                      onChange={(e) => api.put(`/clients/${c.id}/servers/${s.id}`, { usage: e.target.value || null }).then(() => { toast("Saved"); refresh(); }).catch((er) => toast(er.message, true))}>
                      <option value="">Automatic</option><option value="dedicated">Dedicated</option><option value="shared">Shared</option>
                    </select>
                  )}
                </td>
                <td><HealthBadge status={s.health_status} /></td>
                <td className="right">{can("clients.update") && s.linked && <button className="icon-btn" title="Unlink from client" aria-label="Unlink from client" onClick={() => unlink(s.id, s.name)}><Unlink /></button>}</td>
              </tr>
            ))}</tbody>
          </table>
          {!data.servers.length && <Empty>No servers yet. Link an existing server, or use the template wizard.</Empty>}
        </div>
      </div>

      <div className="card">
        <div className="card-head"><h2>Applications & containers</h2><span className="badge gray">{data.instances.length}</span><span className="spacer" /><Link to="/versions" className="small">Manage in Applications &amp; Services</Link></div>
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>Application</th><th>Container</th><th>Server</th><th>Port</th><th>Database</th><th>Domain</th><th>Version</th><th>Env</th></tr></thead>
            <tbody>{data.instances.map((i) => {
              const Icon = serviceIcon(i.service_type);
              return (
                <tr key={i.id}>
                  <td><b><Icon /> {i.application}</b> <span className="muted">/ {i.component}</span></td>
                  <td className="mono small">{i.container_name || "—"}</td>
                  <td>{i.server || "—"}</td>
                  <td className="mono">{i.port ?? "—"}</td>
                  <td className="small">{i.databases.map((d) => <div key={d.id}><span className="mono">{d.name}</span> <span className="muted">@ {d.server}</span></div>)}{!i.databases.length && "—"}</td>
                  <td className="mono small">{i.domain || "—"}</td>
                  <td className="mono"><b>{i.version}</b></td>
                  <td><span className="badge gray">{i.environment}</span></td>
                </tr>
              );
            })}</tbody>
          </table>
          {!data.instances.length && <Empty>No application instances recorded for {c.name}.</Empty>}
        </div>
      </div>

      <div className="grid grid-2">
        <div className="card">
          <div className="card-head"><h2>Databases</h2><span className="spacer" />{can("clients.create") && <button className="btn sm primary" onClick={() => setDbEdit("new")}><Plus /> Database</button>}</div>
          <table className="tbl">
            <thead><tr><th>Database</th><th>Server</th><th>Used by</th><th /></tr></thead>
            <tbody>{data.databases.map((d) => (
              <tr key={d.id}>
                <td><b className="mono">{d.name}</b><div className="small muted">{d.engine}{d.port ? ` :${d.port}` : ""}{!d.owned && " · used, owned elsewhere"}</div></td>
                <td>{d.server}</td>
                <td className="small">{d.used_by.join(", ") || "—"}</td>
                <td className="right">{can("clients.update") && <button className="icon-btn" title="Edit" aria-label="Edit database" onClick={() => editDb(d.id)}><Pencil /></button>}</td>
              </tr>
            ))}</tbody>
          </table>
          {!data.databases.length && <Empty>No databases recorded.</Empty>}
        </div>
        <div className="card">
          <div className="card-head"><h2>Domains & routing</h2><span className="spacer" /><Link to="/domains" className="small">Manage domains</Link></div>
          <ul className="feed">
            {data.domains.map((d) => (
              <li key={d.id} style={{ flexDirection: "column", alignItems: "stretch" }}>
                <div className="row"><b className="mono row" style={{ gap: 6 }}><Globe />{d.name}</b><span className="spacer" /><HealthBadge status={d.health_status} />{d.ssl_expires_at && <span className="small muted">SSL {fmtDate(d.ssl_expires_at)}</span>}</div>
                <div className="small muted">Entry: {d.entry_server || "—"}</div>
                {d.routes.map((r, k) => <div key={k} className="small mono"><CornerDownRight size={12} /> {r.path} → {r.upstream || "?"}{r.port ? ` :${r.port}` : ""}</div>)}
              </li>
            ))}
          </ul>
          {!data.domains.length && <Empty>No domains.</Empty>}
        </div>
      </div>
      {dbEdit && <DatabaseForm initial={dbEdit === "new" ? null : dbEdit} clientId={c.id} onClose={() => setDbEdit(null)} onSaved={() => { setDbEdit(null); refresh(); }} />}
    </div>
  );
}

export function DatabaseForm({ initial, clientId, onClose, onSaved }: { initial: Database | null; clientId?: number; onClose: () => void; onSaved: () => void }) {
  const { toast, confirm } = useUi();
  const { can } = useAuth();
  const { data: servers } = useLoad(() => api.get<Server[]>("/servers"));
  const { data: clients } = useLoad(() => api.get<Client[]>("/clients"));
  const { data: instances } = useLoad(() => api.get<Deployment[]>("/deployments").catch(() => [] as Deployment[]));
  const [f, setF] = useState({
    name: initial?.name || "", engine: initial?.engine || "postgresql", server_id: String(initial?.server.id || ""),
    client_id: String(initial?.client?.id || clientId || ""), port: initial?.port ? String(initial.port) : "5432",
    instance_id: String(initial?.instance_id || ""), notes: initial?.notes || "",
    connection_ids: initial?.connections.map((x) => x.id) || ([] as number[]),
  });
  const set = (k: keyof typeof f, v: unknown) => setF((p) => ({ ...p, [k]: v }));
  const label = (d: Deployment) => `${d.application.name} / ${d.component}${d.client ? ` [${d.client.name}]` : ""}${d.server ? ` @ ${d.server.name}` : ""}`;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const body = { ...f, server_id: +f.server_id, client_id: f.client_id ? +f.client_id : null, port: f.port ? +f.port : null,
      instance_id: f.instance_id ? +f.instance_id : null, notes: f.notes || null };
    try {
      if (initial) await api.put(`/databases/${initial.id}`, body);
      else await api.post("/databases", body);
      toast("Database saved");
      onSaved();
    } catch (err) {
      toast((err as Error).message, true);
    }
  };
  const remove = async () => {
    if (!initial || !(await confirm(`Delete database record ${initial.name}?`, <p>Only the record in CloudOps is removed — nothing changes on the server.</p>))) return;
    await api.del(`/databases/${initial.id}`).then(onSaved).catch((err) => toast(err.message, true));
  };
  const engines = (instances || []).filter((d) => d.service_type === "database" && (!f.server_id || d.server?.id === +f.server_id));
  return (
    <FormModal wide title={initial ? `Edit ${initial.name}` : "Add database"} onClose={onClose} formId="dbf" value={f}
      footer={initial && can("clients.delete") ? <button className="btn danger" onClick={remove}>Delete</button> : undefined}>
      <form id="dbf" className="form-grid" onSubmit={submit}>
        <Field label="Database name" required><input required className="mono" value={f.name} onChange={(e) => set("name", e.target.value)} placeholder="tagid_v4_prod" /></Field>
        <Field label="Engine"><select value={f.engine} onChange={(e) => set("engine", e.target.value)}>{["postgresql", "mysql", "mariadb", "mongodb", "redis", "mssql", "oracle", "other"].map((x) => <option key={x}>{x}</option>)}</select></Field>
        <Field label="Database server" required><select required value={f.server_id} onChange={(e) => set("server_id", e.target.value)}><option value="">Select…</option>{servers?.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.environment.name})</option>)}</select></Field>
        <Field label="Port"><input type="number" min={1} max={65535} value={f.port} onChange={(e) => set("port", e.target.value)} /></Field>
        <Field label="Owning client"><select value={f.client_id} onChange={(e) => set("client_id", e.target.value)}><option value="">— shared / none —</option>{clients?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
        <Field label="Engine container (optional)"><select value={f.instance_id} onChange={(e) => set("instance_id", e.target.value)}><option value="">—</option>{engines.map((d) => <option key={d.id} value={d.id}>{label(d)}</option>)}</select></Field>
        <div className="form-section">Applications using this database</div>
        <div className="full"><ChipPicker options={(instances || []).filter((d) => d.service_type !== "database").map((d) => ({ value: d.id, label: label(d) }))} value={f.connection_ids} onChange={(v) => set("connection_ids", v)} empty="No application instances recorded yet." /></div>
        <Field label="Notes" full><textarea value={f.notes} onChange={(e) => set("notes", e.target.value)} /></Field>
      </form>
    </FormModal>
  );
}

function ClientServices({ clientId }: { clientId: number }) {
  const { data } = useLoad(() => api.get<Deployment[]>("/deployments", { client_id: clientId }), [clientId]);
  return (
    <div className="card table-wrap">
      <table className="tbl">
        <thead><tr><th>Service</th><th>Type</th><th>Application</th><th>Server</th><th>Port</th><th>Version</th><th>Env</th></tr></thead>
        <tbody>{data?.map((d) => {
          const s = SERVICE_STYLE[d.service_type] || SERVICE_STYLE.other;
          return (
            <tr key={d.id}><td><b><s.icon /> {d.component}</b></td><td><span className="badge" style={{ background: s.color + "22", color: s.color }}>{s.label}</span></td>
              <td>{d.application.name}</td><td>{d.server?.name || "—"}</td><td className="mono">{d.port ?? "—"}</td>
              <td className="mono">{d.current_version}</td><td><EnvBadge env={d.environment} /></td></tr>
          );
        })}</tbody>
      </table>
      {data && !data.length && <Empty>No services yet. Add them under Applications & Services, or use the template wizard.</Empty>}
      <div className="filters" style={{ borderTop: "1px solid var(--border)", borderBottom: 0 }}>
        <span className="small muted">Manage services, versions and connections in <Link to="/versions">Applications & Services</Link>.</span>
      </div>
    </div>
  );
}
