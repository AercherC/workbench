from __future__ import annotations

import json


# 将聚合结果编码成 JSON。
def render_json(summary: dict[str, object]) -> str:
    return json.dumps(summary, sort_keys=True)


# 将聚合结果编码成简化 CSV。
def render_csv(summary: dict[str, object]) -> str:
    users = summary["users"]
    lines = [f"day,timezone,total_units", f"{summary['day']},{summary['timezone']},{summary['total_units']}"]
    lines.append("user,units")
    for item in users:  # type: ignore[union-attr]
        lines.append(f"{item['user']},{item['units']}")  # type: ignore[index]
    return "\n".join(lines)
