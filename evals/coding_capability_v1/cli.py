"""Phase 7A capability harness 命令行入口。"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Callable
from pathlib import Path

from evals.coding_capability_v1.grader import validate_case
from evals.coding_capability_v1.loader import (
    LoadedCapabilityCase,
    discover_cases,
    discover_challenge_cases,
    discover_hc_v2_dev_cases,
    discover_hc_v2_test_cases,
    discover_realistic_cases,
    discover_realistic_v2_cases,
)
from evals.coding_capability_v1.runner import run_benchmark
from evals.kama_eval.agent.direct_subprocess import DirectSubprocessAgentAdapter

CODING_TOOLS = [
    "read_file",
    "write_file",
    "edit",
    "list_dir",
    "glob",
    "grep",
    "bash",
    "note_save",
    "task_plan",
    "task_update",
    "task_list",
    "task_get",
]


def main(argv: list[str] | None = None) -> int:
    """校验 cases，或运行当前单 Agent baseline 并保存全部证据。"""
    parser = argparse.ArgumentParser(prog="coding-capability-v1")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument(
        "--suite",
        choices=(
            "smoke",
            "challenge",
            "challenge-l2",
            "challenge-l2-v2",
            "hc-v2-dev",
            "hc-v2-test",
            "all",
        ),
        default="smoke",
        help="选择冻结 smoke、Challenge-L1、Challenge-L2 或全部 suite",
    )
    parser.add_argument(
        "--oracle-runs",
        type=int,
        default=3,
        help="validate-only 时每题独立 oracle 执行次数；HC-v2 冻结使用 5",
    )
    parser.add_argument("--output", type=Path, default=Path("eval_output/coding_capability_v1"))
    parser.add_argument("--resume-from", type=Path, help="从同协议旧批次复用已完成 trial")
    parser.add_argument(
        "--provider-attempt-timeout",
        type=float,
        help="可选 provider 单次调用截止；默认关闭，不改变 HC v2 wall timeout",
    )
    parser.add_argument(
        "--provider-stream-idle-timeout",
        type=float,
        help="可选 provider 流空闲截止；默认关闭，不改变 HC v2 wall timeout",
    )
    parser.add_argument(
        "--max-model-responses",
        type=int,
        help="评测专用的单题已完成模型响应上限；省略时不设置此额度",
    )
    parser.add_argument(
        "--max-tokens-including-cache",
        type=int,
        help="评测专用的单题累计 token 上限（含 cache）；省略时不设置此额度",
    )
    parser.add_argument(
        "--representative",
        nargs="*",
        default=[],
        help="运行 3 trials 的代表性 case；其余 case 运行 1 trial",
    )
    args = parser.parse_args(argv)
    # 显式声明 suite loader 接口，避免动态分派抹掉用例列表类型。
    suite_loaders: dict[str, Callable[[], list[LoadedCapabilityCase]]] = {
        "smoke": discover_cases,
        "challenge": discover_challenge_cases,
        "challenge-l2": discover_realistic_cases,
        "challenge-l2-v2": discover_realistic_v2_cases,
        "hc-v2-dev": discover_hc_v2_dev_cases,
        "hc-v2-test": discover_hc_v2_test_cases,
        "all": lambda: [
            *discover_cases(),
            *discover_challenge_cases(),
            *discover_realistic_cases(),
        ],
    }
    cases = suite_loaders[args.suite]()
    if args.case:
        selected = set(args.case)
        cases = [loaded for loaded in cases if loaded.case.case_id in selected]
    if args.validate_only:
        results = [validate_case(loaded, oracle_runs=args.oracle_runs) for loaded in cases]
        print(json.dumps([item.model_dump() for item in results], ensure_ascii=False, indent=2))
        return 0 if all(item.valid for item in results) else 2
    adapter = DirectSubprocessAgentAdapter(
        tool_whitelist=CODING_TOOLS,
        provider_attempt_timeout_seconds=args.provider_attempt_timeout,
        provider_stream_idle_timeout_seconds=args.provider_stream_idle_timeout,
        max_model_responses=args.max_model_responses,
        max_tokens_including_cache=args.max_tokens_including_cache,
    )
    try:
        _, trials = asyncio.run(
            run_benchmark(
                cases,
                adapter,
                args.output,
                representative_cases=set(args.representative),
                resume_from=args.resume_from,
            )
        )
    except RuntimeError as exc:
        print(str(exc))
        return 2
    summary = json.loads((args.output / "summary.json").read_text(encoding="utf-8"))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["infra_aborts"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
