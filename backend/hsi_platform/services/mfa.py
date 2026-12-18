"""TOTP 双因素认证工具：密钥生成、验证码校验、恢复码。"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlencode

# 去除易混淆字符（0/O、1/I），保持人工抄写友好。
_RECOVERY_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def generate_totp_secret() -> str:
    """生成 Base32 编码的 TOTP 共享密钥（160 bit，约 32 字符）。"""
    return base64.b32encode(os.urandom(20)).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    raw = "".join(str(secret or "").split()).upper()
    if not raw:
        raise ValueError("TOTP 密钥为空")
    padding = "=" * (-len(raw) % 8)
    return base64.b32decode(raw + padding, casefold=True)


def _timestamp_value(timestamp: float | int | datetime | None) -> float:
    if timestamp is None:
        return time.time()
    if isinstance(timestamp, datetime):
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        return timestamp.timestamp()
    return float(timestamp)


def totp_code(
    secret: str,
    timestamp: float | int | datetime | None = None,
    period: int = 30,
    digits: int = 6,
) -> str:
    """按 RFC 6238（HMAC-SHA1）生成指定时间点的 TOTP 验证码。"""
    if period <= 0:
        raise ValueError("TOTP 周期必须大于 0")
    if digits <= 0 or digits > 9:
        raise ValueError("TOTP 位数无效")
    key = _decode_secret(secret)
    counter = int(_timestamp_value(timestamp) // period)
    digest = hmac.new(key, counter.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return f"{value % (10 ** digits):0{digits}d}"


def _normalize_code(code: str) -> str:
    return "".join(str(code or "").split())


def verify_totp(
    secret: str,
    code: str,
    *,
    timestamp: float | int | datetime | None = None,
    window: int = 1,
) -> bool:
    """校验 TOTP 验证码，允许前后 ``window`` 个时间步，常量时间比较。"""
    candidate = _normalize_code(code)
    if len(candidate) != 6 or not candidate.isdigit():
        return False
    base_ts = _timestamp_value(timestamp)
    window = max(0, int(window))
    matched = False
    try:
        for offset in range(-window, window + 1):
            expected = totp_code(secret, base_ts + offset * 30)
            # 逐项比较完，避免因提前返回产生时间差。
            if hmac.compare_digest(expected, candidate):
                matched = True
    except (ValueError, TypeError, binascii.Error):
        return False
    return matched


def build_otpauth_url(secret: str, username: str, issuer: str = "HISplatform") -> str:
    """构造可被认证器 App 识别的 otpauth:// URL。"""
    issuer_text = str(issuer or "HISplatform")
    account = str(username or "")
    label = f"{quote(issuer_text, safe='')}:{quote(account, safe='')}"
    query = urlencode(
        [
            ("secret", str(secret or "")),
            ("issuer", issuer_text),
            ("algorithm", "SHA1"),
            ("digits", "6"),
            ("period", "30"),
        ]
    )
    return f"otpauth://totp/{label}?{query}"


def generate_recovery_codes(count: int = 8) -> list[str]:
    """生成一次性恢复码（形如 ``ABCD-EFGH``）。"""
    codes: list[str] = []
    for _ in range(max(0, int(count))):
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(8))
        codes.append(f"{raw[:4]}-{raw[4:]}")
    return codes


def normalize_recovery_code(code: str) -> str:
    return "".join(str(code or "").upper().split()).replace("-", "")


def hash_recovery_code(code: str) -> str:
    """恢复码统一标准化后做 SHA-256，数据库中只保存哈希。"""
    return hashlib.sha256(normalize_recovery_code(code).encode("utf-8")).hexdigest()


def verify_and_consume_recovery_code(stored_json: str, code: str) -> tuple[bool, str]:
    """校验恢复码；命中则从 JSON 列表中移除并返回剩余列表。"""
    normalized = normalize_recovery_code(code)
    if not normalized:
        return False, stored_json
    try:
        stored = json.loads(stored_json or "[]")
    except (TypeError, ValueError):
        stored = []
    if not isinstance(stored, list):
        stored = []
    stored_items = [str(item) for item in stored if isinstance(item, str)]
    target = hash_recovery_code(normalized)
    matched_index = -1
    for index, item in enumerate(stored_items):
        if hmac.compare_digest(item, target):
            matched_index = index
    if matched_index < 0:
        return False, stored_json
    remaining = stored_items[:matched_index] + stored_items[matched_index + 1 :]
    return True, json.dumps(remaining, ensure_ascii=False)
