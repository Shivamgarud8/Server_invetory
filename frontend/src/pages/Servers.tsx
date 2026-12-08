import { ChevronRight, ClipboardPaste, Download, FileJson, Plus, Radar, X } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { DraftsButton, FormModal, useDraftParam, type Draft } from "../components/form";
import { PageHead } from "../components/Layout";
import { copyText } from "../components/PasswordGenerator";
import { ChipPicker, Empty, EnvBadge, Field, HealthBadge, Modal, RoleChips, StatusBadge, TagChips, TagPicker, useUi } from "../components/ui";
import { api, download } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useDebounced, useLoad, useLookups } from "../lib/hooks";
import type { Client, Network, RoleDetails, Server } from "../lib/types";
import { RoleSections, cleanRoleDetails } from "../components/roleDetails";

export const SERVER_STATUSES = ["Active", "Maintenance", "Inactive", "Decommissioned"];
const SERVER_TYPES = ["Application Server", "Database Server", "Docker Host", "Registry", "Load Balancer", "Monitoring", "Storage", "Bastion", "Other"];

export function ipOf(s: Server, type: Network["ip_type"]) {
  return s.networks.filter((n) => n.ip_type === type).map((n) => n.ip_address.split("/")[0]).join(", ");
}

export const IP_TYPE_LABEL: Record<Network["ip_type"], string> = {
  public: "Public IP", private: "Private IP", vpn: "VPN / NetBird IP", additional: "Additional IP",
};

export function useRoleNames() {
  const lk = useLookups();
  return Object.fromEntries(lk.serverRoles.map((r) => [r.code, r.name]));
}

