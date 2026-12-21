"""Release groups (version consistency), deployment groups and deployment requests.

The portal records and approves deployments; it does not run them. The flow is:
request → review (approve / reject / send back) → someone deploys outside the portal → marks it deployed or failed.
"Deployed" writes the new version on every target with a version-history row (source = deployment).

Users limited to some environments see a group only when its environment is one of theirs (or it has none), and
only its members on their servers; they edit only groups of their own environments.
"""
import re
from urllib.parse import unquote
from collections import Counter, defaultdict
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session

from .. import deploy_mail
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
    DeployPlaceOut,
    DeployRequestIn,
    DeployRequestOut,
    DeployResultIn,
    DeployTargetOut,
    GroupMemberOut,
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


def _get_group(db: Session, p: Principal, group_id: int) -> TargetGroup:
    g = db.get(TargetGroup, group_id)
    if not g or not (g.environment_id is None or p.can_env(g.environment_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Group not found")
    return g


def _member_visible(p: Principal, m: TargetGroupMember) -> bool:
    return m.server is None or p.can_env(m.server.environment_id)


def _group_out(p: Principal, g: TargetGroup) -> TargetGroupOut:
    out = TargetGroupOut.model_validate(g)
    out.members = [GroupMemberOut.model_validate(m) for m in g.members if _member_visible(p, m)]
    return out


def _require_group_env(p: Principal, environment_id: int | None) -> None:
    """A restricted user may only save groups of their own environments; a group with no environment covers all."""
    if environment_id is None and p.env_ids() is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only users with access to all environments can edit "
                                                       "groups that have no environment")
    p.require_env(environment_id)


def _check_name(db: Session, kind: str, name: str, own_id: int | None = None) -> None:
    other = db.scalar(select(TargetGroup.id).where(TargetGroup.kind == kind, TargetGroup.name == name))
    if other is not None and other != own_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "A group with this name already exists")


def _set_members(db: Session, p: Principal, g: TargetGroup, body: TargetGroupIn) -> None:
    for m in body.members:
        if m.server_id is not None:
            srv = db.get(Server, m.server_id)
            if not srv or not p.can_env(srv.environment_id):
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown server")
        if m.client_id is not None and not db.get(Client, m.client_id):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown client")
    # members on servers this user cannot see were not shown to them: keep them
    kept = [(m.server_id, m.client_id, m.label) for m in g.members if not _member_visible(p, m)]
    g.members.clear()
    db.flush()  # free the unique (group, server, client) slots before re-adding
    for i, (server_id, client_id, label) in enumerate([*((m.server_id, m.client_id, m.label) for m in body.members),
                                                         *kept]):
        g.members.append(TargetGroupMember(server_id=server_id, client_id=client_id, label=label, sort_order=i))


@router.get("/groups", response_model=list[TargetGroupOut])
def list_groups(kind: str, db: Session = Depends(get_db), p: Principal = Depends(_user)):
    if kind not in (RELEASE, DEPLOYMENT):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "kind must be release or deployment")
    _need_any(p, *_group_view_perms(kind))
    stmt = select(TargetGroup).where(TargetGroup.kind == kind).order_by(TargetGroup.name)
    env_ids = p.env_ids()
    if env_ids is not None:
        stmt = stmt.where(or_(TargetGroup.environment_id.is_(None), TargetGroup.environment_id.in_(env_ids or {-1})))
    return [_group_out(p, g) for g in db.scalars(stmt).unique()]


@router.post("/groups", response_model=TargetGroupOut, status_code=201)
def create_group(body: TargetGroupIn, request: Request, db: Session = Depends(get_db), p: Principal = Depends(_user)):
    _need_any(p, _group_edit_perm(body.kind))
    _require_group_env(p, body.environment_id)
    if body.environment_id is not None:
        get_env(db, body.environment_id)
    _check_name(db, body.kind, body.name.strip())
    g = TargetGroup(kind=body.kind, name=body.name.strip(), description=body.description, color=body.color,
                    environment_id=body.environment_id)
    db.add(g)
    _set_members(db, p, g, body)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A group with this name already exists")
    audit(db, request, "GROUP_CREATED", p.user, entity_type=f"{g.kind}_group", entity_id=g.id, entity_label=g.name,
          details={"members": len(g.members)})
    db.commit()
    db.refresh(g)
    return _group_out(p, g)


