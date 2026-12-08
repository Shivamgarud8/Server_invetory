/** Release groups: is every member of a group on the same version? One table per group. */
import { Plus } from "lucide-react";
import { useState } from "react";
import { PageHead } from "../components/Layout";
import { GroupEditor, MemberChips } from "../components/groups";
import { EnvBadge, StatusIcon, useUi } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useLoad } from "../lib/hooks";
import type { Consistency, TargetGroup } from "../lib/types";

export function Releases() {
  const { can } = useAuth();
  const { toast, confirm } = useUi();
  const { data: groups, reload, loading } = useLoad(() => api.get<TargetGroup[]>("/groups", { kind: "release" }));
  const [editing, setEditing] = useState<TargetGroup | "new" | null>(null);
  const canEdit = can("versions.update");

  const remove = async (g: TargetGroup) => {
    if (!(await confirm(`Delete “${g.name}”?`, <p>Only the group is removed. Servers, clients and versions stay as they are.</p>, true))) return;
    await api.del(`/groups/${g.id}`).then(() => (toast("Group deleted"), reload())).catch((e) => toast(e.message, true));
  };

  return (
    <>
      <PageHead title="Release groups" sub="Check that a set of clients or servers all run the same version.">
        {canEdit && <button className="btn primary" onClick={() => setEditing("new")}><Plus /> New release group</button>}
      </PageHead>
      <div className="legend-row small muted">
        <span><span className="dot ok" /> All the same</span>
        <span><span className="dot warn" /> Different from the others</span>
        <span><span className="dot gray" /> Not installed there</span>
      </div>
      {!loading && !groups?.length && (
        <div className="card empty">
          <p><b>No release groups yet.</b></p>
          <p>Make one for clients that should always be on the same release, for example all retail clients.</p>
          {canEdit && <button className="btn primary" onClick={() => setEditing("new")}><Plus /> New release group</button>}
        </div>
      )}
      <div className="grid">
        {groups?.map((g) => <GroupCard key={g.id} group={g} canEdit={canEdit} onEdit={() => setEditing(g)} onDelete={() => remove(g)} />)}
      </div>
      {editing && <GroupEditor kind="release" group={editing === "new" ? null : editing}
        onClose={() => setEditing(null)} onSaved={() => (setEditing(null), reload())} />}
    </>
  );
}

function GroupCard({ group, canEdit, onEdit, onDelete }: { group: TargetGroup; canEdit: boolean; onEdit: () => void; onDelete: () => void }) {
  const { data: c } = useLoad(() => api.get<Consistency>(`/groups/${group.id}/consistency`), [group]);
  return (
    <div className="card">
      <div className="card-head">
        <h2>{group.name}</h2>
        {group.environment && <EnvBadge env={group.environment} />}
        {c && (c.columns.length === 0 ? <span className="badge gray">Nothing tracked yet</span>
          : c.mismatches ? <span className="badge warn"><StatusIcon tone="warn" /> {c.mismatches} out of step</span>
            : <span className="badge ok"><StatusIcon tone="ok" /> All the same</span>)}
        <span className="spacer" />
        {canEdit && <><button className="btn sm" onClick={onEdit}>Edit</button><button className="btn sm danger" onClick={onDelete}>Delete</button></>}
      </div>
      <div className="card-pad" style={{ paddingBottom: 10 }}>
        {group.description && <p className="muted" style={{ marginTop: 0 }}>{group.description}</p>}
        <MemberChips group={group} />
      </div>
      {c && c.columns.length > 0 && (
        <div className="table-wrap">
          <table className="tbl matrix">
            <thead>
              <tr>
                <th>Member</th>
                {c.columns.map((col) => (
                  <th key={col.application + col.component} title={col.expected ? `Most members run ${col.expected}` : undefined}>
                    {col.application}<div className="small" style={{ textTransform: "none", fontWeight: 500 }}>{col.component}</div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {c.rows.map((r) => (
                <tr key={r.member_id}>
                  <td><b>{r.display}</b></td>
                  {r.cells.map((cell, i) => {
                    const col = c.columns[i];
                    if (!cell.versions.length) return <td key={i}><span className="muted">—</span></td>;
                    return <td key={i}>{cell.versions.map((v) => {
                      const off = col.state === "mismatch" && v !== col.expected;
                      return <span key={v} className={`ver ${off ? "old" : ""}`} title={off ? `Others run ${col.expected}` : "Same as the others"}>{off && <><StatusIcon tone="warn" />{" "}</>}{v}</span>;
                    })}</td>;
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {c && c.columns.length === 0 && group.members.length > 0 && (
        <div className="empty small">None of these members has a version recorded yet. Add them under Applications &amp; Services.</div>
      )}
    </div>
  );
}
