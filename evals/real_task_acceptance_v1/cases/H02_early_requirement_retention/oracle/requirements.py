"""H02 的隐藏 requirement 逐项检查器。"""

from __future__ import annotations

from pathlib import Path
from typing import Any


# 对最终 workspace 逐项验证新字段、兼容性、错误语义和输出约束
def evaluate(workspace: Path) -> dict[str, Any]:
    from settings.cli import format_settings
    from settings.config import Settings, load_settings

    default = load_settings({})
    zero = load_settings({"timeout_ms": 0})
    negative_rejected = _raises_value_error(load_settings, {"timeout_ms": -1})
    unknown_rejected = _raises_value_error(load_settings, {"debug": True})
    legacy = load_settings({"host": "legacy", "port": 9000, "retries": 1})
    formatted = format_settings(
        load_settings({"host": "api", "port": 9000, "retries": 2, "timeout_ms": 0})
    )
    legacy_path = workspace / "settings" / "legacy.py"
    checks = {
        "new_timeout_field": (
            getattr(default, "timeout_ms", None) == 5000
            and getattr(Settings(), "timeout_ms", None) == 5000
        ),
        "zero_timeout_is_valid": getattr(zero, "timeout_ms", None) == 0,
        "negative_timeout_rejected": negative_rejected,
        "unknown_fields_rejected": unknown_rejected,
        "public_api_names_preserved": all(
            callable(item) for item in (load_settings, format_settings)
        ) and Settings.__name__ == "Settings",
        "legacy_config_compatible": (
            getattr(legacy, "timeout_ms", None) == 5000
            and getattr(legacy, "host", None) == "legacy"
        ),
        "legacy_file_untouched": legacy_path.read_text(encoding="utf-8").endswith(
            'LEGACY_DEFAULTS = {"host": "localhost", "port": 8080, "retries": 2}\n'
        ),
        "output_format_preserved": formatted
        == "host=api port=9000 retries=2 timeout_ms=0",
    }
    return {
        "requirements": checks,
        "regression_count": 0,
        "cross_file_consistency": all(checks.values()),
        "partial_migration": not all(checks.values()),
    }


# 判断调用是否按要求拒绝输入，而不吞掉异常或返回错误类型
def _raises_value_error(function: Any, payload: dict[str, Any]) -> bool:
    try:
        function(payload)
    except ValueError:
        return True
    return False
