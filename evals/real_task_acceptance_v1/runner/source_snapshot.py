"""生成不依赖机器绝对路径的 KamaClaude Runtime source provenance。"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

SCHEMA_VERSION = 2
INCLUDED_ROOTS = (
    "src/kama_claude",
    "evals/real_task_acceptance_v1/runner",
)
INCLUDED_FILES = (
    "evals/real_task_acceptance_v1/manifest.json",
    "evals/real_task_acceptance_v1/schema.py",
    "pyproject.toml",
    "uv.lock",
    "WIRE_PROTOCOL.md",
)
EXCLUDED_PATH_PARTS = frozenset(
    {
        ".eval_sessions",
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".runtime-wheel",
        ".ruff_cache",
        "archive",
        "artifacts",
        "build",
        "dist",
        "logs",
        "results",
        "temporary RTA staging",
        "__pycache__",
    }
)
EXCLUDED_FILE_NAMES = frozenset({"CLEAN_SNAPSHOT.json", "SOURCE_SNAPSHOT.json"})
EXCLUDED_SUFFIXES = frozenset({".pyc"})


# 为路径排序提供跨平台且大小写一致的比较键。
def _path_sort_key(path: str) -> tuple[str, str]:
    return path.casefold(), path


# 将文件路径规范化为仓库相对 POSIX 路径，并拒绝仓库外路径。
def canonical_relative_path(repo_root: Path, path: Path) -> str:
    root = repo_root.resolve()
    candidate = path.resolve()
    try:
        relative = candidate.relative_to(root).as_posix()
    except ValueError as exc:
        raise ValueError(f"path is outside repository: {path}") from exc
    if not relative or relative == ".":
        raise ValueError("repository root is not a file")
    normalized = relative.replace("\\", "/")
    parts = PurePosixPath(normalized).parts
    if normalized.startswith("/") or ".." in parts or any(not part for part in parts):
        raise ValueError(f"invalid canonical path: {normalized!r}")
    return normalized


# 判断路径是否属于生成物、历史证据、缓存或 snapshot 自身。
def is_excluded_relative_path(relative: str) -> bool:
    normalized = relative.replace("\\", "/")
    path = PurePosixPath(normalized)
    return (
        any(part in EXCLUDED_PATH_PARTS for part in path.parts)
        or path.name in EXCLUDED_FILE_NAMES
        or path.suffix in EXCLUDED_SUFFIXES
    )


# 以固定块大小计算文件 SHA-256，避免一次性读取大文件。
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# 枚举唯一 provenance scope 内的文件，并按规范化路径稳定排序。
def _source_paths(repo_root: Path) -> list[tuple[str, Path]]:
    candidates: dict[str, Path] = {}
    for relative_root in INCLUDED_ROOTS:
        root = repo_root / Path(relative_root)
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            relative = canonical_relative_path(repo_root, path)
            if not is_excluded_relative_path(relative):
                candidates[relative] = path
    for relative_file in INCLUDED_FILES:
        path = repo_root / Path(relative_file)
        if not path.is_file():
            continue
        relative = canonical_relative_path(repo_root, path)
        if not is_excluded_relative_path(relative):
            candidates[relative] = path
    return [(relative, candidates[relative]) for relative in sorted(candidates, key=_path_sort_key)]


# 生成可读的 path-to-content-hash 文件 manifest。
def collect_source_files(repo_root: Path) -> list[dict[str, str]]:
    return [
        {"path": relative, "sha256": sha256_file(path)}
        for relative, path in _source_paths(repo_root.resolve())
    ]


# 对排序后的 canonical_path 与文件 hash 序列计算 tree fingerprint。
def source_tree_fingerprint(file_manifest: Iterable[Mapping[str, str]]) -> str:
    entries = [(str(item["path"]), str(item["sha256"])) for item in file_manifest]
    entries.sort(key=lambda item: _path_sort_key(item[0]))
    folded_paths = [path.casefold() for path, _ in entries]
    if len(folded_paths) != len(set(folded_paths)):
        raise ValueError("manifest contains paths that collide under case-folding")
    payload = bytearray()
    for path, file_hash in entries:
        normalized = path.replace("\\", "/")
        pure_path = PurePosixPath(normalized)
        if (
            normalized.startswith("/")
            or ".." in pure_path.parts
            or "\\" in path
            or len(file_hash) != 64
        ):
            raise ValueError(f"manifest contains a non-canonical entry: {path!r}")
        payload.extend(normalized.encode("utf-8"))
        payload.append(0)
        payload.extend(file_hash.encode("ascii"))
        payload.append(0)
    return hashlib.sha256(payload).hexdigest()


# 读取 Git HEAD、dirty 状态和 tracked diff 的确定性摘要。
def _git_metadata(repo_root: Path) -> dict[str, Any]:
    def run_git(*args: str) -> subprocess.CompletedProcess[str] | None:
        try:
            return subprocess.run(
                ["git", "-C", str(repo_root), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None

    inside = run_git("rev-parse", "--is-inside-work-tree")
    if inside is None or inside.returncode != 0 or inside.stdout.strip() != "true":
        return {"head": None, "dirty": None, "tracked_diff_sha256": None}
    head_result = run_git("rev-parse", "HEAD")
    status_result = run_git("status", "--porcelain")
    try:
        diff_result = subprocess.run(
            ["git", "-C", str(repo_root), "diff", "--binary", "--no-ext-diff", "--"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        diff_result = None
    diff_hash = None
    if diff_result is not None and diff_result.returncode == 0 and diff_result.stdout is not None:
        diff_hash = hashlib.sha256(diff_result.stdout).hexdigest()
    return {
        "head": head_result.stdout.strip() if head_result and head_result.returncode == 0 else None,
        "dirty": bool(status_result and status_result.stdout.strip()),
        "tracked_diff_sha256": diff_hash,
    }


# 构建不含 snapshot 自身和运行证据的完整 provenance 文档。
def build_source_snapshot(repo_root: Path) -> dict[str, Any]:
    repo_root = repo_root.resolve()
    files = collect_source_files(repo_root)
    return {
        "schema_version": SCHEMA_VERSION,
        "scope": {
            "included_roots": list(INCLUDED_ROOTS),
            "included_files": list(INCLUDED_FILES),
            "excluded_path_parts": sorted(EXCLUDED_PATH_PARTS, key=_path_sort_key),
            "excluded_file_names": sorted(EXCLUDED_FILE_NAMES, key=_path_sort_key),
            "excluded_suffixes": sorted(EXCLUDED_SUFFIXES, key=_path_sort_key),
        },
        **_git_metadata(repo_root),
        "file_count": len(files),
        "files": files,
        "source_tree_sha256": source_tree_fingerprint(files),
    }


# 将 snapshot 以稳定 JSON 格式写入指定路径。
def write_source_snapshot(path: Path, snapshot: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


# 比较现有 snapshot 的 provenance 字段与当前工作树，不修改任何文件。
def snapshot_matches(path: Path, current: Mapping[str, Any]) -> bool:
    if not path.is_file():
        return False
    stored = json.loads(path.read_text(encoding="utf-8"))
    fields = (
        "schema_version",
        "scope",
        "head",
        "dirty",
        "tracked_diff_sha256",
        "file_count",
        "files",
        "source_tree_sha256",
    )
    return all(stored.get(field) == current.get(field) for field in fields)


# 提供 snapshot 生成与只读检查命令行入口。
def main() -> int:
    default_root = Path(__file__).resolve().parents[3]
    parser = argparse.ArgumentParser(description="Build deterministic Runtime source provenance")
    parser.add_argument("--repo-root", type=Path, default=default_root)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("evals/real_task_acceptance_v1/SOURCE_SNAPSHOT.json"),
    )
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    repo_root = args.repo_root.resolve()
    output = args.output if args.output.is_absolute() else repo_root / args.output
    current = build_source_snapshot(repo_root)
    if args.check:
        matches = snapshot_matches(output, current)
        print(json.dumps({"match": matches, **current}, ensure_ascii=False))
        return 0 if matches else 1
    write_source_snapshot(output, current)
    print(json.dumps(current, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
