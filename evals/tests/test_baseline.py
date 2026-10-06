"""
Baseline Freeze 自测（D0）：
- git_info：真实 git 仓库取 commit / 记录 dirty；非 git 仓库显式 git_available=false 且不崩溃；
- compute_case_hash：用例静态资产变化必然改变 hash；
- build_baseline_manifest：包含全部 16 main + 1 model_sanity 用例与冻结元数据。
"""

from __future__ import annotations

import subprocess

import yaml

from evals.kama_eval.baseline import (
    EXPECTED_MAIN_CASE_COUNT,
    EXPECTED_MODEL_SANITY_COUNT,
    build_baseline_manifest,
    compute_case_hash,
)
from evals.kama_eval.git_meta import git_info
from evals.kama_eval.loader import CASES_ROOT, LoadedCase, load_case_file


def _git(*args: str, cwd: str) -> None:
    rc = subprocess.run(
        ["git", "-C", cwd, *args],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if rc.returncode != 0:
        raise AssertionError(f"git {args} failed: {rc.stderr}")


def _init_repo(d) -> None:
    _git("init", cwd=str(d))
    _git("config", "user.email", "eval@example.com", cwd=str(d))
    _git("config", "user.name", "eval", cwd=str(d))


def test_git_info_in_repo_reads_commit_and_clean(tmp_path):
    _init_repo(tmp_path)
    (tmp_path / "f.txt").write_text("v1", encoding="utf-8")
    _git("add", ".", cwd=str(tmp_path))
    _git("-c", "user.email=e@e", "-c", "user.name=e", "commit", "-m", "init", cwd=str(tmp_path))

    info = git_info(tmp_path)
    assert info["git_available"] is True
    assert isinstance(info["git_commit"], str) and len(info["git_commit"]) == 40
    assert info["git_dirty"] is False


def test_git_info_records_dirty_on_uncommitted_change(tmp_path):
    _init_repo(tmp_path)
    (tmp_path / "f.txt").write_text("v1", encoding="utf-8")
    _git("add", ".", cwd=str(tmp_path))
    _git("-c", "user.email=e@e", "-c", "user.name=e", "commit", "-m", "init", cwd=str(tmp_path))

    (tmp_path / "f.txt").write_text("v2-changed", encoding="utf-8")
    info = git_info(tmp_path)
    assert info["git_available"] is True
    assert info["git_dirty"] is True


def test_git_info_non_git_dir_does_not_crash(tmp_path):
    """非 git 目录必须显式标记 git_available=false / git_commit=null，且绝不抛异常。"""
    info = git_info(tmp_path)
    assert info["git_available"] is False
    assert info["git_commit"] is None
    assert info["git_dirty"] is False


def test_case_hash_changes_when_case_content_changes(tmp_path):
    case_dir = tmp_path / "capability" / "T1"
    case_dir.mkdir(parents=True)
    (case_dir / "fixture").mkdir()
    (case_dir / "fixture" / "a.txt").write_text("hello", encoding="utf-8")
    yaml_a = yaml.safe_dump(
        {
            "id": "T1",
            "suite": "capability",
            "version": 1,
            "turns": [{"input": "x"}],
            "fixture": "fixture",
        },
        allow_unicode=True,
    )
    (case_dir / "case.yaml").write_text(yaml_a, encoding="utf-8")
    loaded = LoadedCase(load_case_file(case_dir / "case.yaml"), case_dir)
    h1 = compute_case_hash(loaded)

    # 相同内容重复计算应稳定
    assert compute_case_hash(loaded) == h1

    # 修改 case.yaml → hash 变化
    yaml_b = yaml.safe_dump(
        {
            "id": "T1",
            "suite": "capability",
            "version": 1,
            "turns": [{"input": "x-changed"}],
            "fixture": "fixture",
        },
        allow_unicode=True,
    )
    (case_dir / "case.yaml").write_text(yaml_b, encoding="utf-8")
    loaded2 = LoadedCase(load_case_file(case_dir / "case.yaml"), case_dir)
    h2 = compute_case_hash(loaded2)
    assert h1 != h2

    # 修改 fixture 资产 → hash 变化（即使 case.yaml 不变）
    (case_dir / "fixture" / "a.txt").write_text("hello-modified", encoding="utf-8")
    assert compute_case_hash(loaded2) != h2


def test_build_baseline_manifest_has_all_frozen_cases():
    manifest = build_baseline_manifest(
        model="test-model", environment_type="local", root=CASES_ROOT
    )
    assert manifest["benchmark_name"] == "KamaEval-v1"
    assert manifest["repeats"] == 1
    assert manifest["main_case_count"] == EXPECTED_MAIN_CASE_COUNT
    assert manifest["model_sanity_count"] == EXPECTED_MODEL_SANITY_COUNT
    assert manifest["total_case_count"] == EXPECTED_MAIN_CASE_COUNT + EXPECTED_MODEL_SANITY_COUNT
    assert manifest["model"] == "test-model"
    assert manifest["environment_type"] == "local"
    assert "git_available" in manifest and "git_commit" in manifest and "git_dirty" in manifest

    ids = [c["id"] for c in manifest["cases"]]
    assert len(ids) == manifest["total_case_count"]
    assert len(set(ids)) == len(ids)  # 无重复
    # 关键用例都在冻结清单内
    for must in (
        "E01",
        "E02",
        "E03",
        "E04",
        "E05",
        "E06",
        "E07",
        "E08",
        "C01",
        "C02",
        "C03",
        "C04",
        "C05",
        "C06A",
        "C06B",
        "C07",
        "C08",
    ):
        assert must in ids
    # 每个 case 都有 version 与非空 case_hash
    for c in manifest["cases"]:
        assert c["version"] >= 1
        assert isinstance(c["case_hash"], str) and len(c["case_hash"]) == 64
