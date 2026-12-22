"""Deployment-request email (3.1.0): one thread per request, the approver in CC on every message.

Outgoing: the first mail carries every detail of the request; each later entry of its activity (edit, review, comment,
cancel, deployed / failed) is sent as a reply with the same subject plus In-Reply-To / References, so Gmail, Outlook and
Apple Mail show the whole conversation as one thread. It goes out through the SMTP account of Email & Reports.

Incoming (optional): the scheduler reads the same mailbox over IMAP (a Gmail app password works for both) and adds
"Reply all" answers to the request's activity. Only people on the thread or active portal users are accepted, and an
email can never approve, reject or otherwise change a request.

Settings live in app_settings["deploy_requests"]; the SMTP password stays in app_settings["email"] (encrypted).
"""

import email
import email.policy
import imaplib
import re
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr, parsedate_to_datetime
from html import escape, unescape
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import reports
from .audit import audit
from .config import get_settings
from .models import DeploymentComment, DeploymentRequest, User

KEY = "deploy_requests"
DEFAULT = {
    "email_enabled": True,
    "to": [],  # who deploys (empty = the Email & Reports recipients)
    "cc": [],  # copied on every message, e.g. the approving manager
    "cc_requester": True,
    "subject_prefix": "Deployment Request",
    "notify_events": True,  # edits, reviews, cancel, deployed / failed
    "notify_comments": True,
    "imap_enabled": False,
    "imap_host": "imap.gmail.com",
    "imap_port": 993,
    "imap_folder": "INBOX",
    "imap_interval_minutes": 2,
    "imap_last_check_at": None,  # last successful read (replies are searched from one day before it)
    "imap_last_attempt_at": None,  # last try, successful or not: a broken login is not retried every tick
    "imap_last_error": None,
}

STATUS_LABEL = {
    "submitted": "Waiting for review", "changes_requested": "Needs changes", "approved": "Approved",
    "rejected": "Rejected", "cancelled": "Cancelled", "deployed": "Deployed", "failed": "Failed",
}
# green = ok, yellow = warning, red = critical, grey = unknown/closed (CLAUDE.md rule 8); blue = approved/waiting
STATUS_COLOR = {
    "submitted": "#d97706", "changes_requested": "#d97706", "approved": "#2563eb", "rejected": "#dc2626",
    "cancelled": "#64748b", "deployed": "#16a34a", "failed": "#dc2626",
}


def ref(r: DeploymentRequest) -> str:
    return f"DR-{r.id:04d}"


def _env_list(v: str) -> list[str]:
    return [x for x in (y.strip() for y in re.split(r"[,;\s]+", v or "")) if "@" in x][:20]


def load(db: Session) -> dict:
    cfg, row = reports.load(db, KEY, DEFAULT)
    if row is None:  # never saved: start from DEPLOY_EMAIL_TO / DEPLOY_EMAIL_CC in .env
        s = get_settings()
        cfg = {**cfg, "to": _env_list(s.deploy_email_to), "cc": _env_list(s.deploy_email_cc)}
    return cfg


def save(db: Session, cfg: dict) -> None:
    reports.save(db, KEY, cfg)


def smtp_account(db: Session) -> tuple[dict, str | None]:
    cfg, row = reports.load(db, reports.EMAIL_KEY, reports.DEFAULT_EMAIL)
    return cfg, reports.read_secrets(row, reports.EMAIL_KEY).get(reports.SECRET_SMTP)


def smtp_ready(smtp_cfg: dict, password: str | None) -> bool:
    return bool(smtp_cfg.get("from_address") and smtp_cfg.get("smtp_host")
                and (not smtp_cfg.get("smtp_username") or password))


def _dedupe(items: list[str], exclude: set[str] = frozenset()) -> list[str]:
    seen, out = set(exclude), []
    for x in items:
        k = (x or "").strip().lower()
        if k and k not in seen:
            seen.add(k)
            out.append(x.strip())
    return out


