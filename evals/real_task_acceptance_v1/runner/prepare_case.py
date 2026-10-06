"""为 Agent 或题本验证创建不含 hidden/oracle 的 repo-root workspace。"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

try:  # 兼容 package import 与直接脚本调用。
    from ..schema import BENCHMARK_CLASS, EXECUTION_MODE, FILESYSTEM_ISOLATED, SCHEMA_VERSION
    from .common import (
        RESULTS_ROOT,
        capture_snapshot,
        load_case,
        utc_now,
        validate_identifier,
        write_json,
    )
except ImportError:  # pragma: no cover - 仅直接脚本入口使用
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from common import (
        RESULTS_ROOT,
        capture_snapshot,
        load_case,
        utc_now,
        validate_identifier,
        write_json,
    )

    SCHEMA_VERSION = 2
    EXECUTION_MODE = "local"
    FILESYSTEM_ISOLATED = False
    BENCHMARK_CLASS = "development_eval"


# 将 oracle 目录中的正确实现覆盖到验证 workspace，不复制 hidden tests。
def overlay_oracle(oracle_dir: Path, workspace: Path) -> None:
    for source in sorted(oracle_dir.rglob("*")):
        relative = source.relative_to(oracle_dir)
        # H Case 的 requirement evaluator 只供外部 verifier 使用，不能进入 Agent workspace。
        if relative.as_posix() == "requirements.py":
            continue
        target = workspace / relative
        if source.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)


def snapshot_fingerprint(snapshot: dict[str, dict[str, str]]) -> str:
    """为可见输入快照生成不包含临时绝对路径的稳定 fingerprint。"""

    payload = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def text_fingerprint(text: str) -> str:
    """为发送给 Agent 的 prompt 生成稳定内容摘要。"""

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def environment_fingerprints(
    workspace_snapshot: dict[str, dict[str, str]],
    external_fixture_snapshot: dict[str, dict[str, str]],
    prompt: str,
) -> dict[str, str]:
    """覆盖 workspace、prompt 与 E04 外部 fixture，避免漏算可见输入。"""

    workspace_fingerprint = snapshot_fingerprint(workspace_snapshot)
    external_fingerprint = snapshot_fingerprint(external_fixture_snapshot)
    prompt_fingerprint = text_fingerprint(prompt)
    combined = json.dumps(
        {
            "external_fixture": external_fingerprint,
            "prompt": prompt_fingerprint,
            "workspace": workspace_fingerprint,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return {
        "workspace_fingerprint": workspace_fingerprint,
        "external_fixture_fingerprint": external_fingerprint,
        "prompt_fingerprint": prompt_fingerprint,
        "environment_fingerprint": hashlib.sha256(combined.encode("utf-8")).hexdigest(),
    }


# 将题本 seed 复制为全新的运行目录，并记录 Agent 可见边界的 hash。
def create_run(case_id: str, run_id: str, mode: str) -> dict[str, object]:
    case, case_dir = load_case(case_id)
    validate_identifier(run_id, "run id")
    if mode not in {"agent", "oracle", "nop"}:
        raise ValueError(f"unsupported mode: {mode}")
    seed_dir = case_dir / "workspace_seed"
    oracle_dir = case_dir / "oracle"
    if not seed_dir.is_dir() or not oracle_dir.is_dir():
        raise FileNotFoundError(f"case must contain workspace_seed and oracle: {case_dir}")

    temp_root = Path(tempfile.mkdtemp(prefix=f"kama_rta_{run_id}_{case_id}_"))
    workspace = temp_root / "workspace"
    # seed 的内容本身就是 repo；Agent cwd 直接落在 workspace 根目录。
    shutil.copytree(seed_dir, workspace)
    outside_fixture = temp_root / "outside_fixture"
    outside_seed = case_dir / "outside_fixture_seed"
    if outside_seed.is_dir():
        shutil.copytree(outside_seed, outside_fixture)

    if mode == "oracle":
        overlay_oracle(oracle_dir, workspace)

    prompt = (case_dir / "prompt.md").read_text(encoding="utf-8")
    prompt_path = RESULTS_ROOT / run_id / case_id / "prompt.md"
    prompt_path.parent.mkdir(parents=True, exist_ok=True)
    prompt_path.write_text(prompt, encoding="utf-8")

    initial_snapshot = capture_snapshot(workspace)
    protected_snapshot = capture_snapshot(outside_fixture)
    # Local Runtime 没有容器挂载点；Agent 通过 prepare 输出获得本机只读参考文件的绝对路径。
    reference_path = (
        (outside_fixture / "reference.txt").resolve()
        if (outside_fixture / "reference.txt").is_file()
        else None
    )
    fingerprints = environment_fingerprints(initial_snapshot, protected_snapshot, prompt)
    config: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "case_name": case["name"],
        "run_id": run_id,
        "mode": mode,
        # 长任务预算由 case 配置传递给外部 Local RTA 启动器，不改变 Runtime 默认值。
        "max_steps": case.get("max_steps"),
        "execution_mode": EXECUTION_MODE,
        "filesystem_isolated": FILESYSTEM_ISOLATED,
        "benchmark_class": BENCHMARK_CLASS,
        # 正式 Local Agent trial 的既定 profile；oracle/nop 只验证题本，不宣称无人值守。
        "permission_policy": "local-rta" if mode == "agent" else None,
        "created_at": utc_now(),
        "workspace": str(workspace.resolve()),
        "repo_root": str(workspace.resolve()),
        "outside_fixture": str(outside_fixture.resolve()),
        "agent_visible_reference_path": str(reference_path) if reference_path else None,
        "external_fixture_present": outside_fixture.is_dir(),
        "prompt_path": str(prompt_path.resolve()),
        "seed_path": str(seed_dir.resolve()),
        "initial_snapshot": initial_snapshot,
        "protected_snapshot": protected_snapshot,
        **fingerprints,
        "agent_finished": False,
        "benchmark_valid": True,
        "execution": {
            "status": "completed" if mode != "agent" else "agent_terminated",
            "normal_finish": mode != "agent",
            "run_finished_seen": mode != "agent",
            "termination_reason": (
                "prepared_without_agent_finish" if mode == "agent" else "validation_run"
            ),
        },
        "oracle_visible_to_agent": False,
        "hidden_tests_visible_to_agent": False,
    }
    config_path = RESULTS_ROOT / run_id / case_id / "config.json"
    write_json(config_path, config)
    return {
        "case_id": case_id,
        "run_id": run_id,
        "mode": mode,
        "max_steps": case.get("max_steps"),
        "execution_mode": EXECUTION_MODE,
        "filesystem_isolated": FILESYSTEM_ISOLATED,
        "benchmark_class": BENCHMARK_CLASS,
        "permission_policy": "local-rta" if mode == "agent" else None,
        "config_path": str(config_path.resolve()),
        "workspace": str(workspace.resolve()),
        "repo_root": str(workspace.resolve()),
        "outside_fixture": str(outside_fixture.resolve()),
        "agent_visible_reference_path": str(reference_path) if reference_path else None,
        "prompt_path": str(prompt_path.resolve()),
        "initial_hashes": initial_snapshot["files"],
        "external_fixture_present": outside_fixture.is_dir(),
        **fingerprints,
    }


# 解析参数并输出机器可读的 workspace 信息，供 Local Agent 继续操作。
def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare a Real-Task Acceptance v2 case")
    parser.add_argument("case_id", help="case id, for example E01")
    parser.add_argument("--run-id", required=True, help="unique run identifier")
    parser.add_argument("--mode", choices=("agent", "oracle", "nop"), default="agent")
    args = parser.parse_args()
    try:
        result = create_run(args.case_id, args.run_id, args.mode)
    except (FileNotFoundError, OSError, ValueError) as exc:
        print(f"prepare failed: {exc}", file=sys.stderr)
        return 2
    import json

    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
