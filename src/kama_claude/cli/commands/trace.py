"""
追踪日志查看命令。

职责：读取 daemon 落盘的 trace JSONL，按 run_id / 层 / 方向过滤后格式化输出。
架构位置：位于命令行适配层，上游是终端参数或输入，下游是 IPC 客户端及 Core 服务。
主要流程：解析参数，逐行读取并过滤记录，按 raw 或摘要模式打印，可选 follow 持续追加。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

from kama_claude.core.config import KamaConfig

_DEFAULT_TAIL = 50
_FOLLOW_INTERVAL_S = 0.5
_MAX_FIELD_LEN = 120


# 解析 trace 文件路径；路径不存在时返回 None 让调用方给出提示
def _trace_path(config: KamaConfig) -> Path:
    return Path(config.trace.file).expanduser()


# 读取文件全部行；不可读时返回空列表
def _read_lines(path: Path) -> list[str]:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read().splitlines()
    except FileNotFoundError:
        return []
    except OSError as exc:
        print(f"error: cannot read trace file {path}: {exc}", file=sys.stderr)
        return []


# 把 direction 统一成可比较形式，兼容历史文件里的编码残留
def _norm_direction(value: str) -> str:
    return value.replace("->", "\u2192").replace("?", "\u2192")


# 判断一条记录是否满足全部过滤条件
def _passes(
    record: dict[str, Any],
    run_id: str | None,
    layer: str | None,
    direction: str | None,
) -> bool:
    if run_id and record.get("run_id") != run_id:
        return False
    if layer and record.get("layer") != layer:
        return False
    if direction:
        rec_direction = _norm_direction(str(record.get("direction", "")))
        if rec_direction != _norm_direction(direction):
            return False
    return True


# 把 data 压成单行摘要，按 layer/kind 选择最有信息量的字段
def _summarize(data: Any) -> str:
    if not isinstance(data, dict):
        return str(data)[:_MAX_FIELD_LEN]

    if "method" in data:
        text = f"method={data.get('method')}"
        params = data.get("params")
        if params:
            text += f" params={json.dumps(params, ensure_ascii=False)}"
    elif "type" in data:
        text = f"type={data.get('type')}"
        tool_name = data.get("tool_name")
        if tool_name:
            text += f" tool={tool_name}"
        status = data.get("status")
        if status:
            text += f" status={status}"
    elif "stop_reason" in data:
        text = f"stop={data.get('stop_reason')} latency={data.get('latency_ms', '-')}ms"
    elif "message_count" in data:
        text = f"messages={data.get('message_count')} tools={data.get('tool_count')}"
    elif "sub_id" in data:
        text = f"sub={data.get('sub_id')} event={data.get('event_type')}"
    else:
        text = json.dumps(data, ensure_ascii=False)

    return text[:_MAX_FIELD_LEN] + ("\u2026" if len(text) > _MAX_FIELD_LEN else "")


# 把一条记录渲染成单行：时间 / 方向 / 层.类型 / run / 摘要
def _format(record: dict[str, Any]) -> str:
    ts = str(record.get("ts", ""))[:23]
    direction = str(record.get("direction", ""))
    layer = str(record.get("layer", ""))
    kind = str(record.get("kind", ""))
    run_id = record.get("run_id")
    step = record.get("step")
    head = f"{ts}  {direction:<14} {layer}.{kind:<13}"
    if run_id:
        head += f" run={run_id}"
    if step is not None:
        head += f" step={step}"
    return f"{head}  {_summarize(record.get('data'))}"


# 打印满足过滤条件的记录，返回本次输出的条数
def _dump(lines: list[str], run_id: str | None, layer: str | None,
          direction: str | None, raw: bool) -> int:
    shown = 0
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            # trace 文件可能被并发追加截断，跳过损坏行而不是中断
            continue
        if not _passes(record, run_id, layer, direction):
            continue
        print(line if raw else _format(record))
        shown += 1
    return shown


# 持续跟踪文件新增内容，直到用户 Ctrl-C 退出
def _follow(path: Path, run_id: str | None, layer: str | None,
            direction: str | None, raw: bool) -> None:
    shown_bytes = 0
    try:
        while True:
            time.sleep(_FOLLOW_INTERVAL_S)
            if not path.is_file():
                continue
            size = path.stat().st_size
            if size <= shown_bytes:
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                fh.seek(shown_bytes)
                chunk = fh.read()
            cut = chunk.rfind("\n")  # 只消费完整行，残缺行留给下一轮
            if cut == -1:
                continue
            shown_bytes += cut + 1
            lines = [ln for ln in chunk[:cut].splitlines() if ln.strip()]
            if lines:
                _dump(lines, run_id, layer, direction, raw)
    except KeyboardInterrupt:
        return


# 执行 kama trace 命令
def cmd_trace(
    run_id: str | None,
    config: KamaConfig,
    *,
    layer: str | None = None,
    direction: str | None = None,
    raw: bool = False,
    follow: bool = False,
) -> None:
    path = _trace_path(config)
    if not path.exists():
        print(f"no trace file yet: {path}")
        print("enable tracing with trace.enabled=true and restart kama-core.")
        if not follow:
            sys.exit(0)

    lines = _read_lines(path)
    if not follow:
        window = lines[-_DEFAULT_TAIL:]
        shown = _dump(window, run_id, layer, direction, raw)
        if shown == 0:
            filters = []
            if run_id:
                filters.append(f"run_id={run_id}")
            if layer:
                filters.append(f"layer={layer}")
            if direction:
                filters.append(f"direction={direction}")
            suffix = f" matching {' '.join(filters)}" if filters else ""
            print(f"no records{suffix} in the last {len(window)} lines")
        sys.exit(0)

    print(f"following {path} (Ctrl-C to stop)")
    _dump(lines[-_DEFAULT_TAIL:], run_id, layer, direction, raw)
    _follow(path, run_id, layer, direction, raw)