export function Servers({ clientId, embedded }: { clientId?: number; embedded?: boolean } = {}) {
  const { can } = useAuth();
  const { toast } = useUi();
  const lk = useLookups();
  const nav = useNavigate();
  const [sp] = useSearchParams();
  const [q, setQ] = useState("");
  const [env, setEnv] = useState(sp.get("environment_id") || "");
  const [status, setStatus] = useState("");
  const [tag, setTag] = useState("");
  const [client, setClient] = useState(clientId ? String(clientId) : sp.get("client_id") || "");
  const [role, setRole] = useState(sp.get("role") || "");
  const roleNames = useRoleNames();
  const dq = useDebounced(q);
  const params = { q: dq, environment_id: env, status, tag_id: tag, client_id: client, role };
  const { data, reload } = useLoad(() => api.get<Server[]>("/servers", params), [dq, env, status, tag, client, role]);
  const { data: clients } = useLoad(() => (embedded ? Promise.resolve([] as Client[]) : api.get<Client[]>("/clients").catch(() => [])));
  const [editing, setEditing] = useState<Server | "new" | null>(null);
  const [draft, setDraft] = useState<Draft<SF> | undefined>();
  const [checking, setChecking] = useState(false);
  const resume = (d: Draft<SF>) => {
    if (!d.editId) { setDraft(d); setEditing("new"); return; }
    api.get<Server>(`/servers/${d.editId}`).then((s) => { setDraft(d); setEditing(s); }).catch((e) => toast(e.message, true));
  };
  useDraftParam<SF>("server", resume);
  const closeForm = () => { setEditing(null); setDraft(undefined); };

  const checkNow = async () => {
    setChecking(true);
    try {
      await api.post("/monitoring/check", { server_ids: (data || []).map((s) => s.id), domain_ids: [] });
      toast("Status checked");
      reload();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setChecking(false);
    }
  };

  const actions = (
    <>
      <button className="btn" disabled={checking || !data?.length} onClick={checkNow}>{checking ? "Checking…" : <><Radar /> Check status</>}</button>
      <button className="btn" onClick={() => download("/servers/export", params).catch((e) => toast(e.message, true))}><Download /> Export CSV</button>
      <DraftsButton kind="server" onResume={(d) => resume(d as Draft<SF>)} />
      {can("servers.create") && <button className="btn primary" onClick={() => setEditing("new")}><Plus /> Add Server</button>}
    </>
  );

  return (
    <>
      {!embedded && <PageHead title="Server Inventory" sub="All servers across clients and environments">{actions}</PageHead>}
      <div className="card">
        <div className="filters">
          {embedded && <div className="row" style={{ width: "100%" }}><span className="spacer" />{actions}</div>}
          {!embedded && <select value={client} onChange={(e) => setClient(e.target.value)}><option value="">All clients</option>{clients?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>}
          <input type="search" placeholder="Search name, IP, hostname, description…" value={q} onChange={(e) => setQ(e.target.value)} />
          <select value={env} onChange={(e) => setEnv(e.target.value)}><option value="">All environments</option>{lk.environments.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select>
          <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="">Any status</option>{SERVER_STATUSES.map((s) => <option key={s}>{s}</option>)}</select>
          <select value={tag} onChange={(e) => setTag(e.target.value)}><option value="">All tags</option>{lk.tags.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select>
          <select value={role} onChange={(e) => setRole(e.target.value)}><option value="">All roles</option><option value="none">No role yet</option>{lk.serverRoles.map((r) => <option key={r.code} value={r.code}>{r.name}</option>)}</select>
          <span className="spacer" />
          <span className="muted small" style={{ alignSelf: "center" }}>{data?.length ?? 0} servers</span>
        </div>
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>Server</th><th>Env</th><th>Roles</th><th>Primary IP</th><th>Private / VPN / Public</th><th>CPU / RAM / Disk</th><th>Reachability</th><th>Status</th></tr></thead>
            <tbody>
              {data?.map((s) => (
                <tr key={s.id} className="clickable" onClick={() => nav(`/servers/${s.id}`)}>
                  <td><b>{s.name}</b>{s.tags.length > 0 && <div style={{ marginTop: 3 }}><TagChips tags={s.tags} /></div>}</td>
                  <td><EnvBadge env={s.environment} /></td>
                  <td className="small"><RoleChips roles={s.roles} names={roleNames} />{s.server_type && <div className="muted">{s.server_type}</div>}</td>
                  <td className="mono">{s.primary_ip || <span className="muted">—</span>}</td>
                  <td className="mono small">{ipOf(s, "private") || "—"}<div>{ipOf(s, "vpn") || "—"}</div><div>{ipOf(s, "public") || "—"}</div></td>
                  <td className="small nowrap">
                    {s.spec?.cpu_cores ?? "–"} vCPU · {s.spec?.ram_gb != null ? `${+s.spec.ram_gb} GB` : "–"} · {s.spec?.disk_gb != null ? `${+s.spec.disk_gb} GB` : "–"}
                    {s.spec?.extra_storage_gb != null && <div className="muted">+ {+s.spec.extra_storage_gb} GB extra</div>}
                  </td>
                  <td><HealthBadge status={s.health_status} detail={s.health_detail} at={s.health_checked_at} /></td>
                  <td><StatusBadge status={s.status} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          {data && !data.length && <Empty>No servers found.</Empty>}
        </div>
      </div>
      {editing && <ServerForm initial={editing === "new" ? null : editing} draft={draft} defaultClientId={clientId} onClose={closeForm} onSaved={(s) => { closeForm(); reload(); if (!embedded) nav(`/servers/${s.id}`); }} />}
    </>
  );
}

const FACTS_CMD = `echo "hostname=$(hostname -f)"; echo "cpu=$(nproc)"; echo "ram_gb=$(awk '/MemTotal/{printf "%.0f",$2/1048576}' /proc/meminfo)"; echo "disk_gb=$(df -BG --output=size / | tail -1 | tr -dc 0-9)"; echo "ips=$(hostname -I)"`;

export interface SF {
  name: string; hostname: string; environment_id: string; client_ids: number[]; roles: string[]; server_type: string; provider: string; location: string;
  ssh_user: string; ssh_port: string; ssh_auth_method: string; ssh_key_ref: string; mount_points: string; exposed_ports: string;
  firewall_notes: string; backup_policy: string; recovery_instructions: string;
  os_name: string; os_version: string; kernel_version: string; architecture: string; docker_version: string;
  compose_version: string; status: string; owner: string; purpose: string; notes: string;
  prometheus_instance: string; cadvisor_instance: string; grafana_url: string;
  cpu_cores: string; ram_gb: string; disk_gb: string; extra_storage_gb: string;
  role_details: RoleDetails;
  networks: { ip_type: Network["ip_type"]; ip_address: string; label: string; is_primary: boolean }[]; tag_ids: number[];
}

/** Fields a JSON import may fill (only those the form shows). */
const TEXT_FIELDS = ["name", "hostname", "server_type", "provider", "location", "status", "purpose", "notes", "ssh_user", "ssh_auth_method",
  "ssh_key_ref", "prometheus_instance", "cadvisor_instance", "grafana_url"] as const;

export function ServerForm({ initial, draft, prefill, noDraft, defaultClientId, onClose, onSaved }: {
  initial: Server | null; draft?: Draft<SF>; defaultClientId?: number; onClose: () => void; onSaved: (s: Server) => void;
  /** Values to start a new server with (e.g. the IP typed in the template wizard). */
  prefill?: Partial<SF>;
  /** Hide Save as Draft (when opened from inside another form). */
  noDraft?: boolean;
}) {
  const { data: clients } = useLoad(() => api.get<Client[]>("/clients").catch(() => [] as Client[]));
  const [jsonOpen, setJsonOpen] = useState(false);
  const [jsonText, setJsonText] = useState("");
  const lk = useLookups();
  const { toast } = useUi();
  const [busy, setBusy] = useState(false);
  const [facts, setFacts] = useState(false);
  const [factsText, setFactsText] = useState("");
  const [f, setF] = useState<SF>(() => ({ ...{
    name: initial?.name || "", hostname: initial?.hostname || "", environment_id: String(initial?.environment.id || ""),
    client_ids: initial ? initial.clients.map((c) => c.id) : defaultClientId ? [defaultClientId] : [], roles: initial?.roles || [],
    ssh_user: initial?.ssh_user || "", ssh_port: initial?.ssh_port ? String(initial.ssh_port) : "22", ssh_auth_method: initial?.ssh_auth_method || "",
    ssh_key_ref: initial?.ssh_key_ref || "", mount_points: initial?.mount_points || "", exposed_ports: initial?.exposed_ports || "",
    firewall_notes: initial?.firewall_notes || "", backup_policy: initial?.backup_policy || "", recovery_instructions: initial?.recovery_instructions || "",
    server_type: initial?.server_type || "", provider: initial?.provider || "", location: initial?.location || "",
    os_name: initial?.os_name || "", os_version: initial?.os_version || "", kernel_version: initial?.kernel_version || "",
    architecture: initial?.architecture || "", docker_version: initial?.docker_version || "", compose_version: initial?.compose_version || "",
    status: initial?.status || "Active", owner: initial?.owner || "", purpose: initial?.purpose || "", notes: initial?.notes || "",
    prometheus_instance: initial?.prometheus_instance || "", cadvisor_instance: initial?.cadvisor_instance || "", grafana_url: initial?.grafana_url || "",
    cpu_cores: initial?.spec?.cpu_cores != null ? String(initial.spec.cpu_cores) : "", ram_gb: initial?.spec?.ram_gb != null ? String(+initial.spec.ram_gb) : "",
    disk_gb: initial?.spec?.disk_gb != null ? String(+initial.spec.disk_gb) : "",
    extra_storage_gb: initial?.spec?.extra_storage_gb != null ? String(+initial.spec.extra_storage_gb) : "",
    role_details: initial?.role_details || {},
    networks: initial?.networks.map((n) => ({ ip_type: n.ip_type, ip_address: n.ip_address.replace(/\/(32|128)$/, ""), label: n.label || "", is_primary: n.is_primary })) || [],
    tag_ids: initial?.tags.map((t) => t.id) || [],
  }, ...(prefill || {}), ...(draft?.data || {}) }));
  const set = (k: keyof SF, v: SF[keyof SF]) => setF((p) => ({ ...p, [k]: v }));

  useEffect(() => {
    if (!initial && !f.environment_id && lk.environments.length === 1) set("environment_id", String(lk.environments[0].id));
  }, [lk.environments]); // eslint-disable-line react-hooks/exhaustive-deps

  const applyFacts = () => {
    const kv = Object.fromEntries(factsText.split("\n").map((l) => l.split(/=(.*)/s).map((x) => x?.trim())).filter((p) => p[0] && p[1]));
    const ips: string[] = (kv.ips || "").split(/\s+/).filter((ip: string) => ip && !ip.startsWith("172.17.") && !ip.includes(":"));
    setF((p) => ({
      ...p,
      hostname: kv.hostname || p.hostname, cpu_cores: kv.cpu || p.cpu_cores, ram_gb: kv.ram_gb || p.ram_gb, disk_gb: kv.disk_gb || p.disk_gb,
      networks: ips.length && !p.networks.some((n) => n.ip_address) ? ips.map((ip) => ({ ip_type: (ip.startsWith("100.") ? "vpn" : "private") as Network["ip_type"], ip_address: ip, label: ip.startsWith("100.") ? "NetBird" : "", is_primary: false })) : p.networks,
    }));
    setFacts(false);
    toast("Server facts applied — review before saving");
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    const num = (v: string) => (v === "" ? null : +v);
    const body = {
      ...f, environment_id: +f.environment_id, ssh_port: f.ssh_port ? +f.ssh_port : null,
      spec: { cpu_cores: num(f.cpu_cores), ram_gb: num(f.ram_gb), disk_gb: num(f.disk_gb), extra_storage_gb: num(f.extra_storage_gb) },
      role_details: cleanRoleDetails(f.role_details),
      networks: f.networks.filter((n) => n.ip_address.trim()).map((n) => ({ ...n, label: n.label || null })),
    };
    try {
      const s = initial ? await api.put<Server>(`/servers/${initial.id}`, body) : await api.post<Server>("/servers", body);
      toast(initial ? "Server updated" : "Server added");
      onSaved(s);
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };

  const netSet = (i: number, k: "ip_type" | "ip_address" | "label", v: string) =>
    set("networks", f.networks.map((n, j) => (j === i ? { ...n, [k]: v } : n)));
  const setPrimary = (i: number) => set("networks", f.networks.map((n, j) => ({ ...n, is_primary: j === i })));

  return (
    <FormModal wide title={initial ? `Edit ${initial.name}` : "Add server"} onClose={onClose} formId="srv-form" saving={busy} value={f}
      draft={noDraft ? undefined : { kind: "server", title: f.name || initial?.name || "", editId: initial?.id ?? null, draftId: draft?.id }}
      footer={<>
        <button type="button" className="btn" onClick={() => setFacts(true)}><ClipboardPaste /> Paste server facts</button>
        <button type="button" className="btn" onClick={() => setJsonOpen(true)}><FileJson /> Import JSON</button>
      </>}>
      <form id="srv-form" className="form-grid" onSubmit={submit}>
        <div className="form-section" style={{ borderTop: 0, marginTop: 0, paddingTop: 0 }}>Server</div>
        <Field label="Server name" required><input required value={f.name} onChange={(e) => set("name", e.target.value)} placeholder="srv-p-03-db" /></Field>
        <Field label="Environment" required>
          <select required value={f.environment_id} onChange={(e) => set("environment_id", e.target.value)}>
            <option value="">Select…</option>{lk.environments.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
          </select>
        </Field>
        <Field label="Status"><select value={f.status} onChange={(e) => set("status", e.target.value)}>{SERVER_STATUSES.map((s) => <option key={s}>{s}</option>)}</select></Field>
        <div />

        <div className="form-section">Roles</div>
        <div className="full">
          <ChipPicker options={lk.serverRoles.map((r) => ({ value: r.code, label: r.name }))} value={f.roles} onChange={(v) => set("roles", v)} />
          <p className="small muted" style={{ margin: "6px 0 0" }}>Pick every role this server plays. Each role adds its own fields below. Add custom roles in Settings.</p>
        </div>
        <RoleSections roles={f.roles} value={f.role_details} onChange={(v) => set("role_details", v)} />

        <div className="form-section">IP addresses</div>
        <div className="full grid" style={{ gap: 8 }}>
          {f.networks.map((n, i) => (
            <div key={i} className="row">
              <select value={n.ip_type} onChange={(e) => netSet(i, "ip_type", e.target.value)} style={{ width: 170 }}>
                {Object.entries(IP_TYPE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
              <input className="mono" placeholder="10.80.0.13" value={n.ip_address} onChange={(e) => netSet(i, "ip_address", e.target.value)} />
              <input placeholder="Label (eth0, NetBird…)" value={n.label} onChange={(e) => netSet(i, "label", e.target.value)} style={{ maxWidth: 180 }} />
              <label className="check nowrap" title="Main address used for SSH and checks"><input type="radio" name="primary-ip" checked={n.is_primary} onChange={() => setPrimary(i)} /> Primary</label>
              <button type="button" className="icon-btn" aria-label="Remove IP" title="Remove IP" onClick={() => set("networks", f.networks.filter((_, j) => j !== i))}><X /></button>
            </div>
          ))}
          <div className="row wrap">
            {(["private", "public", "vpn", "additional"] as const).map((t) => (
              <button key={t} type="button" className="btn sm" onClick={() => set("networks", [...f.networks, { ip_type: t, ip_address: "", label: t === "vpn" ? "NetBird" : "", is_primary: false }])}><Plus /> {IP_TYPE_LABEL[t]}</button>
            ))}
          </div>
          <p className="small muted" style={{ margin: 0 }}>Add only the addresses the server really has. Without a primary, the private IP is used, then VPN, then public.</p>
        </div>

        <div className="form-section">CPU / RAM / Disk</div>
        <Field label="CPU cores"><input type="number" min={0} value={f.cpu_cores} onChange={(e) => set("cpu_cores", e.target.value)} /></Field>
        <Field label="RAM (GB)"><input type="number" min={0} step="0.5" value={f.ram_gb} onChange={(e) => set("ram_gb", e.target.value)} /></Field>
        <Field label="Disk (GB)"><input type="number" min={0} value={f.disk_gb} onChange={(e) => set("disk_gb", e.target.value)} /></Field>
        <Field label="Extra storage (GB)"><input type="number" min={0} value={f.extra_storage_gb} onChange={(e) => set("extra_storage_gb", e.target.value)} placeholder="Extra volumes, e.g. /data" /></Field>

        <Field label="Tags" full><TagPicker all={lk.tags} value={f.tag_ids} onChange={(v) => set("tag_ids", v)} /></Field>

        <details className="more">
          <summary><ChevronRight /> More details <span className="small muted">(hostname, description, clients, SSH, monitoring, notes)</span></summary>
          <div className="form-grid">
            <Field label="Hostname"><input value={f.hostname} onChange={(e) => set("hostname", e.target.value)} /></Field>
            <Field label="Server type (free text)">
              <input list="server-types" value={f.server_type} onChange={(e) => set("server_type", e.target.value)} />
              <datalist id="server-types">{SERVER_TYPES.map((t) => <option key={t} value={t} />)}</datalist>
            </Field>
            <Field label="Provider"><input value={f.provider} onChange={(e) => set("provider", e.target.value)} placeholder="AWS, Azure, Hetzner, On-prem…" /></Field>
            <Field label="Location"><input value={f.location} onChange={(e) => set("location", e.target.value)} placeholder="ap-south-1 / Mumbai DC" /></Field>
            <Field label="Description" full><input value={f.purpose} onChange={(e) => set("purpose", e.target.value)} placeholder="What this server is for" /></Field>
            <div className="full">
              <span className="small" style={{ fontWeight: 600 }}>Clients using this server</span>
              <div style={{ marginTop: 6 }}><ChipPicker options={(clients || []).map((c) => ({ value: c.id, label: c.name, color: c.color }))} value={f.client_ids} onChange={(v) => set("client_ids", v)} empty="No clients yet." /></div>
              <p className="small muted" style={{ margin: "6px 0 0" }}>Usually set by the client's template wizard. More than one client = <b>shared</b>.</p>
            </div>
            <Field label="SSH user"><input className="mono" value={f.ssh_user} onChange={(e) => set("ssh_user", e.target.value)} placeholder="ubuntu" /></Field>
            <Field label="SSH port"><input type="number" min={1} max={65535} value={f.ssh_port} onChange={(e) => set("ssh_port", e.target.value)} /></Field>
            <Field label="Auth method"><select value={f.ssh_auth_method} onChange={(e) => set("ssh_auth_method", e.target.value)}><option value="">—</option><option value="key">SSH key</option><option value="password">Password</option><option value="key+password">Key + password</option></select></Field>
            <Field label="Private key reference"><input value={f.ssh_key_ref} onChange={(e) => set("ssh_key_ref", e.target.value)} placeholder="Where the key lives, never the key" /></Field>
            <Field label="Prometheus instance (node_exporter)"><input className="mono" value={f.prometheus_instance} onChange={(e) => set("prometheus_instance", e.target.value)} placeholder="10.0.0.5:9100" /></Field>
            <Field label="cAdvisor instance"><input className="mono" value={f.cadvisor_instance} onChange={(e) => set("cadvisor_instance", e.target.value)} placeholder="10.0.0.5:8080" /></Field>
            <Field label="Grafana dashboard URL" full><input value={f.grafana_url} onChange={(e) => set("grafana_url", e.target.value)} placeholder="Empty = Grafana link template from Settings" /></Field>
            <Field label="Notes" full><textarea value={f.notes} onChange={(e) => set("notes", e.target.value)} /></Field>
          </div>
        </details>
      </form>

      {jsonOpen && (
        <Modal locked title="Import server from JSON" onClose={() => setJsonOpen(false)}
          footer={<><button className="btn" onClick={() => setJsonOpen(false)}>Cancel</button><button className="btn primary" onClick={() => {
            try {
              const j = JSON.parse(jsonText);
              setF((p) => {
                const n = { ...p } as SF & Record<string, unknown>;
                for (const k of TEXT_FIELDS) if (j[k] != null) n[k] = String(j[k]);
                if (j.ssh_port != null) n.ssh_port = String(j.ssh_port);
                const sp = j.spec || {};
                for (const k of ["cpu_cores", "ram_gb", "disk_gb", "extra_storage_gb"] as const) if (sp[k] != null) n[k] = String(sp[k]);
                if (j.role_details && typeof j.role_details === "object") n.role_details = j.role_details;
                if (Array.isArray(j.networks)) n.networks = j.networks.map((x: { ip_type?: string; ip_address: string; label?: string; is_primary?: boolean }) => {
                  const known = ["public", "private", "vpn", "additional"].includes(x.ip_type || "");
                  return { ip_type: (known ? x.ip_type : x.ip_type ? "additional" : "private") as Network["ip_type"], ip_address: String(x.ip_address), label: x.label || (known ? "" : x.ip_type || ""), is_primary: !!x.is_primary };
                });
                if (Array.isArray(j.roles)) n.roles = j.roles.map(String);
                const env = lk.environments.find((e) => e.name === (j.environment?.name || j.environment));
                if (env) n.environment_id = String(env.id);
                return n;
              });
              setJsonOpen(false);
              toast("Fields filled from JSON — review before saving");
            } catch {
              toast("Invalid JSON", true);
            }
          }}>Apply</button></>}>
          <p className="muted small" style={{ marginTop: 0 }}>Paste a server exported from this portal (server page → Export JSON) or an inventory entry. Fields are only filled into the form; nothing is saved until you click Save.</p>
          <textarea className="mono" rows={14} value={jsonText} onChange={(e) => setJsonText(e.target.value)} placeholder={'{"name": "snitch-app", "roles": ["application"], "networks": [{"ip_type": "private", "ip_address": "10.10.0.11"}]}'} />
        </Modal>
      )}

      {facts && (
        <Modal locked title="Paste server facts" onClose={() => setFacts(false)}
          footer={<><button className="btn" onClick={() => setFacts(false)}>Cancel</button><button className="btn primary" onClick={applyFacts}>Apply</button></>}>
          <p className="muted" style={{ marginTop: 0 }}>1. Run this on the server (read-only, no sudo needed):</p>
          <div className="row" style={{ alignItems: "flex-start" }}>
            <pre className="mono small" style={{ whiteSpace: "pre-wrap", wordBreak: "break-all", background: "var(--panel-2)", padding: 10, borderRadius: 8, margin: 0, flex: 1 }}>{FACTS_CMD}</pre>
            <button className="btn sm" onClick={() => copyText(FACTS_CMD, 0).then(() => toast("Command copied"))}>Copy</button>
          </div>
          <p className="muted">2. Paste the output here:</p>
          <textarea className="mono" rows={9} value={factsText} onChange={(e) => setFactsText(e.target.value)} placeholder={"hostname=srv-p-03-db\ncpu=4\n…"} />
        </Modal>
      )}
    </FormModal>
  );
}