@router.put("/groups/{group_id}", response_model=TargetGroupOut)
def update_group(group_id: int, body: TargetGroupIn, request: Request, db: Session = Depends(get_db),
                 p: Principal = Depends(_user)):
    g = _get_group(db, p, group_id)
    _need_any(p, _group_edit_perm(g.kind))
    if body.kind != g.kind:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A group's kind cannot change")
    _require_group_env(p, g.environment_id)
    _require_group_env(p, body.environment_id)
    if body.environment_id is not None:
        get_env(db, body.environment_id)
    _check_name(db, g.kind, body.name.strip(), g.id)
    g.name, g.description, g.color, g.environment_id = body.name.strip(), body.description, body.color, body.environment_id
    _set_members(db, p, g, body)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A group with this name already exists")
    audit(db, request, "GROUP_UPDATED", p.user, entity_type=f"{g.kind}_group", entity_id=g.id, entity_label=g.name,
          details={"members": len(g.members)})
    db.commit()
    db.refresh(g)
    return _group_out(p, g)


@router.delete("/groups/{group_id}", status_code=204)
def delete_group(group_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(_user)):
    g = _get_group(db, p, group_id)
    _need_any(p, _group_edit_perm(g.kind))
    _require_group_env(p, g.environment_id)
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
    g = _get_group(db, p, group_id)
    _need_any(p, *_group_view_perms(g.kind))
    per_member: list[tuple[TargetGroupMember, dict[tuple[str, str], set[str]]]] = []
    columns: set[tuple[str, str]] = set()
    for m in (m for m in g.members if _member_visible(p, m)):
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
    # view-only roles may read the conversation; the requester, reviewers and deployers take part in it
    acts = ["comment"] if mine or reviewer or p.can("deployments.deploy") else []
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
        form=r.form or "inventory", server_id=r.server_id, server_name=r.server.name if r.server else None,
        place_label=r.place_label, deploy_date=r.deploy_date, window_start=r.window_start, window_end=r.window_end,
        anytime=bool(r.anytime), requester_email=r.requester_email,
        actions=_actions(p, r),
        comments=[DeployCommentOut.model_validate(c) for c in r.comments] if with_comments else None,
        email_status=r.email_status, email_error=r.email_error,
        **(_email_out(r) if with_comments else {}),
    )


def _email_out(r: DeploymentRequest) -> dict:
    """Who is on the request's email thread (detail view only)."""
    db = object_session(r)
    cfg = deploy_mail.load(db)
    to, cc = deploy_mail.recipients(db, r, cfg)
    return {"email_subject": r.email_subject or deploy_mail.subject_for(r, cfg), "email_to": to, "email_cc": cc}


def _event(r: DeploymentRequest, who: str, body: str, kind: str = "event") -> DeploymentComment:
    c = DeploymentComment(author=who, kind=kind, body=body, source="portal")
    r.comments.append(c)
    return c


def _mail(db: Session, r: DeploymentRequest, c: DeploymentComment | None = None) -> None:
    """After the change is committed: mail it into the request's thread (3.1.0). A mail failure never undoes the
    change; it is stored on the request (email_status / email_error) and shown in the UI."""
    if c is None:
        deploy_mail.send_request(db, r)
    else:
        deploy_mail.send_update(db, r, c)
    db.commit()


_VERSION_LIKE = re.compile(r"^[vV]?\d")


def _retag(image: str | None, tag: str) -> str:
    """Put a request's image tag on one target's image: "harbor/tagid/api:4.26.0" + "4.27.0" → "harbor/tagid/api:4.27.0".
    A digest (@sha256:…) is replaced by the tag; a registry port ("harbor:5000/…") is not a tag. A value with "/", ":"
    or "@" is a full image reference and is used as given; so is the tag when the target has no image, or when its
    image is itself a bare tag ("4.26.0")."""
    if not image or any(ch in tag for ch in "/:@"):
        return tag
    name = image.split("@", 1)[0]
    if "/" not in name and ":" not in name and _VERSION_LIKE.match(name):
        return tag
    if name.rfind(":") > name.rfind("/"):
        name = name[:name.rfind(":")]
    return f"{name}:{tag}"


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
        g = _get_group(db, p, body.deployment_group_id)
        member_conds = [c for c in (_member_filter(m) for m in g.members) if c]
        if not member_conds:
            return []
        stmt = stmt.where(or_(*[and_(*c) for c in member_conds]))
    return list(db.scalars(stmt.order_by(ApplicationVersion.id)).unique())


# github.com/<org>/<repo>/releases/tag/<tag> or …/tree/<branch>
_GITHUB = re.compile(r"^https?://(?:www\.)?github\.com/[^/]+/([^/?#]+)(?:/(?:releases/tag|tree)/([^?#]+))?", re.I)


