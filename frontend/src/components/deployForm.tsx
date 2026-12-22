/** The developers' deployment-request form (3.2.0): the same fields as the Google form it replaces.
 *  Client / Server comes from the client architecture; the application and version are read from the GitHub link. */
import { useMemo, useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useLoad, useLookups } from "../lib/hooks";
import type { DeployPlace, DeployRequest } from "../lib/types";
import { EmailPreview } from "./deployEmail";
import { FormModal } from "./form";
import { Field, useUi } from "./ui";

const OTHER = "other";
const placeKey = (clientId: number | null, serverId: number) => `${clientId ?? ""}:${serverId}`;
const hhmm = (t: string | null | undefined) => (t ? t.slice(0, 5) : "");
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);

/** github.com/<org>/<repo>/releases/tag/<tag> or …/tree/<branch> → [repo, tag]; mirrors the backend */
export function githubParts(url: string): [string, string] | null {
  const m = /^https?:\/\/(?:www\.)?github\.com\/[^/]+\/([^/?#]+)(?:\/(?:releases\/tag|tree)\/([^?#]+))?/i.exec(url.trim());
  if (!m) return null;
  return [m[1].replace(/\.git$/, ""), m[2] ? decodeURIComponent(m[2]).replace(/\/$/, "") : ""];
}

export function SimpleRequestForm({ initial, onClose, onSaved, onDetailed }: {
  initial: DeployRequest | null; onClose: () => void; onSaved: (r: DeployRequest) => void; onDetailed?: () => void;
}) {
  const { toast } = useUi();
  const { me } = useAuth();
  const lk = useLookups();
  const { data: places, error: placesError } = useLoad(() => api.get<DeployPlace[]>("/deploy-requests/places"));
  const [f, setF] = useState(() => ({
    place: initial ? (initial.server_id ? placeKey(initial.client?.id ?? null, initial.server_id) : OTHER) : "",
    place_label: initial && !initial.server_id ? initial.place_label || "" : "",
    environment_id: initial && !initial.server_id ? String(initial.environment.id) : "",
    deploy_date: initial?.deploy_date || "",
    anytime: initial?.anytime ?? false,
    window_start: hhmm(initial?.window_start),
    window_end: hhmm(initial?.window_end),
    github_release_url: initial?.github_release_url || "",
    notes: initial?.notes || "",
    requester_email: initial?.requester_email ?? me?.email ?? "",
  }));
  const [busy, setBusy] = useState(false);
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF((p) => ({ ...p, [k]: v }));

  // clients first (one entry per client and server), then servers that no client uses
  const groups = useMemo(() => {
    const m = new Map<string, DeployPlace[]>();
    for (const p of places || []) {
      const g = p.client_name || "";
      m.set(g, [...(m.get(g) || []), p]);
    }
    return [...m.entries()];
  }, [places]);
  const chosen = places?.find((p) => placeKey(p.client_id, p.server_id) === f.place);
  const gh = githubParts(f.github_release_url);
  const other = f.place === OTHER;

  const ready = !!(f.place && (!other || (f.place_label.trim() && f.environment_id)) && f.deploy_date
    && (f.anytime || f.window_start) && gh);

  const save = async () => {
    const body = {
      form: "simple",
      client_id: chosen?.client_id ?? null, server_id: chosen?.server_id ?? null,
      place_label: other ? f.place_label : null, environment_id: other ? +f.environment_id : null,
      deploy_date: f.deploy_date, anytime: f.anytime,
      window_start: f.anytime ? null : f.window_start || null, window_end: f.anytime ? null : f.window_end || null,
      github_release_url: f.github_release_url, notes: f.notes, requester_email: f.requester_email,
    };
    setBusy(true);
    try {
      const r = initial ? await api.put<DeployRequest>(`/deploy-requests/${initial.id}`, body) : await api.post<DeployRequest>("/deploy-requests", body);
      if (r.email_status === "failed") toast(`${initial ? "Request updated" : "Request saved"}, but the email could not be sent: ${r.email_error || "unknown error"}. Open it and press Resend email.`, true);
      else toast(initial ? "Request updated" : r.email_status === "sent" ? "Request submitted and emailed" : "Request submitted");
      onSaved(r);
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <FormModal title={initial ? `Edit request #${initial.id}` : "Deployment request"} onClose={onClose} value={f}
      onSave={save} saving={busy} canSave={ready} saveLabel={initial ? "Save" : "Submit"}>
      <div className="form-grid">
        <Field label="Client Name / Server Name" required full>
          <select value={f.place} onChange={(e) => set("place", e.target.value)} autoFocus={!initial}>
            <option value="">{places ? "Choose…" : "Loading…"}</option>
            {groups.map(([client, rows]) => (
              <optgroup key={client || "-"} label={client || "Servers without a client"}>
                {rows.map((p) => (
                  <option key={placeKey(p.client_id, p.server_id)} value={placeKey(p.client_id, p.server_id)}>
                    {(p.client_name ? `${p.client_name} / ` : "") + p.server_name + (p.ip ? ` (${p.ip})` : "")} · {p.environment.name}
                  </option>
                ))}
              </optgroup>
            ))}
            <option value={OTHER}>Other — not in CloudOps yet…</option>
          </select>
        </Field>
        {placesError && <div className="full alert warn small">Could not load the client / server list: {placesError}. Choose “Other” and type it.</div>}
        {other && <>
          <Field label="Client / server name" required><input value={f.place_label} maxLength={255} onChange={(e) => set("place_label", e.target.value)} placeholder="e.g. SU-PROD V4 (10.129.0.81)" /></Field>
          <Field label="Environment" required>
            <select value={f.environment_id} onChange={(e) => set("environment_id", e.target.value)}>
              <option value="">Choose…</option>
              {lk.environments.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
            </select>
          </Field>
        </>}

        <Field label="Deployment date" required>
          <input type="date" value={f.deploy_date} min={initial ? undefined : today()} onChange={(e) => set("deploy_date", e.target.value)} />
        </Field>
        <Field label="Time">
          <label className="check" style={{ minHeight: 36 }}><input type="checkbox" checked={f.anytime} onChange={(e) => set("anytime", e.target.checked)} /> Anytime on that day</label>
        </Field>
        {!f.anytime && <>
          <Field label="Deployment start time" required><input type="time" value={f.window_start} onChange={(e) => set("window_start", e.target.value)} /></Field>
          <Field label="Deployment end time"><input type="time" value={f.window_end} onChange={(e) => set("window_end", e.target.value)} /></Field>
        </>}

        <Field label="GitHub release URL" required full>
          <input value={f.github_release_url} onChange={(e) => set("github_release_url", e.target.value)}
            placeholder="https://github.com/<org>/<repo>/releases/tag/v1.2.3" />
        </Field>
        {f.github_release_url.trim() && <p className="full small" style={{ margin: "-4px 0 0" }}>
          {gh ? <span className="muted">Application <b className="text">{gh[0]}</b>{gh[1] ? <> · version <b className="text mono">{gh[1]}</b></> : " · no tag in the link"}</span>
            : <span className="badge warn">Paste a github.com link, e.g. …/releases/tag/v1.2.3</span>}
        </p>}

        <Field label="Notes for DevOps team" full>
          <textarea value={f.notes} onChange={(e) => set("notes", e.target.value)} placeholder="e.g. Inform once it is done, downtime needed, run migrations…" />
        </Field>

        <Field label="Submitted by"><input value={me?.full_name || me?.username || ""} disabled /></Field>
        <Field label="Developer email (copied on every email)">
          <input type="email" value={f.requester_email} onChange={(e) => set("requester_email", e.target.value)} placeholder="you@tagid.co.in" />
        </Field>

        {!initial && <div className="full"><EmailPreview /></div>}
        {onDetailed && <p className="full small muted" style={{ margin: 0 }}>
          DevOps: to also update the recorded versions of servers when it is deployed, use the{" "}
          <button type="button" className="linklike" onClick={onDetailed}>detailed form</button>.
        </p>}
      </div>
    </FormModal>
  );
}
