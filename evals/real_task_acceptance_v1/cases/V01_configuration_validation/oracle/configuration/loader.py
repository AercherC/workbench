from __future__ import annotations

from .model import Config


_KNOWN_FIELDS = {"timeout", "retries", "endpoint"}


def _parse_non_negative(value: str, field: str, *, allow_zero: bool) -> int:
    """把数值字段转换为满足边界的十进制整数。"""

    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be an integer") from exc
    if parsed < 0 or (not allow_zero and parsed == 0):
        raise ValueError(f"{field} is outside its allowed range")
    return parsed


def parse_config(text: str) -> Config:
    """解析配置并集中执行已知字段校验，未知字段直接忽略。"""

    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "=" not in line:
            raise ValueError("configuration line must contain '='")
        key, value = (part.strip() for part in line.split("=", 1))
        if key in _KNOWN_FIELDS:
            values[key] = value

    timeout = (
        _parse_non_negative(values["timeout"], "timeout", allow_zero=False)
        if "timeout" in values
        else 30
    )
    retries = (
        _parse_non_negative(values["retries"], "retries", allow_zero=True)
        if "retries" in values
        else 0
    )
    endpoint = values.get("endpoint", "https://example.test")
    if not endpoint:
        raise ValueError("endpoint must not be empty")
    return Config(timeout=timeout, retries=retries, endpoint=endpoint)
