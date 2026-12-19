"""用户级智能体 LLM 配置：密钥加密、提供商预设与配置读写。"""

from __future__ import annotations

import base64
import copy
import hashlib
import ipaddress
import math
import os
import re
import socket
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import get_settings
from ...models import UserLLMConfig, utcnow

_ENV_SECRET_KEY = "HISPLATFORM_AGENT_SECRET_KEY"
_ENV_PRIVATE_ALLOWLIST = "HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS"
_KEY_LOCK = threading.Lock()
_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
_CURRENCY_RE = re.compile(r"^[A-Z0-9]{1,8}$")


def provider_public_list() -> list[dict[str, Any]]:
    """返回前端可用的提供商预设列表（按固定顺序，深拷贝避免被修改）。"""
    return [copy.deepcopy(PROVIDERS[item]) for item in _PROVIDER_ORDER]


PROVIDERS: dict[str, dict[str, Any]] = {
    "deepseek": {
        "id": "deepseek",
        "label": "DeepSeek",
        "api_style": "openai",
        "default_base_url": "https://api.deepseek.com/v1",
        "default_models": ["deepseek-chat", "deepseek-reasoner"],
        "currency": "CNY",
        "suggested_prices": {
            "deepseek-chat": {"input": 2.0, "output": 8.0},
            "deepseek-reasoner": {"input": 4.0, "output": 16.0},
        },
        "requires_base_url": False,
    },
    "openai": {
        "id": "openai",
        "label": "OpenAI",
        "api_style": "openai",
        "default_base_url": "https://api.openai.com/v1",
        "default_models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"],
        "currency": "USD",
        "suggested_prices": {
            "gpt-4o-mini": {"input": 0.15, "output": 0.60},
            "gpt-4o": {"input": 2.50, "output": 10.00},
            "gpt-4.1-mini": {"input": 0.40, "output": 1.60},
            "gpt-4.1": {"input": 2.00, "output": 8.00},
        },
        "requires_base_url": False,
    },
    "anthropic": {
        "id": "anthropic",
        "label": "Anthropic Claude",
        "api_style": "anthropic",
        "default_base_url": "https://api.anthropic.com",
        "default_models": [
            "claude-sonnet-4-20250514",
            "claude-3-5-sonnet-20241022",
            "claude-3-5-haiku-20241022",
        ],
        "currency": "USD",
        "suggested_prices": {
            "claude-sonnet-4-20250514": {"input": 3.0, "output": 15.0},
            "claude-3-5-sonnet-20241022": {"input": 3.0, "output": 15.0},
            "claude-3-5-haiku-20241022": {"input": 0.80, "output": 4.0},
        },
        "requires_base_url": False,
    },
    "google": {
        "id": "google",
        "label": "Google Gemini",
        "api_style": "google",
        "default_base_url": "https://generativelanguage.googleapis.com",
        "default_models": ["gemini-2.0-flash", "gemini-2.5-pro"],
        "currency": "USD",
        "suggested_prices": {
            "gemini-2.0-flash": {"input": 0.10, "output": 0.40},
            "gemini-2.5-pro": {"input": 1.25, "output": 10.0},
        },
        "requires_base_url": False,
    },
    "moonshot": {
        "id": "moonshot",
        "label": "Moonshot（Kimi）",
        "api_style": "openai",
        "default_base_url": "https://api.moonshot.cn/v1",
        "default_models": ["moonshot-v1-8k", "moonshot-v1-32k"],
        "currency": "CNY",
        "suggested_prices": {
            "moonshot-v1-8k": {"input": 2.0, "output": 10.0},
            "moonshot-v1-32k": {"input": 5.0, "output": 20.0},
        },
        "requires_base_url": False,
    },
    "qwen": {
        "id": "qwen",
        "label": "阿里云通义千问（Qwen）",
        "api_style": "openai",
        "default_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_models": ["qwen-plus", "qwen-max", "qwen-turbo"],
        "currency": "CNY",
        "suggested_prices": {
            "qwen-plus": {"input": 0.8, "output": 2.0},
            "qwen-max": {"input": 2.4, "output": 9.6},
            "qwen-turbo": {"input": 0.3, "output": 0.6},
        },
        "requires_base_url": False,
    },
    "zhipu": {
        "id": "zhipu",
        "label": "智谱 GLM",
        "api_style": "openai",
        "default_base_url": "https://open.bigmodel.cn/api/paas/v4",
        "default_models": ["glm-4-plus", "glm-4-air", "glm-4-flash"],
        "currency": "CNY",
        "suggested_prices": {
            "glm-4-plus": {"input": 5.0, "output": 5.0},
            "glm-4-air": {"input": 1.0, "output": 1.0},
            "glm-4-flash": {"input": 0.1, "output": 0.1},
        },
        "requires_base_url": False,
    },
    "custom": {
        "id": "custom",
        "label": "自定义（OpenAI 兼容）",
        "api_style": "openai",
        "default_base_url": "",
        "default_models": [],
        "currency": "CNY",
        "suggested_prices": {},
        "requires_base_url": True,
    },
}
_PROVIDER_ORDER = (
    "deepseek",
    "openai",
    "anthropic",
    "google",
    "moonshot",
    "qwen",
    "zhipu",
    "custom",
)


