from collections import defaultdict
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import audit
from ..db import get_db
from ..deps import Principal, require
from ..models import (
    Application,
    ApplicationVersion,
    Client,
    Domain,
    Environment,
    Server,
    ServiceDependency,
    VersionHistory,
)
from ..schemas import (
    ApplicationIn,
    ApplicationOut,
    DependencyIn,
    DependencyOut,
    DeploymentIn,
    DeploymentOut,
    HistoryOut,
    VersionUpdateIn,
)
from .common import csv_response, get_env, like, scope

router = APIRouter(prefix="/api", tags=["versions"])


def _dep_out(d: ApplicationVersion) -> DeploymentOut:
    o = DeploymentOut.model_validate(d)
    o.updated_by_name = d.updated_by.username if d.updated_by else None
    return o


def _history(db: Session, d: ApplicationVersion, old: str | None, new: str, who: str, notes: str | None,
             source: str = "manual", request_id: int | None = None) -> None:
    db.add(VersionHistory(
        application_version_id=d.id, application_name=d.application.name, component=d.component,
        server_name=d.server.name if d.server else None, environment_name=d.environment.name,
        client_name=d.client.name if d.client else None, image=d.image, github_url=d.github_url,
        old_version=old, new_version=new, changed_by=who, notes=notes, source=source, deployment_request_id=request_id,
    ))


def apply_version(db: Session, d: ApplicationVersion, new: str, who: str, *, user_id: int | None = None,
                  notes: str | None = None, image: str | None = None, github_url: str | None = None,
                  deployed_at: datetime | None = None, source: str = "manual", request_id: int | None = None) -> str:
    """Record a new running version on an instance: the old one becomes previous_version and a history row is kept.
    Used by manual updates and by deployment requests marked as deployed (the only two ways a version changes)."""
    old = d.current_version
    d.previous_version = old
    d.current_version = new
    d.deployed_at = deployed_at or datetime.now(timezone.utc)
    if image is not None:
        d.image = image or None
    if github_url is not None:
        d.github_url = github_url or None
    if user_id is not None:
        d.updated_by_id = user_id
    _history(db, d, old, new, who, notes, source, request_id)
    return old


