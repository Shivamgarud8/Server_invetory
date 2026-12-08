import { FilePen, Plus, Server as ServerIcon, X } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import { useLoad, useLookups } from "../lib/hooks";
import type { Client, RoleDetails, Server } from "../lib/types";
import { ServerForm, type SF } from "../pages/Servers";
import { SERVICE_STYLE } from "./Architecture";
import { DraftsButton, useDraftParam, useDrafts, useUnloadWarning, type Draft } from "./form";
import { DB_ENGINES } from "./roleDetails";
import { ChipPicker, EnvBadge, RoleChips, useUi } from "./ui";

// ---------------------------------------------------------------- plan model

interface WService { on: boolean; application: string; component: string; container_name: string; service_type: string; port: string }
interface WDatabase { name: string; engine: string; port: string }
interface WRow {
  key: string;
  /** A saved server: linked to the client, never copied. */
  server_id: number | null;
  /** What was typed in the server box (name or IP). */
  query: string;
  // A new server (created when the template is applied)
  name: string; roles: string[]; private_ip: string; public_ip: string; vpn_ip: string;
  /** Nginx usage for this client: "" = automatic (count of clients). */
  usage: "" | "dedicated" | "shared";
  services: WService[];
  databases: WDatabase[];
  domains: string[];
}
interface WTier { title: string; roles: string[]; rows: WRow[] }
export interface WPlan { template: string; env: string; tiers: WTier[] }

/** "2-tier" and "3-tier" are titles for the starting layout; every tier can hold any number of servers. */
const TEMPLATES: { key: string; title: string; text: string; tiers: { title: string; roles: string[] }[] }[] = [
  { key: "single", title: "Single server", text: "Everything on one server", tiers: [{ title: "Server", roles: ["proxy", "frontend", "application", "worker", "database", "cache"] }] },
  { key: "two_tier", title: "2-tier", text: "Web + application, then database", tiers: [
    { title: "Tier 1 · Web & application", roles: ["proxy", "frontend", "application", "worker"] },
    { title: "Tier 2 · Database", roles: ["database", "cache"] }] },
  { key: "three_tier", title: "3-tier", text: "Web / Nginx, application, database", tiers: [
    { title: "Tier 1 · Web / Nginx", roles: ["proxy"] },
    { title: "Tier 2 · Application", roles: ["frontend", "application", "worker"] },
    { title: "Tier 3 · Database", roles: ["database", "cache"] }] },
  { key: "custom", title: "Custom", text: "Start with one empty tier", tiers: [{ title: "Servers", roles: [] }] },
];

let seq = 0;
const newKey = () => `r${Date.now().toString(36)}${seq++}`;
const isIp = (v: string) => /^\d{1,3}(\.\d{1,3}){3}$/.test(v.trim()) || /^[0-9a-f:]+:[0-9a-f:]*$/i.test(v.trim());
const ipsOf = (s: Server) => s.networks.map((n) => n.ip_address.split("/")[0]);
const svc = (application: string, component: string, service_type: string, port: number | "" = "", container_name = ""): WService =>
  ({ on: true, application, component, container_name, service_type, port: String(port) });

/** Services a new server row starts with, from its roles. Every value stays editable. */
function servicesForRoles(roles: string[], code: string): WService[] {
  const out: WService[] = [];
  if (roles.includes("proxy")) out.push(svc("Nginx", "Nginx", "proxy", 443));
  if (roles.includes("frontend")) out.push(svc(`${code} UI`, "UI", "ui", 3000));
  if (roles.includes("application")) out.push(svc(`${code} API`, "API", "api", 8080));
  if (roles.includes("worker")) out.push(svc(`${code} Worker`, "Worker", "worker"));
  if (roles.includes("database")) out.push(svc("PostgreSQL", "PostgreSQL", "database", 5432));
  if (roles.includes("cache")) out.push(svc("Redis", "Redis", "cache", 6379));
  return out;
}

/**
 * Services, databases and domains a saved server already has (from its role details), else from its roles.
 * Domains and database names are only copied when no other client uses the server: on a shared server they
 * belong to the other clients.
 */
