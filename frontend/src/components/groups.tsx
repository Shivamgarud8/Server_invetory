/** Release groups and deployment groups share one editor: a name plus a list of members.
 *  A member is a client, a server, or a client on one server. */
import { Plus, X } from "lucide-react";
import { useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useLoad, useLookups } from "../lib/hooks";
import type { Client, GroupKind, Server, TargetGroup } from "../lib/types";
import { Field, Modal, useUi } from "./ui";

interface MemberRow { server_id: string; client_id: string; label: string }

const KIND_TEXT: Record<GroupKind, { title: string; help: string }> = {
  release: {
    title: "release group",
    help: "Everything in this group should run the same version. The page shows green when it does and yellow when something is behind.",
  },
  deployment: {
    title: "deployment group",
    help: "A saved list of places you deploy to together. Pick it in a deployment request instead of choosing targets each time.",
  },
};

export function memberHelp() {
  return <p className="small muted" style={{ margin: "0 0 8px" }}>
    Pick a <b>client</b> (that client everywhere), a <b>server</b> (everything on it), or <b>both</b> (that client on that server).
  </p>;
}

export function GroupEditor({ kind, group, onClose, onSaved }: {
  kind: GroupKind; group: TargetGroup | null; onClose: () => void; onSaved: () => void;
}) {
  const { toast } = useUi();
  const { can } = useAuth();
  const lk = useLookups();
  const { data: servers } = useLoad(() => api.get<Server[]>("/servers").catch(() => [] as Server[]));
  const { data: clients } = useLoad(() => api.get<Client[]>("/clients").catch(() => [] as Client[]));
  const [name, setName] = useState(group?.name || "");
  const [description, setDescription] = useState(group?.description || "");
  const [env, setEnv] = useState(group?.environment ? String(group.environment.id) : "");
  const [members, setMembers] = useState<MemberRow[]>(
    group?.members.map((m) => ({ server_id: m.server ? String(m.server.id) : "", client_id: m.client ? String(m.client.id) : "", label: m.label || "" }))
      || [{ server_id: "", client_id: "", label: "" }],
  );
  const [busy, setBusy] = useState(false);
  const text = KIND_TEXT[kind];

  const setRow = (i: number, k: keyof MemberRow, v: string) => setMembers((ms) => ms.map((m, j) => (j === i ? { ...m, [k]: v } : m)));
  const save = async () => {
    const rows = members.filter((m) => m.server_id || m.client_id);
    const body = {
      kind, name, description, environment_id: env ? +env : null,
      members: rows.map((m) => ({ server_id: m.server_id ? +m.server_id : null, client_id: m.client_id ? +m.client_id : null, label: m.label })),
    };
    setBusy(true);
    try {
      if (group) await api.put(`/groups/${group.id}`, body);
      else await api.post("/groups", body);
      toast(`Saved “${name}”`);
      onSaved();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal wide title={group ? `Edit ${text.title}` : `New ${text.title}`} onClose={onClose}
      footer={<><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" disabled={busy || !name.trim()} onClick={save}>{busy ? "Saving…" : "Save"}</button></>}>
      <p className="small muted" style={{ marginTop: 0 }}>{text.help}</p>
      <div className="form-grid">
        <Field label="Name" required><input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder={kind === "release" ? "e.g. Retail clients" : "e.g. Metro production"} /></Field>
        <Field label="Environment (optional)">
          <select value={env} onChange={(e) => setEnv(e.target.value)}>
            <option value="">Any environment</option>
            {lk.environments.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </select>
        </Field>
        <Field label="Description" full><input value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
        <div className="form-section">Members</div>
        <div className="full">
          {memberHelp()}
          {(!can("clients.view") || !can("servers.view")) && <div className="alert warn" style={{ marginBottom: 8 }}>
            The client and server lists need the {[!can("clients.view") && "Clients “View”", !can("servers.view") && "Server Inventory “View”"]
              .filter(Boolean).join(" and ")} permission. Ask an admin to add it to your role.</div>}
          <table className="tbl">
            <thead><tr><th>Client</th><th>Server</th><th>Label (optional)</th><th /></tr></thead>
            <tbody>
              {members.map((m, i) => (
                <tr key={i}>
                  <td><select value={m.client_id} onChange={(e) => setRow(i, "client_id", e.target.value)}>
                    <option value="">— any client —</option>
                    {(clients || []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                  </select></td>
                  <td><select value={m.server_id} onChange={(e) => setRow(i, "server_id", e.target.value)}>
                    <option value="">— any server —</option>
                    {(servers || []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                  </select></td>
                  <td><input value={m.label} onChange={(e) => setRow(i, "label", e.target.value)} /></td>
                  <td className="right"><button className="icon-btn" aria-label="Remove member" title="Remove member" onClick={() => setMembers((ms) => ms.filter((_, j) => j !== i))}><X /></button></td>
                </tr>
              ))}
            </tbody>
          </table>
          <button className="btn sm" style={{ marginTop: 8 }} onClick={() => setMembers((ms) => [...ms, { server_id: "", client_id: "", label: "" }])}><Plus /> Add member</button>
        </div>
      </div>
    </Modal>
  );
}

export function MemberChips({ group }: { group: TargetGroup }) {
  if (!group.members.length) return <span className="muted small">No members yet</span>;
  return <span className="row wrap" style={{ gap: 4 }}>{group.members.map((m) => <span key={m.id} className="badge gray">{m.display}</span>)}</span>;
}
