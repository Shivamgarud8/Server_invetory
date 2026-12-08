import { Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { PageHead } from "../components/Layout";
import { Field, Modal, useUi } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { invalidateLookups, useLoad } from "../lib/hooks";
import type { CredentialType, Environment, ServerRoleType, Tag } from "../lib/types";
import { MonitoringSettings } from "./SettingsMonitoring";

type Kind = "environments" | "tags" | "credential-types" | "server-roles";

export function SettingsPage() {
  const { can } = useAuth();
  return (
    <>
      <PageHead title="Settings" sub="Lookup lists, SSL thresholds and monitoring integrations" />
      <div className="grid grid-3">
        <LookupCard<Environment> kind="environments" title="Environments" blank={{ name: "", color: "#64748b", sort_order: 100, is_production: false }}
          render={(e) => <><span className="badge env" style={{ background: e.color }}>{e.name}</span>{e.is_production && <span className="badge danger">production</span>}<span className="small muted">order {e.sort_order}</span></>} />
        <LookupCard<Tag> kind="tags" title="Tags" blank={{ name: "", color: "#52525b" }}
          render={(t) => <span className="badge tag" style={{ color: t.color, borderColor: t.color }}>{t.name}</span>} />
        <LookupCard<CredentialType> kind="credential-types" title="Credential types" blank={{ name: "", default_port: null }}
          render={(t) => <><b>{t.name}</b>{t.default_port && <span className="small muted mono">:{t.default_port}</span>}</>} />
        <LookupCard<ServerRoleType> kind="server-roles" title="Server roles" blank={{ code: "", name: "", sort_order: 200, is_system: false }}
          render={(r) => <><b>{r.name}</b><span className="small muted mono">{r.code}</span>{r.is_system && <span className="badge gray">built-in</span>}</>} />
      </div>
      {can("monitoring.manage") && <MonitoringSettings />}
    </>
  );
}

function LookupCard<T extends { id: number; name: string }>({ kind, title, blank, render }: {
  kind: Kind; title: string; blank: Omit<T, "id">; render: (x: T) => React.ReactNode;
}) {
  const { toast, confirm } = useUi();
  const { data, reload } = useLoad(() => api.get<T[]>(`/${kind}`));
  const [editing, setEditing] = useState<(Partial<T> & { id?: number }) | null>(null);

  const save = async () => {
    if (!editing) return;
    const { id, is_system: _sys, ...body } = editing as Record<string, unknown> & { id?: number };
    try {
      if (id) await api.put(`/${kind}/${id}`, body);
      else await api.post(`/${kind}`, body);
      setEditing(null);
      invalidateLookups();
      reload();
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  const remove = async (x: T) => {
    if (!(await confirm(`Delete ${x.name}?`))) return;
    await api.del(`/${kind}/${x.id}`).then(() => (invalidateLookups(), reload())).catch((e) => toast(e.message, true));
  };
  const e = editing as Record<string, unknown> | null;
  const setE = (k: string, v: unknown) => setEditing({ ...(editing as object), [k]: v } as Partial<T>);

  return (
    <div className="card">
      <div className="card-head"><h2>{title}</h2><span className="spacer" /><button className="btn sm" onClick={() => setEditing({ ...blank } as Partial<T>)}><Plus /> Add</button></div>
      <ul className="feed">
        {data?.map((x) => (
          <li key={x.id} style={{ alignItems: "center" }}>
            <span className="row" style={{ flex: 1 }}>{render(x)}</span>
            <button className="icon-btn" title="Edit" aria-label="Edit" onClick={() => setEditing({ ...x })}><Pencil /></button>
            {!(x as { is_system?: boolean }).is_system && <button className="icon-btn" title="Delete" aria-label="Delete" onClick={() => remove(x)}><Trash2 /></button>}
          </li>
        ))}
      </ul>
      {e && (
        <Modal title={`${e.id ? "Edit" : "Add"} ${title.toLowerCase().replace(/s$/, "")}`} onClose={() => setEditing(null)}
          footer={<><button className="btn" onClick={() => setEditing(null)}>Cancel</button><button className="btn primary" onClick={save}>Save</button></>}>
          <div className="form-grid">
            <Field label="Name" required><input value={String(e.name ?? "")} onChange={(ev) => setE("name", ev.target.value)} autoFocus /></Field>
            {"code" in e && <Field label="Code (lowercase, e.g. rfid_gateway)" required><input className="mono" value={String(e.code ?? "")} disabled={!!e.is_system} onChange={(ev) => setE("code", ev.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_"))} /></Field>}
            {"color" in e && <Field label="Colour"><input type="color" value={String(e.color)} onChange={(ev) => setE("color", ev.target.value)} style={{ height: 38, padding: 2 }} /></Field>}
            {"sort_order" in e && <Field label="Sort order"><input type="number" value={Number(e.sort_order)} onChange={(ev) => setE("sort_order", +ev.target.value)} /></Field>}
            {"is_production" in e && <label className="check" style={{ alignSelf: "end" }}><input type="checkbox" checked={!!e.is_production} onChange={(ev) => setE("is_production", ev.target.checked)} /> Production environment</label>}
            {"default_port" in e && <Field label="Default port"><input type="number" value={e.default_port == null ? "" : Number(e.default_port)} onChange={(ev) => setE("default_port", ev.target.value ? +ev.target.value : null)} /></Field>}
          </div>
        </Modal>
      )}
    </div>
  );
}
