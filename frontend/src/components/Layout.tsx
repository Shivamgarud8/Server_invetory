import {
  Activity, Building2, ClipboardList, DatabaseBackup, FileSpreadsheet, Globe, KeyRound, Layers, LayoutDashboard, Lock,
  LockKeyhole, LogOut, Mail, Menu, Network, Package, PanelLeftClose, PanelLeftOpen, Rocket, Server, Settings, ShieldCheck,
  Users, type LucideIcon,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode, type SyntheticEvent } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../lib/auth";
import { Footer, ThemeSwitcher, useTheme } from "../lib/theme";
import { AllDraftsButton } from "./form";
import { GeneratorModal } from "./PasswordGenerator";
import { EnvBadge } from "./ui";

/** The complete Architecture diagram needs both (GET /api/architecture/full) */
export const ARCHITECTURE_PERMS = ["clients.view", "servers.view"];

/** perm: one permission, or a list where any one is enough; all: a list where every one is needed */
interface Item { to: string; label: string; icon: LucideIcon; perm?: string | string[]; all?: string[] }

const SECTIONS: { title: string; items: Item[] }[] = [
  {
    title: "Overview",
    items: [
      { to: "/", label: "Dashboard", icon: LayoutDashboard, perm: "dashboard.view" },
      { to: "/clients", label: "Clients", icon: Building2, perm: "clients.view" },
      { to: "/architecture", label: "Architecture", icon: Network, all: ARCHITECTURE_PERMS },
    ],
  },
  {
    title: "Infrastructure",
    items: [
      { to: "/credentials", label: "Password Management", icon: LockKeyhole, perm: "credentials.view" },
      { to: "/servers", label: "Server Inventory", icon: Server, perm: "servers.view" },
      { to: "/versions", label: "Applications & Services", icon: Package, perm: "versions.view" },
      { to: "/releases", label: "Release Groups", icon: Layers, perm: "versions.view" },
      { to: "/deployments", label: "Deployments", icon: Rocket, perm: ["deployments.request", "deployments.view", "deployments.review", "deployments.deploy", "deployments.manage"] },
      { to: "/domains", label: "Domains & DNS", icon: Globe, perm: "clients.view" },
      { to: "/monitoring", label: "Monitoring", icon: Activity, perm: "servers.view" },
      { to: "/generator", label: "Password Generator", icon: KeyRound },
    ],
  },
  {
    title: "Administration",
    items: [
      { to: "/users", label: "User Management", icon: Users, perm: "users.view" },
      { to: "/roles", label: "Roles & Permissions", icon: ShieldCheck, perm: "users.view" },
      { to: "/backup", label: "Backup & Recovery", icon: DatabaseBackup, perm: "backup.export" },
      { to: "/reports", label: "Email & Reports", icon: Mail, perm: "reports.manage" },
      { to: "/audit", label: "Audit Logs", icon: ClipboardList, perm: "audit.view" },
      { to: "/import", label: "Excel Import", icon: FileSpreadsheet, perm: "import.run" },
      { to: "/settings", label: "Settings", icon: Settings, perm: "settings.manage" },
    ],
  },
];

const SIDEBAR_KEY = "tagid.sidebar";

function storedCollapsed() {
  try {
    return localStorage.getItem(SIDEBAR_KEY) === "collapsed";
  } catch {
    return false;
  }
}

