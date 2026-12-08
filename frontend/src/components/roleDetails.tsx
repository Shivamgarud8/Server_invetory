import { Plus, X } from "lucide-react";
import type { ContainerRow, RoleDetails } from "../lib/types";
import { Field } from "./ui";

/** Which role codes show which section. One server can have many roles, so many sections. */
export const ROLE_SECTIONS: { key: keyof RoleDetails; title: string; roles: string[]; help: string }[] = [
  { key: "nginx", title: "Nginx", roles: ["proxy"], help: "Domains this Nginx serves, where it sends traffic, and its open ports." },
  { key: "frontend", title: "Frontend / UI", roles: ["frontend"], help: "UI containers on this server and their ports." },
  { key: "api", title: "API / Worker", roles: ["application", "worker"], help: "API and worker containers on this server and their ports." },
  { key: "database", title: "Database", roles: ["database"], help: "Database engine, port and the databases on this server." },
  { key: "redis", title: "Redis", roles: ["cache"], help: "Redis port on this server." },
];

export const DB_ENGINES = ["postgresql", "mysql", "mariadb", "mongodb", "mssql", "oracle", "other"];

export const sectionsFor = (roles: string[]) => ROLE_SECTIONS.filter((s) => s.roles.some((r) => roles.includes(r)));

const portOrNull = (v: string) => (v === "" ? null : Math.max(1, Math.min(65535, Math.floor(+v) || 0)) || null);

/** Drops empty rows and blank values before saving. */
export function cleanRoleDetails(d: RoleDetails): RoleDetails {
  const list = (v?: string[]) => (v || []).map((x) => x.trim()).filter(Boolean);
  const rows = (v?: ContainerRow[]) => (v || []).filter((c) => c.name.trim()).map((c) => ({ name: c.name.trim(), port: c.port || null }));
  return {
    nginx: d.nginx ? { domains: list(d.nginx.domains), upstreams: list(d.nginx.upstreams), ports: d.nginx.ports?.trim() || null } : null,
    frontend: d.frontend ? { containers: rows(d.frontend.containers) } : null,
    api: d.api ? { containers: rows(d.api.containers) } : null,
    database: d.database ? { engine: d.database.engine || null, port: d.database.port || null, databases: list(d.database.databases) } : null,
    redis: d.redis ? { port: d.redis.port || null } : null,
  };
}

/** A list of short texts: one input per row, add and remove. */
export function TextList({ value, onChange, placeholder, addLabel, mono }: {
  value: string[]; onChange: (v: string[]) => void; placeholder?: string; addLabel: string; mono?: boolean;
}) {
  return (
    <div className="grid" style={{ gap: 6 }}>
      {value.map((v, i) => (
        <div key={i} className="row">
          <input className={mono ? "mono" : ""} value={v} placeholder={placeholder} onChange={(e) => onChange(value.map((x, j) => (j === i ? e.target.value : x)))} />
          <button type="button" className="icon-btn" title="Remove" aria-label="Remove" onClick={() => onChange(value.filter((_, j) => j !== i))}><X /></button>
        </div>
      ))}
      <div><button type="button" className="btn sm" onClick={() => onChange([...value, ""])}><Plus /> {addLabel}</button></div>
    </div>
  );
}

