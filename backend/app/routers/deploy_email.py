"""Deployment-request email settings (3.1.0): who gets the thread (To / CC), and reading replies back over IMAP.

The SMTP account itself (host, login, app password) stays in Email & Reports, so the same permission manages both.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from .. import deploy_mail
from ..audit import audit, diff
from ..db import get_db
from ..deps import Principal, get_principal, require
from ..schemas import DeployEmailSettingsIn

router = APIRouter(prefix="/api/deploy-email", tags=["deploy-email"])

REQUEST_PERMS = ("deployments.request", "deployments.view", "deployments.review", "deployments.deploy")


@router.get("/meta")
def meta(db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    """What the request form shows: who will get the email. No secrets."""
    if not any(p.can(c) for c in REQUEST_PERMS):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing permission: deployments.request")
    cfg = deploy_mail.load(db)
    smtp_cfg, pw = deploy_mail.smtp_account(db)
    return {"email_enabled": bool(cfg.get("email_enabled")), "smtp_ready": deploy_mail.smtp_ready(smtp_cfg, pw),
            "to": list(cfg.get("to") or []) or list(smtp_cfg.get("recipients") or []), "cc": cfg.get("cc") or [],
            "cc_requester": bool(cfg.get("cc_requester")), "my_email": p.user.email,
            "imap_enabled": bool(cfg.get("imap_enabled"))}


def _settings_out(db: Session) -> dict:
    smtp_cfg, pw = deploy_mail.smtp_account(db)
    return {**deploy_mail.load(db), "smtp_ready": deploy_mail.smtp_ready(smtp_cfg, pw),
            "smtp_from": smtp_cfg.get("from_address") or None, "smtp_username": smtp_cfg.get("smtp_username") or None,
            "report_recipients": smtp_cfg.get("recipients") or []}


@router.get("/settings")
def get_settings_(db: Session = Depends(get_db), _: Principal = Depends(require("reports.manage"))):
    return _settings_out(db)


@router.put("/settings")
def put_settings(body: DeployEmailSettingsIn, request: Request, db: Session = Depends(get_db),
                 p: Principal = Depends(require("reports.manage"))):
    before = deploy_mail.load(db)
    after = {**before, **body.model_dump(), "to": [str(x) for x in body.to], "cc": [str(x) for x in body.cc]}
    deploy_mail.save(db, after)
    keys = DeployEmailSettingsIn.model_fields
    audit(db, request, "DEPLOY_EMAIL_SETTINGS_UPDATED", p.user, entity_type="settings", entity_label="deploy_requests",
          details=diff({k: before.get(k) for k in keys}, {k: after.get(k) for k in keys}))
    db.commit()
    return _settings_out(db)


@router.post("/check")
def check_mailbox(request: Request, db: Session = Depends(get_db), p: Principal = Depends(require("reports.manage"))):
    """Read replies now instead of waiting for the scheduler."""
    try:
        res = deploy_mail.sync_replies(db)
    except ValueError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e))
    audit(db, request, "DEPLOY_EMAIL_MAILBOX_CHECKED", p.user, entity_type="settings", entity_label="deploy_requests",
          details=res)
    db.commit()
    return res
