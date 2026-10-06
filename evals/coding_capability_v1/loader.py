"""Phase 7A case 发现、解析与静态资产定位。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import ValidationError

from evals.coding_capability_v1.schema import CapabilityCase

CASES_ROOT = Path(__file__).resolve().parent / "cases"
CHALLENGE_CASES_ROOT = Path(__file__).resolve().parent / "challenge_cases"
REALISTIC_CASES_ROOT = Path(__file__).resolve().parent / "cases_hc"
REALISTIC_V2_CASES_ROOT = Path(__file__).resolve().parent / "cases_hc_v2"
HC_V2_DEV_CASES_ROOT = Path(__file__).resolve().parent / "cases_hc_v2_dev"
HC_V2_TEST_CASES_ROOT = REALISTIC_V2_CASES_ROOT


class CapabilityCaseError(ValueError):
    """Case schema 或静态资产无效。"""


@dataclass(frozen=True)
class LoadedCapabilityCase:
    """已校验的 case 及其外置 fixture/hidden/oracle 路径。"""

    case: CapabilityCase
    case_dir: Path

    @property
    def fixture_dir(self) -> Path:
        return self.case_dir / self.case.workspace_fixture

    @property
    def hidden_dir(self) -> Path:
        return self.case_dir / "hidden_tests"

    @property
    def oracle_dir(self) -> Path:
        return self.case_dir / "oracle"


def load_case(path: Path) -> LoadedCapabilityCase:
    """解析单个 case.yaml，并确认 fixture/hidden/oracle 都在 evaluator 侧。"""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        case = CapabilityCase.model_validate(raw)
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise CapabilityCaseError(f"invalid case {path}: {exc}") from exc
    loaded = LoadedCapabilityCase(case=case, case_dir=path.parent)
    missing = [
        name
        for name, candidate in (
            ("fixture", loaded.fixture_dir),
            ("hidden_tests", loaded.hidden_dir),
            ("oracle", loaded.oracle_dir),
        )
        if not candidate.is_dir()
    ]
    if missing:
        raise CapabilityCaseError(f"{case.case_id} missing assets: {', '.join(missing)}")
    return loaded


def discover_cases(root: Path = CASES_ROOT) -> list[LoadedCapabilityCase]:
    """按 case id 稳定发现指定 suite 的 canonical cases。"""
    paths = [*root.glob("[CH][0-9][0-9]/case.yaml"), *root.glob("HC[0-9][0-9]/case.yaml")]
    return [load_case(path) for path in sorted(paths)]


def discover_challenge_cases() -> list[LoadedCapabilityCase]:
    """发现与 C01-C12 隔离存放的 H01-H18 challenge suite。"""
    return discover_cases(CHALLENGE_CASES_ROOT)


def discover_realistic_cases() -> list[LoadedCapabilityCase]:
    """发现单独冻结的 HC01-HC12 realistic challenge suite。"""
    return discover_cases(REALISTIC_CASES_ROOT)


def discover_realistic_v2_cases() -> list[LoadedCapabilityCase]:
    """发现独立的 Challenge-L2 v2，避免更改 HC v1 题本。"""
    return discover_cases(REALISTIC_V2_CASES_ROOT)


# 发现只用于造题与预算校准的 HC-v2-dev cases
def discover_hc_v2_dev_cases() -> list[LoadedCapabilityCase]:
    """发现仅用于校准造题方法的 HC-v2-dev 题本。"""
    return discover_cases(HC_V2_DEV_CASES_ROOT)


# 发现首次正式运行前完成冻结的 HC-v2-test cases
def discover_hc_v2_test_cases() -> list[LoadedCapabilityCase]:
    """发现首次正式运行前冻结的 HC-v2-test 题本。"""
    return discover_cases(HC_V2_TEST_CASES_ROOT)


def case_hash(loaded: LoadedCapabilityCase) -> str:
    """哈希 case 契约与资产；v2 排除执行时生成的缓存，旧版哈希口径不变。"""
    digest = hashlib.sha256()
    for path in sorted(p for p in loaded.case_dir.rglob("*") if p.is_file()):
        rel = path.relative_to(loaded.case_dir).as_posix()
        if loaded.case.version >= 2 and (
            "__pycache__" in path.parts or ".pytest_cache" in path.parts or path.suffix == ".pyc"
        ):
            continue
        digest.update(rel.encode("utf-8") + b"\0" + path.read_bytes())
    return digest.hexdigest()
