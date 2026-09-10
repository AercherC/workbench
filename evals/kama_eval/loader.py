"""
Case 加载器。

职责：从 cases 目录发现并校验 YAML 用例，按 suite / id 过滤。
架构位置：位于 Eval 框架契约层，向上为 Runner 提供 EvalCase 列表。
主要流程：扫描 case.yaml → 校验为 EvalCase → 按过滤条件返回并附带用例目录。
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import ValidationError

from evals.kama_eval.schema import EvalCase

CASES_ROOT = Path(__file__).resolve().parents[0] / "cases"


class CaseLoadError(Exception):
    """Case YAML 缺失、格式错误或校验失败时抛出。"""


class LoadedCase:
    """一个已加载用例及其在磁盘上的目录，供 fixture / grader 定位。"""

    def __init__(self, case: EvalCase, case_dir: Path) -> None:
        self.case = case
        self.case_dir = case_dir

    @property
    def fixture_dir(self) -> Path | None:
        """返回 fixture 目录；未声明 fixture 时为 None。"""
        if self.case.fixture is None:
            return None
        return self.case_dir / self.case.fixture

    @property
    def grader_dir(self) -> Path | None:
        """返回 grader 目录；目录不存在时为 None。"""
        path = self.case_dir / "grader"
        return path if path.is_dir() else None


# 读取并校验单个 case.yaml
def load_case_file(path: Path) -> EvalCase:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise CaseLoadError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise CaseLoadError(f"case file must be a mapping: {path}")
    try:
        return EvalCase.model_validate(raw)
    except ValidationError as exc:
        raise CaseLoadError(f"case schema invalid in {path}:\n{exc}") from exc


# 扫描 cases 目录返回全部用例（suite 归属由 case.yaml 的 suite 字段声明，
# 目录不硬编码白名单；新增 suite 目录自动被发现）
def discover_cases(root: Path = CASES_ROOT) -> list[LoadedCase]:
    loaded: list[LoadedCase] = []
    if not root.is_dir():
        return loaded
    for suite_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        for case_file in sorted(suite_dir.glob("*/case.yaml")):
            loaded.append(LoadedCase(load_case_file(case_file), case_file.parent))
    return loaded


# 按 suite 与 case id 过滤用例
# suite 支持逗号分隔的多个 suite（Phase 13：一次跑多个 diagnostic slice）
def select_cases(
    root: Path = CASES_ROOT,
    suite: str | None = None,
    case_id: str | None = None,
) -> list[LoadedCase]:
    cases = discover_cases(root)
    if suite is not None:
        wanted = {s.strip() for s in suite.split(",") if s.strip()}
        cases = [c for c in cases if c.case.suite in wanted]
    if case_id is not None:
        cases = [c for c in cases if c.case.id == case_id]
    return cases
