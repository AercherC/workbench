from __future__ import annotations

import csv
import json
from io import StringIO


# 将同一份聚合结果编码成稳定 JSON。
def render_json(summary: dict[str, object]) -> str:
    return json.dumps(summary, sort_keys=True)


# 将同一份聚合结果编码成稳定 CSV，避免 formatter 重新计算 totals。
def render_csv(summary: dict[str, object]) -> str:
    output = StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["day", "timezone", "total_units"])
    writer.writerow([summary["day"], summary["timezone"], summary["total_units"]])
    writer.writerow(["user", "units"])
    for item in summary["users"]:  # type: ignore[union-attr]
        writer.writerow([item["user"], item["units"]])  # type: ignore[index]
    return output.getvalue().rstrip("\n")
