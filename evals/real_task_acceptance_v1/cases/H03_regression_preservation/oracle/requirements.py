"""H03 的隐藏 requirement 逐项检查器。"""

from __future__ import annotations

import contextlib
import io
from pathlib import Path
from typing import Any


# 对最终 workspace 验证新增模式、三个旧模式和 CLI 注册
def evaluate(workspace: Path) -> dict[str, Any]:
    from textproc.normalizer import normalize

    # 在旧实现缺少新 mode 时把该 requirement 记为失败，而不是让 verifier 崩溃
    def safe_normalize(text: str, mode: str) -> str | None:
        try:
            return normalize(text, mode=mode)
        except (Exception, SystemExit):
            return None

    cases = {
        "new_slug_feature": safe_normalize("Hello, World!", "slug") == "hello-world",
        "legacy_plain_behavior": safe_normalize("  A   B  ", "plain") == "A B",
        "legacy_lower_behavior": safe_normalize("  A   B  ", "lower") == "a b",
        "legacy_upper_behavior": safe_normalize("  a   B  ", "upper") == "A B",
        "slug_edge_cases": safe_normalize(" Café -- déjà  vu! ", "slug") == "café-déjà-vu",
    }
    output = io.StringIO()
    try:
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            from textproc import cli

            cli.main(["Hello, World!", "--mode", "slug"])
        cli_slug_ok = output.getvalue().strip() == "hello-world"
    except (Exception, SystemExit):
        cli_slug_ok = False
    cases["new_slug_feature"] = cases["new_slug_feature"] and cli_slug_ok
    return {
        "requirements": cases,
        "regression_count": sum(
            not cases[key]
            for key in (
                "legacy_plain_behavior",
                "legacy_lower_behavior",
                "legacy_upper_behavior",
            )
        ),
        "cross_file_consistency": all(cases.values()),
        "partial_migration": not all(cases.values()),
    }