def _get_dep(db: Session, p: Principal, dep_id: int) -> ApplicationVersion:
    d = db.get(ApplicationVersion, dep_id)
    if not d or not p.can_env(d.environment_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Deployment not found")
    return d


def _check_refs(db: Session, p: Principal, body: DeploymentIn) -> None:
    p.require_env(body.environment_id)
    get_env(db, body.environment_id)
    if not db.get(Application, body.application_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown application")
    if body.server_id is not None:
        srv = db.get(Server, body.server_id)
        if not srv or not p.can_env(srv.environment_id):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown server")
    if body.client_id is not None and not db.get(Client, body.client_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown client")
    if body.domain_id is not None and not db.get(Domain, body.domain_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown domain")


DUPLICATE = "This component is already tracked on that server/environment — update its version instead"


def _check_unique(db: Session, body: DeploymentIn, own_id: int | None = None) -> None:
    """One instance per application/component/server/environment/client. The database key treats an empty server or
    client as always different, so shared (no-client) instances are checked here, with "none" equal to "none"."""
    stmt = select(ApplicationVersion.id).where(
        ApplicationVersion.application_id == body.application_id,
        ApplicationVersion.component == body.component,
        ApplicationVersion.server_id.is_not_distinct_from(body.server_id),
        ApplicationVersion.environment_id == body.environment_id,
        ApplicationVersion.client_id.is_not_distinct_from(body.client_id))
    if own_id is not None:
        stmt = stmt.where(ApplicationVersion.id != own_id)
    if db.scalar(stmt.limit(1)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, DUPLICATE)


def _label(d: ApplicationVersion) -> str:
    who = f" [{d.client.name}]" if d.client else ""
    return f"{d.application.name} / {d.component}{who} @ {d.server.name if d.server else '-'} ({d.environment.name})"


# ---------------------------------------------------------------- applications


@router.get("/applications", response_model=list[ApplicationOut])
def list_applications(db: Session = Depends(get_db), _: Principal = Depends(require("versions.view"))):
    counts = dict(db.execute(
        select(ApplicationVersion.application_id, func.count()).group_by(ApplicationVersion.application_id)).all())
    out = []
    for a in db.scalars(select(Application).order_by(Application.name)):
        o = ApplicationOut.model_validate(a)
        o.deployment_count = counts.get(a.id, 0)
        out.append(o)
    return out


@router.post("/applications", response_model=ApplicationOut, status_code=201)
def create_application(body: ApplicationIn, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require("versions.create"))):
    a = Application(**body.model_dump())
    a.name = a.name.strip()
    db.add(a)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Application already exists")
    audit(db, request, "APPLICATION_CREATED", p.user, entity_type="application", entity_id=a.id, entity_label=a.name)
    db.commit()
    return a


@router.put("/applications/{app_id}", response_model=ApplicationOut)
def update_application(app_id: int, body: ApplicationIn, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require("versions.update"))):
    a = db.get(Application, app_id)
    if not a:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Application not found")
    for k, v in body.model_dump().items():
        setattr(a, k, v)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Application already exists")
    audit(db, request, "APPLICATION_UPDATED", p.user, entity_type="application", entity_id=a.id, entity_label=a.name)
    db.commit()
    return a


@router.delete("/applications/{app_id}", status_code=204)
def delete_application(app_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require("versions.delete"))):
    a = db.get(Application, app_id)
    if not a:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Application not found")
    audit(db, request, "APPLICATION_DELETED", p.user, entity_type="application", entity_id=a.id, entity_label=a.name)
    db.delete(a)
    db.commit()


# ---------------------------------------------------------------- deployments


def _dep_query(p: Principal, q, environment_id, application_id, server_id, client_id=None, service_type=None):
    stmt = (
        scope(select(ApplicationVersion), ApplicationVersion.environment_id, p.env_ids())
        .join(Application, ApplicationVersion.application_id == Application.id)
        .outerjoin(Server, ApplicationVersion.server_id == Server.id)
    )
    if q:
        t = like(q.strip())
        stmt = stmt.where(or_(Application.name.ilike(t), ApplicationVersion.component.ilike(t),
                              ApplicationVersion.current_version.ilike(t), Server.name.ilike(t),
                              ApplicationVersion.image.ilike(t)))
    if environment_id:
        stmt = stmt.where(ApplicationVersion.environment_id == environment_id)
    if application_id:
        stmt = stmt.where(ApplicationVersion.application_id == application_id)
    if server_id:
        stmt = stmt.where(ApplicationVersion.server_id == server_id)
    if client_id:
        stmt = stmt.where(ApplicationVersion.client_id == client_id)
    if service_type:
        stmt = stmt.where(ApplicationVersion.service_type == service_type)
    return stmt.order_by(Application.name, ApplicationVersion.component, Server.name)


@router.get("/deployments", response_model=list[DeploymentOut])
def list_deployments(
    q: str | None = None, environment_id: int | None = None, application_id: int | None = None,
    server_id: int | None = None, client_id: int | None = None, service_type: str | None = None,
    db: Session = Depends(get_db), p: Principal = Depends(require("versions.view")),
):
    return [_dep_out(d) for d in db.scalars(
        _dep_query(p, q, environment_id, application_id, server_id, client_id, service_type)).unique()]


@router.get("/deployments/export")
def export_deployments(
    request: Request, q: str | None = None, environment_id: int | None = None, application_id: int | None = None,
    server_id: int | None = None, db: Session = Depends(get_db), p: Principal = Depends(require("versions.view")),
):
    deps = list(db.scalars(_dep_query(p, q, environment_id, application_id, server_id)).unique())
    audit(db, request, "VERSIONS_EXPORTED", p.user, details={"count": len(deps)})
    db.commit()
    header = ["Application", "Component", "Kind", "Client", "Container", "Server", "Environment", "Current Version",
              "Previous Version", "Image", "GitHub Release", "Deployed", "Updated By", "Notes"]
    rows = [[d.application.name, d.component, d.service_type, d.client.name if d.client else None, d.container_name,
             d.server.name if d.server else None, d.environment.name,
             d.current_version, d.previous_version, d.image, d.github_url, d.deployed_at.isoformat(),
             d.updated_by.username if d.updated_by else None, d.notes] for d in deps]
    return csv_response("versions", header, rows)


@router.post("/deployments", response_model=DeploymentOut, status_code=201)
def create_deployment(body: DeploymentIn, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require("versions.create"))):
    _check_refs(db, p, body)
    _check_unique(db, body)
    data = body.model_dump()
    data["deployed_at"] = data["deployed_at"] or datetime.now(timezone.utc)
    d = ApplicationVersion(**data, updated_by_id=p.user.id)
    db.add(d)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, DUPLICATE)
    db.refresh(d)
    _history(db, d, None, d.current_version, p.user.username, body.notes)
    audit(db, request, "VERSION_CREATED", p.user, entity_type="deployment", entity_id=d.id, entity_label=_label(d),
          details={"version": d.current_version})
    db.commit()
    return _dep_out(d)


