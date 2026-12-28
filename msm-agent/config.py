"""Agent configuration from environment variables.

No secrets are logged. The agent holds only a static bearer token for
panel→agent auth; it never performs DIS/crypto operations.
"""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MSM_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Auth — required in production; empty only for test fixtures that inject env.
    agent_token: str = ""

    # Bind
    agent_host: str = "127.0.0.1"
    agent_port: int = 9000

    # Filesystem root for all server data (path-traversal boundary)
    servers_dir: str = "/opt/msm/servers"

    # Guardian operational metadata is deliberately outside workload mounts.
    guardian_state_dir: str = "/var/lib/msm-agent/guardian"
    guardian_loop_interval_seconds: float = 5.0

    # Docker — empty means rootless default unix:///run/user/UID/docker.sock
    docker_host: str = ""

    # Misc
    agent_log_level: str = "INFO"
    agent_version: str = "1.0.0"

    # TLS (self-signed). When both set, uvicorn serves HTTPS.
    # Panel pins cert SHA-256 via node.tls_fingerprint.
    tls_certfile: str = ""
    tls_keyfile: str = ""

    # Container name prefix — only game containers with this prefix are manageable
    # (managed postgres uses a fixed name below, separate from this prefix)
    container_name_prefix: str = "msm-srv-"

    # Defaults for container stop grace period (seconds)
    default_stop_timeout: int = 30

    # File limits
    max_upload_size: int = 100 * 1024 * 1024  # 100 MB
    max_read_size: int = 5 * 1024 * 1024  # 5 MB text reads

    # Managed Postgres (Phase 7) — per-node container; panel passes passwords in RAM only
    managed_postgres_image: str = "postgres:17-alpine"
    managed_postgres_container_name: str = "msm-postgres"
    managed_postgres_network: str = "msm-pg-hub"
    require_network_isolation: bool = False
    managed_postgres_host: str = "127.0.0.1"
    managed_postgres_port: int = 15432
    managed_postgres_data_dir: str = "/opt/msm/postgres"
    managed_postgres_statement_timeout_ms: int = 5000
    managed_postgres_row_limit: int = 500

    # Container resource ceilings & mandatory fallback defaults (never uncapped)
    default_container_cpu_percent: float = 200.0
    default_container_ram_mb: int = 2048
    default_container_pids_limit: int = 512
    max_container_pids_limit: int = 2048
    host_reserved_ram_mb: int = 1536
    container_oom_score_adj: int = 500
    container_blkio_read_bps: int = 250 * 1024 * 1024
    container_blkio_write_bps: int = 200 * 1024 * 1024
    container_blkio_read_iops: int = 5000
    container_blkio_write_iops: int = 4000

    # Container runtime & sandbox policies
    allowed_container_runtimes: str = "runc,runsc,kata,kata-qemu,kata-fc"
    default_untrusted_runtime: str = "runc"
    coding_sandbox_python_image: str = "python:3.12-slim"
    allowed_code_mode_images: str = "python:3.12-slim,python:3.13-slim"
    git_helper_image: str = "alpine/git:latest"

    # OS disk quota enforcement ("auto" | "prjquota" | "loopback" | "none")
    quota_driver: str = "auto"
    require_disk_quota: bool = False

    # Archive decompression safety caps
    max_archive_members: int = 100_000
    max_archive_extract_bytes: int = 20 * 1024 * 1024 * 1024

    def servers_path(self) -> Path:
        return Path(self.servers_dir).resolve(strict=False)

    def guardian_path(self) -> Path:
        return Path(self.guardian_state_dir).resolve(strict=False)


settings = Settings()
