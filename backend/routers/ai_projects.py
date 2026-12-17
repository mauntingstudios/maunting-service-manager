"""API-Routen fuer universelle Singra KI-Projekte (Wissen, Dateien, Coding-Sandbox & Git)."""

from __future__ import annotations

from datetime import datetime
import logging
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import get_db
from dependencies import require_global, verify_csrf
from models import User
from services import (
    ai_project_publish,
    ai_project_quota_service,
    ai_project_service,
    ai_project_wiki_service,
    permission_service,
)
from services.ai_project_publish import AiProjectPublishGuardError
from services.ai_project_quota_service import AiProjectQuotaError
from services.ai_project_service import AiProjectError

router = APIRouter(prefix="/api/ai/projects", tags=["ai-projects"])
logger = logging.getLogger(__name__)


class AiProjectCreatePayload(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    system_prompt: str | None = Field(default=None, max_length=12000)
    icon: str = Field(default="folder-code", max_length=48)
    color: str = Field(default="emerald", max_length=32)
    project_kind: str = Field(default="coding", pattern="^(coding|docs|general)$")
    team_id: int | None = None
    sandbox_mode: str = Field(default="server", pattern="^(server|local|none)$")
    sandbox_enabled: bool | None = None
    local_path: str | None = Field(default=None, max_length=1024)
    local_directory: str | None = Field(default=None, max_length=1024)
    git_provider: str | None = Field(default=None, pattern="^(github|gitlab)$")
    git_repo_url: str | None = Field(default=None, max_length=1024)
    git_branch: str | None = Field(default="main", max_length=120)
    git_token: str | None = Field(default=None, max_length=512)


class AiProjectUpdatePayload(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    system_prompt: str | None = Field(default=None, max_length=12000)
    icon: str | None = Field(default=None, max_length=48)
    color: str | None = Field(default=None, max_length=32)
    project_kind: str | None = Field(default=None, pattern="^(coding|docs|general)$")
    pinned: bool | None = None
    team_id: int | None = None
    clear_team: bool | None = None
    sandbox_mode: str | None = Field(default=None, pattern="^(server|local|none)$")
    sandbox_enabled: bool | None = None
    local_path: str | None = Field(default=None, max_length=1024)
    local_directory: str | None = Field(default=None, max_length=1024)
    git_provider: str | None = Field(default=None, pattern="^(github|gitlab)$")
    git_repo_url: str | None = Field(default=None, max_length=1024)
    git_branch: str | None = Field(default=None, max_length=120)
    git_token: str | None = Field(default=None, max_length=512)
    clear_git_token: bool | None = None


class AiProjectResponse(BaseModel):
    id: str
    user_id: int
    owner_user_id: int | None = None
    team_id: int | None = None
    name: str
    description: str | None = None
    system_prompt: str | None = None
    icon: str
    color: str
    project_kind: str = "coding"
    pinned: bool
    sandbox_mode: str
    sandbox_enabled: bool = True
    sandbox_path: str | None = None
    local_path: str | None = None
    local_directory: str | None = None
    git_provider: str | None = None
    git_repo_url: str | None = None
    git_branch: str | None = None
    git_token_configured: bool = False
    file_count: int = 0
    wiki_enabled: bool = False
    wiki_auto_update: bool = False
    wiki_path: str = ".singra/wiki"
    wiki_status: str = "idle"
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class AiProjectFileWritePayload(BaseModel):
    path: str = Field(min_length=1, max_length=240)
    content: str = Field(default="")
    mime_type: str = Field(default="text/plain", max_length=80)


class AiProjectFileResponse(BaseModel):
    id: str
    project_id: str
    path: str
    content: str
    mime_type: str
    size_bytes: int
    updated_at: datetime
    diff: dict[str, object] | None = None

    model_config = {"from_attributes": True}


class AiProjectEnvironmentSwitchPayload(BaseModel):
    environment: str = Field(default="dev", pattern="^(dev|production|prod)$")


class AiProjectPublishPayload(BaseModel):
    node_id: str | None = None
    release_notes: str | None = Field(default=None, max_length=500)
    mode: str | None = Field(default=None, max_length=32)
    domain: str | None = Field(default=None, max_length=160)
    domain_assignment_id: int | None = Field(default=None, ge=1)
    enable_database: bool | None = None
    backend_proxy_url: str | None = Field(default=None, max_length=240)
    api_path: str | None = Field(default=None, max_length=120)
    bind_ip: str | None = Field(default=None, max_length=64)
    merge_to_main: bool = False
    target_server_id: int | None = Field(default=None, ge=1)
    frontend_server_id: int | None = Field(default=None, ge=1)
    backend_server_id: int | None = Field(default=None, ge=1)


class AiProjectCommandPayload(BaseModel):
    command: str = Field(min_length=1, max_length=2000)
    timeout_seconds: int = Field(default=25, ge=2, le=60)


class AiProjectGitClonePayload(BaseModel):
    repo_url: str | None = Field(default=None, max_length=1024)
    branch: str | None = Field(default=None, max_length=120)
    provider: str | None = Field(default=None, pattern="^(github|gitlab)$")
    token: str | None = Field(default=None, max_length=512)


class AiProjectGitCommitPayload(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    push: bool = False
    token: str | None = Field(default=None, max_length=512)


class AiProjectGitCreateRepoPayload(BaseModel):
    repo_name: str | None = Field(default=None, max_length=120)
    private: bool = True
    description: str | None = Field(default=None, max_length=350)
    provider: str = Field(default="github", pattern="^(github|gitlab)$")
    token: str | None = Field(default=None, max_length=512)


class AiProjectPreviewInspectPayload(BaseModel):
    viewports: list[str] | None = None
    interactions: list[dict[str, Any]] | None = None


AiProjectPreviewInspectPayload.model_rebuild()


class AiProjectDevStartPayload(BaseModel):
    mode: str | None = Field(default=None, max_length=32)
    node_id: str | None = None
    frontend_port: int | None = None
    backend_port: int | None = None
    enable_database: bool | None = None


class AiProjectGitBranchPayload(BaseModel):
    branch: str | None = Field(default=None, max_length=120)


class AiProjectGitOpenPrPayload(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=2000)
    target_branch: str = Field(default="main", max_length=120)
    token: str | None = Field(default=None, max_length=512)


@router.get("", response_model=list[AiProjectResponse])
def list_projects(
    team_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> list[AiProjectResponse]:
    rows = ai_project_service.list_projects(db, user, team_id=team_id)
    return [AiProjectResponse.model_validate(r) for r in rows]


@router.get("/quota")
def get_project_quota(
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> dict[str, object]:
    return ai_project_quota_service.get_quota_summary(db, user)


@router.post("", response_model=AiProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: AiProjectCreatePayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> AiProjectResponse:
    try:
        row = ai_project_service.create_project(
            db,
            user,
            **payload.model_dump(),
        )
        return AiProjectResponse.model_validate(row)
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{project_id}", response_model=AiProjectResponse)
def get_project(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> AiProjectResponse:
    try:
        row = ai_project_service.get_project(db, user, project_id)
        return AiProjectResponse.model_validate(row)
    except AiProjectError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/{project_id}", response_model=AiProjectResponse)
def update_project(
    project_id: str,
    payload: AiProjectUpdatePayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> AiProjectResponse:
    try:
        row = ai_project_service.update_project(
            db,
            user,
            project_id,
            **payload.model_dump(exclude_unset=True),
        )
        return AiProjectResponse.model_validate(row)
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> Response:
    try:
        ai_project_service.delete_project(db, user, project_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except AiProjectError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/{project_id}/files", response_model=list[AiProjectFileResponse])
def list_project_files(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> list[AiProjectFileResponse]:
    try:
        rows = ai_project_service.list_project_files(db, user, project_id)
        return [AiProjectFileResponse.model_validate(r) for r in rows]
    except AiProjectError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{project_id}/files", response_model=AiProjectFileResponse)
@router.put("/{project_id}/files", response_model=AiProjectFileResponse)
def write_project_file(
    project_id: str,
    payload: AiProjectFileWritePayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.coding.use")),
    _: None = Depends(verify_csrf),
) -> AiProjectFileResponse:
    try:
        row = ai_project_service.write_project_file(
            db,
            user,
            project_id,
            rel_path=payload.path,
            content=payload.content,
            mime_type=payload.mime_type,
        )
        try:
            proj = ai_project_service.get_project(db, user, project_id)
            ai_project_wiki_service.maybe_schedule_auto_update(
                db, user, proj, changed_path=row.path
            )
        except Exception:
            logger.debug(
                "Auto-Wiki-Update nach Datei-Upload uebersprungen project_id=%s",
                project_id,
                exc_info=True,
            )
        resp = AiProjectFileResponse.model_validate(row)
        resp.diff = getattr(row, "_last_diff", None)
        return resp
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{project_id}/files", status_code=status.HTTP_204_NO_CONTENT)
def delete_project_file(
    project_id: str,
    path: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> Response:
    try:
        ai_project_service.delete_project_file(db, user, project_id, path)
        try:
            proj = ai_project_service.get_project(db, user, project_id)
            ai_project_wiki_service.maybe_schedule_auto_update(
                db, user, proj, changed_path=path
            )
        except Exception:
            logger.debug(
                "Auto-Wiki-Update nach Datei-Loeschung uebersprungen project_id=%s",
                project_id,
                exc_info=True,
            )
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/exec")
def execute_project_command(
    project_id: str,
    payload: AiProjectCommandPayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.coding.use")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_service.run_project_command(
            db,
            user,
            project_id,
            payload.command,
            timeout_seconds=payload.timeout_seconds,
        )
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{project_id}/agents-rules")
def get_project_agents_rules(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> dict[str, object]:
    try:
        return ai_project_service.get_project_agents_rules(db, user, project_id)
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{project_id}/git/status")
def get_project_git_status(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> dict[str, object]:
    try:
        return ai_project_service.git_status(db, user, project_id)
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/git/sync")
def sync_project_git(
    project_id: str,
    payload: AiProjectGitClonePayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_service.git_clone_or_pull(
            db,
            user,
            project_id,
            repo_url=payload.repo_url,
            branch=payload.branch,
            provider=payload.provider,
            token=payload.token,
        )
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/git/commit")
def commit_project_git(
    project_id: str,
    payload: AiProjectGitCommitPayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.coding.use")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_service.git_commit_and_push(
            db,
            user,
            project_id,
            message=payload.message,
            push=payload.push,
            token=payload.token,
        )
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/git/create-repo")
def create_project_git_repo(
    project_id: str,
    payload: AiProjectGitCreateRepoPayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_service.git_create_remote_repository(
            db,
            user,
            project_id,
            repo_name=payload.repo_name,
            private=payload.private,
            description=payload.description,
            provider=payload.provider,
            token=payload.token,
        )
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{project_id}/environment")
def get_project_environment(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> dict[str, object]:
    try:
        return ai_project_service.get_project_environment(db, user, project_id)
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/environment/switch")
def switch_project_environment(
    project_id: str,
    payload: AiProjectEnvironmentSwitchPayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_service.switch_project_environment(
            db, user, project_id, payload.environment
        )
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{project_id}/publish-options")
async def get_project_publish_options(
    project_id: str,
    node_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> dict[str, object]:
    from models import DomainAssignment, Node, UserDomain
    from services import network_interfaces_service, cloudflare_service
    from services.node_client import NodeClient

    github_configured = bool(ai_project_service.resolve_git_token_for_user(db, user, "github"))
    can_create_servers = permission_service.has_global_permission(db, user, "servers.create")
    target_servers = ai_project_publish.list_rented_publish_targets(db, user)
    domain_assignments = [
        {
            "id": row.id,
            "hostname": row.hostname,
            "domain": row.domain.domain,
            "label": row.label,
            "state": row.state,
        }
        for row in (
            db.query(DomainAssignment)
            .join(UserDomain, UserDomain.id == DomainAssignment.domain_id)
            .filter(
                DomainAssignment.target_type == "ai_project",
                DomainAssignment.target_id == str(project_id),
                DomainAssignment.purpose == "ai_project_prod",
                DomainAssignment.state == "active",
                UserDomain.verified.is_(True),
            )
            .order_by(DomainAssignment.id.asc())
            .all()
        )
    ]

    if not can_create_servers:
        return {
            "mode": "rented_server",
            "nodes": [],
            "chosen_node_id": None,
            "chosen_node_name": None,
            "public_ips": [],
            "default_ip": None,
            "cloudflare_configured": False,
            "cloudflare_zones": [],
            "github_configured": github_configured,
            "target_servers": target_servers,
            "domain_assignments": [],
        }

    all_nodes = db.query(Node).all()
    nodes_data = [
        {
            "id": n.id,
            "name": n.name,
            "is_local": n.is_local,
            "public_bind_ip": getattr(n, "public_bind_ip", None),
        }
        for n in all_nodes
    ]

    target_node: Node | None = None
    if node_id:
        node_str = node_id.strip()
        if node_str.isdigit():
            target_node = db.get(Node, int(node_str))
        else:
            target_node = db.query(Node).filter(Node.name.ilike(node_str)).first()

    if target_node is None:
        target_node = db.query(Node).order_by(Node.is_local.desc(), Node.id.asc()).first()

    public_ips: list[dict[str, Any]] = []
    default_ip: str | None = None

    if target_node and not target_node.is_local:
        try:
            client = NodeClient.from_node(target_node, timeout=5.0)
            remote_ifaces = client.interfaces()
            if isinstance(remote_ifaces, dict):
                for iface in remote_ifaces.get("interfaces", []):
                    ip = iface.get("ip")
                    if ip and not iface.get("is_loopback"):
                        public_ips.append(iface)
                default_ip = remote_ifaces.get("default_bind_ip")
        except Exception:
            pass
    else:
        host_ifaces = network_interfaces_service.list_host_interfaces()
        for h in host_ifaces:
            if not h.is_loopback:
                public_ips.append(h.to_dict())
        default_ip = network_interfaces_service.default_bind_ip()

    if target_node and getattr(target_node, "public_bind_ip", None):
        node_bind_ip = target_node.public_bind_ip.strip()
        if node_bind_ip:
            if not any(item["ip"] == node_bind_ip for item in public_ips):
                public_ips.insert(0, {
                    "ip": node_bind_ip,
                    "interface": "node_configured",
                    "is_loopback": False,
                    "is_private": False,
                    "is_link_local": False,
                })
            default_ip = node_bind_ip

    cf_configured = cloudflare_service.is_configured()
    cf_zones: list[dict[str, Any]] = []
    if cf_configured:
        try:
            raw_zones = await cloudflare_service.list_zones()
            cf_zones = [
                {"id": z.get("id"), "name": z.get("name"), "status": z.get("status")}
                for z in raw_zones
            ]
        except Exception:
            pass

    return {
        "mode": "operator",
        "nodes": nodes_data,
        "chosen_node_id": target_node.id if target_node else None,
        "chosen_node_name": target_node.name if target_node else "Lokaler Node",
        "public_ips": public_ips,
        "default_ip": default_ip or (public_ips[0]["ip"] if public_ips else "127.0.0.1"),
        "cloudflare_configured": cf_configured,
        "cloudflare_zones": cf_zones,
        "github_configured": github_configured,
        "target_servers": target_servers,
        "domain_assignments": domain_assignments,
    }


@router.post("/{project_id}/dev-database")
def ensure_project_dev_database(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        res = ai_project_service.ensure_dev_database(db, user, project_id)
        if not res:
            return {"ok": False, "message": "Keine Datenbank-Dateien oder SQL-Schema im Projekt vorhanden."}
        return {"ok": True, **res}
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/publish")
def publish_project_to_production(
    project_id: str,
    payload: AiProjectPublishPayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_service.publish_project_to_production(
            db,
            user,
            project_id,
            node_id=payload.node_id,
            release_notes=payload.release_notes,
            mode=payload.mode,
            domain=payload.domain,
            domain_assignment_id=payload.domain_assignment_id,
            enable_database=payload.enable_database,
            backend_proxy_url=payload.backend_proxy_url,
            api_path=payload.api_path,
            bind_ip=payload.bind_ip,
            merge_to_main=payload.merge_to_main,
            target_server_id=payload.target_server_id,
            frontend_server_id=payload.frontend_server_id,
            backend_server_id=payload.backend_server_id,
        )
    except AiProjectPublishGuardError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{project_id}/production-files")
def list_project_production_files(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> list[dict[str, object]]:
    try:
        return ai_project_service.list_production_files(db, user, project_id)
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{project_id}/cross-project-components")
def search_project_reusable_components(
    project_id: str,
    query: str = Query(default="", max_length=200),
    limit: int = Query(default=8, ge=1, le=25),
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> list[dict[str, object]]:
    try:
        return ai_project_service.search_cross_project_components(
            db,
            user,
            current_project_id=project_id,
            query=query,
            limit=limit,
        )
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/preview/inspect")
def inspect_project_preview(
    project_id: str,
    payload: AiProjectPreviewInspectPayload | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        vps = payload.viewports if payload else None
        inter = payload.interactions if payload else None
        return ai_project_service.inspect_project_preview(
            db, user, project_id, viewports=vps, interactions=inter
        )
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/dev/start")
def start_project_dev_environment(
    project_id: str,
    payload: AiProjectDevStartPayload | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    if not permission_service.has_global_permission(db, user, "ai.projects.preview"):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "preview_permission_required",
                "message": "Für die Live-Vorschau im Projekt-Editor wird die Berechtigung ai.projects.preview benötigt.",
            },
        )
    from services.singra import dev_env
    from services.singra.release import SingraBuildError
    try:
        opts = payload.model_dump() if payload else {}
        return dev_env.start_dev_environment(db, user, project_id, options=opts)
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except (AiProjectError, SingraBuildError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/dev/stop")
def stop_project_dev_environment(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    from services.singra import dev_env
    try:
        return dev_env.stop_dev_environment(db, user, project_id)
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{project_id}/dev/status")
def get_project_dev_environment_status(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> dict[str, object]:
    from services.singra import dev_env
    try:
        return dev_env.get_dev_environment_status(db, user, project_id)
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/test")
def run_project_tests(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_service.verify_project_sandbox(db, user, project_id)
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{project_id}/test-runs")
def list_project_test_runs(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> list[dict[str, object]]:
    from models.singra_test_run import SingraTestRun
    import json as _json

    try:
        ai_project_service.get_project(db, user, project_id)
    except AiProjectError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    runs = (
        db.query(SingraTestRun)
        .filter(SingraTestRun.project_id == project_id)
        .order_by(SingraTestRun.started_at.desc())
        .limit(20)
        .all()
    )
    result = []
    for r in runs:
        summary_parsed = None
        if r.summary_json:
            try:
                summary_parsed = _json.loads(r.summary_json)
            except Exception:
                pass
        result.append({
            "id": r.id,
            "project_id": r.project_id,
            "environment": r.environment,
            "release_checksum": r.release_checksum,
            "kind": r.kind,
            "status": r.status,
            "summary": summary_parsed,
            "artifacts_path": r.artifacts_path,
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "finished_at": r.finished_at.isoformat() if r.finished_at else None,
        })
    return result


@router.post("/{project_id}/git/branch")
def git_create_or_checkout_branch(
    project_id: str,
    payload: AiProjectGitBranchPayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_service.git_branch(db, user, project_id, branch_name=payload.branch)
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/git/open-pr")
def git_open_pull_request(
    project_id: str,
    payload: AiProjectGitOpenPrPayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_service.git_open_pr(
            db,
            user,
            project_id,
            title=payload.title,
            body=payload.body,
            target_branch=payload.target_branch,
            token=payload.token,
        )
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{project_id}/git/merge-to-main")
def git_merge_branch_to_main(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_service.merge_to_main(db, user, project_id)
    except AiProjectQuotaError as exc:
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    except AiProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{project_id}/deployments")
def list_project_deployments(
    project_id: str,
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> list[dict[str, object]]:
    from models.singra_deployment import SingraDeployment
    import json as _json

    try:
        ai_project_service.get_project(db, user, project_id)
    except AiProjectError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    deps = (
        db.query(SingraDeployment)
        .filter(SingraDeployment.project_id == project_id)
        .order_by(SingraDeployment.created_at.desc())
        .limit(limit)
        .all()
    )
    result = []
    for d in deps:
        diag = None
        if d.diagnostics_json:
            try:
                diag = _json.loads(d.diagnostics_json)
            except Exception:
                diag = d.diagnostics_json
        result.append({
            "id": d.id,
            "project_id": d.project_id,
            "environment": d.environment,
            "version": d.version,
            "task_id": d.task_id,
            "status": d.status,
            "phase": d.phase,
            "error_code": d.error_code,
            "error_detail": d.error_detail,
            "diagnostics": diag,
            "release_path": d.release_path,
            "created_at": d.created_at.isoformat() if d.created_at else None,
            "finished_at": d.finished_at.isoformat() if d.finished_at else None,
        })
    return result


@router.get("/{project_id}/deployments/{deployment_id}")
def get_project_deployment(
    project_id: str,
    deployment_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.manage")),
) -> dict[str, object]:
    from models.singra_deployment import SingraDeployment
    import json as _json

    try:
        ai_project_service.get_project(db, user, project_id)
    except AiProjectError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    dep = db.get(SingraDeployment, deployment_id)
    if not dep or dep.project_id != project_id:
        raise HTTPException(status_code=404, detail="Deployment nicht gefunden.")
    diag = None
    if dep.diagnostics_json:
        try:
            diag = _json.loads(dep.diagnostics_json)
        except Exception:
            diag = dep.diagnostics_json
    return {
        "id": dep.id,
        "project_id": dep.project_id,
        "environment": dep.environment,
        "version": dep.version,
        "task_id": dep.task_id,
        "status": dep.status,
        "phase": dep.phase,
        "error_code": dep.error_code,
        "error_detail": dep.error_detail,
        "diagnostics": diag,
        "release_path": dep.release_path,
        "created_at": dep.created_at.isoformat() if dep.created_at else None,
        "finished_at": dep.finished_at.isoformat() if dep.finished_at else None,
    }


# ── Projekt-Wiki (DeepWiki) ──────────────────────────────────────────────


class AiProjectWikiSettingsPayload(BaseModel):
    wiki_enabled: bool | None = None
    wiki_auto_update: bool | None = None
    wiki_path: str | None = Field(default=None, max_length=120)


class AiProjectWikiPageWritePayload(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    category: str = Field(default="module", max_length=32)
    summary: str = Field(default="", max_length=500)
    content_markdown: str = Field(default="", max_length=120_000)
    source_files: list[str] = Field(default_factory=list, max_length=100)


class AiProjectWikiGeneratePayload(BaseModel):
    mode: str = Field(default="generate", pattern="^(generate|update)$")
    changed_files: list[str] | None = Field(default=None, max_length=50)


class AiProjectWikiCommitPayload(BaseModel):
    message: str | None = Field(default=None, max_length=500)
    push: bool = False


def _wiki_error_to_http(exc: Exception) -> HTTPException:
    if isinstance(exc, AiProjectQuotaError):
        return HTTPException(status_code=403, detail={"code": exc.code, "message": str(exc)})
    msg = str(exc)
    status_code = 404 if "nicht gefunden" in msg.lower() else 400
    return HTTPException(status_code=status_code, detail=msg)


@router.get("/{project_id}/wiki")
def get_project_wiki(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.wiki")),
) -> dict[str, object]:
    try:
        return ai_project_wiki_service.get_wiki_overview(db, user, project_id)
    except (AiProjectQuotaError, AiProjectError) as exc:
        raise _wiki_error_to_http(exc) from exc


@router.patch("/{project_id}/wiki/settings")
def patch_project_wiki_settings(
    project_id: str,
    payload: AiProjectWikiSettingsPayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.wiki")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_wiki_service.update_wiki_settings(
            db,
            user,
            project_id,
            wiki_enabled=payload.wiki_enabled,
            wiki_auto_update=payload.wiki_auto_update,
            wiki_path=payload.wiki_path,
        )
    except (AiProjectQuotaError, AiProjectError) as exc:
        raise _wiki_error_to_http(exc) from exc


@router.get("/{project_id}/wiki/search")
def search_project_wiki(
    project_id: str,
    q: str = Query(min_length=1, max_length=500),
    limit: int = Query(5, ge=1, le=15),
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.wiki")),
) -> list[dict[str, object]]:
    try:
        return ai_project_wiki_service.search_wiki(db, user, project_id, q, limit=limit)
    except (AiProjectQuotaError, AiProjectError) as exc:
        raise _wiki_error_to_http(exc) from exc


@router.get("/{project_id}/wiki/pages/{slug}")
def get_project_wiki_page(
    project_id: str,
    slug: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.wiki")),
) -> dict[str, object]:
    try:
        return ai_project_wiki_service.get_wiki_page(db, user, project_id, slug)
    except (AiProjectQuotaError, AiProjectError) as exc:
        raise _wiki_error_to_http(exc) from exc


@router.put("/{project_id}/wiki/pages/{slug}")
def put_project_wiki_page(
    project_id: str,
    slug: str,
    payload: AiProjectWikiPageWritePayload,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.wiki")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_wiki_service.upsert_wiki_page(
            db,
            user,
            project_id,
            slug=slug,
            title=payload.title,
            category=payload.category,
            summary=payload.summary,
            markdown=payload.content_markdown,
            source_files=payload.source_files,
            updated_by="user",
        )
    except (AiProjectQuotaError, AiProjectError) as exc:
        raise _wiki_error_to_http(exc) from exc


@router.delete("/{project_id}/wiki/pages/{slug}")
def delete_project_wiki_page(
    project_id: str,
    slug: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.wiki")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_wiki_service.delete_wiki_page(db, user, project_id, slug)
    except (AiProjectQuotaError, AiProjectError) as exc:
        raise _wiki_error_to_http(exc) from exc


@router.post("/{project_id}/wiki/pages/{slug}/doc")
def open_project_wiki_doc(
    project_id: str,
    slug: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.wiki")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_wiki_service.open_page_doc(db, user, project_id, slug)
    except (AiProjectQuotaError, AiProjectError) as exc:
        raise _wiki_error_to_http(exc) from exc


@router.post("/{project_id}/wiki/pages/{slug}/doc/sync")
def sync_project_wiki_doc(
    project_id: str,
    slug: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.wiki")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_wiki_service.sync_page_from_doc(db, user, project_id, slug)
    except (AiProjectQuotaError, AiProjectError) as exc:
        raise _wiki_error_to_http(exc) from exc


@router.post("/{project_id}/wiki/sync")
def sync_project_wiki_workspace(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.wiki")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_wiki_service.sync_from_workspace(db, user, project_id)
    except (AiProjectQuotaError, AiProjectError) as exc:
        raise _wiki_error_to_http(exc) from exc


@router.post("/{project_id}/wiki/generate")
def generate_project_wiki(
    project_id: str,
    payload: AiProjectWikiGeneratePayload | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.wiki")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    mode = "update" if (payload and payload.mode == "update") else "generate"
    changed = payload.changed_files if payload else None
    try:
        return ai_project_wiki_service.trigger_wiki_worker(
            db, user, project_id, mode=mode, changed_files=changed
        )
    except (AiProjectQuotaError, AiProjectError) as exc:
        raise _wiki_error_to_http(exc) from exc


@router.post("/{project_id}/wiki/commit")
def commit_project_wiki(
    project_id: str,
    payload: AiProjectWikiCommitPayload | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_global("ai.projects.wiki")),
    _: None = Depends(verify_csrf),
) -> dict[str, object]:
    try:
        return ai_project_wiki_service.commit_wiki(
            db,
            user,
            project_id,
            message=payload.message if payload else None,
            push=bool(payload.push) if payload else False,
        )
    except (AiProjectQuotaError, AiProjectError) as exc:
        raise _wiki_error_to_http(exc) from exc