function fromSaved(s: Server, code: string, clientId: number): Pick<WRow, "services" | "databases" | "domains"> {
  const own = !s.clients.some((c) => c.id !== clientId);
  const d: RoleDetails = s.role_details || {};
  const services: WService[] = [];
  if (s.roles.includes("proxy")) {
    const port = Number((d.nginx?.ports || "").split(/[^0-9]+/).filter(Boolean).pop()) || 443;
    services.push(svc("Nginx", "Nginx", "proxy", port, ""));
  }
  for (const c of d.frontend?.containers || []) services.push(svc(c.name, c.name, "ui", c.port ?? "", c.name));
  for (const c of d.api?.containers || []) services.push(svc(c.name, c.name, /worker/i.test(c.name) ? "worker" : "api", c.port ?? "", c.name));
  if (d.database?.engine || s.roles.includes("database")) {
    const engine = d.database?.engine || "postgresql";
    services.push(svc(engine === "postgresql" ? "PostgreSQL" : engine, engine === "postgresql" ? "PostgreSQL" : engine, "database", d.database?.port ?? ""));
  }
  if (d.redis || s.roles.includes("cache")) services.push(svc("Redis", "Redis", "cache", d.redis?.port ?? 6379));
  const has = (t: string) => services.some((x) => x.service_type === t);
  for (const x of servicesForRoles(s.roles, code)) if (!has(x.service_type)) services.push(x);
  return {
    services,
    databases: own ? (d.database?.databases || []).map((name) => ({ name, engine: d.database?.engine || "postgresql", port: String(d.database?.port ?? "") })) : [],
    domains: own ? [...(d.nginx?.domains || [])] : [],
  };
}

function emptyRow(roles: string[], code: string, name = ""): WRow {
  return { key: newKey(), server_id: null, query: name, name, roles, private_ip: "", public_ip: "", vpn_ip: "", usage: "",
    services: servicesForRoles(roles, code), databases: [], domains: [] };
}

function startPlan(template: string, code: string): WPlan {
  const t = TEMPLATES.find((x) => x.key === template) || TEMPLATES[2];
  return { template: t.key, env: "", tiers: t.tiers.map((x) => ({ title: x.title, roles: x.roles, rows: [emptyRow(x.roles, code)] })) };
}

/** proxy → ui/api; ui → api on the same server; api/worker → database/cache/queue/storage */
function autoDeps(services: { service_type: string; server_index: number }[]) {
  const deps: { from_index: number; to_index: number }[] = [];
  services.forEach((a, i) => services.forEach((b, j) => {
    if (i === j) return;
    const link = (a.service_type === "proxy" && ["ui", "api"].includes(b.service_type)) ||
      (a.service_type === "ui" && b.service_type === "api" && a.server_index === b.server_index) ||
      (["api", "worker"].includes(a.service_type) && ["database", "cache", "queue", "storage"].includes(b.service_type));
    if (link) deps.push({ from_index: i, to_index: j });
  }));
  return deps;
}

// ---------------------------------------------------------------- wizard

