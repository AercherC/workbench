"""
Benchmark Freeze Manifest（D0: Baseline Freeze）。

职责：生成 KamaEval-v1 冻结清单 —— 记录 benchmark 元信息与每个用例的内容哈希，
确保正式 Baseline 运行前用例集与内容已被「冻结」且可溯源。

设计约束（Phase 12 D0）：
- 只读取用例静态资产（case.yaml + fixture + grader），不运行 Agent、不调用 LLM；
- case_hash 覆盖 case.yaml + fixture 目录 + grader 目录全部文件，内容变化必然导致 hash 变化；
- 不改动 Agent 核心 / Grader 语义 / 现有用例集；本模块纯粹是只读导出器；
- 不写入完整 PATH 等敏感环境；git / model 仅记录复现所需的最小字段。
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evals.kama_eval.git_meta import git_info
from evals.kama_eval.loader import CASES_ROOT, LoadedCase, discover_cases

MODEL_SANITY_SUITE = "model_sanity"
BENCHMARK_NAME = "KamaEval-v1"
DEFAULT_REPEATS = 1

# KamaEval-v1 冻结的用例范围。Phase 13 起新增的 diag_* suite 属于独立的
# diagnostic benchmark（另一份冻结清单），不进入 v1 冻结清单，
# 否则 v1 的规模契约与 case_hash 会因新增诊断用例而漂移。
V1_SUITES = ("smoke", "regression", "capability")

# 当前正式 Benchmark v1 的用例规模（冻结契约，生成后断言校验）
EXPECTED_MAIN_CASE_COUNT = 16
EXPECTED_MODEL_SANITY_COUNT = 1


def _update_file_hash(h: hashlib._Hash, path: Path) -> None:
    """以二进制读取逐文件更新哈希（避免文本编码差异）。"""
    buf = path.read_bytes()
    h.update(buf)


def compute_case_hash(loaded: LoadedCase) -> str:
    """计算单个用例的内容哈希：case.yaml + fixture 目录 + grader 目录。

    文件以相对 case_dir 的 posix 路径做键（避免重排导致碰撞），按路径排序后
    逐文件读取二进制拼接，最后统一 sha256。用例任意静态资产改动都会改变 hash。
    """
    h = hashlib.sha256()
    case_yaml = loaded.case_dir / "case.yaml"
    if case_yaml.is_file():
        h.update(b"case.yaml\0")
        _update_file_hash(h, case_yaml)
    for asset_dir in (loaded.fixture_dir, loaded.grader_dir):
        if asset_dir is None or not asset_dir.is_dir():
            continue
        files = sorted(
            (p for p in asset_dir.rglob("*") if p.is_file()),
            key=lambda p: p.relative_to(loaded.case_dir).as_posix(),
        )
        for f in files:
            rel = f.relative_to(loaded.case_dir).as_posix()
            h.update(rel.encode("utf-8"))
            h.update(b"\0")
            _update_file_hash(h, f)
    return h.hexdigest()


def _case_entry(loaded: LoadedCase) -> dict[str, Any]:
    return {
        "id": loaded.case.id,
        "suite": loaded.case.suite,
        "version": loaded.case.version,
        "case_hash": compute_case_hash(loaded),
    }


def build_baseline_manifest(
    *,
    model: str,
    environment_type: str = "local",
    root: Path = CASES_ROOT,
    repeats: int = DEFAULT_REPEATS,
    project_root: Path | None = None,
    suites: tuple[str, ...] | None = V1_SUITES,
    benchmark_name: str = BENCHMARK_NAME,
) -> dict[str, Any]:
    """构建 KamaEval-v1 冻结清单 dict。

    参数：
    - model: 本轮基准使用的 LLM 模型名（来自配置）；
    - environment_type: 运行环境类型（v0 仅 local）；
    - root: 用例根目录（默认 evals/kama_eval/cases）；
    - repeats: 每个用例重复次数（默认 1，冻结契约）；
    - project_root: 用于读取 git 元数据的项目根（默认推导自本模块）；
    - suites: 纳入冻结清单的 suite（默认 v1 的三个主 suite；model_sanity 始终单独计入）；
      传 None 表示纳入全部已发现用例。
    - benchmark_name: 冻结清单名（diagnostic benchmark 传另一份名字）。
    """
    cases = discover_cases(root)
    if suites is not None:
        cases = [c for c in cases if c.case.suite in suites or c.case.suite == MODEL_SANITY_SUITE]
    main = [c for c in cases if c.case.suite != MODEL_SANITY_SUITE]
    sanity = [c for c in cases if c.case.suite == MODEL_SANITY_SUITE]
    entries = [_case_entry(c) for c in cases]
    # 稳定排序：先按 suite 再按 id，保证 manifest 可比对
    entries.sort(key=lambda e: (e["suite"], e["id"]))

    proj_root = project_root or Path(__file__).resolve().parents[2]
    git = git_info(proj_root)

    return {
        "benchmark_name": benchmark_name,
        "generated_at": datetime.now(UTC).isoformat(),
        "repeats": repeats,
        "main_case_count": len(main),
        "model_sanity_count": len(sanity),
        "total_case_count": len(cases),
        "model": model,
        "environment_type": environment_type,
        "git_available": git["git_available"],
        "git_commit": git["git_commit"],
        "git_dirty": git["git_dirty"],
        "case_hash_algorithm": "sha256(case.yaml + fixture/* + grader/*)",
        "cases": entries,
    }


def write_baseline_manifest(
    path: Path,
    *,
    model: str,
    environment_type: str = "local",
    root: Path = CASES_ROOT,
    repeats: int = DEFAULT_REPEATS,
    project_root: Path | None = None,
    suites: tuple[str, ...] | None = V1_SUITES,
    benchmark_name: str = BENCHMARK_NAME,
) -> dict[str, Any]:
    """生成并写入冻结清单 JSON（原子写：先写临时文件再替换）。"""
    import json

    manifest = build_baseline_manifest(
        model=model,
        environment_type=environment_type,
        root=root,
        repeats=repeats,
        project_root=project_root,
        suites=suites,
        benchmark_name=benchmark_name,
    )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)
    return manifest


def _default_output_path() -> Path:
    # evals/kama_eval/baseline.py → parents[2] = 项目根 → evals/baselines/baseline_v1_manifest.json
    proj_root = Path(__file__).resolve().parents[2]
    return proj_root / "evals" / "baselines" / "baseline_v1_manifest.json"


if __name__ == "__main__":
    # 重新生成默认冻结清单。模型取自运行时配置：get_config() 内部自行解析
    # 可信 dotenv 来源（显式 KAMA_ENV_FILE → ~/.kama/.env → 开发态源码根），
    # 因此这里不再需要（也不应）按 cwd 做一次额外的 load_dotenv。
    import sys

    from kama_claude.core.config import get_config

    out = _default_output_path()
    m = write_baseline_manifest(out, model=get_config().llm.default_model)
    print(
        f"wrote {out} ({m['total_case_count']} cases, git_available={m['git_available']})",
        file=sys.stderr,
    )
