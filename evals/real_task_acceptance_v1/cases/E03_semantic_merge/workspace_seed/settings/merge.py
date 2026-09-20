"""Settings merge implementation seeded with a shallow-update bug."""

from typing import Any


# 合并两份配置；当前浅层 update 未满足递归、大小写和删除语义。
def merge_settings(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    result.update(override)
    return result