export function TemplateWizard({ client, onDone }: { client: Client; onDone: () => void }) {
  const { toast } = useUi();
  const lk = useLookups();
  const nav = useNavigate();
  const { save: saveDraft, remove: removeDraft } = useDrafts();
  const { data: saved, reload: reloadServers } = useLoad(() => api.get<Server[]>("/servers"));
  const code = (client.code || client.name).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "client";
  const start = TEMPLATES.some((t) => t.key === client.architecture_type) ? client.architecture_type : "three_tier";
  const [plan, setPlan] = useState<WPlan>(() => startPlan(start, code));
  const [draftId, setDraftId] = useState<string | undefined>();
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [register, setRegister] = useState<{ tier: number; row: number; prefill: Partial<SF> } | null>(null);
  const top = useRef<HTMLDivElement>(null);
  useUnloadWarning(dirty);

  useDraftParam<WPlan>("wizard", (d) => {
    if (d.editId === client.id) { setPlan(d.data); setDraftId(d.id); setDirty(false); }
  });

  const update = (fn: (p: WPlan) => WPlan) => { setPlan(fn); setDirty(true); };
  const setRow = (ti: number, ri: number, fn: (r: WRow) => WRow) =>
    update((p) => ({ ...p, tiers: p.tiers.map((t, i) => (i !== ti ? t : { ...t, rows: t.rows.map((r, j) => (j === ri ? fn(r) : r)) })) }));
  const byId = useMemo(() => new Map((saved || []).map((s) => [s.id, s])), [saved]);

  const choose = (key: string) => {
    if (key === plan.template) return;
    setPlan((p) => ({ ...startPlan(key, code), env: p.env }));
    setDirty(true);
  };

  /** Typing in the server box: a saved name or IP selects that server; anything else is a new server. */
  const typeServer = (ti: number, ri: number, q: string) => {
    const v = q.trim().toLowerCase();
    const hit = v ? (saved || []).find((s) => s.name.toLowerCase() === v || ipsOf(s).includes(v)) : undefined;
    setRow(ti, ri, (r) => {
      if (hit) return { ...r, query: hit.name, server_id: hit.id, ...fromSaved(hit, code, client.id) };
      const ip = isIp(q);
      return { ...r, query: q, server_id: null, name: ip ? r.name : q.trim(), private_ip: ip ? q.trim() : r.private_ip,
        ...(r.server_id ? { services: servicesForRoles(r.roles, code), databases: [], domains: [] } : {}) };
    });
  };

  const draftNow = () => {
    const id = saveDraft({ id: draftId, kind: "wizard", title: `${client.name} — ${TEMPLATES.find((t) => t.key === plan.template)?.title}`,
      editId: client.id, path: `/clients/${client.id}?tab=template`, data: plan });
    setDraftId(id);
    setDirty(false);
    toast("Wizard saved as draft");
  };

  const flat = plan.tiers.flatMap((t) => t.rows);
  const problems: string[] = [];
  const ids = flat.map((r) => r.server_id).filter(Boolean);
  if (new Set(ids).size !== ids.length) problems.push("The same saved server is listed twice.");
  flat.forEach((r) => {
    if (r.server_id) return;
    if (!r.name.trim()) problems.push("Every new server needs a name (or pick a saved server).");
    else if (!r.roles.length) problems.push(`Give ${r.name} at least one role.`);
    const clash = (saved || []).find((s) => s.name.toLowerCase() === r.name.trim().toLowerCase()
      || [r.private_ip, r.public_ip, r.vpn_ip].some((ip) => ip.trim() && ipsOf(s).includes(ip.trim())));
    if (clash) problems.push(`${r.name || r.private_ip} matches the saved server ${clash.name} — pick it from the list.`);
  });

  const apply = async () => {
    const envId = Number(plan.env || lk.environments[0]?.id);
    if (!envId) return toast("Pick an environment", true);
    if (problems.length) return toast(problems[0], true);
    const services: { server_index: number; application: string; component: string; service_type: string; port: number | null; container_name: string | null }[] = [];
    const databases: { server_index: number; name: string; engine: string; port: number | null }[] = [];
    const domains: { server_index: number; name: string }[] = [];
    flat.forEach((r, i) => {
      r.services.filter((s) => s.on && s.application.trim() && s.component.trim()).forEach((s) => services.push({
        server_index: i, application: s.application.trim(), component: s.component.trim(), service_type: s.service_type,
        port: s.port ? Number(s.port) : null, container_name: s.container_name.trim() || null }));
      r.databases.filter((d) => d.name.trim()).forEach((d) => databases.push({ server_index: i, name: d.name.trim(), engine: d.engine, port: d.port ? Number(d.port) : null }));
      r.domains.filter((d) => d.trim()).forEach((d) => domains.push({ server_index: i, name: d.trim() }));
    });
    setBusy(true);
    try {
      const res = await api.post<{ servers: number; linked: number; services: number; databases: number; domains: number; skipped_domains: string[] }>(`/clients/${client.id}/apply-template`, {
        template: plan.template,
        servers: flat.map((r) => (r.server_id ? { server_id: r.server_id, usage: r.usage || null } : {
          name: r.name.trim(), roles: r.roles, environment_id: envId, usage: r.usage || null,
          private_ip: r.private_ip.trim() || null, public_ip: r.public_ip.trim() || null, vpn_ip: r.vpn_ip.trim() || null,
        })),
        services, databases, domains, dependencies: autoDeps(services),
      });
      if (draftId) removeDraft(draftId);
      setDirty(false);
      toast(`Linked ${res.linked} and created ${res.servers} servers, ${res.services} services, ${res.databases} databases, ${res.domains} domains`
        + (res.skipped_domains.length ? ` (already recorded: ${res.skipped_domains.join(", ")})` : ""));
      onDone();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid wizard" style={{ gap: 16 }} ref={top}>
      <div className="row wrap">
        <div className="grid grid-4 grow" style={{ gap: 10 }}>
          {TEMPLATES.map((t) => (
            <button key={t.key} className={`card card-pad client-card tpl ${plan.template === t.key ? "on" : ""}`} onClick={() => choose(t.key)} aria-pressed={plan.template === t.key}>
              <b>{t.title}</b><div className="small muted" style={{ marginTop: 4 }}>{t.text}</div>
            </button>
          ))}
        </div>
      </div>
      <div className="row wrap">
        <label className="field" style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>Environment for new servers
          <select value={plan.env} onChange={(e) => update((p) => ({ ...p, env: e.target.value }))} style={{ width: 170 }}>{lk.environments.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select>
        </label>
        <span className="spacer" />
        {dirty && <span className="badge warn">unsaved</span>}
        <DraftsButton kind="wizard" onResume={(d: Draft) => {
          if (d.editId === client.id) { setPlan(d.data as WPlan); setDraftId(d.id); setDirty(false); }
          else nav(`${d.path}&draft=${encodeURIComponent(d.id)}`);
        }} />
        <button className="btn" onClick={draftNow}><FilePen /> Save as Draft</button>
        <button className="btn primary" disabled={busy || !!problems.length} title={problems[0]} onClick={apply}>{busy ? "Saving…" : "Save to client"}</button>
      </div>
      {dirty && problems.length > 0 && <div className="alert warn">{problems[0]}</div>}

      {plan.tiers.map((tier, ti) => (
        <div key={ti} className="card card-pad grid tier" style={{ gap: 10 }}>
          <div className="row">
            <input className="tier-title" value={tier.title} aria-label="Tier title" onChange={(e) => update((p) => ({ ...p, tiers: p.tiers.map((t, i) => (i === ti ? { ...t, title: e.target.value } : t)) }))} />
            <span className="spacer" />
            <button className="btn sm" onClick={() => update((p) => ({ ...p, tiers: p.tiers.map((t, i) => (i === ti ? { ...t, rows: [...t.rows, emptyRow(t.roles, code)] } : t)) }))}><Plus /> Add server</button>
            {plan.tiers.length > 1 && tier.rows.length === 0 && <button className="icon-btn" title="Remove tier" aria-label="Remove tier" onClick={() => update((p) => ({ ...p, tiers: p.tiers.filter((_, i) => i !== ti) }))}><X /></button>}
          </div>
          {tier.rows.map((r, ri) => (
            <RowEditor key={r.key} row={r} saved={saved || []} server={r.server_id ? byId.get(r.server_id) : undefined} clientId={client.id} code={code}
              onType={(q) => typeServer(ti, ri, q)} onChange={(fn) => setRow(ti, ri, fn)}
              onRemove={() => update((p) => ({ ...p, tiers: p.tiers.map((t, i) => (i === ti ? { ...t, rows: t.rows.filter((_, j) => j !== ri) } : t)) }))}
              onRegister={() => setRegister({ tier: ti, row: ri, prefill: {
                name: r.name, roles: r.roles.length ? r.roles : tier.roles, environment_id: plan.env || String(lk.environments[0]?.id || ""),
                networks: r.private_ip ? [{ ip_type: "private", ip_address: r.private_ip, label: "", is_primary: true }] : [],
              } })} />
          ))}
          {!tier.rows.length && <p className="muted small" style={{ margin: 0 }}>No servers in this tier.</p>}
        </div>
      ))}
      <div className="row">
        <button className="btn sm" onClick={() => update((p) => ({ ...p, tiers: [...p.tiers, { title: `Tier ${p.tiers.length + 1}`, roles: [], rows: [] }] }))}><Plus /> Add tier</button>
        <span className="spacer" />
        <span className="small muted">Saved servers are linked, never copied. Nothing is installed or changed on real servers.</span>
      </div>

      {register && (
        <ServerForm initial={null} noDraft prefill={register.prefill} onClose={() => setRegister(null)} onSaved={(s) => {
          const { tier, row } = register;
          setRegister(null);
          reloadServers();
          setRow(tier, row, (r) => ({ ...r, query: s.name, server_id: s.id, ...fromSaved(s, code, client.id) }));
        }} />
      )}
    </div>
  );
}

// ---------------------------------------------------------------- one server row

function RowEditor({ row: r, saved, server, clientId, code, onType, onChange, onRemove, onRegister }: {
  row: WRow; saved: Server[]; server?: Server; clientId: number; code: string;
  onType: (q: string) => void; onChange: (fn: (r: WRow) => WRow) => void; onRemove: () => void; onRegister: () => void;
}) {
  const lk = useLookups();
  const roleNames = Object.fromEntries(lk.serverRoles.map((x) => [x.code, x.name]));
  const roles = server ? server.roles : r.roles;
  const listId = `srv-list-${r.key}`;
  const users = server ? new Set([...server.clients.map((c) => c.id), clientId]).size : 1;
  const auto = users > 1 ? "shared" : "dedicated";
  const setSvc = (i: number, k: keyof WService, v: string | boolean) => onChange((x) => ({ ...x, services: x.services.map((s, j) => (j === i ? { ...s, [k]: v } : s)) }));
  const unknown = !server && r.query.trim() !== "";

  return (
    <div className={`wrow ${server ? "saved" : "new"}`}>
      <div className="row wrap" style={{ gap: 8 }}>
        <ServerIcon />
        <input className="srv-pick" list={listId} value={r.query} placeholder="Pick a saved server or type an IP / name" onChange={(e) => onType(e.target.value)} aria-label="Server" />
        <datalist id={listId}>
          {saved.map((s) => <option key={s.id} value={s.name}>{[s.environment.name, ...ipsOf(s)].join(" · ")}</option>)}
          {saved.flatMap((s) => ipsOf(s).map((ip) => <option key={`${s.id}-${ip}`} value={ip}>{s.name}</option>))}
        </datalist>
        {server ? <span className="badge ok">saved server · linked</span> : <span className="badge gray">new server</span>}
        {unknown && <button className="btn sm" onClick={onRegister}><Plus /> Register new server</button>}
        {roles.includes("proxy") && (
          <span className="row" style={{ gap: 6 }} title="Counted from the clients mapped to this Nginx; you can override it">
            <span className={`badge ${(r.usage || auto) === "shared" ? "warn" : "gray"}`}>Nginx {(r.usage || auto)}{!r.usage && users > 1 ? ` · ${users} clients` : ""}</span>
            <select value={r.usage} onChange={(e) => onChange((x) => ({ ...x, usage: e.target.value as WRow["usage"] }))} style={{ width: 120 }} aria-label="Nginx usage">
              <option value="">Automatic</option><option value="dedicated">Dedicated</option><option value="shared">Shared</option>
            </select>
          </span>
        )}
        <span className="spacer" />
        <button className="icon-btn" title="Remove server from the template" aria-label="Remove server" onClick={onRemove}><X /></button>
      </div>

      {server ? (
        <div className="row wrap small" style={{ gap: 10, marginTop: 8 }}>
          <EnvBadge env={server.environment} />
          <span className="mono">{ipsOf(server).join(", ") || "no IP"}</span>
          <RoleChips roles={server.roles} names={roleNames} />
          {server.clients.length > 0 && <span className="muted">used by {server.clients.map((c) => c.name).join(", ")}</span>}
        </div>
      ) : (
        <div className="form-grid" style={{ marginTop: 8 }}>
          <label className="field"><span className="req">Name</span><input value={r.name} onChange={(e) => onChange((x) => ({ ...x, name: e.target.value }))} placeholder="web-01" /></label>
          <label className="field"><span>Private IP</span><input className="mono" value={r.private_ip} onChange={(e) => onChange((x) => ({ ...x, private_ip: e.target.value }))} placeholder="10.0.0.10" /></label>
          <label className="field"><span>Public IP</span><input className="mono" value={r.public_ip} onChange={(e) => onChange((x) => ({ ...x, public_ip: e.target.value }))} /></label>
          <label className="field"><span>VPN / NetBird IP</span><input className="mono" value={r.vpn_ip} onChange={(e) => onChange((x) => ({ ...x, vpn_ip: e.target.value }))} placeholder="100.x.x.x" /></label>
          <div className="full"><ChipPicker options={lk.serverRoles.map((x) => ({ value: x.code, label: x.name }))} value={r.roles}
            onChange={(v) => onChange((x) => {
              const added = servicesForRoles(v.filter((c) => !x.roles.includes(c)), code).filter((s) => !x.services.some((y) => y.service_type === s.service_type));
              return { ...x, roles: v, services: [...x.services, ...added] };
            })} /></div>
        </div>
      )}

      <div className="wrow-sub">
        <div className="row"><b className="small">Instances / containers</b><span className="spacer" />
          <button className="btn sm" onClick={() => onChange((x) => ({ ...x, services: [...x.services, svc("", "", "other")] }))}><Plus /> Instance</button></div>
        {r.services.length > 0 && (
          <table className="tbl compact">
            <thead><tr><th /><th>Application</th><th>Instance</th><th>Container</th><th>Type</th><th>Port</th><th /></tr></thead>
            <tbody>{r.services.map((s, i) => (
              <tr key={i} style={{ opacity: s.on ? 1 : 0.45 }}>
                <td><input type="checkbox" checked={s.on} onChange={(e) => setSvc(i, "on", e.target.checked)} aria-label="Include" /></td>
                <td><input value={s.application} onChange={(e) => setSvc(i, "application", e.target.value)} /></td>
                <td><input value={s.component} onChange={(e) => setSvc(i, "component", e.target.value)} /></td>
                <td><input className="mono" value={s.container_name} onChange={(e) => setSvc(i, "container_name", e.target.value)} placeholder="optional" /></td>
                <td><select value={s.service_type} onChange={(e) => setSvc(i, "service_type", e.target.value)}>{Object.entries(SERVICE_STYLE).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</select></td>
                <td><input className="mono" value={s.port} onChange={(e) => setSvc(i, "port", e.target.value.replace(/[^0-9]/g, ""))} style={{ width: 80 }} /></td>
                <td><button className="icon-btn" title="Remove" aria-label="Remove instance" onClick={() => onChange((x) => ({ ...x, services: x.services.filter((_, j) => j !== i) }))}><X /></button></td>
              </tr>
            ))}</tbody>
          </table>
        )}
      </div>

      {roles.includes("database") && (
        <div className="wrow-sub">
          <div className="row"><b className="small">Databases for this client</b><span className="spacer" />
            <button className="btn sm" onClick={() => onChange((x) => ({ ...x, databases: [...x.databases, { name: "", engine: x.databases[0]?.engine || "postgresql", port: x.databases[0]?.port || "" }] }))}><Plus /> Database</button></div>
          {r.databases.map((d, i) => (
            <div key={i} className="row" style={{ marginTop: 6 }}>
              <input className="mono" value={d.name} placeholder="database name" onChange={(e) => onChange((x) => ({ ...x, databases: x.databases.map((y, j) => (j === i ? { ...y, name: e.target.value } : y)) }))} />
              <select value={d.engine} onChange={(e) => onChange((x) => ({ ...x, databases: x.databases.map((y, j) => (j === i ? { ...y, engine: e.target.value } : y)) }))} style={{ width: 140 }}>{DB_ENGINES.map((e) => <option key={e}>{e}</option>)}</select>
              <input className="mono" value={d.port} placeholder="port" style={{ width: 90 }} onChange={(e) => onChange((x) => ({ ...x, databases: x.databases.map((y, j) => (j === i ? { ...y, port: e.target.value.replace(/[^0-9]/g, "") } : y)) }))} />
              <button className="icon-btn" title="Remove" aria-label="Remove database" onClick={() => onChange((x) => ({ ...x, databases: x.databases.filter((_, j) => j !== i) }))}><X /></button>
            </div>
          ))}
        </div>
      )}

      {roles.includes("proxy") && (
        <div className="wrow-sub">
          <div className="row"><b className="small">Domains on this Nginx</b><span className="spacer" />
            <button className="btn sm" onClick={() => onChange((x) => ({ ...x, domains: [...x.domains, ""] }))}><Plus /> Domain</button></div>
          {r.domains.map((d, i) => (
            <div key={i} className="row" style={{ marginTop: 6 }}>
              <input className="mono" value={d} placeholder="shop.example.com" onChange={(e) => onChange((x) => ({ ...x, domains: x.domains.map((y, j) => (j === i ? e.target.value : y)) }))} />
              <button className="icon-btn" title="Remove" aria-label="Remove domain" onClick={() => onChange((x) => ({ ...x, domains: x.domains.filter((_, j) => j !== i) }))}><X /></button>
            </div>
          ))}
          {r.domains.length > 0 && <p className="small muted" style={{ margin: "6px 0 0" }}>Domains get SSL and uptime monitoring automatically.</p>}
        </div>
      )}
    </div>
  );
}
