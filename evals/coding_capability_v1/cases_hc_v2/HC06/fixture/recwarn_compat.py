"""為凍結的 pytest 源文件提供最小導入兼容。"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType


def load_warnings_recorder() -> ModuleType:
    """按路徑載入歷史實現，補齊新版 pytest 已移除的舊哨兵。"""
    from _pytest import deprecated

    if not hasattr(deprecated, "WARNS_NONE_ARG"):
        deprecated.WARNS_NONE_ARG = object()
    path = Path(__file__).parent / "src" / "_pytest" / "recwarn.py"
    spec = importlib.util.spec_from_file_location("hc_frozen_recwarn", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load historical warning recorder from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module