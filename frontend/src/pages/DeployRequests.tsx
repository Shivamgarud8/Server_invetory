/** Deployment requests: ask → review → deploy outside the portal → mark deployed or failed.
 *  Marking "deployed" updates the version on every target and writes version history. */
import { ChevronRight, ExternalLink, Mail, Plus, Send } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { PageHead } from "../components/Layout";
import { GroupEditor, MemberChips } from "../components/groups";
import { FormModal } from "../components/form";
import { DeployEmailSettings, EmailPreview } from "../components/deployEmail";
import { SimpleRequestForm } from "../components/deployForm";
import { ClientChip, EnvBadge, Field, Modal, StatusIcon, fmtDate, timeAgo, useUi } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useLoad, useLookups } from "../lib/hooks";
import type { Application, Client, DeployRequest, DeployStatus, Deployment, Server, TargetGroup } from "../lib/types";

export const DEPLOY_PERMS = ["deployments.request", "deployments.view", "deployments.review", "deployments.deploy", "deployments.manage"];
/** Permissions that open the request list (deployments.manage alone only edits deployment groups) */
export const REQUEST_PERMS = ["deployments.request", "deployments.view", "deployments.review", "deployments.deploy"];

const STATUS: Record<DeployStatus, [string, string, string]> = {
  submitted: ["warn", "Waiting for review", "A reviewer needs to approve, reject or send it back."],
  changes_requested: ["warn", "Needs changes", "The requester should edit the request and send it again."],
  approved: ["primary", "Approved — ready to deploy", "Deploy it, then mark it deployed or failed here."],
  rejected: ["danger", "Rejected", "This request will not be deployed."],
  cancelled: ["gray", "Cancelled", "This request was withdrawn."],
  deployed: ["ok", "Deployed", "The new version is recorded on every target."],
  failed: ["danger", "Failed", "The deployment failed. Versions were not changed."],
};

export function DeployStatusBadge({ status }: { status: DeployStatus }) {
  const [cls, label, help] = STATUS[status];
  return <span className={`badge ${cls}`} title={help}>{label}</span>;
}

type Tab = "requests" | "groups" | "email";

export function DeployRequests() {
  const { can } = useAuth();
  const [sp, setSp] = useSearchParams();
  const seeRequests = REQUEST_PERMS.some(can);
  const tab: Tab = !seeRequests ? "groups" : (sp.get("tab") as Tab) || "requests";
  const openId = Number(sp.get("request")) || null;
  const startNew = sp.get("new") === "1";
  return (
    <>
      <PageHead title="Deployments" sub="Ask for a new version, get it approved, then record that it is live." />
      <div className="steps">
        <span><b>1</b> Request</span><ChevronRight /><span><b>2</b> Review</span><ChevronRight /><span><b>3</b> Deploy (outside the portal)</span><ChevronRight /><span><b>4</b> Mark deployed</span>
      </div>
      <div className="tabs">
        {seeRequests && <button className={tab === "requests" ? "active" : ""} onClick={() => setSp({})}>Requests</button>}
        <button className={tab === "groups" ? "active" : ""} onClick={() => setSp({ tab: "groups" })}>Deployment groups</button>
        {can("reports.manage") && <button className={tab === "email" ? "active" : ""} onClick={() => setSp({ tab: "email" })}><Mail size={14} /> Email</button>}
      </div>
      {!seeRequests && <div className="alert info" style={{ marginBottom: 12 }}>
        You can manage deployment groups. To see or make deployment requests you need the Deployments
        “Request”, “View”, “Review” or “Deploy” permission.</div>}
      {tab === "requests" ? <RequestList openId={openId} startNew={startNew} onOpen={(id) => setSp(id ? { request: String(id) } : {})} />
        : tab === "email" && can("reports.manage") ? <DeployEmailSettings />
          : <DeploymentGroups canEdit={can("deployments.manage")} />}
    </>
  );
}

// ---------------------------------------------------------------- list