def github_parts(url: str) -> tuple[str | None, str | None]:
    """(repository, tag or branch) from a GitHub link; (None, None) when it is not one."""
    m = _GITHUB.match(url or "")
    if not m:
        return None, None
    repo = m.group(1).removesuffix(".git")
    ref_ = unquote(m.group(2)).rstrip("/") if m.group(2) else None
    return repo[:128], (ref_[:64] if ref_ else None)


def place_name(client_name: str | None, server: Server) -> str:
    ip = server.primary_ip
    return (f"{client_name} / " if client_name else "") + server.name + (f" ({ip})" if ip else "")


def _apply_simple(db: Session, p: Principal, r: DeploymentRequest, body: DeployRequestIn) -> None:
    """The developers' form: where (client / server), when, which GitHub release, notes. No tracked targets."""
    client = None
    if body.client_id is not None:
        client = db.get(Client, body.client_id)
        if not client:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown client")
    if body.server_id:
        srv = db.get(Server, body.server_id)
        if not srv or not p.can_env(srv.environment_id):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown server")
        env_id, label = srv.environment_id, place_name(client.name if client else None, srv)
    else:
        srv, env_id, label = None, body.environment_id, body.place_label
        p.require_env(env_id)
        get_env(db, env_id)
    repo, ref_ = github_parts(body.github_release_url or "")
    r.form = "simple"
    r.application_id, r.application_name = None, repo or "GitHub release"
    r.component, r.client_id, r.server_id, r.environment_id = None, client.id if client else None, \
        srv.id if srv else None, env_id
    r.place_label = (label or "")[:255]
    r.release_group_id = r.deployment_group_id = None
    r.current_version, r.requested_version = None, body.requested_version or ref_ or "see GitHub link"
    r.github_release_url, r.image_tag, r.notes = body.github_release_url, None, body.notes
    r.deploy_date, r.window_start, r.window_end, r.anytime = body.deploy_date, body.window_start, body.window_end, \
        body.anytime
    r.requester_email = str(body.requester_email) if body.requester_email else (p.user.email or None)
    r.targets = []


def when_text(r: DeploymentRequest) -> str:
    """"23 Dec 2026, anytime" / "23 Dec 2026, 21:00–23:00" / "" for inventory requests."""
    if not r.deploy_date:
        return ""
    day = r.deploy_date.strftime("%d %b %Y")
    if r.anytime or not r.window_start:
        return f"{day}, anytime"
    return f"{day}, {r.window_start:%H:%M}" + (f"–{r.window_end:%H:%M}" if r.window_end else "")


def _summary(r: DeploymentRequest) -> str:
    """One line for the activity list."""
    if r.form == "simple":
        return f"{r.application_name} {r.requested_version} on {r.place_label} — {when_text(r)}"
    return f"{r.application_name}{' / ' + r.component if r.component else ''} {r.requested_version} " \
           f"on {len(r.targets)} target(s)"