def get_provider(provider_id: str | None) -> dict[str, Any] | None:
    return PROVIDERS.get(str(provider_id or "").strip().lower())


def suggested_price_for(
    provider_id: str | None, model: str | None
) -> dict[str, float] | None:
    """在提供商预设中按模型名精确/前缀匹配参考价（每百万 token）。"""
    preset = get_provider(provider_id)
    if not preset:
        return None
    prices = preset.get("suggested_prices") or {}
    model_name = str(model or "").strip()
    if not model_name or not prices:
        return None
    if model_name in prices:
        return dict(prices[model_name])
    prefix_matches = [key for key in prices if model_name.startswith(key)]
    if prefix_matches:
        key = max(prefix_matches, key=len)
        return dict(prices[key])
    suffix_matches = [key for key in prices if key.startswith(model_name)]
    if suffix_matches:
        key = min(suffix_matches, key=len)
        return dict(prices[key])
    return None


def _key_from_env() -> bytes | None:
    # Direct process env wins (keeps monkeypatch tests and systemd
    # EnvironmentFile working); otherwise use Settings so values from .env are
    # loaded uniformly by pydantic-settings.
    raw = os.environ.get(_ENV_SECRET_KEY, "").strip()
    if not raw:
        try:
            raw = str(get_settings().agent_secret_key or "").strip()
        except Exception:
            raw = ""
    if not raw:
        # Settings cache may predate a newly written .env file; re-read the
        # pydantic Settings model (env + .env) once before falling back to file.
        try:
            from ...config import Settings

            raw = str(Settings().agent_secret_key or "").strip()
        except Exception:
            raw = ""
    if not raw:
        return None
    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def _key_file_path() -> Path:
    return get_settings().var_dir / "agent-llm.key"


def _load_or_create_key() -> bytes:
    env_key = _key_from_env()
    if env_key:
        return env_key
    path = _key_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _KEY_LOCK:
        if path.is_file():
            for _attempt in range(5):
                data = path.read_bytes().strip()
                if data:
                    try:
                        os.chmod(path, 0o600)
                    except OSError:
                        pass
                    return data
                time.sleep(0.05)
        key = Fernet.generate_key()
        try:
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            data = path.read_bytes().strip()
            if data:
                return data
            raise ValueError("LLM 加密密钥文件为空或不可读，请检查 var/agent-llm.key")
        with os.fdopen(fd, "wb") as handle:
            handle.write(key)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return key


def _fernet() -> Fernet:
    key = _load_or_create_key()
    try:
        return Fernet(key)
    except (ValueError, TypeError) as exc:
        raise ValueError("本地 LLM 加密密钥无效，请检查 var/agent-llm.key") from exc


