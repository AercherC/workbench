"""验证 Runtime source provenance 的 scope、规范化与确定性。"""

from __future__ import annotations

from pathlib import Path

from evals.real_task_acceptance_v1.runner.source_snapshot import (
    build_source_snapshot,
    source_tree_fingerprint,
)


# 创建最小且包含所有直接配置入口的 provenance 测试仓库。
def _make_fixture(root: Path) -> None:
    files = {
        "src/kama_claude/core.py": "VALUE = 1\n",
        "evals/real_task_acceptance_v1/runner/run.py": "RUNNER = 1\n",
        "evals/real_task_acceptance_v1/schema.py": "SCHEMA = 1\n",
        "evals/real_task_acceptance_v1/manifest.json": "{\"version\": 1}\n",
        "pyproject.toml": "[project]\nname = 'fixture'\n",
        "uv.lock": "version = 1\n",
        "WIRE_PROTOCOL.md": "protocol\n",
    }
    for relative, text in files.items():
        path = root / Path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


# 返回 snapshot 中用于断言的确定性字段。
def _stable_fields(snapshot: dict[str, object]) -> tuple[object, object, object]:
    return snapshot["files"], snapshot["file_count"], snapshot["source_tree_sha256"]


# 功能：验证同一工作树连续生成的文件清单与 tree fingerprint 完全一致
# 设计：使用无 Git 的最小 fixture，隔离机器状态并直接比较完整 provenance 内容
def test_SP1_same_tree_is_deterministic(tmp_path: Path) -> None:
    _make_fixture(tmp_path)
    first = build_source_snapshot(tmp_path)
    second = build_source_snapshot(tmp_path)
    assert _stable_fields(first) == _stable_fields(second)


# 功能：验证修改 SOURCE_SNAPSHOT.json 自身不会改变 source fingerprint
# 设计：把 snapshot 放在 scope 根目录并连续改写，覆盖 self-reference 与内容污染边界
def test_SP2_snapshot_self_reference_is_excluded(tmp_path: Path) -> None:
    _make_fixture(tmp_path)
    snapshot_path = tmp_path / "evals/real_task_acceptance_v1/SOURCE_SNAPSHOT.json"
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    snapshot_path.write_text("old\n", encoding="utf-8")
    first = build_source_snapshot(tmp_path)
    snapshot_path.write_text("new\n", encoding="utf-8")
    second = build_source_snapshot(tmp_path)
    assert _stable_fields(first) == _stable_fields(second)


# 功能：验证 results、archive、logs 和缓存文件不会进入 source fingerprint
# 设计：同时覆盖 suite 根目录与受管目录下的生成物，确认排除规则不依赖枚举顺序
def test_SP3_generated_evidence_is_excluded(tmp_path: Path) -> None:
    _make_fixture(tmp_path)
    first = build_source_snapshot(tmp_path)
    for relative in (
        "evals/real_task_acceptance_v1/results/run/result.json",
        "evals/real_task_acceptance_v1/archive/old.txt",
        "evals/real_task_acceptance_v1/runner/logs/run.log",
        "evals/real_task_acceptance_v1/runner/__pycache__/module.pyc",
        "evals/real_task_acceptance_v1/runner/.runtime-wheel/image.txt",
    ):
        path = tmp_path / Path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("generated\n", encoding="utf-8")
    second = build_source_snapshot(tmp_path)
    assert _stable_fields(first) == _stable_fields(second)


# 功能：验证受管 Agent Runtime 源码字节变化必然改变 tree fingerprint
# 设计：只修改 src/kama_claude 下的一个文件，确保测试命中核心 Runtime scope
def test_SP4_runtime_source_changes_fingerprint(tmp_path: Path) -> None:
    _make_fixture(tmp_path)
    first = build_source_snapshot(tmp_path)
    (tmp_path / "src/kama_claude/core.py").write_text("VALUE = 2\n", encoding="utf-8")
    second = build_source_snapshot(tmp_path)
    assert first["source_tree_sha256"] != second["source_tree_sha256"]


# 功能：验证受管 RTA runner 源码变化必然改变 tree fingerprint
# 设计：修改 runner 文件而非题本或结果，确认本地评测执行逻辑属于 provenance scope
def test_SP5_rta_runtime_source_changes_fingerprint(tmp_path: Path) -> None:
    _make_fixture(tmp_path)
    first = build_source_snapshot(tmp_path)
    (tmp_path / "evals/real_task_acceptance_v1/runner/run.py").write_text(
        "RUNNER = 2\n", encoding="utf-8"
    )
    second = build_source_snapshot(tmp_path)
    assert first["source_tree_sha256"] != second["source_tree_sha256"]


# 功能：验证相同内容位于不同绝对路径时 manifest 与 fingerprint 一致
# 设计：构造两个独立临时根目录，证明 hash 输入只使用 repo-relative path 与内容 hash
def test_SP6_absolute_repo_location_is_irrelevant(tmp_path: Path) -> None:
    first_root = tmp_path / "first" / "repo"
    second_root = tmp_path / "second" / "repo"
    _make_fixture(first_root)
    _make_fixture(second_root)
    first = build_source_snapshot(first_root)
    second = build_source_snapshot(second_root)
    assert _stable_fields(first) == _stable_fields(second)
    assert all("\\" not in item["path"] and ":" not in item["path"] for item in first["files"])


# 功能：验证文件 manifest 的输入顺序变化不会改变 tree fingerprint
# 设计：反转已生成清单后重新计算，直接覆盖排序稳定性而不依赖文件系统枚举顺序
def test_SP7_manifest_order_is_irrelevant(tmp_path: Path) -> None:
    _make_fixture(tmp_path)
    snapshot = build_source_snapshot(tmp_path)
    files = snapshot["files"]
    assert isinstance(files, list)
    assert source_tree_fingerprint(files) == source_tree_fingerprint(reversed(files))