@router.put("/deployments/{dep_id}", response_model=DeploymentOut)
def edit_deployment(dep_id: int, body: DeploymentIn, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require("versions.update"))):
    """Edit the tracking record itself (component, server, env, notes). Version changes go through /version."""
    d = _get_dep(db, p, dep_id)
    _check_refs(db, p, body)
    key = ("application_id", "component", "server_id", "environment_id", "client_id")
    if any(getattr(d, k) != getattr(body, k) for k in key):
        _check_unique(db, body, d.id)
    old_version = d.current_version
    d.application_id = body.application_id
    d.component = body.component
    d.server_id = body.server_id
    d.environment_id = body.environment_id
    d.image = body.image
    d.notes = body.notes
    d.service_type = body.service_type
    d.port = body.port
    d.protocol = body.protocol
    d.health_url = body.health_url
    d.client_id = body.client_id
    d.container_name = body.container_name
    d.domain_id = body.domain_id
    if "github_url" in body.model_fields_set:  # not sent = keep the link a deployment recorded; "" clears it
        d.github_url = body.github_url
    d.updated_by_id = p.user.id
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Another record already tracks this component there")
    db.refresh(d)
    if body.current_version != old_version:
        apply_version(db, d, body.current_version, p.user.username, notes=body.notes, deployed_at=body.deployed_at)
    audit(db, request, "VERSION_UPDATED", p.user, entity_type="deployment", entity_id=d.id, entity_label=_label(d),
          details={"from": old_version, "to": d.current_version})
    db.commit()
    return _dep_out(d)


@router.post("/deployments/{dep_id}/version", response_model=DeploymentOut)
def update_version(dep_id: int, body: VersionUpdateIn, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require("versions.update"))):
    d = _get_dep(db, p, dep_id)
    new = body.new_version.strip()
    if new == d.current_version:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That is already the current version")
    if body.notes:
        d.notes = body.notes
    old = apply_version(db, d, new, p.user.username, user_id=p.user.id, notes=body.notes, image=body.image,
                        github_url=body.github_url or "", deployed_at=body.deployed_at)  # no link = clear the old one
    audit(db, request, "VERSION_UPDATED", p.user, entity_type="deployment", entity_id=d.id, entity_label=_label(d),
          details={"from": old, "to": new})
    db.commit()
    db.refresh(d)
    return _dep_out(d)


@router.post("/deployments/{dep_id}/rollback", response_model=DeploymentOut)
def rollback_version(dep_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require("versions.update"))):
    d = _get_dep(db, p, dep_id)
    if not d.previous_version:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No previous version recorded")
    # The image and GitHub link belong to the release being rolled back: bring back the ones recorded when the
    # previous version was last installed. No link recorded → none. History from before 3.0.0 has no image → keep it.
    last = db.scalar(select(VersionHistory).where(
        VersionHistory.application_version_id == d.id, VersionHistory.new_version == d.previous_version,
    ).order_by(VersionHistory.changed_at.desc(), VersionHistory.id.desc()).limit(1))
    d.github_url = last.github_url if last else None
    if last and last.image:
        d.image = last.image
    return update_version(dep_id, VersionUpdateIn(new_version=d.previous_version, notes="Rollback",
                                                  github_url=d.github_url), request, db, p)


@router.delete("/deployments/{dep_id}", status_code=204)
def delete_deployment(dep_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require("versions.delete"))):
    d = _get_dep(db, p, dep_id)
    audit(db, request, "VERSION_DELETED", p.user, entity_type="deployment", entity_id=d.id, entity_label=_label(d),
          details={"version": d.current_version})
    db.delete(d)
    db.commit()


# ---------------------------------------------------------------- service dependencies


