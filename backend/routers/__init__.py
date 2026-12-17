from .auth import router as auth_router
from .admin import router as admin_router
from .servers import router as servers_router
from .backups import router as backups_router
from .mods import router as mods_router
from .system import router as system_router
from .steam import router as steam_router
from .curseforge import router as curseforge_router
from .modrinth import router as modrinth_router
from .thunderstore import router as thunderstore_router
from .panel_settings import router as panel_settings_router
from .files import router as files_router
from .roles import router as roles_router
from .permissions import router as permissions_router
from .blueprints import router as blueprints_router
from .oauth import router as oauth_router
from .databases import router as databases_router
from .postgres_studio import panel_router as panel_database_studio_router
from .postgres_studio import router as postgres_studio_router
from .sqlite_studio import router as sqlite_studio_router
from .webhooks_outbound import router as webhooks_outbound_router
from .singra_webhook import router as singra_webhook_router
from .frontend_webhook import router as frontend_webhook_router
from .frontend_previews_auth import router as frontend_previews_auth_router
from .frontend_deployments import router as frontend_deployments_router
from .backup_config import router as backup_config_router
from .panel_backups import router as panel_backups_router
from .nodes import router as nodes_router
from .incidents import router as incidents_router
from .change_timeline import router as change_timeline_router
from .guardian import router as guardian_router
from .ai_settings import router as ai_settings_router
from .tasks import router as tasks_router
from .ai_providers import router as ai_providers_router
from .ai_chat import router as ai_chat_router
from .ai_voice import router as ai_voice_router
from .ai_actions import router as ai_actions_router
from .desktop import router as desktop_router
from .ai_approvals import router as ai_approvals_router
from .ai_autonomy import router as ai_autonomy_router
from .ai_memory import router as ai_memory_router
from .ai_tasks import router as ai_tasks_router
from .ai_skills import router as ai_skills_router
from .ai_attachments import router as ai_attachments_router
from .ai_projects import router as ai_projects_router
from .ai_mcp import router as ai_mcp_router
from .credentials import router as credentials_router
from .teams import router as teams_router
from .hoster_admin import router as hoster_admin_router
from .hoster_api import router as hoster_api_router, redeem_router as hoster_handoff_router
from .shop import router as shop_router
from .user_integrations import router as user_integrations_router
from .popups import router as popups_router
from .news import router as news_router
from .calendar import router as calendar_router
from .notes import router as notes_router
from .docs import router as docs_router
from .docs_internal import router as docs_internal_router
from .vault import router as vault_router
from .sync_events import router as sync_events_router, sync_alias_router
from .notification_channels import router as notification_channels_router
from .social import router as social_router
from .social_calls import router as social_calls_router, admin_router as livekit_admin_router
from .browser_suche import router as browser_suche_router
from .browser_wetter import router as browser_wetter_router
from .passes import router as passes_router
from .cosmetics import router as cosmetics_router
from .monitoring import router as monitoring_router
from .domains import router as domains_router
from .status_pages import router as status_pages_router

__all__ = [
    "auth_router",
    "admin_router",
    "servers_router",
    "backups_router",
    "mods_router",
    "system_router",
    "steam_router",
    "curseforge_router",
    "modrinth_router",
    "thunderstore_router",
    "panel_settings_router",
    "files_router",
    "roles_router",
    "permissions_router",
    "blueprints_router",
    "oauth_router",
    "databases_router",
    "postgres_studio_router",
    "panel_database_studio_router",
    "webhooks_outbound_router",
    "singra_webhook_router",
    "frontend_webhook_router",
    "frontend_previews_auth_router",
    "frontend_deployments_router",
    "backup_config_router",
    "panel_backups_router",
    "nodes_router",
    "incidents_router",
    "change_timeline_router",
    "guardian_router",
    "ai_settings_router",
    "tasks_router",
    "ai_providers_router",
    "ai_chat_router",
    "ai_voice_router",
    "ai_actions_router",
    "desktop_router",
    "ai_approvals_router",
    "ai_autonomy_router",
    "ai_memory_router",
    "ai_tasks_router",
    "ai_skills_router",
    "ai_attachments_router",
    "ai_projects_router",
    "ai_mcp_router",
    "credentials_router",
    "teams_router",
    "hoster_admin_router",
    "hoster_api_router",
    "hoster_handoff_router",
    "shop_router",
    "user_integrations_router",
    "popups_router",
    "news_router",
    "calendar_router",
    "notes_router",
    "docs_router",
    "docs_internal_router",
    "vault_router",
    "sync_events_router",
    "notification_channels_router",
    "sync_alias_router",
    "social_router",
    "social_calls_router",
    "livekit_admin_router",
    "browser_suche_router",
    "browser_wetter_router",
    "sqlite_studio_router",
    "passes_router",
    "cosmetics_router",
    "monitoring_router",
    "domains_router",
    "status_pages_router",
]  # noqa: E501
