import { LucideProvider } from "lucide-react";
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { ARCHITECTURE_PERMS, Forbidden, Layout } from "./components/Layout";
import { UiProvider } from "./components/ui";
import { AuthProvider, useAuth } from "./lib/auth";
import { ThemeProvider } from "./lib/theme";
import { ArchitecturePage } from "./pages/ArchitecturePage";
import { AuditLogs } from "./pages/AuditLogs";
import { Backup } from "./pages/Backup";
import { ClientWorkspace, Clients } from "./pages/Clients";
import { DEPLOY_PERMS, DeployRequests } from "./pages/DeployRequests";
import { Domains } from "./pages/Domains";
import { MonitorDetail } from "./pages/MonitorDetail";
import { Monitoring } from "./pages/Monitoring";
import { Reports } from "./pages/Reports";
import { Credentials } from "./pages/Credentials";
import { Dashboard } from "./pages/Dashboard";
import { GeneratorPage } from "./pages/GeneratorPage";
import { ImportPage } from "./pages/ImportPage";
import { ForcePasswordChange, Login } from "./pages/Login";
import { Profile } from "./pages/Profile";
import { Releases } from "./pages/Releases";
import { Roles } from "./pages/Roles";
import { ServerDetail } from "./pages/ServerDetail";
import { Servers } from "./pages/Servers";
import { SettingsPage } from "./pages/Settings";
import { Users } from "./pages/Users";
import { Versions } from "./pages/Versions";
import "./styles.css";

// Apply the saved theme before first paint to avoid a light/dark flash
try {
  const t = localStorage.getItem("tagid.theme");
  const dark = t === "dark" || ((!t || t === "system") && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
} catch {
  /* ignore */
}

/** perm: one permission, or a list where any one is enough; all: a list where every one is needed */
function Guard({ perm, all, children }: { perm?: string | string[]; all?: string[]; children: React.ReactNode }) {
  const { can } = useAuth();
  const ok = (!perm || (Array.isArray(perm) ? perm.some(can) : can(perm))) && (!all || all.every(can));
  return <>{ok ? children : <Forbidden />}</>;
}

function App() {
  const { me, loading, can } = useAuth();
  if (loading) return null;
  if (!me) return <Login />;
  if (me.must_change_password) return <ForcePasswordChange />;
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={can("dashboard.view") ? <Dashboard /> : <Profile />} />
        <Route path="clients" element={<Guard perm="clients.view"><Clients /></Guard>} />
        <Route path="clients/:id" element={<Guard perm="clients.view"><ClientWorkspace /></Guard>} />
        <Route path="domains" element={<Guard perm="clients.view"><Domains /></Guard>} />
        <Route path="architecture" element={<Guard all={ARCHITECTURE_PERMS}><ArchitecturePage /></Guard>} />
        <Route path="monitoring" element={<Guard perm="servers.view"><Monitoring /></Guard>} />
        <Route path="monitoring/domains/:id" element={<Guard perm="monitoring.view"><MonitorDetail /></Guard>} />
        <Route path="backup" element={<Guard perm="backup.export"><Backup /></Guard>} />
        <Route path="reports" element={<Guard perm="reports.manage"><Reports /></Guard>} />
        <Route path="credentials" element={<Guard perm="credentials.view"><Credentials /></Guard>} />
        <Route path="servers" element={<Guard perm="servers.view"><Servers /></Guard>} />
        <Route path="servers/:id" element={<Guard perm="servers.view"><ServerDetail /></Guard>} />
        <Route path="versions" element={<Guard perm="versions.view"><Versions /></Guard>} />
        <Route path="releases" element={<Guard perm="versions.view"><Releases /></Guard>} />
        <Route path="deployments" element={<Guard perm={DEPLOY_PERMS}><DeployRequests /></Guard>} />
        <Route path="generator" element={<GeneratorPage />} />
        <Route path="users" element={<Guard perm="users.view"><Users /></Guard>} />
        <Route path="roles" element={<Guard perm="users.view"><Roles /></Guard>} />
        <Route path="audit" element={<Guard perm="audit.view"><AuditLogs /></Guard>} />
        <Route path="import" element={<Guard perm="import.run"><ImportPage /></Guard>} />
        <Route path="settings" element={<Guard perm="settings.manage"><SettingsPage /></Guard>} />
        <Route path="profile" element={<Profile />} />
        <Route path="*" element={<div className="empty">Page not found</div>} />
      </Route>
    </Routes>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    {/* One icon set (lucide): 16px in text and buttons, colour follows the text */}
    <LucideProvider size={16} strokeWidth={2}>
      <BrowserRouter>
        <ThemeProvider>
          <UiProvider>
            <AuthProvider>
              <App />
            </AuthProvider>
          </UiProvider>
        </ThemeProvider>
      </BrowserRouter>
    </LucideProvider>
  </React.StrictMode>,
);
