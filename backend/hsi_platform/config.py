from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime configuration, overridable through HISPLATFORM_* env vars."""

    model_config = SettingsConfigDict(
        env_prefix="HISPLATFORM_",
        env_file=(PROJECT_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "HIS Platform"
    app_version: str = "0.1.0"
    root_dir: Path = PROJECT_ROOT

    database_url: str = f"sqlite:///{PROJECT_ROOT / 'var' / 'hsi.db'}"

    storage_backend: str = "minio"  # minio | local
    # 对象存储静态加密（AES-256-GCM 分块流式，兼容历史明文对象）
    storage_encryption_enabled: bool = True
    # 可选主密钥（来自环境/受限 EnvironmentFile）；为空时使用/生成 var/storage-encryption.key
    storage_encryption_key: str = ""
    minio_endpoint: str = "127.0.0.1:9000"
    minio_access_key: str = "hsiadmin"
    minio_secret_key: str = "change-me"
    minio_bucket: str = "hsi-platform"
    minio_secure: bool = False
    minio_data_dir: Path = PROJECT_ROOT / "var" / "minio-data"
    local_objects_dir: Path = PROJECT_ROOT / "var" / "objects"

    cache_dir: Path = PROJECT_ROOT / "var" / "cache"
    work_dir: Path = PROJECT_ROOT / "var" / "work"
    log_dir: Path = PROJECT_ROOT / "var" / "logs"
    dataset_source_root: Path = Path("data/dataset")
    external_repos_root: Path = Path("vendor/models/compare")
    adapters_dir: Path = PROJECT_ROOT / "adapters"

    max_concurrent_runs: int = 1
    embedded_scheduler: bool = True  # false: 由独立 python -m hsi_platform.worker 运行调度器
    default_device: str = "auto"
    model_runtime: str = "docker"  # docker（默认沙箱）| host（受信任环境回退）
    runner_mode: str = "tmux"  # tmux | process

    # The sidebar agent is Orca's own web client. The platform only detects the
    # local runtime and embeds it; Orca owns providers, tools, sessions and UI.
    agent_orca_bin: str = "orca"
    agent_zcode_bin: str = ""
    agent_orca_mode: str = "auto"  # auto | attach | own | off
    agent_orca_profile: str = ""
    agent_orca_start_timeout: int = 60
    agent_orca_stop_timeout: int = 25
    agent_workspace: str = ""
    # 个人 LLM API Key / MFA 密文的 Fernet 主密钥（HISPLATFORM_AGENT_SECRET_KEY）。
    # 为空时回退到 var/agent-llm.key。
    agent_secret_key: str = ""
    agent_online_enrich: bool = True
    agent_http_timeout: int = 6

    tmux_session_prefix: str = "hsi-run"
    auth_disabled: bool = False  # tests only
    auth_cookie_name: str = "hsi_session"
    auth_session_days: int = 7
    auth_cookie_secure: bool = False

    # TOTP 双因素认证（MFA）
    mfa_issuer: str = "HISplatform"

    # OIDC 单点登录（SSO）
    oidc_enabled: bool = False
    oidc_provider_name: str = "SSO"
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = ""
    oidc_scopes: str = "openid profile email"
    oidc_auto_create_users: bool = True
    oidc_default_role: str = "researcher"  # researcher | viewer | admin
    oidc_admin_group: str = ""  # 可选：groups claim 命中该组时映射 admin，多个用逗号分隔

    # Security / monitoring thresholds shared across modules.
    disk_warn_percent: int = 85
    disk_critical_percent: int = 95
    # Login rate limiting (env vars use the HISPLATFORM_ prefix):
    #   HISPLATFORM_LOGIN_MAX_FAILURES: per (IP, username) failures in window;
    #     <= 0 disables login rate limiting entirely (legacy behavior).
    #   HISPLATFORM_LOGIN_USERNAME_MAX_FAILURES: per username across all IPs;
    #     <= 0 disables this bucket only.
    #   HISPLATFORM_LOGIN_IP_MAX_FAILURES: per IP across all usernames;
    #     <= 0 disables this bucket only.
    #   HISPLATFORM_LOGIN_FAILURE_WINDOW_MINUTES / HISPLATFORM_LOGIN_LOCKOUT_MINUTES:
    #     sliding window and lockout duration shared by all buckets.
    login_max_failures: int = 5
    login_username_max_failures: int = 5
    login_ip_max_failures: int = 20
    login_failure_window_minutes: int = 15
    login_lockout_minutes: int = 15
    last_seen_update_seconds: int = 300
    audit_retention_days: int = 90
    log_retention_days: int = 14
    temp_retention_hours: int = 24
    docker_image: str = "hsi-model-runner:cu118"
    docker_python: str = "/opt/env/bin/python"
    api_host: str = "127.0.0.1"
    api_port: int = 8010
    # 同源部署和开发期 Vite 代理不需要 CORS；只有显式配置
    # HISPLATFORM_CORS_ORIGINS（JSON 数组）时才开启跨域。
    cors_origins: list[str] = Field(default_factory=list)

    # 安全响应头与可信代理
    security_headers_enabled: bool = True
    content_security_policy: str = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; font-src 'self' data:; "
        "connect-src 'self' ws: wss:; frame-src 'self'; object-src 'none'; "
        "base-uri 'self'; frame-ancestors 'self'"
    )
    hsts_enabled: bool = True
    # 逗号分隔的可信代理 IP/CIDR，例如 127.0.0.1 或 10.0.0.0/8。
    trusted_proxies: str = ""

    # 可观测性与告警
    log_json: bool = False
    access_log_enabled: bool = True
    metrics_enabled: bool = True
    metrics_token: str = ""
    alert_webhook_url: str = ""
    alert_min_interval_seconds: int = 300
    alert_check_interval_seconds: int = 60

    # 实验/任务通知（Webhook + SMTP 邮件）
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_starttls: bool = True
    notification_timeout_seconds: int = 8

    # 通用 API 限流与配额（与其它模块共享的配置项）
    rate_limit_enabled: bool = True
    api_rate_limit_per_minute: int = 600
    heavy_rate_limit_per_minute: int = 60
    upload_rate_limit_per_minute: int = 30
    user_storage_quota_gb: float = 0.0
    max_active_runs_per_user: int = 0

    @property
    def var_dir(self) -> Path:
        return self.root_dir / "var"

    @property
    def frontend_dist(self) -> Path:
        return self.root_dir / "frontend" / "dist"

    @property
    def data_dir(self) -> Path:
        return self.root_dir / "data"

    def ensure_dirs(self) -> None:
        for path in (
            self.var_dir,
            self.cache_dir,
            self.work_dir,
            self.log_dir,
            self.local_objects_dir,
            self.data_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings


def reset_settings_cache() -> None:
    get_settings.cache_clear()
