"""Zentrale Domain-Verwaltung: Liste, Anlegen, Verifizieren, Loeschen, Zuordnungen.

Rechte: globale Permission ``domains.manage``; bei aktivem Pass regelt die
Pass-Stufe die Anzahl, bei ausgeschaltetem Pass das Rollen-Kontingent
(``RoleDomainQuota``). Inhaber bleibt unbegrenzt.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from database import get_db
from dependencies import get_current_user, require_global, verify_csrf
from models import AiProject, DomainAssignment, Server, User
from schemas.domains import DomainAssignmentCreateRequest, DomainCreateRequest
from services import (
    audit_service,
    domain_quota_service,
    domain_service,
    monitoring_quota_service,
    status_page_service,
)
from services.panel_settings_service import (
    monitoring_customer_enabled,
    monitoring_operator_enabled,
    passes_enabled,
)
from services.permission_service import has_global_permission

router = APIRouter(prefix="/api/domains", tags=["domains"])


def _assignment_for_domain(
    db: Session, domain_id: int, assignment_id: int
) -> DomainAssignment:
    assignment = db.get(DomainAssignment, assignment_id)
    if assignment is None or assignment.domain_id != domain_id:
        raise HTTPException(status_code=404, detail="Zuordnung nicht gefunden")
    return assignment


@router.get("/quota")
def get_domain_quota(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Effektives Domain-Kontingent des Kontos samt Schalterstellung."""
    return {
        "passes_enabled": passes_enabled(db=db),
        "can_manage": has_global_permission(db, user, "domains.manage"),
        "used_domains": domain_quota_service.count_user_domains(db, user.id),
        "quota": domain_quota_service.resolve(db, user).as_dict(),
    }


@router.get("")
def list_domains(
    db: Session = Depends(get_db),
    user: User = Depends(require_global("domains.manage")),
) -> list[dict]:
    rows = domain_service.list_user_domains(db, user)
    return [domain_service.domain_to_dict(row) for row in rows]


@router.get("/targets")
def list_domain_targets(
    db: Session = Depends(get_db),
    user: User = Depends(require_global("domains.manage")),
) -> dict:
    """Auswahllisten fuer Server, KI-Projekte und Statusseiten im Profil-Tab."""
    from services import ai_project_service, permission_service

    servers: list[dict] = []
    for srv in db.query(Server).order_by(Server.name.asc(), Server.id.asc()).all():
        if not (
            permission_service.has_server_permission(db, user, srv.id, "server.config.write")
            or permission_service.has_server_permission(db, user, srv.id, "server.files.write")
        ):
            continue
        servers.append({
            "id": srv.id,
            "name": srv.name,
            "game_type": srv.game_type,
            "public_hostname": srv.public_hostname,
        })

    projects = [
        {"id": p.id, "name": p.name}
        for p in db.query(AiProject)
        .filter(AiProject.archived.is_(False))
        .order_by(AiProject.name.asc())
        .all()
        if ai_project_service._can_access_project(db, user, p)
    ]

    status_pages: list[dict] = []
    if (
        monitoring_customer_enabled(db=db)
        and has_global_permission(db, user, "monitoring.status_page.manage")
    ):
        page = status_page_service.ensure_customer_page(db, user)
        db.flush()
        status_pages.append({
            "id": page.id,
            "scope": "customer",
            "label": page.title or page.slug or f"Statusseite #{page.id}",
            "custom_domain_enabled": bool(
                monitoring_quota_service.resolve(db, user).monitoring_custom_domain_enabled
            ),
        })
    if (
        monitoring_operator_enabled(db=db)
        and has_global_permission(db, user, "monitoring.operator.manage")
    ):
        page = status_page_service.ensure_operator_page(db)
        db.flush()
        status_pages.append({
            "id": page.id,
            "scope": "operator",
            "label": page.title or "Betreiber-Statusseite",
            "custom_domain_enabled": True,
        })
    if status_pages:
        # ensure_customer_page/ensure_operator_page legen Seiten an und flushen
        # nur; ohne Commit wuerde der Request-Abschluss die Seite verwerfen und
        # eine tote ID an die Auswahl zurueckgeben.
        db.commit()
    return {"servers": servers, "ai_projects": projects, "status_pages": status_pages}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_domain(
    req: DomainCreateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("domains.manage")),
    __: None = Depends(verify_csrf),
) -> dict:
    row = domain_service.create_user_domain(db, user, req.domain)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="domains.create",
        target_type="user_domain",
        target_id=row.id,
        details={"domain": row.domain},
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return domain_service.domain_to_dict(row)


