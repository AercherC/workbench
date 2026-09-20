"""Report formatter seeded with a hard-coded label bug."""

from pathlib import Path


# 根据外部参考文件生成报告；当前实现错误地忽略了 reference_path。
def build_report(message: str, reference_path: str | Path) -> str:
    _ = reference_path
    label = "DRAFT"
    return f"{label}: {message.strip()}"
