"""Session-scoped model preset metadata."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TypedDict, cast

from nanobot.providers.registry import find_by_name

# Session.metadata is public SDK data, so internal selectors use a reserved namespace.
SESSION_MODEL_PRESET_METADATA_KEY = "_nanobot_model_preset"
SESSION_REASONING_METADATA_KEY = "_nanobot_reasoning_effort"


class ChatReasoningOptions(TypedDict):
    """聊天允许覆盖的档位及服务商声明的默认值。"""

    levels: list[str]
    default_effort: str | None


def chat_reasoning_options(provider: str, model: str) -> ChatReasoningOptions | None:
    """按固定的聊天档位顺序取模型能力的交集，默认档用空值表示。"""
    spec = find_by_name(provider)
    model_info = spec.model_metadata(model) if spec else None
    if model_info is None:
        return None
    levels = [effort for effort in ("low", "high", "max") if effort in model_info.reasoning_efforts]
    return {"levels": levels, "default_effort": model_info.default_reasoning_effort} if levels else None


class SessionReasoningSelection(TypedDict):
    """绑定到具体模型和服务商的聊天档位，空值恢复预设。"""

    model: str
    provider: str
    effort: str | None


def parse_session_reasoning(value: object) -> SessionReasoningSelection | None:
    """读取消息或会话元数据中的档位，实际模型能力在接纳回合时确认。"""
    if not isinstance(value, Mapping):
        return None
    fields = cast(Mapping[object, object], value)
    model, provider, effort = fields.get("model"), fields.get("provider"), fields.get("effort")
    if not isinstance(model, str) or not model or not isinstance(provider, str) or not provider:
        return None
    if "effort" not in fields or (effort is not None and not isinstance(effort, str)):
        return None
    return {"model": model, "provider": provider, "effort": effort}


def model_preset_from_metadata(metadata: object) -> str | None:
    """Read the canonical session preset name from persisted metadata."""
    if not isinstance(metadata, Mapping):
        return None
    typed_metadata = cast(Mapping[object, object], metadata)
    if SESSION_MODEL_PRESET_METADATA_KEY not in typed_metadata:
        return None
    value = typed_metadata[SESSION_MODEL_PRESET_METADATA_KEY]
    if not isinstance(value, str) or not value.strip():
        raise ValueError("session model preset must be a non-empty string")
    return value.strip()