def requester_email(db: Session, r: DeploymentRequest) -> str | None:
    if r.requester_email:  # typed in the simple form (3.2.0)
        return r.requester_email
    u = db.get(User, r.requested_by_id) if r.requested_by_id else None
    return u.email if u and u.email else None


def recipients(db: Session, r: DeploymentRequest, cfg: dict | None = None) -> tuple[list[str], list[str]]:
    cfg = cfg or load(db)
    to = _dedupe(list(cfg.get("to") or []) or list(smtp_account(db)[0].get("recipients") or []))
    cc = list(cfg.get("cc") or [])
    if cfg.get("cc_requester"):
        cc.append(requester_email(db, r) or "")
    return to, _dedupe(cc, {x.lower() for x in to})


def subject_for(r: DeploymentRequest, cfg: dict) -> str:
    # plain ASCII on purpose: clients thread by subject and encoded symbols can be re-folded differently
    head = f"[{ref(r)}] {cfg.get('subject_prefix') or 'Deployment Request'}: "
    if r.form == "simple":
        place = r.place_label or r.environment.name
        day = f" on {r.deploy_date:%d %b %Y}" if r.deploy_date else ""
        return (head + f"{r.application_name} {r.requested_version} to {place}{day}")[:300]
    what = r.application_name + (f" / {r.component}" if r.component else "")
    return (head + f"{what} {r.requested_version} to {r.environment.name}")[:300]


def portal_link(r: DeploymentRequest) -> str | None:
    base = get_settings().public_url.rstrip("/")
    return f"{base}/deployments?request={r.id}" if base else None


# ---------------------------------------------------------------- message content


def fmt_dt(v: datetime | None) -> str:
    if not v:
        return ""
    return v.astimezone(ZoneInfo(get_settings().tz or "Asia/Kolkata")).strftime("%d %b %Y, %H:%M %Z")


def _multiline(s: str | None) -> str:
    return escape(s or "").replace("\n", "<br>")


def _pill(text: str, color: str) -> str:
    return (f'<span style="display:inline-block;padding:2px 10px;border-radius:999px;background:{color};'
            f'color:#fff;font-size:12px;font-weight:600">{escape(text)}</span>')


def _safe_url(u: str | None) -> str | None:
    return u if u and u.lower().startswith(("https://", "http://")) else None


def detail_rows(db: Session, r: DeploymentRequest) -> list[tuple[str, str]]:
    """(label, html) pairs for the first mail; empty values are skipped."""
    version = f"<b>{escape(r.requested_version)}</b>"
    if r.current_version:
        version = f"{escape(r.current_version)} → {version}"
    who = escape(r.requested_by_name)
    mail = requester_email(db, r)
    if mail:
        who += f" &lt;{escape(mail)}&gt;"
    targets = "<br>".join(
        escape(f"{t.component}" + (f" @ {t.server.name}" if t.server else "") + (f" ({t.client.name})" if t.client else "")
               + f" — running {t.current_version}") for t in r.targets)
    gh = _safe_url(r.github_release_url)
    if r.form == "simple":  # the developers' form: the same fields as the Google form it replaces
        when = r.deploy_date.strftime("%A, %d %b %Y") if r.deploy_date else ""
        if r.anytime or not r.window_start:
            when += " — <b>anytime</b>"
        else:
            when += f" — <b>{r.window_start:%H:%M}</b>" + (f" to <b>{r.window_end:%H:%M}</b>" if r.window_end else "")
        rows = [
            ("Request", f"<b>{escape(ref(r))}</b>"),
            ("Status", _pill(STATUS_LABEL.get(r.status, r.status), STATUS_COLOR.get(r.status, "#64748b"))),
            ("Client / Server", f"<b>{escape(r.place_label or '')}</b>"),
            ("Environment", _pill(r.environment.name, r.environment.color or "#64748b")),
            ("Submitted by", who),
            ("Deployment date", when),
            ("GitHub release", f'<a href="{escape(gh)}">{escape(gh)}</a>' if gh else ""),
            ("Application / version", f"{escape(r.application_name)} <b>{escape(r.requested_version)}</b>"),
            ("Notes for DevOps", _multiline(r.notes)),
        ]
        return [(k, v) for k, v in rows if v]
    rows = [
        ("Request", f"<b>{escape(ref(r))}</b>"),
        ("Status", _pill(STATUS_LABEL.get(r.status, r.status), STATUS_COLOR.get(r.status, "#64748b"))),
        ("Requested by", who),
        ("Application", escape(r.application_name) + (f" / {escape(r.component)}" if r.component else "")),
        ("Environment", _pill(r.environment.name, r.environment.color or "#64748b")),
        ("Client", escape(r.client.name) if r.client else ""),
        ("Deployment group", escape(r.deployment_group.name) if r.deployment_group else ""),
        ("Release group", escape(r.release_group.name) if r.release_group else ""),
        ("Version", version),
        ("Image tag", f"<code>{escape(r.image_tag)}</code>" if r.image_tag else ""),
        ("GitHub release", f'<a href="{escape(gh)}">{escape(gh)}</a>' if gh else ""),
        (f"Targets ({len(r.targets)})", targets),
        ("Notes", _multiline(r.notes)),
    ]
    return [(k, v) for k, v in rows if v]


