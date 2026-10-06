"""
环境自测：LocalEnvironment 生成 per-trial nonce、复制 fixture 并渲染 {{nonce}} 占位符、建立初始快照、可清理。
"""

import asyncio
import re

from evals.kama_eval.environment.local import (
    NONCE_ENV_VAR,
    NONCE_PLACEHOLDER,
    LocalEnvironment,
)
from evals.kama_eval.schema import EvalCase


def test_prepare_copies_fixture_and_snapshots(tmp_path):
    fx = tmp_path / "fx"
    fx.mkdir()
    (fx / "a.txt").write_text("AAA", encoding="utf-8")
    case = EvalCase(id="T", suite="smoke", turns=[], fixture="fx")

    env1 = asyncio.run(LocalEnvironment().prepare(case, tmp_path))
    assert (env1.workspace / "a.txt").is_file()
    assert env1.initial_snapshot.get("a.txt") == "AAA"
    # 控制目录与 workspace 分离，避免评测器元数据被快照或 Agent 工具看到。
    assert env1.control_dir is not None
    assert not env1.control_dir.resolve().is_relative_to(env1.workspace.resolve())

    # 第二个 Trial 从同一原始 fixture 完整重建，互不影响
    env2 = asyncio.run(LocalEnvironment().prepare(case, tmp_path))
    assert (env2.workspace / "a.txt").is_file()

    asyncio.run(LocalEnvironment().cleanup(env1))
    asyncio.run(LocalEnvironment().cleanup(env2))
    assert not env1.workspace.exists()
    assert env1.control_dir is not None and not env1.control_dir.exists()


def test_prepare_generates_per_trial_nonce(tmp_path):
    """每个 Trial 的 nonce 不同，且 env / TrialEnvironment.nonce 都带 KAMA_EVAL_TOKEN。"""
    fx = tmp_path / "fx"
    fx.mkdir()
    case = EvalCase(id="T", suite="smoke", turns=[], fixture="fx")

    env1 = asyncio.run(LocalEnvironment().prepare(case, tmp_path))
    env2 = asyncio.run(LocalEnvironment().prepare(case, tmp_path))

    assert env1.nonce is not None
    assert env2.nonce is not None
    assert env1.nonce != env2.nonce, "per-trial nonce 必须唯一"
    assert re.fullmatch(r"[0-9a-f]{16}", env1.nonce), "nonce 必须是 16 hex"
    assert env1.env.get(NONCE_ENV_VAR) == env1.nonce
    assert env2.env.get(NONCE_ENV_VAR) == env2.nonce

    asyncio.run(LocalEnvironment().cleanup(env1))
    asyncio.run(LocalEnvironment().cleanup(env2))


def test_prepare_renders_nonce_placeholder_in_fixture(tmp_path):
    """fixture 文件中的 {{nonce}} 占位符被替换为当前 trial 的真实 nonce。"""
    fx = tmp_path / "fx"
    fx.mkdir()
    (fx / "data.txt").write_text(f"PROJECT_CODE={NONCE_PLACEHOLDER}\n", encoding="utf-8")
    case = EvalCase(id="T", suite="smoke", turns=[], fixture="fx")

    env = asyncio.run(LocalEnvironment().prepare(case, tmp_path))
    rendered = (env.workspace / "data.txt").read_text(encoding="utf-8")
    # 占位符被替换、原始 fixture 未被改
    assert NONCE_PLACEHOLDER not in rendered
    assert env.nonce in rendered
    assert env.initial_snapshot["data.txt"] == rendered

    # 原始 fixture 文件本身保持占位符原样（下次 trial 仍可渲染）
    assert NONCE_PLACEHOLDER in (fx / "data.txt").read_text(encoding="utf-8")

    asyncio.run(LocalEnvironment().cleanup(env))


def test_prepare_without_fixture_still_has_nonce(tmp_path):
    """无 fixture 的 case 也能拿到 nonce（用于 E03 这种 env-only grounding）。"""
    case = EvalCase(id="T", suite="smoke", turns=[])
    env = asyncio.run(LocalEnvironment().prepare(case, tmp_path))
    assert env.nonce is not None
    assert env.env[NONCE_ENV_VAR] == env.nonce
    asyncio.run(LocalEnvironment().cleanup(env))


def test_prepare_snapshot_keys_use_forward_slashes(tmp_path):
    """快照相对路径跨平台统一用正斜杠，避免与 case.yaml 正斜杠路径不匹配（E07 嵌套 fixture 曾踩坑）。"""
    fx = tmp_path / "fx"
    (fx / "src").mkdir(parents=True)
    (fx / "src" / "session").mkdir(parents=True)
    (fx / "src" / "session" / "defaults.py").write_text(
        "DEFAULT_SESSION_TTL = 1739\n", encoding="utf-8"
    )
    case = EvalCase(id="T", suite="smoke", turns=[], fixture="fx")

    env = asyncio.run(LocalEnvironment().prepare(case, tmp_path))
    assert "src/session/defaults.py" in env.initial_snapshot
    assert "\\" not in "".join(env.initial_snapshot.keys())
    assert env.initial_snapshot["src/session/defaults.py"] == "DEFAULT_SESSION_TTL = 1739\n"
    asyncio.run(LocalEnvironment().cleanup(env))
