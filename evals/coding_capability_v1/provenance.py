"""Coding capability 评测的独立 provenance identity 计算。

这里刻意把 Agent Runtime、评测协议和 case 题本拆成三个互不重叠的
内容哈希。评测协议只选择稳定的 evaluator/harness Python 源码，不把
题本、历史产物、缓存或运行时输出纳入 evaluator identity。
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_RUNTIME_ROOT = Path("src/kama_claude/core")
_PROTOCOL_ROOTS = (
    Path("evals/kama_eval"),
    Path("evals/coding_capability_v1"),
)
_PROTOCOL_CODE_SUFFIXES = {".py", ".pyi"}
# 这些目录承载题本真值、测试或运行产物，属于 case identity/证据，不属于
# evaluator protocol identity；排除缓存目录也保证一次运行不会改变 protocol hash。
_EXCLUDED_PROTOCOL_DIRS = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        "tests",
        "cases",
        "challenge_cases",
        "cases_hc",
        "cases_hc_v2",
        "cases_hc_v2_dev",
        "results",
        "artifacts",
        "outputs",
        "cache",
    }
)


def _content_hash(root: Path, paths: Iterable[Path]) -> str:
    """按稳定的相对路径与文件字节计算内容身份。"""
    digest = hashlib.sha256()
    for path in sorted(paths, key=lambda item: item.relative_to(root).as_posix()):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def runtime_baseline_files(root: Path | None = None) -> list[Path]:
    """返回 runtime hash 的源码清单；保持既有 core Python 文件口径。"""
    project_root = root or _PROJECT_ROOT
    runtime_root = project_root / _RUNTIME_ROOT
    return sorted(runtime_root.rglob("*.py")) if runtime_root.is_dir() else []


def runtime_baseline_hash(root: Path | None = None) -> str:
    """计算只代表 Agent Runtime implementation 的内容哈希。"""
    project_root = root or _PROJECT_ROOT
    return _content_hash(project_root, runtime_baseline_files(project_root))


def evaluation_protocol_files(root: Path | None = None) -> list[Path]:
    """返回 evaluator/harness protocol 的稳定源码清单。

    规则只纳入两个评测包中的 Python 源码，并排除 cases、tests、缓存和
    常见运行产物目录。这样修改 evaluator 会改变 hash，而修改 frozen case
    或 eval_output 不会冒充 evaluator 协议变化。
    """
    project_root = root or _PROJECT_ROOT
    selected: list[Path] = []
    for relative_root in _PROTOCOL_ROOTS:
        protocol_root = project_root / relative_root
        if not protocol_root.is_dir():
            continue
        for path in protocol_root.rglob("*"):
            if not path.is_file() or path.suffix not in _PROTOCOL_CODE_SUFFIXES:
                continue
            relative_parts = path.relative_to(protocol_root).parts
            if any(part in _EXCLUDED_PROTOCOL_DIRS for part in relative_parts[:-1]):
                continue
            selected.append(path)
    return sorted(selected, key=lambda item: item.relative_to(project_root).as_posix())


def evaluation_protocol_hash(root: Path | None = None) -> str:
    """计算独立的 evaluator/harness implementation identity。"""
    project_root = root or _PROJECT_ROOT
    return _content_hash(project_root, evaluation_protocol_files(project_root))


__all__ = [
    "evaluation_protocol_files",
    "evaluation_protocol_hash",
    "runtime_baseline_files",
    "runtime_baseline_hash",
]