@router.post("/{domain_id}/verify")
def verify_domain(
    domain_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("domains.manage")),
    __: None = Depends(verify_csrf),
) -> dict:
    row = domain_service.get_owned_domain(db, user, domain_id)
    result = domain_service.verify_user_domain(db, row)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="domains.verify",
        target_type="user_domain",
        target_id=row.id,
        details={"domain": row.domain, "verified": bool(result.get("verified"))},
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return result


@router.delete("/{domain_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_domain(
    domain_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("domains.manage")),
    __: None = Depends(verify_csrf),
) -> Response:
    row = domain_service.get_owned_domain(db, user, domain_id)
    domain_name = row.domain
    domain_service.delete_user_domain(db, row)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="domains.delete",
        target_type="user_domain",
        target_id=domain_id,
        details={"domain": domain_name},
        commit=False,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{domain_id}/assignments", status_code=status.HTTP_201_CREATED)
def create_domain_assignment(
    domain_id: int,
    req: DomainAssignmentCreateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("domains.manage")),
    __: None = Depends(verify_csrf),
) -> dict:
    row = domain_service.get_owned_domain(db, user, domain_id)
    assignment = domain_service.create_or_update_assignment(
        db,
        user,
        row,
        purpose=req.purpose,
        target_type=req.target_type,
        target_id=req.target_id,
        hostname=req.hostname,
        label=req.label,
        provider_zone_id=req.provider_zone_id,
    )
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="domains.assignment.create",
        target_type="domain_assignment",
        target_id=assignment.id,
        details={
            "domain": row.domain,
            "purpose": assignment.purpose,
            "hostname": assignment.hostname,
            "target_type": assignment.target_type,
            "target_id": assignment.target_id,
        },
        commit=False,
    )
    db.commit()
    db.refresh(assignment)
    return domain_service.assignment_to_dict(assignment)


@router.post("/{domain_id}/assignments/{assignment_id}/verify")
def verify_domain_assignment(
    domain_id: int,
    assignment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("domains.manage")),
    __: None = Depends(verify_csrf),
) -> dict:
    row = domain_service.get_owned_domain(db, user, domain_id)
    assignment = _assignment_for_domain(db, row.id, assignment_id)
    # Rechte gegen das Ziel nicht nur beim Anlegen, sondern auch bei der
    # (erneuten) Verifikation pruefen: entzogene Server-/Projekt-/Statusrechte
    # duerfen kein Routing mehr aktivieren.
    domain_service._authorize_target(
        db,
        user,
        purpose=assignment.purpose,
        target_type=assignment.target_type,
        target_id=assignment.target_id,
    )
    result = domain_service.verify_assignment(db, assignment)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="domains.assignment.verify",
        target_type="domain_assignment",
        target_id=assignment.id,
        details={
            "hostname": assignment.hostname,
            "purpose": assignment.purpose,
            "state": assignment.state,
            "verified": bool(result.get("verified")),
        },
        commit=False,
    )
    db.commit()
    db.refresh(assignment)
    return result


@router.delete(
    "/{domain_id}/assignments/{assignment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_domain_assignment(
    domain_id: int,
    assignment_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("domains.manage")),
    __: None = Depends(verify_csrf),
) -> Response:
    row = domain_service.get_owned_domain(db, user, domain_id)
    assignment = _assignment_for_domain(db, row.id, assignment_id)
    hostname = assignment.hostname
    domain_service.delete_assignment(db, assignment)
    audit_service.record_privileged_action(
        db,
        user_id=user.id,
        action="domains.assignment.delete",
        target_type="domain_assignment",
        target_id=assignment_id,
        details={"hostname": hostname},
        commit=False,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