def _apply_body(db: Session, p: Principal, r: DeploymentRequest, body: DeployRequestIn) -> None:
    if body.form == "simple":
        return _apply_simple(db, p, r, body)
    p.require_env(body.environment_id)
    get_env(db, body.environment_id)
    app_ = db.get(Application, body.application_id)
    if not app_:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown application")
    if body.client_id is not None and not db.get(Client, body.client_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown client")
    for gid, kind in ((body.release_group_id, RELEASE), (body.deployment_group_id, DEPLOYMENT)):
        if gid is not None and _get_group(db, p, gid).kind != kind:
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
    r.form, r.server_id, r.place_label = "inventory", None, None
    r.deploy_date = r.window_start = r.window_end = r.requester_email = None
    r.anytime = False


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


@router.get("/deploy-requests/places", response_model=list[DeployPlaceOut])
def list_places(db: Session = Depends(get_db), p: Principal = Depends(_user)):
    """Choices for the simple form's Client / Server field, from the client architecture: every client with each of
    its servers, then servers without a client. Only environments the user may see."""
    _need_any(p, "deployments.request", "deployments.review", "deployments.deploy")
    servers = db.scalars(scope(select(Server), Server.environment_id, p.env_ids())
                         .where(Server.status != "Decommissioned").order_by(Server.name)).unique().all()
    out: list[DeployPlaceOut] = []
    alone: list[DeployPlaceOut] = []
    for s in servers:
        row = {"server_id": s.id, "server_name": s.name, "ip": s.primary_ip, "environment": s.environment}
        links = sorted(s.client_links, key=lambda link: link.client.name.lower())
        for link in links:
            out.append(DeployPlaceOut(client_id=link.client_id, client_name=link.client.name, **row))
        if not links:
            alone.append(DeployPlaceOut(client_id=None, client_name=None, **row))
    out.sort(key=lambda x: (x.client_name or "").lower())
    return out + alone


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
    _event(r, p.user.username, f"Requested {_summary(r)}")
    db.flush()
    audit(db, request, "DEPLOY_REQUEST_CREATED", p.user, entity_type="deploy_request", entity_id=r.id,
          entity_label=f"#{r.id} {r.application_name} → {r.requested_version}")
    db.commit()
    _mail(db, r)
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
        c = _event(r, p.user.username, "Updated and sent for review again")
    else:
        c = _event(r, p.user.username, "Edited the request")
    c.body += f" — now {_summary(r)}"
    audit(db, request, "DEPLOY_REQUEST_UPDATED", p.user, entity_type="deploy_request", entity_id=r.id,
          entity_label=f"#{r.id} {r.application_name} → {r.requested_version}")
    db.commit()
    _mail(db, r, c)
    return _out(p, r, with_comments=True)


@router.post("/deploy-requests/{req_id}/comments", response_model=DeployRequestOut)
def add_comment(req_id: int, body: CommentIn, db: Session = Depends(get_db), p: Principal = Depends(_user)):
    r = _get_req(db, p, req_id)
    if "comment" not in _actions(p, r):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the requester, reviewers and deployers can comment on this request")
    c = _event(r, p.user.username, body.body.strip(), kind="comment")
    c.author_email = p.user.email
    r.updated_at = datetime.now(timezone.utc)
    db.commit()
    _mail(db, r, c)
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
    c = _event(r, p.user.username, text + (f": {body.comment.strip()}" if body.comment and body.comment.strip() else ""))
    audit(db, request, action, p.user, entity_type="deploy_request", entity_id=r.id,
          entity_label=f"#{r.id} {r.application_name} → {r.requested_version}")
    db.commit()
    _mail(db, r, c)
    return _out(p, r, with_comments=True)


@router.post("/deploy-requests/{req_id}/cancel", response_model=DeployRequestOut)
def cancel_request(req_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(_user)):
    r = _get_req(db, p, req_id)
    if "cancel" not in _actions(p, r):
        raise HTTPException(status.HTTP_409_CONFLICT, "This request cannot be cancelled")
    r.status = "cancelled"
    c = _event(r, p.user.username, "Cancelled")
    audit(db, request, "DEPLOY_REQUEST_CANCELLED", p.user, entity_type="deploy_request", entity_id=r.id,
          entity_label=f"#{r.id} {r.application_name} → {r.requested_version}")
    db.commit()
    _mail(db, r, c)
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
                              notes=body.notes or f"Deployment request #{r.id}",
                              image=_retag(d.image, r.image_tag) if r.image_tag else None,
                              github_url=r.github_release_url, source="deployment", request_id=r.id)
                changed += 1
        r.status = "deployed"
        done = f"{changed} of {len(r.targets)} target(s) updated to {r.requested_version}" if r.targets \
            else f"{r.application_name} {r.requested_version} on {r.place_label or 'the server'}"
        c = _event(r, who, f"Marked deployed — {done}" + (f". {body.notes}" if body.notes else ""))
        action = "DEPLOY_REQUEST_DEPLOYED"
    else:
        r.status = "failed"
        c = _event(r, who, "Marked failed — versions were not changed" + (f". {body.notes}" if body.notes else ""))
        action = "DEPLOY_REQUEST_FAILED"
    audit(db, request, action, p.user, entity_type="deploy_request", entity_id=r.id,
          entity_label=f"#{r.id} {r.application_name} → {r.requested_version}", details={"notes": body.notes})
    db.commit()
    _mail(db, r, c)
    return _out(p, r, with_comments=True)


@router.post("/deploy-requests/{req_id}/resend-email", response_model=DeployRequestOut)
def resend_email(req_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(_user)):
    """Send the full request into its email thread again (or for the first time, after a mail failure)."""
    r = _get_req(db, p, req_id)
    if "comment" not in _actions(p, r):  # the requester, reviewers and deployers
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the requester, reviewers and deployers can resend the email")
    err = deploy_mail.send_request(db, r, resend=bool(r.email_message_id))
    audit(db, request, "DEPLOY_REQUEST_EMAIL_SENT", p.user, entity_type="deploy_request", entity_id=r.id,
          entity_label=f"#{r.id} {r.application_name} → {r.requested_version}", details={"error": err})
    db.commit()
    if err:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, err)
    return _out(p, r, with_comments=True)
