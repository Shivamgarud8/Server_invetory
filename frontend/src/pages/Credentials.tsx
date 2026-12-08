import {
  ArrowLeft, ChevronRight, CircleCheck, Copy, Download, Eye, EyeOff, History, Hourglass, KeyRound, Package, Pencil, Plus, Trash2,
} from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { KINDS, KIND_LABEL, QuickAction, openableUrl, sshCommand, type CredKind } from "../components/credentialKinds";
import { DraftsButton, FormModal, useDraftParam, type Draft } from "../components/form";
import { PageHead } from "../components/Layout";
import { GeneratorModal, GeneratorPanel, StrengthMeter, copyText } from "../components/PasswordGenerator";
import { SecretCell } from "../components/SecretCell";
import { ClientChip, Empty, EnvBadge, ExpiryBadge, Field, Modal, StatusBadge, TagChips, TagPicker, daysUntil, fmtDate, timeAgo, useUi } from "../components/ui";
import { api, download } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useDebounced, useLoad, useLookups } from "../lib/hooks";
import type { Client, Credential, Deployment, PasswordHistoryEntry, Server } from "../lib/types";

const STATUSES = ["Active", "Inactive", "Rotating", "Revoked"];

export function Credentials({ clientId, embedded }: { clientId?: number; embedded?: boolean } = {}) {
  const { can } = useAuth();
  const { toast, confirm } = useUi();
  const lk = useLookups();
  const [sp] = useSearchParams();
  const [q, setQ] = useState("");
  const [env, setEnv] = useState(sp.get("environment_id") || "");
  const [kind, setKind] = useState<"" | CredKind>((sp.get("kind") as CredKind) || "");
  const [status, setStatus] = useState("");
  const [tag, setTag] = useState("");
  const [client, setClient] = useState(clientId ? String(clientId) : sp.get("client_id") || "");
  const [rotation, setRotation] = useState(sp.get("rotation") || "");
  const [expiring, setExpiring] = useState(sp.get("expiring") === "1");
  const dq = useDebounced(q);
  const params = { q: dq, environment_id: env, kind, status, tag_id: tag, expiring, client_id: client, rotation };
  const { data, reload } = useLoad(() => api.get<Credential[]>("/credentials", params), [dq, env, kind, status, tag, expiring, client, rotation]);
  const { data: clients } = useLoad(() => (embedded ? Promise.resolve([] as Client[]) : api.get<Client[]>("/clients").catch(() => [] as Client[])));
  const [editing, setEditing] = useState<Credential | "new" | null>(null);
  const [viewing, setViewing] = useState<Credential | null>(null);
  const [rotating, setRotating] = useState<Credential | null>(null);
  const [draft, setDraft] = useState<Draft<FormState> | undefined>();
  const resume = (d: Draft<FormState>) => {
    if (!d.editId) { setDraft(d); setEditing("new"); return; }
    api.get<Credential>(`/credentials/${d.editId}`).then((c) => { setDraft(d); setEditing(c); }).catch((e) => toast(e.message, true));
  };
  useDraftParam<FormState>("credential", resume);
  const closeForm = () => { setEditing(null); setDraft(undefined); };

  const remove = async (c: Credential) => {
    if (!(await confirm(`Delete "${c.name}"?`, <p>The stored password and its history will be destroyed. This cannot be undone.</p>))) return;
    try {
      await api.del(`/credentials/${c.id}`);
      toast("Credential deleted");
      setViewing(null);
      reload();
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  const verify = async (c: Credential) => {
    if (!(await confirm("Confirm the new password works on the real system?", <p>Only confirm after you changed it on <b>{c.server?.name || c.host || "the target"}</b> and logged in with it.</p>, false))) return;
    await api.post(`/credentials/${c.id}/verify`).then(() => (toast("Marked as verified"), reload())).catch((e) => toast(e.message, true));
  };

  const actions = (
    <>
      {can("credentials.export") && <button className="btn" onClick={() => download("/credentials/export", params).catch((e) => toast(e.message, true))}><Download /> Export CSV</button>}
      <DraftsButton kind="credential" onResume={(d) => resume(d as Draft<FormState>)} />
      {can("credentials.create") && <button className="btn primary" onClick={() => setEditing("new")}><Plus /> Add Credential</button>}
    </>
  );
  const groups = KINDS.filter((k) => !kind || k.key === kind).map((k) => ({ ...k, rows: (data || []).filter((c) => c.kind === k.key) }))
    .filter((g) => g.rows.length || kind === g.key);

  return (
    <>
      {!embedded && <PageHead title="Password Management" sub="Encrypted credentials per client, server and service. Every reveal, copy and change is audited.">{actions}</PageHead>}

      <div className="card">
        <div className="filters">
          {embedded && <div className="row" style={{ width: "100%" }}><span className="spacer" />{actions}</div>}
          <input type="search" placeholder="Search name, server, username, host, URL, email…" value={q} onChange={(e) => setQ(e.target.value)} />
          {!embedded && <select value={client} onChange={(e) => setClient(e.target.value)}><option value="">All clients</option>{clients?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>}
          <select value={env} onChange={(e) => setEnv(e.target.value)}><option value="">All environments</option>{lk.environments.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select>
          <select value={kind} onChange={(e) => setKind(e.target.value as "" | CredKind)}><option value="">All types</option>{KINDS.map((k) => <option key={k.key} value={k.key}>{k.plural}</option>)}</select>
          <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="">Any status</option>{STATUSES.map((s) => <option key={s}>{s}</option>)}</select>
          <select value={rotation} onChange={(e) => setRotation(e.target.value)}><option value="">Any rotation</option><option value="due">Rotation due / overdue</option><option value="pending">Awaiting verification</option></select>
          <select value={tag} onChange={(e) => setTag(e.target.value)}><option value="">All tags</option>{lk.tags.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select>
          <label className="check"><input type="checkbox" checked={expiring} onChange={(e) => setExpiring(e.target.checked)} /> Expiring / expired</label>
          <span className="spacer" />
          <span className="muted small" style={{ alignSelf: "center" }}>{data?.length ?? 0} credentials</span>
        </div>
        {groups.map((g) => (
          <div key={g.key} className="cred-group">
            <div className="cred-group-head"><g.icon /> <b>{g.plural}</b> <span className="badge gray">{g.rows.length}</span></div>
            <div className="table-wrap">
              <table className="tbl">
                <thead><tr><th>Name</th>{!embedded && <th>Client</th>}<th>Env</th><th>{g.key === "ssh" ? "Server / host" : "Address"}</th>
                  {g.key !== "link" && <th>Username</th>}{g.key !== "link" && <th>Password</th>}{g.key === "link" && <th>Category</th>}
                  {g.key !== "link" && <th>Changed</th>}<th>Status</th><th /></tr></thead>
                <tbody>
                  {g.rows.map((c) => (
                    <tr key={c.id} className="clickable" onClick={() => setViewing(c)}>
                      <td><b>{c.name}</b>{c.tags.length > 0 && <div style={{ marginTop: 3 }}><TagChips tags={c.tags} /></div>}</td>
                      {!embedded && <td><ClientChip client={c.client} /></td>}
                      <td><EnvBadge env={c.environment} /></td>
                      <td className="small">
                        {c.kind === "ssh" ? <>
                          {c.server ? <Link to={`/servers/${c.server.id}`} onClick={(e) => e.stopPropagation()}>{c.server.name}</Link> : null}
                          <div className="mono muted">{c.host}{c.port ? `:${c.port}` : ""}</div>
                        </> : <span className="mono">{c.url ? c.url.replace(/^https?:\/\//, "") : "—"}</span>}
                        {c.linked_service && <div className="muted"><Package size={14} /> {c.linked_service.label}</div>}
                      </td>
                      {g.key !== "link" && <td className="mono">{c.username || <span className="muted">—</span>}{c.email && <div className="small muted">{c.email}</div>}</td>}
                      {g.key !== "link" && <td><SecretCell credentialId={c.id} hasSecret={c.has_secret} /></td>}
                      {g.key === "link" && <td>{c.category ? <span className="badge gray">{c.category}</span> : "—"}</td>}
                      {g.key !== "link" && <td className="small muted nowrap" title={c.last_change_reason || ""}>{timeAgo(c.password_changed_at)}{c.history_count > 0 && <div><History size={14} /> {c.history_count} previous</div>}</td>}
                      <td><StatusBadge status={c.status} />{g.key !== "link" && <div><RotationBadge c={c} /></div>}<ExpiryBadge date={c.expires_at} /></td>
                      <td className="right nowrap" onClick={(e) => e.stopPropagation()}>
                        <QuickAction c={c} compact />
                        {c.pending_verification && can("credentials.update") && <button className="icon-btn" title="Confirm the new password works on the target" aria-label="Confirm the new password works" onClick={() => verify(c)}><CircleCheck className="ok-text" /></button>}
                        {g.key !== "link" && can("credentials.update") && <button className="icon-btn" title="Generate & assign a new password" aria-label="New password" onClick={() => setRotating(c)}><KeyRound /></button>}
                        {can("credentials.update") && <button className="icon-btn" title="Edit" aria-label="Edit" onClick={() => setEditing(c)}><Pencil /></button>}
                        {can("credentials.delete") && <button className="icon-btn" title="Delete" aria-label="Delete" onClick={() => remove(c)}><Trash2 /></button>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!g.rows.length && <Empty>No {g.plural.toLowerCase()} match these filters.</Empty>}
            </div>
          </div>
        ))}
        {data && !data.length && !kind && <Empty>No credentials match these filters.</Empty>}
      </div>

      {viewing && (
        <Modal wide title={viewing.name} onClose={() => setViewing(null)} footer={<>
          {can("credentials.delete") && <button className="btn danger" onClick={() => remove(viewing)}>Delete</button>}
          <span className="spacer" />
          <QuickAction c={viewing} />
          {viewing.kind !== "link" && can("credentials.update") && <button className="btn" onClick={() => { setRotating(viewing); setViewing(null); }}><KeyRound /> New password</button>}
          {can("credentials.update") && <button className="btn primary" onClick={() => { setEditing(viewing); setViewing(null); }}>Edit</button>}
        </>}>
          <CredentialDetail c={viewing} />
          {viewing.kind !== "link" && <PasswordHistory c={viewing} />}
        </Modal>
      )}
      {rotating && <RotateModal c={rotating} onClose={() => setRotating(null)} onDone={() => { setRotating(null); reload(); }} />}
      {editing && <CredentialForm initial={editing === "new" ? null : editing} draft={draft} defaultClientId={clientId} onClose={closeForm} onSaved={() => { closeForm(); reload(); }} />}
    </>
  );
}

function RotationBadge({ c }: { c: Credential }) {
  if (c.pending_verification) return <span className="badge warn" title="Changed in the portal — confirm it was changed on the target"><Hourglass /> verify</span>;
  if (c.rotation_policy !== "periodic") return <span className="badge gray">static</span>;
  const d = daysUntil(c.next_rotation_at);
  if (d === null) return <span className="badge gray">every {c.rotation_interval_days}d</span>;
  if (d < 0) return <span className="badge danger">overdue {-d}d</span>;
  if (d <= 30) return <span className="badge warn">due in {d}d</span>;
  return <span className="badge ok" title={`every ${c.rotation_interval_days} days`}>{fmtDate(c.next_rotation_at)}</span>;
}

/** Key icon flow: generate (or type) → confirm with a reason → old password moves to the 5-version history. */
function RotateModal({ c, onClose, onDone }: { c: Credential; onClose: () => void; onDone: () => void }) {
  const { toast } = useUi();
  const [pw, setPw] = useState("");
  const [reason, setReason] = useState(c.rotation_policy === "periodic" ? "Scheduled rotation" : "");
  const [step, setStep] = useState<"generate" | "confirm">("generate");
  const [busy, setBusy] = useState(false);
  const assign = async () => {
    setBusy(true);
    try {
      await api.post(`/credentials/${c.id}/password`, { password: pw, reason });
      toast(c.has_secret ? "Password updated — previous version kept in history" : "Password saved");
      onDone();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal wide locked title={<><KeyRound /> New password — {c.name}</>} onClose={onClose}
      footer={step === "confirm" ? <>
        <button className="btn" onClick={() => setStep("generate")}><ArrowLeft /> Back</button>
        <button className="btn primary" disabled={busy || !reason.trim()} onClick={assign}>{busy ? "Saving…" : "Assign password"}</button>
      </> : undefined}>
      {step === "generate" ? (
        <GeneratorPanel onUse={(p) => { setPw(p); setStep("confirm"); }} contextHint={[c.client?.name, c.server?.name, c.credential_type.name].filter(Boolean).join(" ")} />
      ) : (
        <div className="grid" style={{ gap: 12 }}>
          <div className="gen-output">{pw}</div>
          <StrengthMeter value={pw} />
          <Field label="Reason for change" required><input autoFocus value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Scheduled rotation / staff change / suspected exposure" /></Field>
          <div className="alert warn">
            This updates the password <b>stored in the portal</b> only. Change it on <b>{c.server?.name || c.host || "the target system"}</b> too,
            then click the green tick in the list to confirm it works. The current password is kept in the encrypted history (last 5 versions).
          </div>
        </div>
      )}
    </Modal>
  );
}

function PasswordHistory({ c }: { c: Credential }) {
  const { can } = useAuth();
  const { toast } = useUi();
  const { data } = useLoad(() => api.get<PasswordHistoryEntry[]>(`/credentials/${c.id}/history`), [c.id]);
  const [revealFor, setRevealFor] = useState<PasswordHistoryEntry | null>(null);
  const [pwd, setPwd] = useState("");
  const [shown, setShown] = useState<Record<number, string>>({});
  const reveal = async () => {
    if (!revealFor) return;
    try {
      const r = await api.post<{ password: string }>(`/credentials/${c.id}/history/${revealFor.id}/reveal`, { current_password: pwd });
      setShown((s) => ({ ...s, [revealFor.id]: r.password }));
      setTimeout(() => setShown((s) => { const n = { ...s }; delete n[revealFor.id]; return n; }), 20000);
      setRevealFor(null);
      setPwd("");
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  return (
    <div style={{ marginTop: 18 }}>
      <h3><History /> Password history <span className="muted small">(last 5 versions · newest first)</span></h3>
      <div className="timeline">
        <div className="timeline-item current">
          <b>Current password</b> <span className="muted small">set {fmtDate(c.password_changed_at, true)}{c.last_change_reason ? ` · ${c.last_change_reason}` : ""}</span>
          {c.pending_verification && <span className="badge warn" style={{ marginLeft: 6 }}>awaiting verification</span>}
        </div>
        {data?.map((h, i) => (
          <div key={h.id} className="timeline-item">
            <div className="row wrap">
              <b>Version −{i + 1}</b>
              <span className="muted small">used {h.valid_from ? fmtDate(h.valid_from, true) : "?"} → {fmtDate(h.replaced_at, true)}</span>
              <span className="small">replaced by <b>{h.replaced_by || "?"}</b>{h.reason ? ` — ${h.reason}` : ""}</span>
              <span className="spacer" />
              {shown[h.id] ? <span className="secret"><span className="val shown">{shown[h.id]}</span></span>
                : can("credentials.view_history") && <button className="btn sm" onClick={() => setRevealFor(h)}>Reveal</button>}
            </div>
          </div>
        ))}
        {data && !data.length && <div className="muted small" style={{ padding: "6px 0" }}>No previous versions yet.</div>}
      </div>
      <p className="small muted" style={{ margin: "6px 0 0" }}>Old passwords are kept for audit and recovery only — they are never re-applied automatically and never included in exports.</p>
      {revealFor && (
        <Modal title="Confirm it's you" onClose={() => setRevealFor(null)} footer={<><button className="btn" onClick={() => setRevealFor(null)}>Cancel</button><button className="btn primary" onClick={reveal}>Reveal old password</button></>}>
          <p className="muted" style={{ marginTop: 0 }}>Viewing a previous password needs your login password. This is recorded in the audit log.</p>
          <Field label="Your password"><input type="password" autoFocus value={pwd} onChange={(e) => setPwd(e.target.value)} onKeyDown={(e) => e.key === "Enter" && reveal()} /></Field>
        </Modal>
      )}
    </div>
  );
}

function CopyBtn({ value }: { value: string | null }) {
  const { toast } = useUi();
  if (!value) return null;
  return <button className="icon-btn" title="Copy" aria-label="Copy" onClick={() => copyText(value, 0).then(() => toast("Copied"))}><Copy /></button>;
}

function CredentialDetail({ c }: { c: Credential }) {
  const sshCmd = sshCommand(c);
  const url = openableUrl(c.url);
  return (
    <dl className="kv">
      <dt>Type</dt><dd>{KIND_LABEL[c.kind as CredKind] || c.kind}{c.category ? ` · ${c.category}` : ""}</dd>
      <dt>Environment</dt><dd><EnvBadge env={c.environment} /></dd>
      {c.kind === "ssh" && <>
        <dt>Server</dt><dd>{c.server ? <Link to={`/servers/${c.server.id}`}>{c.server.name}</Link> : "—"}</dd>
        <dt>Host / IP</dt><dd className="mono">{c.host || "—"} <CopyBtn value={c.host} /></dd>
        <dt>Port</dt><dd className="mono">{c.port ?? "—"}</dd>
        <dt>Log in with</dt><dd>{c.auth_method === "key" ? "Private key" : "Password"}</dd>
      </>}
      {c.kind !== "link" && <>
        <dt>Username</dt><dd className="mono">{c.username || "—"} <CopyBtn value={c.username} /></dd>
        {c.email && <><dt>Email</dt><dd>{c.email} <CopyBtn value={c.email} /></dd></>}
        <dt>{c.auth_method === "key" ? "Private key" : "Password"}</dt><dd><SecretCell credentialId={c.id} hasSecret={c.has_secret} /></dd>
      </>}
      {sshCmd && <><dt>Command</dt><dd className="mono">{sshCmd} <CopyBtn value={sshCmd} /></dd></>}
      <dt>{c.kind === "link" ? "Link" : "URL"}</dt><dd>{url ? <a href={url} target="_blank" rel="noreferrer noopener">{c.url}</a> : "—"}</dd>
      <dt>Service</dt><dd>{c.service || "—"}</dd>
      <dt>Owner</dt><dd>{c.owner || "—"}</dd>
      <dt>Status</dt><dd><StatusBadge status={c.status} /></dd>
      <dt>Tags</dt><dd><TagChips tags={c.tags} /></dd>
      <dt>Description</dt><dd style={{ whiteSpace: "pre-wrap" }}>{c.description || "—"}</dd>
      <dt>Notes</dt><dd style={{ whiteSpace: "pre-wrap" }}>{c.notes || "—"}</dd>
      <dt>Password changed</dt><dd>{fmtDate(c.password_changed_at, true)}</dd>
      <dt>Expiry</dt><dd><ExpiryBadge date={c.expires_at} /></dd>
      <dt>Storage</dt><dd className="small muted">{c.secret_provider === "hashicorp" ? "HashiCorp Vault (KV v2)" : "AES-256-GCM encrypted"}</dd>
      <dt>Created / updated</dt><dd className="small muted">{fmtDate(c.created_at, true)} · {fmtDate(c.updated_at, true)}</dd>
    </dl>
  );
}

interface FormState {
  kind: CredKind; name: string; category: string; server_id: string; environment_id: string; host: string;
  port: string; username: string; email: string; auth_method: "password" | "key"; password: string; url: string; service: string;
  description: string; owner: string; status: string; expires_at: string; notes: string; tag_ids: number[];
  client_id: string; service_id: string; rotation_policy: string; rotation_interval_days: string; next_rotation_at: string; change_reason: string;
}

/** URL with an http / https switch (some sites only work on one of them). */
function UrlField({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder?: string }) {
  const scheme = /^http:\/\//i.test(value) ? "http" : "https";
  const rest = value.replace(/^https?:\/\//i, "");
  const put = (sch: string, r: string) => onChange(r.trim() ? `${sch}://${r.replace(/^https?:\/\//i, "")}` : "");
  return (
    <div className="row" style={{ gap: 6 }}>
      <div className="seg mono" role="group" aria-label="Protocol">
        {(["https", "http"] as const).map((x) => <button key={x} type="button" className={scheme === x ? "on" : ""} aria-pressed={scheme === x} onClick={() => put(x, rest)}>{x}://</button>)}
      </div>
      <input className="mono" value={rest} placeholder={placeholder} onChange={(e) => put(/^http:\/\//i.test(e.target.value) ? "http" : scheme, e.target.value)} />
    </div>
  );
}

function CredentialForm({ initial, draft, defaultClientId, onClose, onSaved }: { initial: Credential | null; draft?: Draft<FormState>; defaultClientId?: number; onClose: () => void; onSaved: () => void }) {
  const lk = useLookups();
  const { toast } = useUi();
  const { data: servers } = useLoad(() => api.get<Server[]>("/servers"));
  const { data: clients } = useLoad(() => api.get<Client[]>("/clients").catch(() => [] as Client[]));
  const { data: services } = useLoad(() => api.get<Deployment[]>("/deployments").catch(() => [] as Deployment[]));
  const [gen, setGen] = useState(false);
  const [showPw, setShowPw] = useState(false);
  const [changePw, setChangePw] = useState(!initial);
  const [busy, setBusy] = useState(false);
  const [f, setF] = useState<FormState>(() => ({
    kind: (initial?.kind as CredKind) || "ssh", name: initial?.name || "", category: initial?.category || "",
    server_id: String(initial?.server?.id || ""), environment_id: String(initial?.environment.id || ""), host: initial?.host || "",
    port: initial?.port ? String(initial.port) : "", username: initial?.username || "", email: initial?.email || "",
    auth_method: initial?.auth_method === "key" ? "key" : "password", password: "", url: initial?.url || "",
    service: initial?.service || "", description: initial?.description || "", owner: initial?.owner || "",
    status: initial?.status || "Active", expires_at: initial?.expires_at || "", notes: initial?.notes || "",
    tag_ids: initial?.tags.map((t) => t.id) || [],
    client_id: String(initial?.client?.id || defaultClientId || ""), service_id: String(initial?.linked_service?.id || ""),
    rotation_policy: initial?.rotation_policy || "static", rotation_interval_days: initial?.rotation_interval_days ? String(initial.rotation_interval_days) : "90",
    next_rotation_at: initial?.next_rotation_at || "", change_reason: "",
    ...(draft?.data || {}),
  }));
  const set = <K extends keyof FormState>(k: K, v: FormState[K]) => setF((p) => ({ ...p, [k]: v }));

  useEffect(() => {
    if (!initial && !f.environment_id && lk.environments.length === 1) set("environment_id", String(lk.environments[0].id));
  }, [lk.environments]); // eslint-disable-line react-hooks/exhaustive-deps

  /** SSH target: a saved server (by name or IP) fills host, user, port and environment; anything else is a typed host. */
  const [target, setTarget] = useState(() => initial?.server?.name || initial?.host || "");
  const pickTarget = (v: string) => {
    setTarget(v);
    const q = v.trim().toLowerCase();
    const s = servers?.find((x) => x.name.toLowerCase() === q || x.networks.some((n) => n.ip_address.split("/")[0] === q));
    setF((p) => s ? {
      ...p, server_id: String(s.id), host: q === s.name.toLowerCase() ? (s.primary_ip || "") : v.trim(),
      environment_id: String(s.environment.id), username: p.username || s.ssh_user || "", port: p.port || String(s.ssh_port || 22),
      client_id: p.client_id || (s.clients.length === 1 ? String(s.clients[0].id) : ""), name: p.name || `${s.name} ${s.ssh_user || ""}`.trim(),
    } : { ...p, server_id: "", host: v.trim() });
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (f.kind === "web" && !f.url) return toast("Add the website address", true);
    if (f.kind === "link" && !f.url) return toast("Add the link address", true);
    setBusy(true);
    const ssh = f.kind === "ssh";
    const body = {
      ...f, credential_type_id: null, environment_id: +f.environment_id,
      server_id: ssh && f.server_id ? +f.server_id : null, host: ssh ? f.host : null,
      port: ssh ? (f.port ? +f.port : 22) : null, auth_method: ssh ? f.auth_method : null,
      username: f.kind === "link" ? null : f.username, email: ["access", "web"].includes(f.kind) ? f.email : null,
      category: f.kind === "link" ? f.category : f.category || null,
      expires_at: f.expires_at || null, password: f.kind !== "link" && changePw && f.password ? f.password : null,
      client_id: f.client_id ? +f.client_id : null, service_id: f.service_id ? +f.service_id : null,
      rotation_interval_days: f.rotation_policy === "periodic" ? +f.rotation_interval_days || null : null,
      next_rotation_at: f.rotation_policy === "periodic" ? f.next_rotation_at || null : null,
      change_reason: f.change_reason || null,
    };
    try {
      if (initial) await api.put(`/credentials/${initial.id}`, body);
      else await api.post("/credentials", body);
      toast(initial ? "Credential updated" : "Credential saved (encrypted)");
      onSaved();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };

  const secretLabel = f.kind === "ssh" && f.auth_method === "key" ? "Private key" : "Password";
  const secretField = (
    <Field label={secretLabel} full={f.kind === "ssh" && f.auth_method === "key"}>
      {initial && !changePw ? (
        <div className="row"><span className="muted small">{initial.has_secret ? `${secretLabel} stored, unchanged` : `No ${secretLabel.toLowerCase()} stored`}</span>
          <button type="button" className="btn sm" onClick={() => setChangePw(true)}>{initial.has_secret ? "Change" : "Set"}</button></div>
      ) : f.kind === "ssh" && f.auth_method === "key" ? (
        <textarea className="mono" rows={6} value={f.password} onChange={(e) => set("password", e.target.value)} autoComplete="off" spellCheck={false}
          placeholder={"-----BEGIN OPENSSH PRIVATE KEY-----\n…"} />
      ) : (
        <>
          <div className="input-group">
            <input className="mono" type={showPw ? "text" : "password"} value={f.password} onChange={(e) => set("password", e.target.value)} autoComplete="new-password" placeholder="Enter or generate" />
            <button type="button" className="btn" onClick={() => setShowPw(!showPw)} title={showPw ? "Hide" : "Show"} aria-label={showPw ? "Hide password" : "Show password"}>{showPw ? <EyeOff /> : <Eye />}</button>
            <button type="button" className="btn" onClick={() => setGen(true)}><KeyRound /> Generate</button>
          </div>
          <StrengthMeter value={f.password} />
        </>
      )}
    </Field>
  );
  const KindIcon = KINDS.find((k) => k.key === f.kind)!.icon;

  return (
    <FormModal wide title={initial ? `Edit ${initial.name}` : "Add credential"} onClose={onClose} formId="cred-form" saving={busy} value={f}
      draft={{ kind: "credential", title: f.name || initial?.name || "", editId: initial?.id ?? null, draftId: draft?.id }}>
      <form id="cred-form" className="form-grid" onSubmit={submit} autoComplete="off">
        <div className="full">
          <div className="seg kinds" role="group" aria-label="Credential type">
            {KINDS.map((k) => <button key={k.key} type="button" className={f.kind === k.key ? "on" : ""} aria-pressed={f.kind === k.key} onClick={() => set("kind", k.key)}><k.icon /> {k.label}</button>)}
          </div>
          <p className="small muted" style={{ margin: "6px 0 0" }}><KindIcon size={13} /> {KINDS.find((k) => k.key === f.kind)!.help}</p>
        </div>
        <Field label={f.kind === "access" ? "Name (Harbor, Portainer, Registry…)" : "Name"} required>
          <input required value={f.name} onChange={(e) => set("name", e.target.value)}
            placeholder={{ ssh: "db-01 ubuntu", access: "Harbor", web: "AWS console", link: "Portainer" }[f.kind]} />
        </Field>
        <Field label="Environment" required>
          <select required value={f.environment_id} onChange={(e) => set("environment_id", e.target.value)}>
            <option value="">Select…</option>{lk.environments.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
          </select>
        </Field>

        {f.kind === "ssh" && <>
          <Field label="Server or IP" required>
            <input className="mono" list="cred-servers" required value={target} onChange={(e) => pickTarget(e.target.value)} placeholder="Pick a saved server or type an IP / host" />
            <datalist id="cred-servers">
              {servers?.map((s) => <option key={s.id} value={s.name}>{[s.environment.name, ...s.networks.map((n) => n.ip_address.split("/")[0])].join(" · ")}</option>)}
              {servers?.flatMap((s) => s.networks.map((n) => <option key={`${s.id}-${n.id}`} value={n.ip_address.split("/")[0]}>{s.name}</option>))}
            </datalist>
            <span className="small muted">{f.server_id ? `Saved server · connects to ${f.host || "its primary IP"}` : f.host ? "Not a saved server: the typed host is used" : ""}</span>
          </Field>
          <Field label="User" required><input className="mono" required value={f.username} onChange={(e) => set("username", e.target.value)} placeholder="ubuntu" autoComplete="off" /></Field>
          <Field label="Port"><input type="number" min={1} max={65535} value={f.port} onChange={(e) => set("port", e.target.value)} placeholder="22" /></Field>
          <Field label="Log in with">
            <div className="seg" role="group" aria-label="Log in with">
              {(["password", "key"] as const).map((m) => <button key={m} type="button" className={f.auth_method === m ? "on" : ""} aria-pressed={f.auth_method === m}
                onClick={() => { set("auth_method", m); if (initial && initial.auth_method !== m) setChangePw(true); }}>{m === "password" ? "Password" : "Private key"}</button>)}
            </div>
          </Field>
          {secretField}
        </>}

        {(f.kind === "access" || f.kind === "web") && <>
          {f.kind === "web" && <Field label="Website" required full><UrlField value={f.url} onChange={(v) => set("url", v)} placeholder="console.example.com/login" /></Field>}
          <Field label="Username"><input className="mono" value={f.username} onChange={(e) => set("username", e.target.value)} autoComplete="off" /></Field>
          <Field label="Email (optional)"><input type="email" value={f.email} onChange={(e) => set("email", e.target.value)} autoComplete="off" /></Field>
          {secretField}
          {f.kind === "access" && <Field label="URL (optional)"><UrlField value={f.url} onChange={(v) => set("url", v)} placeholder="harbor.example.com" /></Field>}
          {f.kind === "access" && <Field label="Notes" full><textarea value={f.notes} onChange={(e) => set("notes", e.target.value)} placeholder="Do not put passwords or keys here: notes are not encrypted." /></Field>}
          {f.kind === "web" && <p className="full small muted" style={{ margin: 0 }}>Open starts the site in a new tab and copies the password (cleared after 30 s). Filling the login form automatically would need a browser extension, which is not included.</p>}
        </>}

        {f.kind === "link" && <>
          <Field label="Link" required><UrlField value={f.url} onChange={(v) => set("url", v)} placeholder="portainer.example.com" /></Field>
          <Field label="Category"><input list="link-cats" value={f.category} onChange={(e) => set("category", e.target.value)} placeholder="Monitoring, Docs, Admin…" />
            <datalist id="link-cats">{["Monitoring", "Admin", "Docs", "Registry", "Dashboard", "Other"].map((x) => <option key={x} value={x} />)}</datalist></Field>
        </>}

        <Field label="Client"><select value={f.client_id} onChange={(e) => set("client_id", e.target.value)}><option value="">— None —</option>{clients?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
        <div />

        <details className="more">
          <summary><ChevronRight /> More details <span className="small muted">(service, status, {f.kind !== "link" ? "rotation, " : ""}expiry, tags{f.kind !== "access" ? ", notes" : ""})</span></summary>
          <div className="form-grid">
            <Field label="Service (application on the server)">
              <select value={f.service_id} onChange={(e) => set("service_id", e.target.value)}>
                <option value="">— Not linked to a service —</option>
                {services?.filter((d) => !f.server_id || d.server?.id === +f.server_id).map((d) => <option key={d.id} value={d.id}>{d.application.name} / {d.component}{d.server ? ` @ ${d.server.name}` : ""}</option>)}
              </select>
            </Field>
            <Field label="Status"><select value={f.status} onChange={(e) => set("status", e.target.value)}>{STATUSES.map((s) => <option key={s}>{s}</option>)}</select></Field>
            {f.kind !== "link" && <>
              <Field label="Rotation">
                <select value={f.rotation_policy} onChange={(e) => set("rotation_policy", e.target.value)}>
                  <option value="static">Static: does not rotate automatically</option>
                  <option value="periodic">Periodic: must be rotated regularly</option>
                </select>
              </Field>
              {f.rotation_policy === "periodic" ? <>
                <Field label="Rotate every (days)"><input type="number" min={1} value={f.rotation_interval_days} onChange={(e) => set("rotation_interval_days", e.target.value)} /></Field>
                <Field label="Next rotation date"><input type="date" value={f.next_rotation_at} onChange={(e) => set("next_rotation_at", e.target.value)} /></Field>
              </> : <div />}
              {initial && changePw && <Field label="Reason for password change" full><input value={f.change_reason} onChange={(e) => set("change_reason", e.target.value)} placeholder="Scheduled rotation / staff change…" /></Field>}
            </>}
            <Field label="Expiry date"><input type="date" value={f.expires_at} onChange={(e) => set("expires_at", e.target.value)} /></Field>
            <Field label="Description" full><textarea value={f.description} onChange={(e) => set("description", e.target.value)} /></Field>
            {f.kind !== "access" && <Field label="Notes" full><textarea value={f.notes} onChange={(e) => set("notes", e.target.value)} placeholder="Do not put passwords or keys here: notes are not encrypted." /></Field>}
            <Field label="Tags" full><TagPicker all={lk.tags} value={f.tag_ids} onChange={(v) => set("tag_ids", v)} /></Field>
          </div>
        </details>
      </form>
      {gen && <GeneratorModal onClose={() => setGen(false)} onUse={(pw) => { set("password", pw); setChangePw(true); }} />}
    </FormModal>
  );
}