export function Layout() {
  const { me, can, logout } = useAuth();
  const [open, setOpen] = useState(false);
  const [gen, setGen] = useState(false);
  const [collapsed, setCollapsed] = useState(storedCollapsed);
  const [tip, setTip] = useState<{ text: string; top: number; left: number } | null>(null);
  const { config } = useTheme();
  const clicks = useRef<number[]>([]);
  const loc = useLocation();

  useEffect(() => { setOpen(false); setTip(null); }, [loc.pathname]);

  const toggleCollapsed = () => {
    const next = !collapsed;
    setCollapsed(next);
    setTip(null);
    try {
      localStorage.setItem(SIDEBAR_KEY, next ? "collapsed" : "expanded");
    } catch {
      /* storage unavailable */
    }
  };

  // Collapsed sidebar (desktop only): show the name of the item under the pointer or keyboard focus
  const showTip = useCallback((e: SyntheticEvent) => {
    if (!collapsed || !window.matchMedia("(min-width: 901px)").matches) return;
    const el = (e.target as HTMLElement).closest<HTMLElement>("[data-tip]");
    if (!el) return setTip(null);
    const r = el.getBoundingClientRect();
    const text = el.dataset.tip || "";
    const top = r.top + r.height / 2;
    setTip((t) => (t && t.text === text && t.top === top ? t : { text, top, left: r.right + 10 }));
  }, [collapsed]);
  const hideTip = useCallback(() => setTip(null), []);

  // Keyboard shortcut: Ctrl/Cmd + Shift + G opens the generator
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "g") {
        e.preventDefault();
        setGen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Triple-click (within 600ms) on the key icon opens the generator
  const keyClick = () => {
    const now = Date.now();
    clicks.current = [...clicks.current.filter((t) => now - t < 600), now];
    if (clicks.current.length >= 3) {
      clicks.current = [];
      setGen(true);
    }
  };

  if (!me) return null;
  const initials = (me.full_name || me.username).split(/\s+/).map((s) => s[0]).join("").slice(0, 2).toUpperCase();

  return (
    <div className={`app ${collapsed ? "collapsed" : ""}`}>
      <aside className={`sidebar ${open ? "open" : ""}`} onMouseOver={showTip} onFocus={showTip} onMouseLeave={hideTip} onBlur={hideTip}>
        <div className="brand">
          <div className="brand-logo">T</div>
          <div className="nav-label"><b>TAGID INFRA</b><span>Infrastructure Portal</span></div>
        </div>
        <nav className="nav" onScroll={hideTip}>
          {SECTIONS.map((s) => {
            const items = s.items.filter((i) => (!i.perm || (Array.isArray(i.perm) ? i.perm.some(can) : can(i.perm)))
              && (!i.all || i.all.every(can)));
            if (!items.length) return null;
            return (
              <div key={s.title}>
                <div className="nav-section"><span>{s.title}</span></div>
                {items.map((i) => (
                  <NavLink key={i.to} to={i.to} end={i.to === "/"} data-tip={i.label}>
                    <i.icon /><span className="nav-label">{i.label}</span>
                  </NavLink>
                ))}
              </div>
            );
          })}
        </nav>
        <div className="sidebar-foot">
          <NavLink to="/profile" className="userchip" style={{ textDecoration: "none" }} data-tip={`${me.full_name || me.username} · My profile`}>
            <div className="avatar">{initials}</div>
            <div className="nav-label" style={{ minWidth: 0 }}>
              <div style={{ fontWeight: 600 }}>{me.full_name || me.username}</div>
              <div style={{ color: "#a1a1aa", fontSize: 11 }}>{me.roles.join(", ") || "No role"}</div>
            </div>
          </NavLink>
          <button type="button" className="navbtn" onClick={() => logout()} data-tip="Sign out">
            <LogOut /><span className="nav-label">Sign out</span>
          </button>
        </div>
      </aside>
      {tip && <div className="nav-tip" role="tooltip" style={{ top: tip.top, left: tip.left }}>{tip.text}</div>}
      <main className="main">
        <div className="topbar">
          <button className="btn ghost menu-toggle" onClick={() => setOpen(!open)} aria-label="Open menu"><Menu /></button>
          <button className="btn ghost collapse-toggle" onClick={toggleCollapsed} aria-expanded={!collapsed}
            title={collapsed ? "Expand menu" : "Collapse menu to icons"} aria-label={collapsed ? "Expand menu" : "Collapse menu"}>
            {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
          </button>
          {config.server_label && <span className="badge primary" title="This deployment"><Server /> {config.server_label}</span>}
          <span className="muted small">Access:</span>
          {me.all_environments ? <span className="badge gray">All environments</span> : me.environments.map((e) => <EnvBadge key={e.id} env={e} />)}
          {!me.totp_enabled && <NavLink to="/profile" className="badge warn" title="Enable two-factor authentication">2FA off</NavLink>}
          <span className="spacer" />
          {can("deployments.request") && <Link to="/deployments?new=1" className="btn sm primary"
            title="Ask for a new version to be deployed: it is emailed to DevOps with the approver in CC"><Rocket /> Deployment request</Link>}
          <AllDraftsButton />
          <button className="icon-btn" onClick={keyClick} title="Triple-click (or Ctrl+Shift+G) to open the password generator"
            aria-label="Password generator (triple-click)"><KeyRound /></button>
          <button className="btn sm" onClick={() => setGen(true)}>Generate Password</button>
          <ThemeSwitcher />
        </div>
        <div className="content">
          <Outlet />
        </div>
        <Footer />
      </main>
      {gen && <GeneratorModal onClose={() => setGen(false)} />}
    </div>
  );
}

export function PageHead({ title, sub, children }: { title: string; sub?: ReactNode; children?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {sub && <p>{sub}</p>}
      </div>
      <span className="spacer" />
      {children}
    </div>
  );
}

export function Forbidden() {
  return <div className="card card-pad empty"><Lock /> You don't have permission to view this page.</div>;
}
