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
from models import DomainAssignment, User
from schemas.domains import DomainAssignmentCreateRequest, DomainCreateRequest
from services import audit_service, domain_quota_service, domain_service
from services.panel_settings_service import passes_enabled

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
