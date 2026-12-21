/** Deployment-request email (3.1.0): who gets the thread, the preview in the request form, and the settings tab. */
import { Inbox, Mail } from "lucide-react";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { NavLink } from "react-router-dom";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useLoad } from "../lib/hooks";
import type { DeployEmailMeta } from "../lib/types";
import { Field, fmtDate, useUi } from "./ui";

const emails = (v: string) => v.split(/[\s,;]+/).map((x) => x.trim()).filter((x) => x.includes("@"));

/** Shown at the bottom of the request form: exactly who will get the email. */
export function EmailPreview() {
  const { data: m } = useLoad(() => api.get<DeployEmailMeta>("/deploy-email/meta").catch(() => null));
  if (!m) return null;
  if (!m.email_enabled) return <div className="alert info small">Email for deployment requests is switched off: the request is kept in CloudOps only.</div>;
  if (!m.smtp_ready) return <div className="alert warn small">The mail account is not set up yet (Email &amp; Reports). The request is saved and the email can be sent later.</div>;
  const cc = [...m.cc, ...(m.cc_requester && m.my_email ? [`you (${m.my_email})`] : [])];
  return (
    <div className="alert info small">
      <Mail size={13} /> <b>To:</b> {m.to.join(", ") || "—"} · <b>CC:</b> {cc.join(", ") || "—"}. Every update goes to this one email thread.
      {m.cc_requester && !m.my_email && <div style={{ marginTop: 4 }}>Your account has no email address, so you are not copied. Ask an admin to add it in User Management.</div>}
    </div>
  );
}

interface Settings {
  email_enabled: boolean; to: string[]; cc: string[]; cc_requester: boolean; subject_prefix: string;
  notify_events: boolean; notify_comments: boolean;
  imap_enabled: boolean; imap_host: string; imap_port: number; imap_folder: string; imap_interval_minutes: number;
  imap_last_check_at: string | null; imap_last_attempt_at: string | null; imap_last_error: string | null;
  smtp_ready: boolean; smtp_from: string | null; smtp_username: string | null; report_recipients: string[];
}