def _details_table(rows: list[tuple[str, str]]) -> str:
    trs = "".join(
        f'<tr><td style="padding:7px 12px;border-top:1px solid #e5e7eb;color:#64748b;font-size:13px;'
        f'white-space:nowrap;vertical-align:top;width:150px">{escape(k)}</td>'
        f'<td style="padding:7px 12px;border-top:1px solid #e5e7eb;font-size:13px">{v}</td></tr>' for k, v in rows)
    return f'<table style="border-collapse:collapse;width:100%;border:1px solid #e5e7eb">{trs}</table>'


def _wrap(r: DeploymentRequest, inner: str, cfg: dict) -> str:
    link = portal_link(r)
    btn = (f'<p style="margin:18px 0"><a href="{escape(link)}" style="background:#111827;color:#fff;padding:9px 16px;'
           f'border-radius:8px;text-decoration:none;font-weight:600">Open {escape(ref(r))} in CloudOps</a></p>'
           if link else "")
    hint = ("Use <b>Reply all</b> to comment: your reply is added to the request in the portal."
            if cfg.get("imap_enabled") else "Use <b>Reply all</b> so everyone on this request sees your answer.")
    return ('<div style="font-family:Segoe UI,Arial,sans-serif;max-width:760px;color:#111827;line-height:1.45">'
            f'{inner}{btn}<p style="color:#94a3b8;font-size:12px;margin-top:22px">{hint}<br>'
            f'Sent by TagID CloudOps · {escape(ref(r))}</p></div>')


