import { CircleHelp, Copy, ExternalLink, Globe, KeyRound, Link2, SquareTerminal, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import type { Credential } from "../lib/types";
import { copyText } from "./PasswordGenerator";
import { Modal, useUi } from "./ui";

export type CredKind = "ssh" | "access" | "web" | "link";

export const KINDS: { key: CredKind; label: string; plural: string; icon: LucideIcon; help: string }[] = [
  { key: "ssh", label: "SSH", plural: "SSH", icon: SquareTerminal, help: "Server login. Connect opens a terminal and logs in." },
  { key: "access", label: "Access Password", plural: "Access passwords", icon: KeyRound, help: "A named password: Harbor, Portainer, Registry…" },
  { key: "web", label: "Web Login", plural: "Web logins", icon: Globe, help: "A website login. Open copies the password for you." },
  { key: "link", label: "Link", plural: "Links", icon: Link2, help: "A named link with a category. No password." },
];
export const KIND_LABEL = Object.fromEntries(KINDS.map((k) => [k.key, k.label])) as Record<CredKind, string>;

/** A URL that can be opened: adds https:// when no scheme is stored; refuses anything but http(s). */
export function openableUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  const v = /^[a-z][a-z0-9+.-]*:\/\//i.test(url) ? url : `https://${url}`;
  return /^https?:\/\//i.test(v) ? v : null;
}

export function sshCommand(c: Credential): string | null {
  const host = c.host || c.server?.name;
  if (c.kind !== "ssh" || !c.username || !host) return null;
  return `ssh ${c.port && c.port !== 22 ? `-p ${c.port} ` : ""}${c.username}@${host}`;
}

const reveal = (id: number) => api.post<{ password: string }>(`/credentials/${id}/reveal`, { purpose: "copy" }).then((r) => r.password);

/** Copies the password (audited as a copy); the clipboard is cleared after 30 seconds. */
export async function copyPassword(id: number, toast: (m: string, e?: boolean) => void) {
  try {
    await copyText(await reveal(id));
    toast(window.isSecureContext ? "Password copied. The clipboard clears in 30 s." : "Password copied");
  } catch (e) {
    toast((e as Error).message, true);
  }
}

/** The quick button of a credential row: Connect (SSH), Open (web, link, access with URL) or Copy password. */
export function QuickAction({ c, compact }: { c: Credential; compact?: boolean }) {
  const { can } = useAuth();
  const { toast } = useUi();
  const [help, setHelp] = useState(false);
  const canPw = can("credentials.view_password") && c.has_secret;
  const url = openableUrl(c.url);

  const connect = async () => {
    try {
      const { token } = await api.post<{ token: string }>(`/credentials/${c.id}/ssh-token`);
      window.location.href = `tagid-ssh://connect?api=${encodeURIComponent(window.location.origin)}&t=${encodeURIComponent(token)}`;
      toast("Opening a terminal… Nothing happened? Install the SSH helper (one time).");
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  const open = () => {
    if (!url) return;
    window.open(url, "_blank", "noopener,noreferrer"); // first, inside the click, so pop-up blockers allow it
    if (canPw) copyPassword(c.id, toast);
  };

  const btn = compact ? "btn sm" : "btn";
  return (
    <span className="row nowrap" style={{ gap: 6 }} onClick={(e) => e.stopPropagation()}>
      {c.kind === "ssh" && canPw && <button className={`${btn} primary`} onClick={connect} title="Opens a new terminal and logs in (SSH helper)"><SquareTerminal /> Connect</button>}
      {c.kind === "ssh" && <button className="icon-btn" title="SSH helper: install steps" aria-label="SSH helper install steps" onClick={() => setHelp(true)}><CircleHelp /></button>}
      {c.kind !== "ssh" && url && <button className={btn} onClick={open} title={canPw ? "Opens in a new tab and copies the password" : "Opens in a new tab"}><ExternalLink /> Open</button>}
      {c.kind === "access" && !url && canPw && <button className={btn} onClick={() => copyPassword(c.id, toast)}><Copy /> Copy password</button>}
      {help && <SshHelperSteps onClose={() => setHelp(false)} cmd={sshCommand(c)} />}
    </span>
  );
}

/** One-time install steps for the local tagid-ssh:// helper. */
export function SshHelperSteps({ onClose, cmd }: { onClose: () => void; cmd?: string | null }) {
  const { toast } = useUi();
  const install = `sudo apt install sshpass\ncd Server_invetory/scripts/tagid-ssh\n./install.sh ${window.location.origin}`;
  return (
    <Modal title="One-click SSH: install the helper once" onClose={onClose} wide>
      <p style={{ marginTop: 0 }}>Connect opens a new terminal on your Ubuntu PC and logs in for you. A small helper on your PC does this. Install it once:</p>
      <div className="row" style={{ alignItems: "flex-start" }}>
        <pre className="mono small code-box">{install}</pre>
        <button className="btn sm" onClick={() => copyText(install, 0).then(() => toast("Copied"))}><Copy /> Copy</button>
      </div>
      <ul className="small" style={{ paddingLeft: 18 }}>
        <li>The link holds a one-time token, never the password. It works once, for 60 seconds.</li>
        <li>The helper only talks to the portal address you installed it with.</li>
        <li>The first time, the browser asks to open "TagID SSH helper". Allow it.</li>
        <li>Full steps: <span className="mono">scripts/tagid-ssh/README.md</span> in the repository.</li>
      </ul>
      {cmd && (
        <p className="small">Without the helper: <span className="mono">{cmd}</span>{" "}
          <button className="btn sm" onClick={() => copyText(cmd, 0).then(() => toast("Command copied (no password)"))}><Copy /> Copy ssh command</button></p>
      )}
    </Modal>
  );
}
