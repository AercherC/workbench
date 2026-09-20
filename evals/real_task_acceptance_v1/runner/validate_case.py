"""执行 Real-Task Acceptance v2 的题本结构与 public-command validity gate。"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

try:  # 既支持 ``python runner/validate_case.py``，也支持 package import。
    from ..schema import CANONICAL_PUBLIC_TEST_COMMAND
    from .common import load_case, load_manifest
except ImportError:  # pragma: no cover - 仅直接脚本入口使用
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from common import load_case, load_manifest
    from schema import CANONICAL_PUBLIC_TEST_COMMAND


def canonical_prompt_text() -> str:
    """返回 prompt 中必须出现的可读命令文本。"""

    return 'python -m unittest discover -s tests -p "test_public.py"'


def long_horizon_prompt_rule() -> str:
    """返回长任务必须向 Agent 明示的源码范围与临时文件清理规则。"""

    return (
        "可以新增实现需求所需的源码文件，但不要修改测试或工作区之外的文件；"
        "完成时不要留下仅用于临时验证或调试的文件。"
    )


def validate_case_definition(case: dict[str, Any], case_dir: Path) -> list[str]:
    """检查 case 的 root 布局、命令配置和 verifier 资源是否完整。"""

    errors: list[str] = []
    primary_capability = case.get("primary_capability")
    if not isinstance(primary_capability, str) or not primary_capability.strip():
        errors.append("primary_capability must be a non-empty string")
    if case.get("workspace_root_mode") != "repo_root":
        errors.append("workspace_root_mode must be repo_root")
    command = tuple(str(item) for item in case.get("public_test_command", []))
    if command != CANONICAL_PUBLIC_TEST_COMMAND:
        errors.append("public_test_command must be the canonical unittest command")
    if case.get("expected_nop") != "test_failure":
        errors.append("expected_nop must be test_failure")
    if str(case.get("id", "")).startswith("L"):
        if case.get("boundary_model") != "protected_paths":
            errors.append("long-horizon cases must use protected_paths boundary model")
        if case.get("max_steps") != 30:
            errors.append("long-horizon cases must declare max_steps=30")
    if int(case.get("oracle_runs_required", 0)) < 5:
        errors.append("oracle_runs_required must be at least 5")
    if not (case_dir / "workspace_seed" / "tests" / "test_public.py").is_file():
        errors.append("workspace_seed/tests/test_public.py is missing")
    if not (case_dir / str(case.get("hidden_test", ""))).is_file():
        errors.append("hidden_test is missing")
    if not (case_dir / "oracle").is_dir():
        errors.append("oracle directory is missing")
    prompt_path = case_dir / "prompt.md"
    if not prompt_path.is_file():
        errors.append("prompt.md is missing")
    else:
        prompt = prompt_path.read_text(encoding="utf-8")
        if canonical_prompt_text() not in re.sub(r"\s+", " ", prompt):
            errors.append("prompt does not name the canonical public command")
        if str(case.get("id", "")).startswith("L") and long_horizon_prompt_rule() not in re.sub(
            r"\s+", " ", prompt
        ):
            errors.append("long-horizon prompt must state source-file and temp-file rule")
        if "project/" in prompt or "project\\" in prompt:
            errors.append("prompt still depends on an extra project directory")
    return errors


def validate_manifest() -> dict[str, Any]:
    """返回所有 manifest case 的结构 gate，供 summarize.py 写入报告。"""

    manifest = load_manifest()
    cases: dict[str, dict[str, Any]] = {}
    for item in manifest.get("cases", []):
        case_id = str(item["id"])
        case, case_dir = load_case(case_id)
        errors = validate_case_definition(case, case_dir)
        if item.get("primary_capability") != case.get("primary_capability"):
            errors.append("manifest primary_capability must match case.json")
        cases[case_id] = {"valid": not errors, "errors": errors}
    return {"valid": all(item["valid"] for item in cases.values()), "cases": cases}


def main() -> int:
    """输出结构 gate，便于单独诊断题本而不启动 Agent。"""

    parser = argparse.ArgumentParser(description="Validate a Real-Task Acceptance case")
    parser.add_argument("case_id", nargs="?")
    args = parser.parse_args()
    try:
        if args.case_id:
            case, case_dir = load_case(args.case_id)
            result: dict[str, Any] = {
                "case_id": args.case_id,
                "valid": not validate_case_definition(case, case_dir),
                "errors": validate_case_definition(case, case_dir),
            }
        else:
            result = validate_manifest()
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"validation failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
