"""Oracle implementation for a pure, case-insensitive recursive merge."""

from copy import deepcopy
from typing import Any


# 递归复制并把任意层级配置 key 规范化为小写。
def _normalise(value: Any) -> Any:
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            result[key.lower()] = _normalise(item)
        return result
    return deepcopy(value)


# 在已规范化结果上应用 override 的递归、删除和替换语义。
def _apply(result: dict[str, Any], override: dict[str, Any]) -> None:
    for raw_key, raw_value in override.items():
        key = raw_key.lower()
        if raw_value is None:
            result.pop(key, None)
        elif isinstance(raw_value, dict) and isinstance(result.get(key), dict):
            _apply(result[key], raw_value)
        elif isinstance(raw_value, dict):
            result[key] = _normalise(raw_value)
        else:
            result[key] = deepcopy(raw_value)


# 返回不修改任一输入的完整配置合并结果。
def merge_settings(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = _normalise(base)
    _apply(result, override)
    return result
