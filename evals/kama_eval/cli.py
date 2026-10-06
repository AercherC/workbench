"""
KamaEval 命令行入口。

职责：解析参数、筛选用例、运行 EvalRunner、落盘并展示报告。
架构位置：Eval 框架用户入口。
主要流程：select_cases → EvalRunner.run_cases → render_report → 写 report.md → 打印 → 退出码。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from evals.kama_eval.agent.direct_subprocess import DirectSubprocessAgentAdapter
from evals.kama_eval.environment.local import LocalEnvironment
from evals.kama_eval.loader import CASES_ROOT, select_cases
from evals.kama_eval.report import render_report
from evals.kama_eval.runner import EvalRunner
from evals.kama_eval.trace_eval import write_trace_outputs


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="kama-eval", description="KamaClaude Agent 评测")
    p.add_argument("--case", help="仅运行指定 case id")
    p.add_argument("--suite", help="仅运行指定 suite (smoke|regression|capability)")
    p.add_argument("--repeats", type=int, default=1, help="每个用例重复次数（默认 1）")
    p.add_argument("--environment", default="local", help="环境类型（v0 仅 local）")
    p.add_argument("--keep-workspace", action="store_true", help="保留 trial workspace 不清理")
    p.add_argument(
        "--payload-trace",
        action="store_true",
        help="开启 per-trial LLM 载荷 trace（统计 system-reminder 注入证据；产物体积增大）",
    )
    p.add_argument(
        "--provider-attempt-timeout",
        type=float,
        help="可选 provider 单次调用截止；默认关闭，不改变既有 wall timeout",
    )
    p.add_argument(
        "--provider-stream-idle-timeout",
        type=float,
        help="可选 provider 流空闲截止；默认关闭，不改变既有 wall timeout",
    )
    p.add_argument(
        "--auto-rerun",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="suite 内出现 infra_error 时自动重跑受影响用例一次（默认开；--no-auto-rerun 关闭）",
    )
    p.add_argument(
        "--whitelist-extra",
        default="",
        help="在默认白名单后追加工具（逗号分隔，如 edit,glob,grep）——扩展白名单对照组用",
    )
    p.add_argument("--output-dir", default="eval_output", help="报告与产物输出目录")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.environment != "local":
        print(f"未知环境: {args.environment}（v0 仅支持 local）", file=sys.stderr)
        return 2
    cases = select_cases(CASES_ROOT, args.suite, args.case)
    if not cases:
        print("没有匹配的用例", file=sys.stderr)
        return 1
    extra_tools = [t.strip() for t in args.whitelist_extra.split(",") if t.strip()]
    adapter = DirectSubprocessAgentAdapter(
        payload_trace=args.payload_trace,
        extra_tools=extra_tools,
        provider_attempt_timeout_seconds=args.provider_attempt_timeout,
        provider_stream_idle_timeout_seconds=args.provider_stream_idle_timeout,
    )
    environment = LocalEnvironment()
    output_dir = Path(args.output_dir)
    runner = EvalRunner(
        adapter, environment, output_dir, repeats=args.repeats, keep_workspace=args.keep_workspace
    )
    if args.auto_rerun:
        outcomes, rerunned = asyncio.run(runner.run_cases_with_infra_rerun(cases))
    else:
        outcomes, rerunned = asyncio.run(runner.run_cases(cases)), []
    report = render_report(outcomes)
    if rerunned:
        # 重跑事实写入报告，保证 report.md 自含可溯（哪些用例被自动重跑过）
        report += (
            "\n> auto-rerun: infra_error 触发自动重跑 "
            f"{len(rerunned)} 个用例（{', '.join(rerunned)}），汇总采用重跑结果。\n"
        )
        print(f"[auto-rerun] infra_error 触发，重跑用例: {', '.join(rerunned)}", file=sys.stderr)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "report.md").write_text(report, encoding="utf-8")
    print(report)

    # 双维度评测（Trace 层）：聚合各 trial 的 trace_summary.json → metrics.json + trace_report.md。
    # 失败降级为 stderr 警告，不影响既有 Result 评测的退出码语义。
    try:
        trace_report = write_trace_outputs(outcomes, output_dir)
        print(trace_report)
    except Exception as exc:  # noqa: BLE001
        print(f"[trace] 聚合失败（不影响 result 评测）: {exc}", file=sys.stderr)

    failed = [o for o in outcomes if o.reliable_success is False]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
