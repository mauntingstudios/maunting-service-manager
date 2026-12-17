from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from database import get_db
from dependencies import get_current_user
from models import Role, Team, TeamMember, User
from schemas import (
    MePermissionsResponse,
    PermissionCatalogResponse,
    PermissionDefResponse,
)
from services.permission_catalog import GLOBAL_PERMISSIONS, SERVER_PERMISSIONS
from services.permission_service import (
    list_effective_server_permission_keys,
    list_user_effective_global_keys,
)
from services.role_service import effective_user_role_ids

router = APIRouter(prefix="/api/permissions", tags=["permissions"])


@router.get("/catalog", response_model=PermissionCatalogResponse)
def get_catalog(_: User = Depends(get_current_user)) -> PermissionCatalogResponse:
    return PermissionCatalogResponse(
        global_permissions=[
            PermissionDefResponse(key=p.key, group=p.group, label=p.label)
            for p in GLOBAL_PERMISSIONS
        ],
        server_permissions=[
            PermissionDefResponse(key=p.key, group=p.group, label=p.label)
            for p in SERVER_PERMISSIONS
        ],
    )


@router.get("/me", response_model=MePermissionsResponse)
def get_my_permissions(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MePermissionsResponse:
    """Effektive Permissions des aktuell eingeloggten Users.

    Frontend nutzt das, um Buttons/Routen UX-seitig zu verstecken. Backend
    prueft jeden Call zusaetzlich nochmal selbst.
    """
    global_keys = list_user_effective_global_keys(db, user)
    role_ids = effective_user_role_ids(db, user)
    role_names = [
        row[0]
        for row in db.query(Role.name)
        .filter(Role.id.in_(role_ids))
        .order_by(Role.name.asc())
        .all()
    ] if role_ids else []
    server_perms = list_effective_server_permission_keys(db, user)
    has_team_membership = (
        db.query(TeamMember.id)
        .join(Team, Team.id == TeamMember.team_id)
        .filter(TeamMember.user_id == user.id, Team.personal_for_user_id.is_(None))
        .first()
        is not None
    )

    return MePermissionsResponse(
        is_owner=user.is_owner,
        role_id=user.role_id,
        role_name=user.role.name if user.role else None,
        role_ids=role_ids,
        role_names=role_names,
        global_keys=global_keys,
        server_keys=server_perms,
        has_team_membership=has_team_membership,
    )
