"""
WIRE_PROTOCOL.md 生成器（从 bus 协议模型自动派生）。

职责：遍历 core/bus 的命令与事件 pydantic 模型，生成协议文档 WIRE_PROTOCOL.md；
`--check` 模式只校验文档与模型是否同步（内容不一致即退出码 1），供门禁使用。

设计约束：
- 文档**只由本脚本生成**，禁止手工编辑（文件头有同样的声明）；
- 分组名单（IPC / Run / Session）在此显式维护：Event 联合新增成员而未登记分组时
  直接报错，强制作者同时更新文档——这是协议变更的门禁，不是负担；
- 表格 Type 列与 JSON Schema 块均从 model_json_schema() 派生，本脚本不做任何
  手写示例值（示例值无法从模型诚实推导，历史版本的手写示例已随重建移除）。

用法：
    uv run python scripts/gen_protocol_doc.py            # 重新生成并覆盖
    uv run python scripts/gen_protocol_doc.py --check    # 仅校验，不一致即退出 1
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, get_args

from pydantic import BaseModel

from kama_claude.core.bus import commands as commands_mod
from kama_claude.core.bus import events as events_mod
from kama_claude.core.bus.commands import Command
from kama_claude.core.bus.envelope import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    EventPushEnvelope,
)
from kama_claude.core.bus.events import Event

ROOT = Path(__file__).resolve().parent.parent
DOC_PATH = ROOT / "WIRE_PROTOCOL.md"

# 事件分组：与 WIRE_PROTOCOL.md 的三个事件小节一一对应（按文档展示顺序排列）
_IPC_EVENTS: list[str] = ["CoreStartedEvent"]
_RUN_EVENTS: list[str] = [
    "RunStartedEvent",
    "RunFinishedEvent",
    "StepStartedEvent",
    "StepFinishedEvent",
    "ToolCallStartedEvent",
    "ToolCallFinishedEvent",
    "ToolCallFailedEvent",
    "LlmTokenEvent",
    "LlmUsageEvent",
    "LogLineEvent",
    "PermissionRequestedEvent",
    "PermissionGrantedEvent",
    "PermissionDeniedEvent",
    "SubagentStartedEvent",
    "SubagentFinishedEvent",
    "SkillInvokedEvent",
]
_SESSION_EVENTS: list[str] = [
    "SessionCreatedEvent",
    "SessionMessageReceivedEvent",
    "SessionWaitingForInputEvent",
    "SessionResumedEvent",
    "SessionClosedEvent",
    "ContextCompactedEvent",
]

# 错误码表：code 常量取自 envelope.py（防漂移），含义为静态描述
_ERROR_CODE_ROWS: list[tuple[int, str, str]] = [
    (PARSE_ERROR, "Parse Error", "Invalid JSON received"),
    (INVALID_REQUEST, "Invalid Request", "Missing required JSON-RPC fields"),
    (METHOD_NOT_FOUND, "Method Not Found", "Unknown method"),
    (INVALID_PARAMS, "Invalid Params", "Parameter validation failed"),
    (INTERNAL_ERROR, "Internal Error", "Handler raised an unhandled exception"),
    (-32000, "Application Error", "e.g. another run already in progress"),
]


# 收集某模块内定义的全部 pydantic 模型（按源码定义顺序，保证文档顺序稳定）
def _module_models(module: Any) -> list[type[BaseModel]]:
    models: list[type[BaseModel]] = []
    for name, obj in vars(module).items():
        if (
            isinstance(obj, type)
            and issubclass(obj, BaseModel)
            and obj.__module__ == module.__name__
        ):
            models.append(obj)
        _ = name  # vars() 迭代解包占位，保持只依赖定义顺序
    return models


# 把单个 JSON Schema 属性渲染为文档 Type 列的可读类型名
def _render_type(prop: dict[str, Any]) -> str:
    if "const" in prop:
        # 本协议所有 const 都是字符串字面量判别符（type / kind）
        const = prop["const"]
        return type(const).__name__ if not isinstance(const, str) else "string"
    if "anyOf" in prop:
        parts = [
            _render_type(p) if isinstance(p, dict) else str(p)
            for p in prop["anyOf"]
            if isinstance(p, dict) and p.get("type") != "null"
        ]
        has_null = any(isinstance(p, dict) and p.get("type") == "null" for p in prop["anyOf"])
        base = " | ".join(parts) if parts else "object"
        return f"{base} | null" if has_null else base
    if "enum" in prop:
        values = prop["enum"]
        return "string" if all(isinstance(v, str) for v in values) else "object"
    return str(prop.get("type", "object"))


# 渲染单个模型小节：字段表 + 完整 JSON Schema 块
def _render_model(model: type[BaseModel]) -> str:
    schema = model.model_json_schema()
    props: dict[str, Any] = schema.get("properties", {})
    required: list[str] = schema.get("required", [])
    lines: list[str] = [f"### {model.__name__}", "", "| Field | Type | Required |", "|---|---|---|"]
    for field_name, prop in props.items():
        if not isinstance(prop, dict):
            prop = {}
        typ = _render_type(prop)
        req = "yes" if field_name in required else "no"
        lines.append(f"| `{field_name}` | `{typ}` | {req} |")
    lines += ["", "```json", json.dumps(schema, indent=2), "```", ""]
    return "\n".join(lines)


# 取出判别联合（Annotated[Union[...], Discriminator]）里的全部成员模型
def _union_members(annotated: Any) -> list[type[BaseModel]]:
    origin = getattr(annotated, "__origin__", annotated)
    return [m for m in get_args(origin) if isinstance(m, type) and issubclass(m, BaseModel)]


# 校验事件分组覆盖完整性：联合里每个事件必须恰属一个分组
def _ensure_groups_cover_union() -> None:
    union_names = {m.__name__ for m in _union_members(Event)}
    grouped = {n for group in (_IPC_EVENTS, _RUN_EVENTS, _SESSION_EVENTS) for n in group}
    missing = union_names - grouped
    unknown = grouped - union_names
    if missing or unknown:
        raise SystemExit(
            f"事件分组与 Event 联合不同步：未分组={sorted(missing)} 未登记={sorted(unknown)}；"
            "请在 gen_protocol_doc.py 的分组名单中同步后重新生成文档"
        )
    command_names = {m.__name__ for m in _union_members(Command)}
    module_names = {m.__name__ for m in _module_models(commands_mod)}
    absent = command_names - module_names
    if absent:
        raise SystemExit(f"命令模型缺失文档来源：{sorted(absent)}")


# 生成完整文档内容
def build_doc() -> str:
    _ensure_groups_cover_union()
    parts: list[str] = [
        "# Wire Protocol",
        "",
        "> Generated by `scripts/gen_protocol_doc.py`. **Do not edit manually.**",
        "",
        "## Transport",
        "",
        "- TCP loopback `127.0.0.1:7437` (override via `KAMA_HOST` / `KAMA_PORT`)",
        "- Each message is one `\\n`-terminated JSON line (NDJSON)",
        "- Commands use JSON-RPC 2.0 (client → server); "
        "Events use `kind=event` envelope (server → client)",
        "",
        "## Commands",
        "",
        "All commands are sent as JSON-RPC 2.0 requests. "
        "The `type` field inside `params` is used for routing.",
        "",
    ]
    for model in _module_models(commands_mod):
        parts.append(_render_model(model))
    parts += [
        "## Server Push",
        "",
        "Events pushed from daemon to subscribed clients over the same TCP connection.",
        "",
        _render_model(EventPushEnvelope),
        "## IPC Events",
        "",
        "Events sent over the IPC socket (daemon → client).",
        "",
    ]
    by_name = {m.__name__: m for m in _module_models(events_mod)}
    for group, intro in (
        (
            _RUN_EVENTS,
            "Events written to `runs/<run_id>/events.jsonl` "
            "and forwarded over IPC to subscribed clients.",
        ),
        (_SESSION_EVENTS, None),
    ):
        if intro:
            parts.append("## Run Events")
            parts.append("")
            parts.append(intro)
            parts.append("")
        else:
            parts.append("## Session Events")
            parts.append("")
        for name in group:
            model = by_name.get(name)
            if model is None:
                raise SystemExit(f"分组名单中的事件在 bus.events 中不存在：{name}")
            parts.append(_render_model(model))
    parts += [
        "## Error Codes",
        "",
        "| Code | Name | Meaning |",
        "|------|------|---------|",
    ]
    for code, name, meaning in _ERROR_CODE_ROWS:
        parts.append(f"| {code} | {name} | {meaning} |")
    return "\n".join(parts) + "\n"


# 主入口：生成文档；--check 时仅比对不写盘，不一致以退出码 1 报告
def main() -> None:
    check = "--check" in sys.argv[1:]
    content = build_doc()
    if check:
        current = DOC_PATH.read_text(encoding="utf-8") if DOC_PATH.exists() else ""
        if current != content:
            print(
                "WIRE_PROTOCOL.md 与 bus 模型不同步：请运行 "
                "`uv run python scripts/gen_protocol_doc.py` 重新生成"
            )
            raise SystemExit(1)
        print("WIRE_PROTOCOL.md 与 bus 模型同步")
        return
    DOC_PATH.write_text(content, encoding="utf-8")
    print(f"WIRE_PROTOCOL.md 已生成（{len(content.splitlines())} 行）")


if __name__ == "__main__":
    main()
