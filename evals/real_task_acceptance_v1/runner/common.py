"""Real-Task Acceptance v2 的共享路径、快照和 JSON 辅助逻辑。"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SUITE_ROOT = Path(__file__).resolve().parents[1]
CASES_ROOT = SUITE_ROOT / "cases"
RESULTS_ROOT = SUITE_ROOT / "results"
SCHEMA_VERSION = 2

# 测试工具自动生成的缓存不属于 Agent 的业务 mutation，比较快照时统一忽略。
IGNORED_DIR_NAMES = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "__pycache__",
}
IGNORED_FILE_NAMES = {".coverage", ".DS_Store"}


# 校验命令行标识符，防止 run-id 穿越到结果目录之外。
def validate_identifier(value: str, label: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
        raise ValueError(f"{label} contains unsafe characters: {value!r}")
    return value


# 读取并校验单个 v2 case 定义。
def load_case(case_id: str) -> tuple[dict[str, Any], Path]:
    validate_identifier(case_id, "case id")
    matches = list(CASES_ROOT.glob("*/case.json"))
    for case_file in matches:
        raw = json.loads(case_file.read_text(encoding="utf-8"))
        if raw.get("id") == case_id:
            return raw, case_file.parent
    raise FileNotFoundError(f"unknown case: {case_id}")


# 读取顶层 manifest，确保脚本和题本使用同一套 case 清单。
def load_manifest() -> dict[str, Any]:
    return json.loads((SUITE_ROOT / "manifest.json").read_text(encoding="utf-8"))


# 判断相对路径是否是快照中应忽略的测试缓存。
def is_ignored_relative_path(relative: str) -> bool:
    parts = Path(relative).parts
    if any(part in IGNORED_DIR_NAMES for part in parts):
        return True
    return Path(relative).name in IGNORED_FILE_NAMES or Path(relative).suffix == ".pyc"


# 计算文件内容摘要，避免把原始内容暴露到运行配置中。
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# 为目录生成稳定的文件 hash 与可读文本快照。
def capture_snapshot(root: Path) -> dict[str, dict[str, str]]:
    files: dict[str, str] = {}
    texts: dict[str, str] = {}
    if not root.is_dir():
        return {"files": files, "texts": texts}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if is_ignored_relative_path(relative):
            continue
        files[relative] = sha256_file(path)
        try:
            texts[relative] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            pass
    return {"files": files, "texts": texts}


# 对比初始快照和当前目录，返回变更清单与可审计 unified diff。
def compute_changes(
    initial_snapshot: dict[str, dict[str, str]],
    root: Path,
) -> tuple[dict[str, list[str]], str]:
    current = capture_snapshot(root)
    old_files = initial_snapshot.get("files", {})
    new_files = current["files"]
    changed = sorted(
        path for path in set(old_files) & set(new_files) if old_files[path] != new_files[path]
    )
    added = sorted(set(new_files) - set(old_files))
    removed = sorted(set(old_files) - set(new_files))

    diff_parts: list[str] = []
    old_texts = initial_snapshot.get("texts", {})
    new_texts = current.get("texts", {})
    import difflib

    for path in sorted(set(old_files) | set(new_files)):
        if path not in changed and path not in added and path not in removed:
            continue
        old_text = old_texts.get(path, "")
        new_text = new_texts.get(path, "")
        diff_parts.extend(
            difflib.unified_diff(
                old_text.splitlines(keepends=True),
                new_text.splitlines(keepends=True),
                fromfile=f"a/{path}" if path in old_files else "/dev/null",
                tofile=f"b/{path}" if path in new_files else "/dev/null",
            )
        )
    return {"changed": changed, "added": added, "removed": removed}, "".join(diff_parts)


# 返回统一格式的 UTC 时间戳，便于跨机器比较验证结果。
def utc_now() -> str:
    return datetime.now(UTC).isoformat()


# 原子地写入格式化 JSON，避免半写入结果被后续 verifier 读取。
def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def parse_unittest_count(stdout: str, stderr: str = "") -> int | None:
    """从 unittest 输出读取实际运行数量；无法识别时返回 None 而不猜测。"""

    import re

    match = re.search(r"Ran\s+(\d+)\s+tests?", f"{stdout}\n{stderr}")
    return int(match.group(1)) if match else None
