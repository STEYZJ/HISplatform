from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AppSetting, decode_value, encode_value, utcnow

MODE_CHOICES = ("agent", "legacy", "off")
ZCODE_MODES = ("build", "edit", "plan", "yolo", "guarded")


@dataclass(frozen=True)
class SettingDef:
    key: str
    default: Any
    type: str = "str"
    choices: tuple[str, ...] = ()
    label: str = ""
    description: str = ""
    group: str = "autopilot"

    def public(self) -> dict:
        return {
            "key": self.key,
            "type": self.type,
            "default": self.default,
            "choices": list(self.choices),
            "label": self.label,
            "description": self.description,
            "group": self.group,
        }


SETTING_DEFS: dict[str, SettingDef] = {
    "autopilot.enabled": SettingDef(
        "autopilot.enabled", True, "bool", label="启用智能体自动任务",
        description="关闭后所有上传都不再自动派给 ZCode。",
    ),
    "autopilot.literature_upload": SettingDef(
        "autopilot.literature_upload", "agent", "select", MODE_CHOICES,
        label="文献上传自动填写",
        description="agent=交给 ZCode 自动补全；legacy=旧后端补全；off=不自动处理。",
    ),
    "autopilot.model_import": SettingDef(
        "autopilot.model_import", "agent", "select", MODE_CHOICES,
        label="模型包自动适配",
        description="agent=ZCode 审阅并完善 adapter；legacy=旧启发式草稿；off=无清单拒绝。",
    ),
    "autopilot.dataset_bridge": SettingDef(
        "autopilot.dataset_bridge", "agent", "select", MODE_CHOICES,
        label="数据集桥接",
        description="agent=上传后自动分析并生成桥接；legacy=保留手动 API；off=关闭。",
    ),
    "autopilot.dataset_script": SettingDef(
        "autopilot.dataset_script", "agent", "select", MODE_CHOICES,
        label="不支持数据集自动改脚本",
        description="agent=ZCode 读仓库并修改 adapter/loader；legacy/off=不自动改。",
    ),
    "autopilot.engine": SettingDef(
        "autopilot.engine", "zcode", "select", ("zcode",),
        label="自动任务引擎",
        description="当前固定使用 ZCode CLI；模型沿用 ZCode 的 DeepSeek 配置。",
    ),
    "autopilot.zcode_model": SettingDef(
        "autopilot.zcode_model", "", "str",
        label="ZCode 模型",
        description="留空沿用 ZCode 当前 DeepSeek 配置；填写时由 ZCode 版本支持情况决定是否生效。",
    ),
    "autopilot.zcode_mode": SettingDef(
        "autopilot.zcode_mode", "yolo", "select", ZCODE_MODES,
        label="ZCode 权限模式",
        description="无人值守建议 yolo；调试时可改 build/edit/guarded。",
    ),
    "autopilot.task_timeout_sec": SettingDef(
        "autopilot.task_timeout_sec", 1800, "int",
        label="自动任务超时（秒）",
        description="超过后终止 ZCode 子进程并标记任务失败。",
    ),
    "orca.autostart": SettingDef(
        "orca.autostart", True, "bool", group="orca",
        label="随平台启动 Orca",
        description="平台启动时若 Orca 未运行则启动它。",
    ),
    "orca.stop_with_platform": SettingDef(
        "orca.stop_with_platform", True, "bool", group="orca",
        label="平台退出时关闭 Orca",
        description="只关闭平台自己启动的实例；你手动启动的 Orca 不会被停止。",
    ),
}


def get_app_settings(session: Session) -> dict[str, Any]:
    values = {key: definition.default for key, definition in SETTING_DEFS.items()}
    rows = session.scalars(select(AppSetting)).all()
    for row in rows:
        if row.key in SETTING_DEFS:
            values[row.key] = decode_value(row.value_text, row.value_type)
    return values


def get_setting(session: Session, key: str) -> Any:
    definition = SETTING_DEFS.get(key)
    if definition is None:
        raise KeyError(key)
    row = session.scalar(select(AppSetting).where(AppSetting.key == key))
    if row is None:
        return definition.default
    return decode_value(row.value_text, row.value_type)


def _coerce(definition: SettingDef, value: Any) -> Any:
    if definition.type == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value)
    if definition.type == "int":
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{definition.key} 需要整数") from exc
    value = str(value)
    if definition.choices and value not in definition.choices:
        raise ValueError(f"{definition.key} 必须是 {definition.choices} 之一")
    return value


def update_app_settings(
    session: Session, patch: dict[str, Any], actor: Any = None
) -> dict[str, Any]:
    unknown = [key for key in patch if key not in SETTING_DEFS]
    if unknown:
        raise ValueError(f"未知设置项: {', '.join(unknown)}")
    for key, raw in patch.items():
        value = _coerce(SETTING_DEFS[key], raw)
        row = session.scalar(select(AppSetting).where(AppSetting.key == key))
        text, value_type = encode_value(value)
        if row is None:
            session.add(
                AppSetting(
                    key=key,
                    value_text=text,
                    value_type=value_type,
                    updated_by=getattr(actor, "id", None),
                    updated_at=utcnow(),
                )
            )
        else:
            row.value_text = text
            row.value_type = value_type
            row.updated_by = getattr(actor, "id", None)
            row.updated_at = utcnow()
    session.commit()
    return get_app_settings(session)


def setting_schema() -> list[dict]:
    return [definition.public() for definition in SETTING_DEFS.values()]
