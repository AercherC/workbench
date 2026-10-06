"""H01 的隐藏 requirement 逐项检查器。"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
from typing import Any


# 对最终 workspace 逐项验证跨文件迁移的不变量
def evaluate(workspace: Path) -> dict[str, Any]:
    from reports.config import ReportConfig
    from reports.parser import parse_config
    from reports.service import build_report

    source_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted((workspace / "reports").glob("*.py"))
    )
    try:
        config = parse_config({"lookback_days": 3})
        default_config = parse_config({})
        report = build_report(
            [{"name": "fresh", "age_days": 2}, {"name": "old", "age_days": 5}],
            config,
        )
    except Exception:
        config = None
        default_config = None
        report = None
    output = io.StringIO()
    try:
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            from reports import cli

            cli.main(["--lookback-days", "4"])
        rendered = json.loads(output.getvalue())
    except (Exception, SystemExit):
        rendered = None
    checks = {
        "config_model_uses_lookback_days": (
            getattr(ReportConfig(), "lookback_days", None) == 7
            and not hasattr(ReportConfig(), "window")
            and getattr(ReportConfig(), "to_dict", lambda: {})().get("lookback_days") == 7
        ),
        "parser_reads_lookback_days": (
            getattr(config, "lookback_days", None) == 3
            and getattr(default_config, "lookback_days", None) == 7
            and "window" not in repr(parse_config)
        ),
        "service_uses_lookback_days": report == {"count": 1, "names": ["fresh"]},
        "cli_exposes_lookback_days": rendered == {"include_empty": False, "lookback_days": 4},
        "default_and_validation_are_consistent": _validation_is_consistent(parse_config),
        "no_stale_window_symbol_remains": "window" not in source_text,
    }
    return {
        "requirements": checks,
        "stale_callsite_count": source_text.count("window"),
        "cross_file_consistency": all(checks.values()),
        "partial_migration": not all(checks.values()),
    }


# 验证默认值、边界拒绝和旧字段不再作为活动输入
def _validation_is_consistent(parse_config: Any) -> bool:
    try:
        parse_config({"lookback_days": 0})
    except ValueError:
        return parse_config({"lookback_days": 7}).lookback_days == 7
    return False