def _plain(rows: list[tuple[str, str]]) -> str:
    return "\n".join(f"{k}: " + unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n  ", v))) for k, v in rows)


def request_content(db: Session, r: DeploymentRequest, cfg: dict, resend: bool = False) -> tuple[str, str]:
    head = "Deployment request (resent)" if resend else "New deployment request"
    rows = detail_rows(db, r)
    simple = r.form == "simple" and r.place_label
    where = f"{r.place_label} ({r.environment.name})" if simple else r.environment.name
    day = f" on {r.deploy_date:%d %b %Y}" if simple and r.deploy_date else ""
    html = _wrap(r, f'<h2 style="margin:0 0 4px">{escape(head)}</h2>'
                    f'<p style="color:#64748b;margin:0 0 14px">{escape(r.requested_by_name)} asks to deploy '
                    f'<b>{escape(r.application_name)} {escape(r.requested_version)}</b> to '
                    f'<b>{escape(where)}</b>{escape(day)}.</p>{_details_table(rows)}', cfg)
    link = portal_link(r)
    return html, f"{head}\n\n{_plain(rows)}\n" + (f"\nOpen in CloudOps: {link}\n" if link else "")


def update_content(r: DeploymentRequest, c: DeploymentComment, cfg: dict) -> tuple[str, str]:
    label = STATUS_LABEL.get(r.status, r.status)
    if c.kind == "comment":
        head_html = f'<p style="margin:0 0 10px"><b>{escape(c.author)}</b> commented:</p>'
        head_text = f"{c.author} commented:"
    else:
        head_html = (f'<p style="margin:0 0 10px">{_pill(label, STATUS_COLOR.get(r.status, "#64748b"))} &nbsp;'
                     f'<b>{escape(c.author)}</b> updated the request:</p>')
        head_text = f"{c.author} updated the request ({label}):"
    quote = (f'<div style="border-left:3px solid #111827;background:#f8fafc;padding:10px 14px;margin:0 0 16px">'
             f'{_multiline(c.body)}</div>')
    summary = (f'<p style="color:#64748b;font-size:12px;margin:0 0 6px">{escape(ref(r))} · {escape(r.application_name)} '
               f'{escape(r.requested_version)} → {escape(r.environment.name)} · now <b>{escape(label)}</b></p>')
    link = portal_link(r)
    text = f"{head_text}\n\n{c.body}\n\n{ref(r)} is now: {label}." + (f"\nOpen in CloudOps: {link}\n" if link else "")
    return _wrap(r, head_html + quote + summary, cfg), text


# ---------------------------------------------------------------- sending


def _send(db: Session, r: DeploymentRequest, html: str, text: str, cfg: dict) -> str:
    smtp_cfg, password = smtp_account(db)
    if not smtp_ready(smtp_cfg, password):
        raise ValueError("The mail account is not set up: save the SMTP settings in Email & Reports")
    to, cc = recipients(db, r, cfg)
    if not to:
        raise ValueError("No recipients: add the 'To' addresses under Deployments → Email")
    if not r.email_subject:
        r.email_subject = subject_for(r, cfg)
    reply = bool(r.email_message_id)
    msg = EmailMessage()
    msg["Subject"] = ("Re: " if reply else "") + r.email_subject
    msg["From"] = formataddr((smtp_cfg.get("from_name") or "TagID CloudOps", smtp_cfg["from_address"]))
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Date"] = formatdate(localtime=True)
    mid = make_msgid(idstring=ref(r).lower(), domain=smtp_cfg["from_address"].split("@")[-1])
    msg["Message-ID"] = mid
    if reply:
        last = r.email_last_message_id or r.email_message_id
        msg["In-Reply-To"] = last
        msg["References"] = " ".join(dict.fromkeys([r.email_message_id, last]))
    msg["X-TagID-Request"] = ref(r)
    # quoted-printable: 7-bit safe through any relay, also for names and notes in other scripts
    msg.set_content(text, cte="quoted-printable")
    msg.add_alternative(html, subtype="html", cte="quoted-printable")
    reports._smtp_send(smtp_cfg, password, msg)
    if not r.email_message_id:
        r.email_message_id = mid
    r.email_last_message_id = mid
    return mid


def _error(e: Exception) -> str:
    return (str(e) if isinstance(e, ValueError) else f"{type(e).__name__}: {e}")[:1000]


def send_request(db: Session, r: DeploymentRequest, resend: bool = False) -> str | None:
    """Mail the full request (the first message of the thread, or a full re-send into it). Returns an error or None."""
    cfg = load(db)
    if not cfg.get("email_enabled"):
        r.email_status, r.email_error = "disabled", None
        return None
    try:
        html, text = request_content(db, r, cfg, resend)
        _send(db, r, html, text, cfg)
        r.email_status, r.email_error = "sent", None
        return None
    except Exception as e:  # noqa: BLE001 — the request is kept; the reason is shown in the UI
        r.email_status, r.email_error = "failed", _error(e)
        return r.email_error


def send_update(db: Session, r: DeploymentRequest, c: DeploymentComment) -> str | None:
    """Mail one activity entry as a reply in the request's thread. Returns an error or None."""
    cfg = load(db)
    wanted = cfg.get("notify_comments") if c.kind == "comment" else cfg.get("notify_events")
    if not cfg.get("email_enabled") or not wanted:
        c.email_status = "disabled"
        return None
    if not r.email_message_id:  # the first mail never went out: send the full request now instead
        err = send_request(db, r)
        c.email_status = "failed" if err else "sent"
        return err
    try:
        html, text = update_content(r, c, cfg)
        c.email_message_id = _send(db, r, html, text, cfg)
        c.email_status = "sent"
        r.email_status, r.email_error = "sent", None
        return None
    except Exception as e:  # noqa: BLE001
        c.email_status = "failed"
        r.email_status, r.email_error = "failed", _error(e)
        return r.email_error


# ---------------------------------------------------------------- reading replies (IMAP)

_REF_RE = re.compile(r"\[DR-(\d{1,9})\]", re.I)
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _imap_date(d: datetime) -> str:
    return f"{d.day:02d}-{_MONTHS[d.month - 1]}-{d.year}"  # IMAP wants English month names, whatever the locale


def _html_to_text(html: str) -> str:
    html = re.split(r'<div[^>]+class="?gmail_quote|<blockquote|<div[^>]+id="?(?:appendonsend|divRplyFwdMsg)',
                    html, maxsplit=1, flags=re.I)[0]
    html = re.sub(r"(?is)<(style|script|head)[^>]*>.*?</\1>", "", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", html)
    return unescape(re.sub(r"<[^>]+>", "", html))


def strip_quoted(text: str) -> str:
    """Keep only what the person wrote: drop quoted earlier messages and everything after the signature marker."""
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    for i, line in enumerate(lines):
        s = line.strip()
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if s.startswith("On ") and ("wrote:" in s or (nxt.endswith("wrote:") and len(s) < 200)):
            break
        if re.match(r"^-{2,}\s*Original Message\s*-{2,}$", s, re.I) or re.match(r"^_{8,}$", s):
            break
        if s.startswith("From:") and any(lines[j].strip().startswith(("Sent:", "Date:"))
                                         for j in range(i + 1, min(i + 3, len(lines)))):
            break
        if line.rstrip() == "--":
            break
        if s.startswith(">"):
            continue
        out.append(line.rstrip())
    return "\n".join(out).strip()


def message_text(msg) -> str:
    try:
        part = msg.get_body(preferencelist=("plain",))
        if part is not None:
            return strip_quoted(part.get_content())
        part = msg.get_body(preferencelist=("html",))
        return strip_quoted(_html_to_text(part.get_content())) if part is not None else ""
    except (LookupError, KeyError, UnicodeError):
        return ""


def _msg_ids(value) -> list[str]:
    return re.findall(r"<[^<>\s]+>", str(value or ""))


def ingest(db: Session, msg) -> str:
    """Add one received email to its request's activity. Returns added | duplicate | unmatched | ignored."""
    mid = str(msg.get("Message-ID") or "").strip()[:255]
    if not mid:
        return "ignored"
    if db.scalar(select(DeploymentComment.id).where(DeploymentComment.email_message_id == mid)) or \
            db.scalar(select(DeploymentRequest.id).where(DeploymentRequest.email_message_id == mid)):
        return "duplicate"

    refs = _msg_ids(msg.get("In-Reply-To")) + _msg_ids(msg.get("References"))
    r = None
    if refs:
        r = db.scalar(select(DeploymentRequest).where(DeploymentRequest.email_message_id.in_(refs)))
        if r is None:
            rid = db.scalar(select(DeploymentComment.request_id)
                            .where(DeploymentComment.email_message_id.in_(refs)).limit(1))
            r = db.get(DeploymentRequest, rid) if rid else None
    if r is None:
        m = _REF_RE.search(str(msg.get("Subject") or ""))
        r = db.get(DeploymentRequest, int(m.group(1))) if m else None
    if r is None:
        return "unmatched"

    name, addr = parseaddr(str(msg.get("From") or ""))
    addr = addr.strip().lower()
    to, cc = recipients(db, r)
    on_thread = {x.lower() for x in to + cc} | {(requester_email(db, r) or "").lower()}
    user = db.scalar(select(User).where(func.lower(User.email) == addr, User.is_active.is_(True))) if addr else None
    if not addr or (addr not in on_thread and user is None):
        return "ignored"  # not on the thread: strangers never post into a request

    body = message_text(msg)[:4000]
    if not body:
        return "ignored"
    now = datetime.now(timezone.utc)
    try:
        when = parsedate_to_datetime(str(msg.get("Date")))
        when = min(when if when.tzinfo else when.replace(tzinfo=timezone.utc), now)
    except (TypeError, ValueError):
        when = now
    author = user.username if user else (name.strip() or addr)
    r.comments.append(DeploymentComment(author=author[:64], kind="comment", body=body, created_at=when,
                                        source="email", author_email=addr, email_message_id=mid,
                                        email_status="received"))
    r.email_last_message_id = mid
    r.updated_at = now
    audit(db, None, "DEPLOY_REQUEST_EMAIL_REPLY", user, username=addr[:64], entity_type="deploy_request",
          entity_id=r.id, entity_label=f"#{r.id} {r.application_name} → {r.requested_version}")
    db.flush()
    return "added"


def sync_replies(db: Session, now: datetime | None = None) -> dict:
    """Read new replies from the mailbox. Raises ValueError with a readable message when it cannot be read."""
    cfg = load(db)
    if not cfg.get("imap_enabled"):
        raise ValueError("Reading replies by email is switched off")
    smtp_cfg, password = smtp_account(db)
    user = smtp_cfg.get("smtp_username")
    if not user or not password:
        raise ValueError("Save the SMTP username and app password in Email & Reports first")
    now = now or datetime.now(timezone.utc)
    last = datetime.fromisoformat(cfg["imap_last_check_at"]) if cfg.get("imap_last_check_at") else None
    since = (last - timedelta(days=1)) if last else now - timedelta(days=14)
    counts = {"checked": 0, "added": 0, "duplicate": 0, "unmatched": 0, "ignored": 0}
    try:
        conn = imaplib.IMAP4_SSL(cfg.get("imap_host") or "imap.gmail.com", int(cfg.get("imap_port") or 993),
                                 ssl_context=ssl.create_default_context(), timeout=25)
        try:
            conn.login(user, password)
            folder = (cfg.get("imap_folder") or "INBOX").replace('"', "")
            typ, _ = conn.select(f'"{folder}"', readonly=True)
            if typ != "OK":
                raise ValueError(f"Mail folder '{folder}' not found")
            typ, data = conn.search(None, "SINCE", _imap_date(since), "SUBJECT", '"DR-"')
            for num in (data[0].split() if typ == "OK" and data and data[0] else []):
                typ, parts = conn.fetch(num, "(BODY.PEEK[])")  # PEEK: never marks mail as read
                raw = next((p[1] for p in parts or [] if isinstance(p, tuple)), None)
                if typ != "OK" or not raw:
                    continue
                counts["checked"] += 1
                counts[ingest(db, email.message_from_bytes(raw, policy=email.policy.default))] += 1
        finally:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001
                pass
    except Exception as e:
        db.rollback()
        cfg = load(db)
        cfg["imap_last_attempt_at"] = now.isoformat()
        cfg["imap_last_error"] = f"Mailbox login or read failed: {e}" if isinstance(e, imaplib.IMAP4.error) else _error(e)
        save(db, cfg)
        db.commit()
        raise ValueError(cfg["imap_last_error"]) from e
    cfg["imap_last_check_at"] = cfg["imap_last_attempt_at"] = now.isoformat()
    cfg["imap_last_error"] = None
    save(db, cfg)
    return counts


def due_for_sync(cfg: dict, now: datetime) -> bool:
    if not cfg.get("imap_enabled"):
        return False
    last = cfg.get("imap_last_attempt_at") or cfg.get("imap_last_check_at")
    return not last or now - datetime.fromisoformat(last) >= timedelta(minutes=int(cfg.get("imap_interval_minutes") or 2))
