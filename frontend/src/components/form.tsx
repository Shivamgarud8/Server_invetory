import { FilePen, Save, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../lib/auth";
import { timeAgo, useUi } from "./ui";

// ---------------------------------------------------------------- drafts (browser only, never secrets)

/** The forms that can be saved as a draft. */
export type DraftKind = "server" | "client" | "credential" | "domain" | "wizard";
export const DRAFT_LABEL: Record<DraftKind, string> = {
  server: "Server", client: "Client", credential: "Credential", domain: "Domain", wizard: "Architecture template",
};

export interface Draft<T = unknown> {
  id: string;
  kind: DraftKind;
  title: string;
  /** The record being edited, or null for a new one. */
  editId: number | null;
  /** The page that resumes it (opened with ?draft=<id>). */
  path: string;
  data: T;
  saved_at: string;
}

const EVENT = "tagid-drafts";
/** Field names that hold secrets. They are never written to a draft. */
const SECRET = /(pass(word|wd)?|secret|token|private_?key|key_data|api_?key|totp|otp)$/i;

/** Copy of a form value without any secret field, at any depth. */
export function stripSecrets<T>(v: T): T {
  if (Array.isArray(v)) return v.map(stripSecrets) as T;
  if (v && typeof v === "object") {
    return Object.fromEntries(Object.entries(v as Record<string, unknown>)
      .filter(([k]) => !SECRET.test(k))
      .map(([k, x]) => [k, stripSecrets(x)])) as T;
  }
  return v;
}

function storageKey(userId: number | undefined) { return `tagid.drafts.${userId ?? 0}`; }

function readAll(userId: number | undefined): Draft[] {
  try {
    const v = JSON.parse(localStorage.getItem(storageKey(userId)) || "[]");
    return Array.isArray(v) ? v : [];
  } catch { return []; }
}

function writeAll(userId: number | undefined, list: Draft[]) {
  localStorage.setItem(storageKey(userId), JSON.stringify(list));
  window.dispatchEvent(new Event(EVENT));
}

/** Drafts of the signed-in user, optionally of one kind. Updates across components and tabs. */
export function useDrafts(kind?: DraftKind) {
  const { me } = useAuth();
  const uid = me?.id;
  const [all, setAll] = useState<Draft[]>(() => readAll(uid));
  useEffect(() => {
    const sync = () => setAll(readAll(uid));
    sync();
    window.addEventListener(EVENT, sync);
    window.addEventListener("storage", sync);
    return () => { window.removeEventListener(EVENT, sync); window.removeEventListener("storage", sync); };
  }, [uid]);
  const save = useCallback((d: Omit<Draft, "id" | "saved_at"> & { id?: string }) => {
    const id = d.id || `${d.kind}-${Date.now().toString(36)}`;
    const next: Draft = { ...d, id, data: stripSecrets(d.data), saved_at: new Date().toISOString() };
    writeAll(uid, [next, ...readAll(uid).filter((x) => x.id !== id)]);
    return id;
  }, [uid]);
  const remove = useCallback((id: string) => writeAll(uid, readAll(uid).filter((x) => x.id !== id)), [uid]);
  const drafts = kind ? all.filter((d) => d.kind === kind) : all;
  return { drafts, save, remove, get: (id: string) => all.find((d) => d.id === id) };
}

/** Opens the draft named in ?draft=<id> once, then removes the parameter from the address. */
export function useDraftParam<T>(kind: DraftKind, open: (d: Draft<T>) => void) {
  const [sp, setSp] = useSearchParams();
  const { get } = useDrafts(kind);
  const id = sp.get("draft");
  useEffect(() => {
    if (!id) return;
    const d = get(id);
    if (d && d.kind === kind) open(d as Draft<T>);
    const next = new URLSearchParams(sp);
    next.delete("draft");
    setSp(next, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
}

/** A list of saved drafts with Resume and Delete. */
function DraftList({ drafts, onResume, onDelete }: { drafts: Draft[]; onResume: (d: Draft) => void; onDelete: (d: Draft) => void }) {
  if (!drafts.length) return <div className="empty">No drafts.</div>;
  return (
    <ul className="draft-list">
      {drafts.map((d) => (
        <li key={d.id}>
          <FilePen />
          <div className="grow">
            <div><b>{d.title || "Untitled"}</b> <span className="badge gray">{DRAFT_LABEL[d.kind]}</span> {d.editId ? <span className="badge">edit</span> : <span className="badge">new</span>}</div>
            <div className="muted small">Saved {timeAgo(d.saved_at)}</div>
          </div>
          <button className="btn sm primary" onClick={() => onResume(d)}>Resume</button>
          <button className="icon-btn" title="Delete draft" aria-label="Delete draft" onClick={() => onDelete(d)}><Trash2 /></button>
        </li>
      ))}
    </ul>
  );
}

/** "Drafts (n)" button for a list page. Hidden when there are none. */
export function DraftsButton({ kind, onResume }: { kind: DraftKind; onResume: (d: Draft) => void }) {
  const { drafts, remove } = useDrafts(kind);
  const ui = useUi();
  const [open, setOpen] = useState(false);
  if (!drafts.length) return null;
  return (
    <>
      <button className="btn" onClick={() => setOpen(true)}><FilePen /> Drafts ({drafts.length})</button>
      {open && (
        <PlainDialog title={`${DRAFT_LABEL[kind]} drafts`} onClose={() => setOpen(false)}>
          <DraftList drafts={drafts} onResume={(d) => { setOpen(false); onResume(d); }}
            onDelete={async (d) => { if (await ui.confirm("Delete this draft?", <p>{d.title || "Untitled"}</p>)) remove(d.id); }} />
        </PlainDialog>
      )}
    </>
  );
}

/** Top-bar button: every draft of the user, resumed on its own page. */
export function AllDraftsButton() {
  const { drafts, remove } = useDrafts();
  const ui = useUi();
  const nav = useNavigate();
  const [open, setOpen] = useState(false);
  if (!drafts.length) return null;
  return (
    <>
      <button className="btn sm" onClick={() => setOpen(true)} title="Forms you saved as a draft"><FilePen /> Drafts ({drafts.length})</button>
      {open && (
        <PlainDialog title="My drafts" onClose={() => setOpen(false)}>
          <p className="muted small">Drafts are kept in this browser only. Passwords and keys are never saved in a draft.</p>
          <DraftList drafts={drafts}
            onResume={(d) => { setOpen(false); nav(`${d.path}${d.path.includes("?") ? "&" : "?"}draft=${encodeURIComponent(d.id)}`); }}
            onDelete={async (d) => { if (await ui.confirm("Delete this draft?", <p>{d.title || "Untitled"}</p>)) remove(d.id); }} />
        </PlainDialog>
      )}
    </>
  );
}

/** A small dialog that closes on Esc or outside click (no form data inside). */
function PlainDialog({ title, children, onClose }: { title: ReactNode; children: ReactNode; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true">
        <div className="modal-head"><h2>{title}</h2><span className="spacer" />
          <button className="icon-btn" onClick={onClose} aria-label="Close" title="Close"><X /></button></div>
        <div className="modal-body">{children}</div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- unsaved-changes guard

/** Warns before a page refresh or tab close while `dirty` is true. */
export function useUnloadWarning(dirty: boolean) {
  useEffect(() => {
    if (!dirty) return;
    const h = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ""; };
    window.addEventListener("beforeunload", h);
    return () => window.removeEventListener("beforeunload", h);
  }, [dirty]);
}

// ---------------------------------------------------------------- form modal

export interface DraftOpts {
  kind: DraftKind;
  /** Shown in the drafts list, e.g. the server name typed so far. */
  title: string;
  editId?: number | null;
  /** The draft being resumed, so saving it again replaces it. */
  draftId?: string;
  /** Page that resumes it. Defaults to the current page. */
  path?: string;
}

/**
 * A form dialog that never loses typed data: outside clicks and Esc do nothing,
 * Cancel with changes asks Discard / Save as Draft / Keep editing, and the
 * browser warns before a refresh. Save submits the <form id={formId}> inside.
 */
export function FormModal({ title, children, footer, onClose, wide, formId, onSave, value, saving, saveLabel = "Save", draft, canSave = true }: {
  title: ReactNode;
  children: ReactNode;
  /** Extra buttons at the bottom (e.g. Import JSON). Save and Cancel are at the top. */
  footer?: ReactNode;
  onClose: () => void;
  wide?: boolean;
  /** id of the <form> that Save submits. Use onSave instead for forms without a <form>. */
  formId?: string;
  onSave?: () => void;
  /** The form state; changes to it mark the form as unsaved. */
  value: unknown;
  saving?: boolean;
  saveLabel?: string;
  /** Turns on Save as Draft. */
  draft?: DraftOpts;
  canSave?: boolean;
}) {
  const ui = useUi();
  const { save: saveDraft, remove: removeDraft } = useDrafts();
  // Values set by the form itself while it opens (defaults, loaded lists) are not "changes":
  // the baseline follows the value until the user first types or clicks inside the form.
  const current = JSON.stringify(value);
  const snapshot = useRef(current);
  const touched = useRef(false);
  if (!touched.current) snapshot.current = current;
  const dirty = current !== snapshot.current;
  const touch = () => { touched.current = true; };
  const [asking, setAsking] = useState(false);
  const submitted = useRef(false);
  const leaving = useRef(false);
  useUnloadWarning(dirty);

  // A resumed draft is removed once the form is saved for real (the dialog closes after a successful save).
  const draftId = draft?.draftId;
  useEffect(() => () => {
    if (draftId && submitted.current && !leaving.current) removeDraft(draftId);
  }, [draftId, removeDraft]);

  const close = () => { leaving.current = true; onClose(); };
  const cancel = () => (dirty ? setAsking(true) : close());
  const keepDraft = () => {
    if (!draft) return;
    saveDraft({
      id: draft.draftId, kind: draft.kind, title: draft.title.trim() || `Untitled ${DRAFT_LABEL[draft.kind].toLowerCase()}`,
      editId: draft.editId ?? null, path: draft.path || window.location.pathname + window.location.search.replace(/[?&]draft=[^&]*/, ""),
      data: value,
    });
    ui.toast("Saved as draft. Passwords are not kept in drafts.");
    close();
  };

  return (
    <div className="modal-backdrop">
      <div className={`modal ${wide ? "wide" : ""}`} role="dialog" aria-modal="true">
        <div className="modal-head">
          <h2>{title}</h2>
          {dirty && <span className="badge warn" title="This form has changes that are not saved">unsaved</span>}
          <span className="spacer" />
          <div className="row" style={{ gap: 6 }}>
            {draft && <button type="button" className="btn" onClick={keepDraft} disabled={saving}><FilePen /> Save as Draft</button>}
            <button type="button" className="btn" onClick={cancel} disabled={saving}>Cancel</button>
            {canSave && (formId
              ? <button type="submit" form={formId} className="btn primary" disabled={saving} onClick={() => { submitted.current = true; }}><Save /> {saving ? "Saving…" : saveLabel}</button>
              : <button type="button" className="btn primary" disabled={saving} onClick={() => { submitted.current = true; onSave?.(); }}><Save /> {saving ? "Saving…" : saveLabel}</button>)}
          </div>
        </div>
        <div className="modal-body" onInputCapture={touch} onClickCapture={touch} onKeyDownCapture={touch}>{children}</div>
        {footer && <div className="modal-foot" onClickCapture={touch}>{footer}</div>}
      </div>
      {asking && (
        <div className="modal-backdrop">
          <div className="modal" role="alertdialog" aria-modal="true">
            <div className="modal-head"><h2>Unsaved changes</h2></div>
            <div className="modal-body"><p>This form has changes that are not saved. What do you want to do?</p></div>
            <div className="modal-foot">
              <button className="btn danger" onClick={close}>Discard</button>
              {draft && <button className="btn" onClick={keepDraft}><FilePen /> Save as Draft</button>}
              <button className="btn primary" onClick={() => setAsking(false)} autoFocus>Keep editing</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
