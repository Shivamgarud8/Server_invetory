"""Release groups (version consistency), deployment groups and deployment requests.

The portal records and approves deployments; it does not run them. The flow is:
request → review (approve / reject / send back) → someone deploys outside the portal → marks it deployed or failed.
"Deployed" writes the new version on every target with a version-history row (source = deployment).
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import audit
from ..db import get_db
from ..deps import Principal, get_principal
from ..models import (
    Application,
    ApplicationVersion,
    Client,
    DeploymentComment,
    DeploymentRequest,
    Server,
    TargetGroup,
    TargetGroupMember,
)
from ..schemas import (
    OPEN_STATUSES,
    CommentIn,
    ConsistencyCell,
    ConsistencyColumn,
    ConsistencyOut,
    ConsistencyRow,
    DeployCommentOut,
    DeployRequestIn,
    DeployRequestOut,
    DeployResultIn,
    DeployTargetOut,
    ReviewIn,
    TargetGroupIn,
    TargetGroupOut,
)
from .common import get_env, scope
from .versions import apply_version

router = APIRouter(prefix="/api", tags=["releases"])

RELEASE, DEPLOYMENT = "release", "deployment"
EDITABLE = ("submitted", "changes_requested")


def _user(p: Principal = Depends(get_principal)) -> Principal:
    if p.user.must_change_password:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Password change required")
    return p


def _need_any(p: Principal, *codes: str) -> None:
    if not any(p.can(c) for c in codes):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing permission: {' or '.join(codes)}")


# ---------------------------------------------------------------- groups

def _group_view_perms(kind: str) -> tuple[str, ...]:
    if kind == RELEASE:
        return ("versions.view",)
    return ("deployments.manage", "deployments.request", "deployments.view", "deployments.review")


def _group_edit_perm(kind: str) -> str:
    return "versions.update" if kind == RELEASE else "deployments.manage"


def _get_group(db: Session, group_id: int) -> TargetGroup:
    g = db.get(TargetGroup, group_id)
    if not g:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Group not found")
    return g


def _check_name(db: Session, kind: str, name: str, own_id: int | None = None) -> None:
    other = db.scalar(select(TargetGroup.id).where(TargetGroup.kind == kind, TargetGroup.name == name))
    if other is not None and other != own_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "A group with this name already exists")


def _set_members(db: Session, g: TargetGroup, body: TargetGroupIn) -> None:
    for m in body.members:
        if m.server_id is not None and not db.get(Server, m.server_id):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown server")
        if m.client_id is not None and not db.get(Client, m.client_id):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown client")
    g.members.clear()
    db.flush()  # free the unique (group, server, client) slots before re-adding
    for i, m in enumerate(body.members):
        g.members.append(TargetGroupMember(server_id=m.server_id, client_id=m.client_id, label=m.label, sort_order=i))


@router.get("/groups", response_model=list[TargetGroupOut])
def list_groups(kind: str, db: Session = Depends(get_db), p: Principal = Depends(_user)):
    if kind not in (RELEASE, DEPLOYMENT):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "kind must be release or deployment")
    _need_any(p, *_group_view_perms(kind))
    return list(db.scalars(select(TargetGroup).where(TargetGroup.kind == kind).order_by(TargetGroup.name)))


@router.post("/groups", response_model=TargetGroupOut, status_code=201)
def create_group(body: TargetGroupIn, request: Request, db: Session = Depends(get_db), p: Principal = Depends(_user)):
    _need_any(p, _group_edit_perm(body.kind))
    if body.environment_id is not None:
        get_env(db, body.environment_id)
    _check_name(db, body.kind, body.name.strip())
    g = TargetGroup(kind=body.kind, name=body.name.strip(), description=body.description, color=body.color,
                    environment_id=body.environment_id)
    db.add(g)
    _set_members(db, g, body)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A group with this name already exists")
    audit(db, request, "GROUP_CREATED", p.user, entity_type=f"{g.kind}_group", entity_id=g.id, entity_label=g.name,
          details={"members": len(g.members)})
    db.commit()
    db.refresh(g)
    return g


@router.put("/groups/{group_id}", response_model=TargetGroupOut)
def update_group(group_id: int, body: TargetGroupIn, request: Request, db: Session = Depends(get_db),
                 p: Principal = Depends(_user)):
    g = _get_group(db, group_id)
    _need_any(p, _group_edit_perm(g.kind))
    if body.kind != g.kind:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A group's kind cannot change")
    if body.environment_id is not None:
        get_env(db, body.environment_id)
    _check_name(db, g.kind, body.name.strip(), g.id)
    g.name, g.description, g.color, g.environment_id = body.name.strip(), body.description, body.color, body.environment_id
    _set_members(db, g, body)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A group with this name already exists")
    audit(db, request, "GROUP_UPDATED", p.user, entity_type=f"{g.kind}_group", entity_id=g.id, entity_label=g.name,
          details={"members": len(g.members)})
    db.commit()
    db.refresh(g)
    return g


@router.delete("/groups/{group_id}", status_code=204)
def delete_group(group_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(_user)):
    g = _get_group(db, group_id)
    _need_any(p, _group_edit_perm(g.kind))
    audit(db, request, "GROUP_DELETED", p.user, entity_type=f"{g.kind}_group", entity_id=g.id, entity_label=g.name)
    db.delete(g)
    db.commit()


def _member_filter(m: TargetGroupMember):
    """server only = everything on that server; client only = that client anywhere; both = that client there."""
    conds = []
    if m.server_id is not None:
        conds.append(ApplicationVersion.server_id == m.server_id)
    if m.client_id is not None:
        conds.append(ApplicationVersion.client_id == m.client_id)
    return conds


def _member_instances(db: Session, p: Principal, m: TargetGroupMember, extra=()) -> list[ApplicationVersion]:
    stmt = scope(select(ApplicationVersion), ApplicationVersion.environment_id, p.env_ids()).where(
        *_member_filter(m), *extra)
    return list(db.scalars(stmt).unique())


@router.get("/groups/{group_id}/consistency", response_model=ConsistencyOut)
def group_consistency(group_id: int, db: Session = Depends(get_db), p: Principal = Depends(_user)):
    """One row per member, one column per application/component. A column is 'same' when every member that runs it
    runs the same version. Only members of this group are compared with each other."""
    g = _get_group(db, group_id)
    _need_any(p, *_group_view_perms(g.kind))
    per_member: list[tuple[TargetGroupMember, dict[tuple[str, str], set[str]]]] = []
    columns: set[tuple[str, str]] = set()
    for m in g.members:
        found: dict[tuple[str, str], set[str]] = defaultdict(set)
        extra = [ApplicationVersion.environment_id == g.environment_id] if g.environment_id else []
        for d in _member_instances(db, p, m, extra):
            key = (d.application.name, d.component)
            found[key].add(d.current_version)
            columns.add(key)
        per_member.append((m, found))

    cols = sorted(columns, key=lambda k: (k[0].lower(), k[1].lower()))
    out_cols: list[ConsistencyColumn] = []
    for key in cols:
        counts = Counter(v for _, found in per_member for v in found.get(key, ()))
        distinct = set(counts)
        expected = counts.most_common(1)[0][0] if counts else None
        out_cols.append(ConsistencyColumn(application=key[0], component=key[1],
                                          state="same" if len(distinct) <= 1 else "mismatch", expected=expected))
    rows = [ConsistencyRow(member_id=m.id, display=m.display,
                           cells=[ConsistencyCell(versions=sorted(found.get(k, ()))) for k in cols])
            for m, found in per_member]
    return ConsistencyOut(group_id=g.id, columns=out_cols, rows=rows,
                          mismatches=sum(1 for c in out_cols if c.state == "mismatch"))


# ---------------------------------------------------------------- deployment requests

def _get_req(db: Session, p: Principal, req_id: int) -> DeploymentRequest:
    r = db.get(DeploymentRequest, req_id)
    if not r or not p.can_env(r.environment_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Request not found")
    mine = r.requested_by_id == p.user.id
    if not (mine or p.can("deployments.view") or p.can("deployments.review") or p.can("deployments.deploy")):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Request not found")
    return r


def _actions(p: Principal, r: DeploymentRequest) -> list[str]:
    mine = r.requested_by_id == p.user.id
    reviewer = p.can("deployments.review")
    acts = ["comment"]
    if r.status in EDITABLE and (mine or reviewer):
        acts.append("edit")
    if r.status in EDITABLE and reviewer:
        acts.append("review")
    if r.status in OPEN_STATUSES and (mine or reviewer):
        acts.append("cancel")
    if r.status == "approved" and p.can("deployments.deploy"):
        acts.append("result")
    return acts


def _out(p: Principal, r: DeploymentRequest, with_comments: bool = False) -> DeployRequestOut:
    return DeployRequestOut(
        id=r.id, status=r.status, application_id=r.application_id, application_name=r.application_name,
        component=r.component, client=r.client, environment=r.environment,
        release_group_id=r.release_group_id, release_group_name=r.release_group.name if r.release_group else None,
        deployment_group_id=r.deployment_group_id,
        deployment_group_name=r.deployment_group.name if r.deployment_group else None,
        current_version=r.current_version, requested_version=r.requested_version,
        github_release_url=r.github_release_url, image_tag=r.image_tag, notes=r.notes,
        requested_by_id=r.requested_by_id, requested_by_name=r.requested_by_name,
        reviewed_by_name=r.reviewed_by_name, reviewed_at=r.reviewed_at, created_at=r.created_at, updated_at=r.updated_at,
        targets=[DeployTargetOut(id=d.id, component=d.component, client_name=d.client.name if d.client else None,
                                 server_name=d.server.name if d.server else None, current_version=d.current_version)
                 for d in r.targets],
        actions=_actions(p, r),
        comments=[DeployCommentOut.model_validate(c) for c in r.comments] if with_comments else None,
    )


def _event(r: DeploymentRequest, who: str, body: str, kind: str = "event") -> None:
    r.comments.append(DeploymentComment(author=who, kind=kind, body=body))


def _resolve_targets(db: Session, p: Principal, body: DeployRequestIn) -> list[ApplicationVersion]:
    base = scope(select(ApplicationVersion), ApplicationVersion.environment_id, p.env_ids()).where(
        ApplicationVersion.application_id == body.application_id,
        ApplicationVersion.environment_id == body.environment_id)
    if body.target_ids:
        found = list(db.scalars(base.where(ApplicationVersion.id.in_(body.target_ids))).unique())
        if len(found) != len(set(body.target_ids)):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "Some selected targets are not this application in this environment")
        return found
    stmt = base
    if body.component:
        stmt = stmt.where(ApplicationVersion.component == body.component)
    if body.client_id:
        stmt = stmt.where(ApplicationVersion.client_id == body.client_id)
    if body.server_id:
        stmt = stmt.where(ApplicationVersion.server_id == body.server_id)
    if body.deployment_group_id:
        g = _get_group(db, body.deployment_group_id)
        member_conds = [c for c in (_member_filter(m) for m in g.members) if c]
        if not member_conds:
            return []
        stmt = stmt.where(or_(*[and_(*c) for c in member_conds]))
    return list(db.scalars(stmt.order_by(ApplicationVersion.id)).unique())


def _apply_body(db: Session, p: Principal, r: DeploymentRequest, body: DeployRequestIn) -> None:
    p.require_env(body.environment_id)
    get_env(db, body.environment_id)
    app_ = db.get(Application, body.application_id)
    if not app_:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown application")
    if body.client_id is not None and not db.get(Client, body.client_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown client")
    for gid, kind in ((body.release_group_id, RELEASE), (body.deployment_group_id, DEPLOYMENT)):
        if gid is not None and _get_group(db, gid).kind != kind:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Group {gid} is not a {kind} group")
    targets = _resolve_targets(db, p, body)
    if not targets:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Nothing to deploy: no tracked instance matches. Add it under Versions first, "
                            "or pick a different client, server or group.")
    current = sorted({d.current_version for d in targets})
    r.application_id, r.application_name = app_.id, app_.name
    r.component, r.client_id, r.environment_id = body.component, body.client_id, body.environment_id
    r.release_group_id, r.deployment_group_id = body.release_group_id, body.deployment_group_id
    r.current_version = ", ".join(current)[:64]
    r.requested_version = body.requested_version
    r.github_release_url, r.image_tag, r.notes = body.github_release_url, body.image_tag, body.notes
    r.targets = targets


@router.get("/deploy-requests", response_model=list[DeployRequestOut])
def list_requests(mine: bool = False, state: str | None = None, db: Session = Depends(get_db),
                  p: Principal = Depends(_user)):
    """state: open (waiting or approved) | done (deployed / failed / rejected / cancelled) | a single status."""
    see_all = p.can("deployments.view") or p.can("deployments.review") or p.can("deployments.deploy")
    _need_any(p, "deployments.request", "deployments.view", "deployments.review", "deployments.deploy")
    stmt = scope(select(DeploymentRequest), DeploymentRequest.environment_id, p.env_ids())
    if mine or not see_all:
        stmt = stmt.where(DeploymentRequest.requested_by_id == p.user.id)
    if state == "open":
        stmt = stmt.where(DeploymentRequest.status.in_(OPEN_STATUSES))
    elif state == "done":
        stmt = stmt.where(DeploymentRequest.status.not_in(OPEN_STATUSES))
    elif state:
        stmt = stmt.where(DeploymentRequest.status == state)
    rows = db.scalars(stmt.order_by(DeploymentRequest.id.desc()).limit(500)).unique()
    return [_out(p, r) for r in rows]


@router.get("/deploy-requests/{req_id}", response_model=DeployRequestOut)
def get_request(req_id: int, db: Session = Depends(get_db), p: Principal = Depends(_user)):
    return _out(p, _get_req(db, p, req_id), with_comments=True)


@router.post("/deploy-requests", response_model=DeployRequestOut, status_code=201)
def create_request(body: DeployRequestIn, request: Request, db: Session = Depends(get_db),
                   p: Principal = Depends(_user)):
    _need_any(p, "deployments.request")
    r = DeploymentRequest(status="submitted", requested_by_id=p.user.id, requested_by_name=p.user.username)
    _apply_body(db, p, r, body)
    db.add(r)
    _event(r, p.user.username, f"Requested {r.application_name} {r.requested_version} on {len(r.targets)} target(s)")
    db.flush()
    audit(db, request, "DEPLOY_REQUEST_CREATED", p.user, entity_type="deploy_request", entity_id=r.id,
          entity_label=f"#{r.id} {r.application_name} → {r.requested_version}")
    db.commit()
    return _out(p, r, with_comments=True)


@router.put("/deploy-requests/{req_id}", response_model=DeployRequestOut)
def update_request(req_id: int, body: DeployRequestIn, request: Request, db: Session = Depends(get_db),
                   p: Principal = Depends(_user)):
    r = _get_req(db, p, req_id)
    if "edit" not in _actions(p, r):
        raise HTTPException(status.HTTP_409_CONFLICT, "This request can no longer be edited")
    _apply_body(db, p, r, body)
    if r.status == "changes_requested" and r.requested_by_id == p.user.id:
        r.status = "submitted"
        _event(r, p.user.username, "Updated and sent for review again")
    else:
        _event(r, p.user.username, "Edited the request")
    audit(db, request, "DEPLOY_REQUEST_UPDATED", p.user, entity_type="deploy_request", entity_id=r.id,
          entity_label=f"#{r.id} {r.application_name} → {r.requested_version}")
    db.commit()
    return _out(p, r, with_comments=True)


@router.post("/deploy-requests/{req_id}/comments", response_model=DeployRequestOut)
def add_comment(req_id: int, body: CommentIn, db: Session = Depends(get_db), p: Principal = Depends(_user)):
    r = _get_req(db, p, req_id)
    _event(r, p.user.username, body.body.strip(), kind="comment")
    r.updated_at = datetime.now(timezone.utc)
    db.commit()
    return _out(p, r, with_comments=True)


_REVIEW = {
    "approve": ("approved", "Approved", "DEPLOY_REQUEST_APPROVED"),
    "reject": ("rejected", "Rejected", "DEPLOY_REQUEST_REJECTED"),
    "request_changes": ("changes_requested", "Sent back for changes", "DEPLOY_REQUEST_CHANGES_REQUESTED"),
}


@router.post("/deploy-requests/{req_id}/review", response_model=DeployRequestOut)
def review_request(req_id: int, body: ReviewIn, request: Request, db: Session = Depends(get_db),
                   p: Principal = Depends(_user)):
    r = _get_req(db, p, req_id)
    if "review" not in _actions(p, r):
        raise HTTPException(status.HTTP_409_CONFLICT, "This request is not waiting for review")
    if body.action == "request_changes" and not (body.comment or "").strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Say what needs to change")
    new_status, text, action = _REVIEW[body.action]
    r.status = new_status
    r.reviewed_by_name, r.reviewed_at = p.user.username, datetime.now(timezone.utc)
    _event(r, p.user.username, text + (f": {body.comment.strip()}" if body.comment and body.comment.strip() else ""))
    audit(db, request, action, p.user, entity_type="deploy_request", entity_id=r.id,
          entity_label=f"#{r.id} {r.application_name} → {r.requested_version}")
    db.commit()
    return _out(p, r, with_comments=True)


@router.post("/deploy-requests/{req_id}/cancel", response_model=DeployRequestOut)
def cancel_request(req_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(_user)):
    r = _get_req(db, p, req_id)
    if "cancel" not in _actions(p, r):
        raise HTTPException(status.HTTP_409_CONFLICT, "This request cannot be cancelled")
    r.status = "cancelled"
    _event(r, p.user.username, "Cancelled")
    audit(db, request, "DEPLOY_REQUEST_CANCELLED", p.user, entity_type="deploy_request", entity_id=r.id,
          entity_label=f"#{r.id} {r.application_name} → {r.requested_version}")
    db.commit()
    return _out(p, r, with_comments=True)


@router.post("/deploy-requests/{req_id}/result", response_model=DeployRequestOut)
def record_result(req_id: int, body: DeployResultIn, request: Request, db: Session = Depends(get_db),
                  p: Principal = Depends(_user)):
    """After deploying outside the portal: deployed = every target now runs the requested version; failed = no change."""
    r = _get_req(db, p, req_id)
    if "result" not in _actions(p, r):
        raise HTTPException(status.HTTP_409_CONFLICT, "Only approved requests can be marked deployed or failed")
    who = p.user.username
    if body.result == "deployed":
        changed = 0
        for d in r.targets:
            if d.current_version != r.requested_version:
                apply_version(db, d, r.requested_version, who, user_id=p.user.id,
                              notes=body.notes or f"Deployment request #{r.id}", image=r.image_tag,
                              github_url=r.github_release_url, source="deployment", request_id=r.id)
                changed += 1
        r.status = "deployed"
        _event(r, who, f"Marked deployed — {changed} of {len(r.targets)} target(s) updated to {r.requested_version}"
               + (f". {body.notes}" if body.notes else ""))
        action = "DEPLOY_REQUEST_DEPLOYED"
    else:
        r.status = "failed"
        _event(r, who, "Marked failed — versions were not changed" + (f". {body.notes}" if body.notes else ""))
        action = "DEPLOY_REQUEST_FAILED"
    audit(db, request, action, p.user, entity_type="deploy_request", entity_id=r.id,
          entity_label=f"#{r.id} {r.application_name} → {r.requested_version}", details={"notes": body.notes})
    db.commit()
    return _out(p, r, with_comments=True)