/** Deployments → Email tab (needs reports.manage, like the SMTP account itself). */
export function DeployEmailSettings() {
  const { toast } = useUi();
  const { can } = useAuth();
  const { data, error, reload } = useLoad(() => api.get<Settings>("/deploy-email/settings"));
  const [f, setF] = useState<Settings | null>(null);
  const [to, setTo] = useState("");
  const [cc, setCc] = useState("");
  const [busy, setBusy] = useState<"save" | "check" | null>(null);
  useEffect(() => {
    if (data) {
      setF(data);
      setTo(data.to.join(", "));
      setCc(data.cc.join(", "));
    }
  }, [data]);
  const fallback = useMemo(() => data?.report_recipients.join(", ") || "", [data]);
  if (error) return <div className="alert danger">Could not load the email settings: {error}</div>;
  if (!f) return null;
  const set = <K extends keyof Settings>(k: K, v: Settings[K]) => setF((p) => (p ? { ...p, [k]: v } : p));

  const save = async (e?: FormEvent) => {
    e?.preventDefault();
    setBusy("save");
    try {
      const { email_enabled, cc_requester, subject_prefix, notify_events, notify_comments, imap_enabled, imap_host, imap_port, imap_folder, imap_interval_minutes } = f;
      await api.put("/deploy-email/settings", {
        email_enabled, cc_requester, subject_prefix, notify_events, notify_comments, imap_enabled, imap_host, imap_port, imap_folder,
        imap_interval_minutes, to: emails(to), cc: emails(cc),
      });
      toast("Email settings saved");
      reload();
      return true;
    } catch (err) {
      toast((err as Error).message, true);
      return false;
    } finally {
      setBusy(null);
    }
  };
  const check = async () => {
    if (!(await save())) return;
    setBusy("check");
    try {
      const r = await api.post<{ checked: number; added: number; ignored: number }>("/deploy-email/check");
      toast(`Mailbox checked: ${r.checked} message(s), ${r.added} new repl${r.added === 1 ? "y" : "ies"} added${r.ignored ? `, ${r.ignored} ignored` : ""}`);
    } catch (err) {
      toast((err as Error).message, true);
    } finally {
      setBusy(null);
      reload();
    }
  };

  return (
    <form className="grid grid-2" onSubmit={save}>
      <div className="card card-pad form-grid" style={{ alignContent: "start" }}>
        <div className="form-section full" style={{ borderTop: 0, marginTop: 0, paddingTop: 0 }}>Who gets the emails</div>
        <div className={`full alert ${f.smtp_ready ? "info" : "warn"} small`}>
          {f.smtp_ready
            ? <>Sent from <b>{f.smtp_from}</b> with the mail account of Email &amp; Reports.</>
            : <>The mail account is not set up yet. Save the Gmail address and its app password in {can("reports.manage") ? <NavLink to="/reports">Email &amp; Reports</NavLink> : "Email & Reports"} first.</>}
        </div>
        <label className="check full"><input type="checkbox" checked={f.email_enabled} onChange={(e) => set("email_enabled", e.target.checked)} /> <b>Email deployment requests</b></label>
        <Field label="To: who deploys (comma separated)" full>
          <input value={to} onChange={(e) => setTo(e.target.value)} placeholder={fallback ? `Empty = report recipients (${fallback})` : "devops@…"} />
        </Field>
        <Field label="CC on every message, e.g. the approving manager" full>
          <input value={cc} onChange={(e) => setCc(e.target.value)} placeholder="manager@…" />
        </Field>
        <label className="check full"><input type="checkbox" checked={f.cc_requester} onChange={(e) => set("cc_requester", e.target.checked)} /> Also CC the person who made the request</label>
        <Field label="Subject prefix" full><input value={f.subject_prefix} maxLength={60} onChange={(e) => set("subject_prefix", e.target.value)} /></Field>
        <p className="full small muted" style={{ margin: 0 }}>Example: <span className="mono">[DR-0007] {f.subject_prefix}: Snitch API / backend 1.5.0 to PROD</span></p>
        <label className="check full"><input type="checkbox" checked={f.notify_events} onChange={(e) => set("notify_events", e.target.checked)} /> Email edits, reviews and results (approved, sent back, deployed…)</label>
        <label className="check full"><input type="checkbox" checked={f.notify_comments} onChange={(e) => set("notify_comments", e.target.checked)} /> Email comments written in CloudOps</label>
      </div>

      <div className="card card-pad form-grid" style={{ alignContent: "start" }}>
        <div className="form-section full" style={{ borderTop: 0, marginTop: 0, paddingTop: 0 }}>Replies by email</div>
        <label className="check full"><input type="checkbox" checked={f.imap_enabled} onChange={(e) => set("imap_enabled", e.target.checked)} /> <b>Add “Reply all” answers to the request's activity</b></label>
        <p className="full small muted" style={{ margin: 0 }}>
          Reads the same mailbox over IMAP with the same login and app password ({f.smtp_username || "not set"}). Gmail has IMAP on;
          if not, turn it on in Gmail → Settings → Forwarding and POP/IMAP. Only people on the thread or CloudOps users are accepted,
          and an email never approves or changes a request.
        </p>
        <Field label="IMAP host"><input value={f.imap_host} onChange={(e) => set("imap_host", e.target.value)} /></Field>
        <Field label="Port"><input type="number" value={f.imap_port} onChange={(e) => set("imap_port", +e.target.value)} /></Field>
        <Field label="Folder"><input value={f.imap_folder} onChange={(e) => set("imap_folder", e.target.value)} /></Field>
        <Field label="Check every (minutes)"><input type="number" min={1} value={f.imap_interval_minutes} onChange={(e) => set("imap_interval_minutes", +e.target.value)} /></Field>
        <div className="full small">
          Last successful check: <b>{f.imap_last_check_at ? fmtDate(f.imap_last_check_at, true) : "never"}</b>
          {f.imap_last_error && <div className="alert danger" style={{ marginTop: 6 }}>{f.imap_last_error}</div>}
        </div>
        <div className="full row">
          <button type="button" className="btn" disabled={!!busy || !f.imap_enabled} onClick={check}><Inbox /> {busy === "check" ? "Checking…" : "Check mailbox now"}</button>
          <span className="spacer" />
          <button className="btn primary" disabled={!!busy}>{busy === "save" ? "Saving…" : "Save settings"}</button>
        </div>
      </div>
    </form>
  );
}