function RequestList({ openId, startNew, onOpen }: { openId: number | null; startNew: boolean; onOpen: (id: number | null) => void }) {
  const { can } = useAuth();
  const [state, setState] = useState<"open" | "done" | "">("open");
  const [mine, setMine] = useState(false);
  const seeAll = can("deployments.view") || can("deployments.review") || can("deployments.deploy");
  const { data, error, reload, loading } = useLoad(() => api.get<DeployRequest[]>("/deploy-requests", { state, mine: mine ? "true" : "" }), [state, mine]);
  // new = the developers' form (like the Google form); detailed = application + targets, updates recorded versions
  const [form, setForm] = useState<DeployRequest | "new" | "detailed" | null>(null);
  // the "Deployment request" button in the top bar links here with ?new=1
  useEffect(() => {
    if (startNew) {
      if (can("deployments.request")) setForm("new");
      onOpen(null);
    }
  }, [startNew]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="card">
      <div className="filters">
        <span className="segmented">
          {([["open", "Open"], ["done", "Finished"], ["", "All"]] as const).map(([v, l]) => (
            <button key={v} className={state === v ? "on" : ""} onClick={() => setState(v)}>{l}</button>
          ))}
        </span>
        {seeAll && <label className="check"><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Only mine</label>}
        <span className="spacer" />
        {can("deployments.request") && <button className="btn primary" onClick={() => setForm("new")}><Plus /> New deployment request</button>}
      </div>
      {error ? <div className="alert danger">Could not load deployment requests: {error}</div> : !loading && !data?.length ? (
        <div className="empty">{state === "open" ? "Nothing is waiting. " : "No requests here. "}
          {can("deployments.request") && <>Click <b>New deployment request</b> to ask for a new version.</>}</div>
      ) : (
        <div className="table-wrap">
          <table className="tbl">
            <thead><tr><th>#</th><th>Application</th><th>Where</th><th>Version</th><th>When</th><th>Status</th><th>Requested by</th><th>Updated</th></tr></thead>
            <tbody>
              {data?.map((r) => (
                <tr key={r.id} className="clickable" onClick={() => onOpen(r.id)}>
                  <td className="muted">#{r.id}</td>
                  <td><b>{r.application_name}</b>{r.component && <div className="small muted">{r.component}</div>}</td>
                  <td>
                    <div className="row wrap" style={{ gap: 4 }}>
                      <EnvBadge env={r.environment} />
                      {r.form !== "simple" && r.client && <ClientChip client={r.client} />}
                      {r.deployment_group_name && <span className="badge gray">{r.deployment_group_name}</span>}
                    </div>
                    <div className="small muted">{r.form === "simple" ? r.place_label : `${r.targets.length} target${r.targets.length === 1 ? "" : "s"}`}</div>
                  </td>
                  <td className="mono nowrap">{r.form === "simple" ? <b>{r.requested_version}</b>
                    : <><span className="muted">{r.current_version || "—"}</span> → <b>{r.requested_version}</b></>}</td>
                  <td className="small nowrap">{whenText(r) || <span className="muted">—</span>}</td>
                  <td><DeployStatusBadge status={r.status} />{r.email_status === "failed" && <> <span className="badge danger" title={r.email_error || ""}><Mail size={11} /> not emailed</span></>}</td>
                  <td>{r.requested_by_name}</td>
                  <td className="small muted nowrap" title={fmtDate(r.updated_at, true)}>{timeAgo(r.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {form && (form === "new" || (form !== "detailed" && form.form === "simple")
        ? <SimpleRequestForm initial={form === "new" ? null : form} onClose={() => setForm(null)}
          onSaved={(r) => { setForm(null); reload(); onOpen(r.id); }}
          onDetailed={form === "new" && can("versions.update") ? () => setForm("detailed") : undefined} />
        : <RequestForm initial={form === "detailed" ? null : form} onClose={() => setForm(null)}
          onSaved={(r) => { setForm(null); reload(); onOpen(r.id); }} />)}
      {openId != null && <RequestDetail id={openId} onClose={() => onOpen(null)} onChanged={reload}
        onEdit={(r) => { onOpen(null); setForm(r); }} />}
    </div>
  );
}

/** "Wed 23 Dec 2026 · anytime" / "Wed 23 Dec 2026 · 21:00–23:30"; empty for requests made with the detailed form */
export function whenText(r: DeployRequest) {
  if (!r.deploy_date) return "";
  const day = new Date(`${r.deploy_date}T00:00:00`).toLocaleDateString(undefined, { weekday: "short", day: "2-digit", month: "short", year: "numeric" });
  if (r.anytime || !r.window_start) return `${day} · anytime`;
  return `${day} · ${r.window_start.slice(0, 5)}${r.window_end ? `–${r.window_end.slice(0, 5)}` : ""}`;
}

// ---------------------------------------------------------------- form

/** Version from a GitHub release link: …/releases/tag/v4.27.0 → v4.27.0 */
function versionFromUrl(url: string) {
  const m = url.match(/\/releases\/tag\/([^/?#]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}

/** Choices that decide the targets; while none of them changes, an edited request keeps its targets */
const WHERE_FIELDS = ["application_id", "environment_id", "component", "client_id", "server_id", "deployment_group_id"] as const;

function RequestForm({ initial, onClose, onSaved }: { initial: DeployRequest | null; onClose: () => void; onSaved: (r: DeployRequest) => void }) {
  const { toast } = useUi();
  const lk = useLookups();
  const { data: apps } = useLoad(() => api.get<Application[]>("/applications"));
  const { data: clients } = useLoad(() => api.get<Client[]>("/clients").catch(() => [] as Client[]));
  const { data: servers } = useLoad(() => api.get<Server[]>("/servers").catch(() => [] as Server[]));
  const { data: dgroups } = useLoad(() => api.get<TargetGroup[]>("/groups", { kind: "deployment" }).catch(() => [] as TargetGroup[]));
  const { data: rgroups } = useLoad(() => api.get<TargetGroup[]>("/groups", { kind: "release" }).catch(() => [] as TargetGroup[]));
  const [start] = useState(() => ({
    application_id: initial?.application_id ? String(initial.application_id) : "",
    environment_id: initial ? String(initial.environment.id) : "",
    component: initial?.component || "",
    client_id: initial?.client ? String(initial.client.id) : "",
    server_id: "",
    deployment_group_id: initial?.deployment_group_id ? String(initial.deployment_group_id) : "",
    release_group_id: initial?.release_group_id ? String(initial.release_group_id) : "",
    requested_version: initial?.requested_version || "",
    github_release_url: initial?.github_release_url || "",
    image_tag: initial?.image_tag || "",
    notes: initial?.notes || "",
  }));
  const [f, setF] = useState(start);
  const set = (k: keyof typeof f, v: string) => setF((p) => ({ ...p, [k]: v }));
  const [busy, setBusy] = useState(false);
  // Editing keeps the request's own targets until the user changes one of the "What" / "Where" choices
  // (the request does not store its server choice, so re-resolving would widen it to every server).
  const keepTargets = !!initial && WHERE_FIELDS.every((k) => f[k] === start[k]);
  const keptIds = useMemo(() => new Set(initial?.targets.map((t) => t.id) || []), [initial]);

  // Instances of this application in this environment, to preview the targets as the user picks
  const { data: instances } = useLoad(
    () => (f.application_id && f.environment_id
      ? api.get<Deployment[]>("/deployments", { application_id: f.application_id, environment_id: f.environment_id })
      : Promise.resolve([] as Deployment[])),
    [f.application_id, f.environment_id],
  );
  const components = useMemo(() => [...new Set((instances || []).map((d) => d.component))].sort(), [instances]);
  const targets = useMemo(() => {
    let list = instances || [];
    if (keepTargets) return list.filter((d) => keptIds.has(d.id));
    if (f.component) list = list.filter((d) => d.component === f.component);
    if (f.client_id) list = list.filter((d) => d.client?.id === +f.client_id);
    if (f.server_id) list = list.filter((d) => d.server?.id === +f.server_id);
    const g = dgroups?.find((x) => x.id === +f.deployment_group_id);
    if (g) list = list.filter((d) => g.members.some((m) =>
      (!m.server || d.server?.id === m.server.id) && (!m.client || d.client?.id === m.client.id)));
    return list;
  }, [instances, f.component, f.client_id, f.server_id, f.deployment_group_id, dgroups, keepTargets, keptIds]);

  useEffect(() => {
    if (!f.requested_version && f.github_release_url) {
      const v = versionFromUrl(f.github_release_url);
      if (v) set("requested_version", v);
    }
  }, [f.github_release_url]); // eslint-disable-line react-hooks/exhaustive-deps

  const save = async () => {
    const n = (v: string) => (v ? +v : null);
    const body = {
      application_id: +f.application_id, environment_id: +f.environment_id, component: f.component || null,
      client_id: n(f.client_id), server_id: n(f.server_id), deployment_group_id: n(f.deployment_group_id),
      release_group_id: n(f.release_group_id), requested_version: f.requested_version,
      github_release_url: f.github_release_url, image_tag: f.image_tag, notes: f.notes,
      target_ids: keepTargets ? [...keptIds] : [],
    };
    setBusy(true);
    try {
      const r = initial ? await api.put<DeployRequest>(`/deploy-requests/${initial.id}`, body) : await api.post<DeployRequest>("/deploy-requests", body);
      if (r.email_status === "failed") toast(`${initial ? "Request updated" : "Request saved"}, but the email could not be sent: ${r.email_error || "unknown error"}. Open it and press Resend email.`, true);
      else toast(initial ? "Request updated" : r.email_status === "sent" ? "Request sent for review and emailed" : "Request sent for review");
      onSaved(r);
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };
  const ready = f.application_id && f.environment_id && f.requested_version.trim() && targets.length > 0;

  return (
    <FormModal wide title={initial ? `Edit request #${initial.id}` : "New deployment request"} onClose={onClose} value={f}
      onSave={save} saving={busy} canSave={!!ready} saveLabel={initial ? "Save" : "Send for review"}>
      <div className="form-grid">
        <div className="form-section" style={{ borderTop: 0, marginTop: 0, paddingTop: 0 }}>1 · What</div>
        <Field label="Application" required>
          <select value={f.application_id} onChange={(e) => (set("application_id", e.target.value), set("component", ""))}>
            <option value="">Choose…</option>
            {apps?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
        </Field>
        <Field label="Environment" required>
          <select value={f.environment_id} onChange={(e) => set("environment_id", e.target.value)}>
            <option value="">Choose…</option>
            {lk.environments.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </select>
        </Field>
        <Field label="Part (optional)">
          <select value={f.component} onChange={(e) => set("component", e.target.value)} disabled={!components.length}>
            <option value="">All parts</option>
            {components.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </Field>
        <Field label="Release group (optional)">
          <select value={f.release_group_id} onChange={(e) => set("release_group_id", e.target.value)}>
            <option value="">None</option>
            {rgroups?.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
          </select>
        </Field>

        <div className="form-section">2 · Where</div>
        <Field label="Deployment group">
          <select value={f.deployment_group_id} onChange={(e) => set("deployment_group_id", e.target.value)}>
            <option value="">None</option>
            {dgroups?.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
          </select>
        </Field>
        <Field label="Client">
          <select value={f.client_id} onChange={(e) => set("client_id", e.target.value)}>
            <option value="">Any client</option>
            {clients?.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </Field>
        <Field label="Server">
          <select value={f.server_id} onChange={(e) => set("server_id", e.target.value)}>
            <option value="">Any server</option>
            {servers?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
        </Field>
        <div className="full">
          {!f.application_id || !f.environment_id ? <p className="small muted">Choose an application and environment to see the targets.</p>
            : !targets.length ? <div className="alert warn">Nothing matches. This application is not recorded there yet — add it under Applications &amp; Services, or change the choices above.</div>
              : <>
                <p className="small" style={{ margin: "0 0 6px" }}><b>{targets.length}</b> target{targets.length === 1 ? "" : "s"} will get the new version{keepTargets ? " (the same targets as before — change a choice above to pick again)" : ""}:</p>
                <div className="target-list">
                  {targets.map((d) => <span key={d.id} className="badge gray">{d.component}{d.client ? ` · ${d.client.name}` : ""} @ {d.server?.name || "—"} <span className="mono">{d.current_version}</span></span>)}
                </div>
              </>}
        </div>

        <div className="form-section">3 · Version</div>
        <Field label="GitHub release link (optional)" full>
          <input value={f.github_release_url} onChange={(e) => set("github_release_url", e.target.value)} placeholder="https://github.com/<org>/<repo>/releases/tag/v1.2.3" />
        </Field>
        <Field label="New version" required><input className="mono" value={f.requested_version} onChange={(e) => set("requested_version", e.target.value)} placeholder="e.g. 4.27.0" /></Field>
        <Field label="Image tag (optional — replaces only the tag of each target's image)"><input className="mono" value={f.image_tag} onChange={(e) => set("image_tag", e.target.value)} /></Field>
        <Field label="Notes for the reviewer" full><textarea value={f.notes} onChange={(e) => set("notes", e.target.value)} placeholder="What changes, any downtime, when to deploy…" /></Field>
        {!initial && <div className="full"><EmailPreview /></div>}
      </div>
    </FormModal>
  );
}

// ---------------------------------------------------------------- detail

function RequestDetail({ id, onClose, onChanged, onEdit }: { id: number; onClose: () => void; onChanged: () => void; onEdit: (r: DeployRequest) => void }) {
  const { toast, confirm } = useUi();
  const { data: r, error, setData } = useLoad(() => api.get<DeployRequest>(`/deploy-requests/${id}`), [id]);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);

  const act = async (path: string, body?: unknown, done?: string) => {
    setBusy(true);
    try {
      const next = await api.post<DeployRequest>(`/deploy-requests/${id}/${path}`, body);
      setData(next);
      onChanged();
      if (next.email_status === "failed") toast(`${done || "Saved"}, but the email could not be sent: ${next.email_error || "unknown error"}`, true);
      else if (done) toast(done);
      return true;
    } catch (e) {
      toast((e as Error).message, true);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const send = async () => { if (await act("comments", { body: comment })) setComment(""); };
  const review = async (action: "approve" | "reject" | "request_changes") => {
    if (action === "request_changes" && !comment.trim()) return toast("Write what needs to change in the comment box first", true);
    if (action === "reject" && !(await confirm("Reject this request?", <p>It will be closed and not deployed.</p>, true))) return;
    if (await act("review", { action, comment }, { approve: "Approved", reject: "Rejected", request_changes: "Sent back for changes" }[action])) setComment("");
  };
  const result = async (res: "deployed" | "failed") => {
    if (!r) return;
    const ok = await confirm(res === "deployed" ? "Mark as deployed?" : "Mark as failed?",
      res === "deployed"
        ? (r.targets.length
          ? <p>All {r.targets.length} target(s) will be recorded as running <b className="mono">{r.requested_version}</b>. Only do this after the deployment is really live.</p>
          : <p>{r.application_name} <b className="mono">{r.requested_version}</b> on <b>{r.place_label || r.environment.name}</b> will be marked deployed and everyone on the email thread is told. Only do this after it is really live.</p>)
        : <p>Versions stay as they are. Add the reason in the comment box first if you can.</p>, res === "failed");
    if (ok && (await act("result", { result: res, notes: comment }, res === "deployed" ? "Versions updated" : "Marked failed"))) setComment("");
  };
  const resend = async () => {
    setBusy(true);
    try {
      setData(await api.post<DeployRequest>(`/deploy-requests/${id}/resend-email`));
      onChanged();
      toast("Email sent");
    } catch (e) {
      toast((e as Error).message, true);
      onChanged();
      api.get<DeployRequest>(`/deploy-requests/${id}`).then(setData).catch(() => undefined);
    } finally {
      setBusy(false);
    }
  };
  const cancel = async () => {
    if (await confirm("Cancel this request?", <p>It will be closed. You can make a new one later.</p>, true)) await act("cancel", undefined, "Cancelled");
  };

  if (!r) return <Modal title={`Request #${id}`} onClose={onClose}><div className="empty">{error || "Loading…"}</div></Modal>;
  const can = (a: string) => r.actions.includes(a as never);
  return (
    <Modal wide title={<>Request #{r.id} · {r.application_name}</>} onClose={onClose}
      footer={<>
        {can("cancel") && <button className="btn danger" disabled={busy} onClick={cancel}>Cancel request</button>}
        {can("edit") && <button className="btn" disabled={busy} onClick={() => onEdit(r)}>Edit</button>}
        <span className="spacer" />
        {can("review") && <>
          <button className="btn danger" disabled={busy} onClick={() => review("reject")}>Reject</button>
          <button className="btn" disabled={busy} onClick={() => review("request_changes")}>Send back</button>
          <button className="btn primary" disabled={busy} onClick={() => review("approve")}>Approve</button>
        </>}
        {can("result") && <>
          <button className="btn danger" disabled={busy} onClick={() => result("failed")}>Mark failed</button>
          <button className="btn primary" disabled={busy} onClick={() => result("deployed")}>Mark deployed</button>
        </>}
      </>}>
      <div className="row wrap" style={{ marginBottom: 12 }}>
        <DeployStatusBadge status={r.status} />
        <span className="small muted">{STATUS[r.status][2]}</span>
      </div>
      {r.form === "simple" ? <dl className="kv">
        <dt>Client / Server</dt><dd><b>{r.place_label}</b></dd>
        <dt>Environment</dt><dd><EnvBadge env={r.environment} /></dd>
        <dt>Deployment date</dt><dd>{whenText(r)}</dd>
        {r.github_release_url && <><dt>GitHub release</dt><dd><a href={r.github_release_url} target="_blank" rel="noopener noreferrer">{r.github_release_url} <ExternalLink size={12} /></a></dd></>}
        <dt>Application</dt><dd>{r.application_name} <b className="mono">{r.requested_version}</b></dd>
        <dt>Submitted by</dt><dd>{r.requested_by_name}{r.requester_email && <span className="muted"> · {r.requester_email}</span>} · {fmtDate(r.created_at, true)}</dd>
        {r.reviewed_by_name && <><dt>Reviewed by</dt><dd>{r.reviewed_by_name} · {fmtDate(r.reviewed_at, true)}</dd></>}
        {r.notes && <><dt>Notes for DevOps</dt><dd style={{ whiteSpace: "pre-wrap" }}>{r.notes}</dd></>}
      </dl> : <dl className="kv">
        <dt>Version</dt><dd className="mono"><span className="muted">{r.current_version || "—"}</span> → <b>{r.requested_version}</b></dd>
        <dt>Environment</dt><dd><EnvBadge env={r.environment} /></dd>
        {r.component && <><dt>Part</dt><dd>{r.component}</dd></>}
        {r.client && <><dt>Client</dt><dd><ClientChip client={r.client} /></dd></>}
        {r.deployment_group_name && <><dt>Deployment group</dt><dd>{r.deployment_group_name}</dd></>}
        {r.release_group_name && <><dt>Release group</dt><dd>{r.release_group_name}</dd></>}
        {r.github_release_url && <><dt>GitHub release</dt><dd><a href={r.github_release_url} target="_blank" rel="noopener noreferrer">{r.github_release_url} <ExternalLink size={12} /></a></dd></>}
        {r.image_tag && <><dt>Image tag</dt><dd className="mono">{r.image_tag}</dd></>}
        <dt>Requested by</dt><dd>{r.requested_by_name} · {fmtDate(r.created_at, true)}</dd>
        {r.reviewed_by_name && <><dt>Reviewed by</dt><dd>{r.reviewed_by_name} · {fmtDate(r.reviewed_at, true)}</dd></>}
        {r.notes && <><dt>Notes</dt><dd style={{ whiteSpace: "pre-wrap" }}>{r.notes}</dd></>}
      </dl>}

      {r.targets.length > 0 && <>
      <h3 style={{ marginTop: 18 }}>Targets ({r.targets.length})</h3>
      <div className="table-wrap card">
        <table className="tbl">
          <thead><tr><th>Part</th><th>Client</th><th>Server</th><th>Running now</th></tr></thead>
          <tbody>{r.targets.map((t) => (
            <tr key={t.id}><td>{t.component}</td><td>{t.client_name || "—"}</td><td>{t.server_name || "—"}</td>
              <td className="mono">{t.current_version === r.requested_version ? <span className="badge ok"><StatusIcon tone="ok" /> {t.current_version}</span> : t.current_version}</td></tr>
          ))}</tbody>
        </table>
      </div>
      </>}

      {r.email_status && r.email_status !== "disabled" && <>
        <h3 style={{ marginTop: 18 }}>Email thread</h3>
        <div className={`alert ${r.email_status === "failed" ? "danger" : "info"} small`}>
          <div className="row wrap" style={{ gap: 8 }}>
            <Mail size={14} />
            <span className="mono">{r.email_subject || "—"}</span>
            <span className="spacer" />
            {can("comment") && <button className="btn sm" disabled={busy} onClick={resend}><Send /> {r.email_status === "failed" ? "Resend email" : "Send again"}</button>}
          </div>
          <div style={{ marginTop: 4 }}><b>To:</b> {r.email_to.join(", ") || "—"} · <b>CC:</b> {r.email_cc.join(", ") || "—"}</div>
          {r.email_status === "failed"
            ? <div style={{ marginTop: 4 }}><b>The last email was not sent:</b> {r.email_error}</div>
            : <div className="muted" style={{ marginTop: 4 }}>Every update below goes to this one thread. Answers sent with “Reply all” are added here.</div>}
        </div>
      </>}

      <h3 style={{ marginTop: 18 }}>Activity</h3>
      <div className="timeline">
        {r.comments?.map((c) => (
          <div key={c.id} className={`timeline-item ${c.kind === "event" ? "event" : ""}`}>
            <div className="small muted"><b className="text">{c.author}</b> · {fmtDate(c.created_at, true)}
              {c.source === "email" && <> <span className="badge gray" title={c.author_email || ""}><Mail size={11} /> via email</span></>}
              {c.email_status === "failed" && <> <span className="badge danger">not emailed</span></>}</div>
            <div style={{ whiteSpace: "pre-wrap" }} className={c.kind === "event" ? "muted" : ""}>{c.body}</div>
          </div>
        ))}
      </div>
      {(can("comment") || can("review") || can("result")) && <div style={{ marginTop: 12 }}>
        <textarea value={comment} onChange={(e) => setComment(e.target.value)} placeholder="Write a comment… (also used as the note when you approve, send back or mark the result)" />
        <div className="row" style={{ marginTop: 6 }}><span className="spacer" />
          {can("comment") && <button className="btn sm" disabled={busy || !comment.trim()} onClick={send}>Add comment</button>}</div>
      </div>}
    </Modal>
  );
}

// ---------------------------------------------------------------- deployment groups

function DeploymentGroups({ canEdit }: { canEdit: boolean }) {
  const { toast, confirm } = useUi();
  const { data, reload, loading } = useLoad(() => api.get<TargetGroup[]>("/groups", { kind: "deployment" }));
  const [editing, setEditing] = useState<TargetGroup | "new" | null>(null);
  const remove = async (g: TargetGroup) => {
    if (!(await confirm(`Delete “${g.name}”?`, <p>Old requests keep their targets.</p>, true))) return;
    await api.del(`/groups/${g.id}`).then(() => (toast("Group deleted"), reload())).catch((e) => toast(e.message, true));
  };
  return (
    <div className="card">
      <div className="filters">
        <span className="small muted">Saved lists of places you deploy to together.</span>
        <span className="spacer" />
        {canEdit && <button className="btn primary" onClick={() => setEditing("new")}><Plus /> New deployment group</button>}
      </div>
      {!loading && !data?.length ? <div className="empty">No deployment groups yet.</div> : (
        <table className="tbl">
          <thead><tr><th>Name</th><th>Environment</th><th>Members</th><th /></tr></thead>
          <tbody>{data?.map((g) => (
            <tr key={g.id}>
              <td><b>{g.name}</b>{g.description && <div className="small muted">{g.description}</div>}</td>
              <td>{g.environment ? <EnvBadge env={g.environment} /> : <span className="muted">Any</span>}</td>
              <td><MemberChips group={g} /></td>
              <td className="right nowrap">{canEdit && <><button className="btn sm" onClick={() => setEditing(g)}>Edit</button> <button className="btn sm danger" onClick={() => remove(g)}>Delete</button></>}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
      {editing && <GroupEditor kind="deployment" group={editing === "new" ? null : editing}
        onClose={() => setEditing(null)} onSaved={() => (setEditing(null), reload())} />}
    </div>
  );
}