function Containers({ value, onChange, placeholder }: { value: ContainerRow[]; onChange: (v: ContainerRow[]) => void; placeholder: string }) {
  return (
    <div className="grid" style={{ gap: 6 }}>
      {value.map((c, i) => (
        <div key={i} className="row">
          <input className="mono" value={c.name} placeholder={placeholder} onChange={(e) => onChange(value.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} />
          <input className="mono" type="number" min={1} max={65535} value={c.port ?? ""} placeholder="port" style={{ maxWidth: 110 }}
            onChange={(e) => onChange(value.map((x, j) => (j === i ? { ...x, port: portOrNull(e.target.value) } : x)))} />
          <button type="button" className="icon-btn" title="Remove" aria-label="Remove container" onClick={() => onChange(value.filter((_, j) => j !== i))}><X /></button>
        </div>
      ))}
      <div><button type="button" className="btn sm" onClick={() => onChange([...value, { name: "", port: null }])}><Plus /> Add container</button></div>
    </div>
  );
}

/** The role-specific fields of the server form: shown only for the roles the server has. */
export function RoleSections({ roles, value, onChange }: { roles: string[]; value: RoleDetails; onChange: (v: RoleDetails) => void }) {
  const shown = sectionsFor(roles);
  if (!shown.length) return null;
  const put = <K extends keyof RoleDetails>(k: K, v: RoleDetails[K]) => onChange({ ...value, [k]: v });
  return (
    <>
      {shown.map((sec) => (
        <div key={sec.key} className="full role-section">
          <div className="role-section-head"><b>{sec.title}</b><span className="small muted">{sec.help}</span></div>
          {sec.key === "nginx" && (
            <div className="form-grid">
              <Field label="Domains served"><TextList mono value={value.nginx?.domains || []} addLabel="Add domain" placeholder="shop.example.com"
                onChange={(v) => put("nginx", { ...value.nginx, domains: v })} /></Field>
              <Field label="Upstream servers"><TextList mono value={value.nginx?.upstreams || []} addLabel="Add upstream" placeholder="10.0.0.12:8080"
                onChange={(v) => put("nginx", { ...value.nginx, upstreams: v })} /></Field>
              <Field label="Ports"><input className="mono" value={value.nginx?.ports || ""} placeholder="80, 443" onChange={(e) => put("nginx", { ...value.nginx, ports: e.target.value })} /></Field>
            </div>
          )}
          {(sec.key === "frontend" || sec.key === "api") && (
            <Containers value={value[sec.key]?.containers || []} placeholder={sec.key === "frontend" ? "web-ui" : "api / worker"}
              onChange={(v) => put(sec.key, { containers: v })} />
          )}
          {sec.key === "database" && (
            <div className="form-grid">
              <Field label="Engine">
                <select value={value.database?.engine || ""} onChange={(e) => put("database", { ...value.database, engine: e.target.value || null })}>
                  <option value="">Select…</option>{DB_ENGINES.map((x) => <option key={x}>{x}</option>)}
                </select>
              </Field>
              <Field label="Port"><input className="mono" type="number" min={1} max={65535} value={value.database?.port ?? ""} placeholder="5432"
                onChange={(e) => put("database", { ...value.database, port: portOrNull(e.target.value) })} /></Field>
              <Field label="Database names" full><TextList mono value={value.database?.databases || []} addLabel="Add database" placeholder="app_prod"
                onChange={(v) => put("database", { ...value.database, databases: v })} /></Field>
            </div>
          )}
          {sec.key === "redis" && (
            <div className="form-grid">
              <Field label="Port"><input className="mono" type="number" min={1} max={65535} value={value.redis?.port ?? ""} placeholder="6379"
                onChange={(e) => put("redis", { port: portOrNull(e.target.value) })} /></Field>
            </div>
          )}
        </div>
      ))}
    </>
  );
}

/** Read-only view of the role details for the server page. */
export function RoleDetailsView({ roles, value }: { roles: string[]; value: RoleDetails | null }) {
  const shown = sectionsFor(roles);
  if (!shown.length) return null;
  const v = value || {};
  const none = <span className="muted">—</span>;
  const list = (xs?: string[]) => (xs?.length ? <span className="mono">{xs.join(", ")}</span> : none);
  const rows = (xs?: ContainerRow[]) => (xs?.length ? xs.map((c, i) => <div key={i} className="mono">{c.name}{c.port ? ` :${c.port}` : ""}</div>) : none);
  return (
    <dl className="kv">
      {shown.map((sec) => {
        if (sec.key === "nginx") return [
          <dt key="a">Nginx domains</dt>, <dd key="b">{list(v.nginx?.domains)}</dd>,
          <dt key="c">Nginx upstreams</dt>, <dd key="d">{list(v.nginx?.upstreams)}</dd>,
          <dt key="e">Nginx ports</dt>, <dd key="f" className="mono">{v.nginx?.ports || none}</dd>,
        ];
        if (sec.key === "frontend" || sec.key === "api") return [<dt key={sec.key}>{sec.title}</dt>, <dd key={sec.key + "v"}>{rows(v[sec.key]?.containers)}</dd>];
        if (sec.key === "database") return [
          <dt key="a">Database</dt>, <dd key="b" className="mono">{[v.database?.engine, v.database?.port && `:${v.database.port}`].filter(Boolean).join(" ") || none}</dd>,
          <dt key="c">Databases</dt>, <dd key="d">{list(v.database?.databases)}</dd>,
        ];
        return [<dt key="a">Redis port</dt>, <dd key="b" className="mono">{v.redis?.port || none}</dd>];
      })}
    </dl>
  );
}