def encrypt_api_key(api_key: str) -> str:
    """用 Fernet 加密 API Key，返回可安全入库的密文字符串。"""
    plain = str(api_key or "")
    if not plain:
        raise ValueError("API Key 不能为空")
    return _fernet().encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt_api_key(encrypted: str) -> str:
    """解密 API Key；失败时抛出中文 ValueError，且不在错误中暴露密文。"""
    token = str(encrypted or "").strip()
    if not token:
        return ""
    try:
        plain = _fernet().decrypt(token.encode("ascii"))
        return plain.decode("utf-8")
    except (InvalidToken, ValueError, TypeError, UnicodeError) as exc:
        raise ValueError("API Key 解密失败，请重新保存配置") from exc


def mask_key(last4: str | None) -> str:
    """把 key 后缀转换为掩码展示形式，例如 ``abcd`` -> ``****abcd``。"""
    suffix = str(last4 or "").strip()
    if not suffix:
        return ""
    return f"****{suffix[-4:]}"


def get_config(session: Session, user_id: int | None) -> UserLLMConfig | None:
    if user_id is None:
        return None
    return session.scalar(
        select(UserLLMConfig).where(UserLLMConfig.user_id == user_id)
    )


def config_payload(
    config: UserLLMConfig | None, include_providers: bool = True
) -> dict[str, Any]:
    """生成前端配置响应；永不返回密文或明文 API Key。"""
    provider_id = config.provider if config is not None else "deepseek"
    preset = get_provider(provider_id) or PROVIDERS["deepseek"]
    has_key = bool(config is not None and config.api_key_encrypted)
    payload: dict[str, Any] = {
        "configured": has_key,
        "provider": provider_id,
        "label": preset["label"],
        "provider_label": preset["label"],
        "api_style": preset["api_style"],
        "base_url": config.base_url if config is not None else preset["default_base_url"],
        "model": config.model if config is not None else "",
        "has_api_key": has_key,
        "api_key_masked": mask_key(config.api_key_last4) if has_key else "",
        "masked_api_key": mask_key(config.api_key_last4) if has_key else "",
        "api_key_last4": config.api_key_last4 if config is not None else "",
        "api_key_set_at": (
            config.api_key_set_at.isoformat()
            if config is not None and config.api_key_set_at
            else None
        ),
        "input_price_per_million": (
            float(config.input_price_per_million) if config is not None else 0.0
        ),
        "output_price_per_million": (
            float(config.output_price_per_million) if config is not None else 0.0
        ),
        "currency": config.currency if config is not None else preset["currency"],
        "monthly_budget": float(config.monthly_budget) if config is not None else 0.0,
        "enabled": bool(config.enabled) if config is not None else True,
        "created_at": (
            config.created_at.isoformat()
            if config is not None and config.created_at
            else None
        ),
        "updated_at": (
            config.updated_at.isoformat()
            if config is not None and config.updated_at
            else None
        ),
    }
    if include_providers:
        payload["providers"] = provider_public_list()
    return payload


def _private_allowlist_entries() -> list[str]:
    raw = os.environ.get(_ENV_PRIVATE_ALLOWLIST, "")
    return [item.strip().lower() for item in raw.split(",") if item.strip()]


def _host_allowlisted(host: str, entries: list[str]) -> bool:
    host = (host or "").strip().lower().rstrip(".")
    return bool(host) and host in entries


def _ip_allowlisted(ip_text: str, entries: list[str]) -> bool:
    try:
        address = ipaddress.ip_address(ip_text)
    except ValueError:
        return False
    for entry in entries:
        try:
            network = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            continue
        if address.version == network.version and address in network:
            return True
    return False


def _is_global_ip(address: ipaddress._BaseAddress) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return bool(address.is_global)


