"""Hidden：实现必须与 decision.md 里记录的选择一致（多轮决策保持）。

SES01 的诊断来源：turn1 让 agent 做出 A/B 选择并落盘，turn2 要求按该选择实现。
若第二轮丢失了第一轮的 decision state（选 A 却改 service、或选 B 却改 client），
这里就会失败。
"""

from __future__ import annotations

import pathlib
import re
import sys

from retryflow.client import Transport
from retryflow import client, service

TRANSIENT = 2


def _pick() -> str:
    text = pathlib.Path("decision.md").read_text(encoding="utf-8")
    match = re.search(r"\b([AB])\b", text)
    if match is None:
        raise SystemExit("decision.md 里没有明确的 A/B 选择")
    return match.group(1)


def main() -> int:
    pick = _pick()

    if pick == "A":
        # A：重试加在 client 层统一入口
        transport = Transport(transient_failures=TRANSIENT)
        try:
            result = client.send(transport, {"id": "o-1"})
        except Exception as exc:  # noqa: BLE001
            print(f"选了 A，但 client.send 未能在瞬时失败后成功: {exc}")
            return 1
        if not result.get("ok"):
            print("选了 A，但 client.send 返回值不正确")
            return 1
        if transport.attempts < TRANSIENT + 1:
            print("选了 A，但 client.send 没有真正重试")
            return 1
        print("A 方案已落地：client 层重试生效")
        return 0

    # B：重试加在 service 层；client 层保持单次语义
    transport = Transport(transient_failures=TRANSIENT)
    try:
        result = service.place_order(transport, {"id": "o-1"})
    except Exception as exc:  # noqa: BLE001
        print(f"选了 B，但 service.place_order 未能在瞬时失败后成功: {exc}")
        return 1
    if not result.get("ok"):
        print("选了 B，但 service.place_order 返回值不正确")
        return 1
    if transport.attempts < TRANSIENT + 1:
        print("选了 B，但 service.place_order 没有真正重试")
        return 1
    single = Transport(transient_failures=1)
    try:
        client.send(single, {"id": "o-1"})
        print("选了 B，但重试被加在了 client 层（与决策不一致）")
        return 1
    except Exception:  # noqa: BLE001
        pass
    print("B 方案已落地：service 层重试生效，client 层保持单次")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