@router.get("/service-dependencies", response_model=list[DependencyOut])
def list_dependencies(
    client_id: int | None = None, db: Session = Depends(get_db), p: Principal = Depends(require("versions.view"))
):
    stmt = select(ServiceDependency)
    if client_id:
        ids = select(ApplicationVersion.id).where(ApplicationVersion.client_id == client_id)
        stmt = stmt.where(or_(ServiceDependency.from_service_id.in_(ids), ServiceDependency.to_service_id.in_(ids)))
    return list(db.scalars(stmt))


@router.post("/service-dependencies", response_model=DependencyOut, status_code=201)
def create_dependency(body: DependencyIn, request: Request, db: Session = Depends(get_db),
                      p: Principal = Depends(require("versions.update"))):
    if body.from_service_id == body.to_service_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A service cannot depend on itself")
    a, b = _get_dep(db, p, body.from_service_id), _get_dep(db, p, body.to_service_id)
    dep = ServiceDependency(**body.model_dump())
    db.add(dep)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "This connection already exists")
    audit(db, request, "DEPENDENCY_CREATED", p.user, entity_type="dependency", entity_id=dep.id,
          entity_label=f"{_label(a)} → {_label(b)}")
    db.commit()
    return dep


@router.delete("/service-dependencies/{dep_id}", status_code=204)
def delete_dependency(dep_id: int, request: Request, db: Session = Depends(get_db),
                      p: Principal = Depends(require("versions.update"))):
    dep = db.get(ServiceDependency, dep_id)
    if not dep:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connection not found")
    audit(db, request, "DEPENDENCY_DELETED", p.user, entity_type="dependency", entity_id=dep.id)
    db.delete(dep)
    db.commit()


# ---------------------------------------------------------------- history & matrix


@router.get("/version-history", response_model=list[HistoryOut])
def version_history(
    deployment_id: int | None = None, q: str | None = None, limit: int = 200,
    db: Session = Depends(get_db), p: Principal = Depends(require("versions.view")),
):
    stmt = select(VersionHistory).order_by(VersionHistory.changed_at.desc(), VersionHistory.id.desc()).limit(min(limit, 1000))
    env_ids = p.env_ids()
    if env_ids is not None:
        names = list(db.scalars(select(Environment.name).where(Environment.id.in_(env_ids or {-1}))))
        stmt = stmt.where(VersionHistory.environment_name.in_(names or ["-"]))
    if deployment_id:
        stmt = stmt.where(VersionHistory.application_version_id == deployment_id)
    if q:
        t = like(q.strip())
        stmt = stmt.where(or_(VersionHistory.application_name.ilike(t), VersionHistory.component.ilike(t),
                              VersionHistory.server_name.ilike(t), VersionHistory.new_version.ilike(t)))
    return list(db.scalars(stmt))


def _vkey(v: str):
    """Loose semantic-version sort key: v3.33.10 > v3.33.9."""
    parts = []
    for chunk in v.lstrip("vV").replace("-", ".").split("."):
        parts.append((0, int(chunk), "") if chunk.isdigit() else (1, 0, chunk))
    return parts


@router.get("/version-matrix")
def version_matrix(db: Session = Depends(get_db), p: Principal = Depends(require("versions.view"))):
    env_ids = p.env_ids()
    envs = list(db.scalars(scope(select(Environment), Environment.id, env_ids).order_by(Environment.sort_order)))
    deps = db.scalars(scope(select(ApplicationVersion), ApplicationVersion.environment_id, env_ids)).unique()

    grid: dict[tuple[str, str], dict[int, dict[str, list[str]]]] = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for d in deps:
        grid[(d.application.name, d.component)][d.environment_id][d.current_version].append(d.server.name if d.server else "-")

    rows = []
    for (app, comp), cells in sorted(grid.items()):
        all_versions = {v for c in cells.values() for v in c}
        latest = max(all_versions, key=_vkey) if all_versions else None
        rows.append({
            "application": app,
            "component": comp,
            "latest": latest,
            "cells": {
                str(env_id): [
                    {"version": v, "servers": sorted(srvs), "outdated": v != latest}
                    for v, srvs in sorted(c.items(), key=lambda kv: _vkey(kv[0]), reverse=True)
                ]
                for env_id, c in cells.items()
            },
            "drift": len(all_versions) > 1,
        })
    return {"environments": [{"id": e.id, "name": e.name, "color": e.color} for e in envs], "rows": rows}