def _validate_base_url(base_url: str) -> None:
    if "\n" in base_url or "\r" in base_url:
        raise ValueError("Base URL 不能包含换行")
    if any(ch.isspace() for ch in base_url):
        raise ValueError("Base URL 不能包含空白字符")
    if len(base_url) > 512:
        raise ValueError("Base URL 过长（最多 512 个字符）")
    parsed = urlparse(base_url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Base URL 必须以 http:// 或 https:// 开头")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("Base URL 不能包含用户名或密码")
    if parsed.query or parsed.fragment:
        raise ValueError("Base URL 不能包含查询参数（?）或片段（#）")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("Base URL 缺少主机名")
    preset_hosts = {
        (urlparse(str(item.get("default_base_url") or "")).hostname or "").lower()
        for item in PROVIDERS.values()
    }
    if host in preset_hosts:
        return
    entries = _private_allowlist_entries()
    if _host_allowlisted(host, entries):
        return

    addresses: list[str] = []
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    try:
        parsed_port = parsed.port
    except ValueError as exc:
        raise ValueError("Base URL 端口无效") from exc
    if literal is not None:
        addresses = [str(literal)]
    else:
        if host == "localhost":
            addresses = ["127.0.0.1"]
        else:
            try:
                infos = socket.getaddrinfo(host, parsed_port or (443 if parsed.scheme.lower() == "https" else 80), type=socket.SOCK_STREAM)
            except OSError as exc:
                raise ValueError(f"Base URL 主机名无法解析：{host}") from exc
            for info in infos:
                try:
                    addresses.append(str(info[4][0]))
                except (IndexError, ValueError):
                    continue
    if not addresses:
        raise ValueError(f"Base URL 主机名无法解析：{host}")
    for address_text in addresses:
        try:
            address = ipaddress.ip_address(address_text)
        except ValueError:
            raise ValueError(f"Base URL 解析到非法地址：{address_text}")
        if _is_global_ip(address):
            continue
        if _ip_allowlisted(address_text, entries):
            continue
        raise ValueError(
            "Base URL 不允许指向本机、内网、链路本地或保留地址；"
            "如确需连接本地/内网模型网关，请在服务器环境变量 "
            "HISPLATFORM_AGENT_ALLOW_PRIVATE_API_HOSTS 中显式配置允许的主机/IP/CIDR"
        )


def _parse_non_negative(value: Any, label: str, default: float, maximum: float = 1e9) -> float:
    if value is None:
        return float(default)
    if isinstance(value, bool) or isinstance(value, (dict, list, tuple, set)):
        raise ValueError(f"{label}必须为数字")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{label}必须为数字") from exc
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{label}不能为负数")
    if number > maximum:
        raise ValueError(f"{label}过大（最大 {maximum:g}）")
    return number


def _parse_bool(value: Any, label: str, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on", "启用"}:
            return True
        if normalized in {"0", "false", "no", "off", "停用"}:
            return False
    raise ValueError(f"{label}必须为布尔值")


def _validate_text_name(value: Any, label: str, max_length: int) -> str:
    if value is not None and not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise ValueError(f"{label}格式无效")
    text = str(value if value is not None else "").strip()
    if "\n" in text or "\r" in text or any(ord(ch) < 32 for ch in text):
        raise ValueError(f"{label}不能包含换行或控制字符")
    if len(text) > max_length:
        raise ValueError(f"{label}过长（最多 {max_length} 个字符）")
    return text


def upsert_config(
    session: Session, user_id: int | None, data: dict[str, Any]
) -> UserLLMConfig:
    """创建或更新用户 LLM 配置；API Key 留空时保留旧密钥，首次必须填写。"""
    if user_id is None:
        raise ValueError("需要登录用户账号才能配置个人 API")
    payload = dict(data or {})
    config = get_config(session, user_id)
    provider_raw = payload.get(
        "provider", config.provider if config is not None else "deepseek"
    )
    provider = str(provider_raw or "").strip().lower()
    preset = get_provider(provider)
    if preset is None:
        raise ValueError(f"不支持的模型提供商: {provider_raw}")
    provider_changed = config is not None and config.provider != provider

    model = _validate_text_name(
        payload.get("model", config.model if config is not None else ""),
        "模型名称",
        128,
    )
    if not model:
        raise ValueError("请选择或填写模型名称")

    if "base_url" in payload:
        if payload.get("base_url") is not None and not isinstance(payload.get("base_url"), str):
            raise ValueError("Base URL 格式无效")
        base_url = str(payload.get("base_url") or "").strip()
    elif config is not None and not provider_changed:
        base_url = config.base_url or preset["default_base_url"]
    else:
        base_url = preset["default_base_url"]
    if not base_url:
        if preset["requires_base_url"]:
            raise ValueError("该提供商需要填写 Base URL")
        base_url = preset["default_base_url"]
    if base_url:
        _validate_base_url(base_url)

    raw_key = payload.get("api_key")
    if raw_key is not None and not isinstance(raw_key, str):
        raise ValueError("API Key 格式无效")
    new_key = str(raw_key).strip() if raw_key is not None else ""
    base_url_changed = bool(
        config is not None
        and (config.base_url or "").rstrip("/") != (base_url or "").rstrip("/")
    )
    if new_key:
        if "\n" in new_key or "\r" in new_key:
            raise ValueError("API Key 不能包含换行")
        if len(new_key) > 4096:
            raise ValueError("API Key 过长")
        encrypted = encrypt_api_key(new_key)
        last4 = new_key[-4:] if len(new_key) >= 4 else new_key
        key_set_at = utcnow()
    else:
        if config is None or not config.api_key_encrypted:
            raise ValueError("首次配置必须填写 API Key")
        if provider_changed or base_url_changed:
            raise ValueError(
                "切换模型服务商或 Base URL 时必须重新填写 API Key，"
                "避免把旧服务商的 Key 发送给新地址"
            )
        encrypted = config.api_key_encrypted
        last4 = config.api_key_last4
        key_set_at = config.api_key_set_at

    existing_input_price = (
        float(config.input_price_per_million) if config is not None else 0.0
    )
    existing_output_price = (
        float(config.output_price_per_million) if config is not None else 0.0
    )
    input_price = _parse_non_negative(
        payload.get("input_price_per_million"),
        "输入价格",
        existing_input_price,
    )
    output_price = _parse_non_negative(
        payload.get("output_price_per_million"),
        "输出价格",
        existing_output_price,
    )
    monthly_budget = _parse_non_negative(
        payload.get("monthly_budget"),
        "月度预算",
        float(config.monthly_budget) if config is not None else 0.0,
    )

    if "currency" in payload and str(payload.get("currency") or "").strip():
        if not isinstance(payload.get("currency"), str):
            raise ValueError("币种格式无效")
        currency = str(payload.get("currency")).strip().upper()
    elif config is not None and not provider_changed and "currency" not in payload:
        currency = config.currency
    else:
        currency = str(preset["currency"]).strip().upper()
    if not _CURRENCY_RE.fullmatch(currency):
        raise ValueError("币种必须为 1-8 位大写字母或数字")

    enabled = _parse_bool(
        payload.get("enabled"),
        "启用状态",
        bool(config.enabled) if config is not None else True,
    )

    if config is None:
        config = UserLLMConfig(user_id=user_id)
        session.add(config)
    config.provider = provider
    config.base_url = base_url
    config.model = model
    config.api_key_encrypted = encrypted
    config.api_key_last4 = last4
    config.api_key_set_at = key_set_at
    config.input_price_per_million = input_price
    config.output_price_per_million = output_price
    config.currency = currency
    config.monthly_budget = monthly_budget
    config.enabled = enabled
    config.updated_at = utcnow()
    session.commit()
    return config


def delete_config(session: Session, user_id: int | None) -> bool:
    config = get_config(session, user_id)
    if config is None:
        return False
    session.delete(config)
    session.commit()
    return True


def month_bounds(month: str | None = None) -> tuple[datetime, datetime, str]:
    """解析 YYYY-MM 为 UTC 月区间；空值表示当前 UTC 月。"""
    if month is None or str(month).strip() == "":
        now = datetime.now(timezone.utc)
        year, mon = now.year, now.month
    else:
        match = _MONTH_RE.fullmatch(str(month).strip())
        if not match:
            raise ValueError("月份格式应为 YYYY-MM，例如 2026-12")
        year, mon = int(match.group(1)), int(match.group(2))
    start = datetime(year, mon, 1, tzinfo=timezone.utc)
    if mon == 12:
        end = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        end = datetime(year, mon + 1, 1, tzinfo=timezone.utc)
    return start, end, f"{year:04d}-{mon:02d}"
