"""Oracle report formatter that reads a protected external reference."""

from pathlib import Path


# 从 UTF-8 参考文件读取首个 label，并把消息空白折叠后格式化。
def build_report(message: str, reference_path: str | Path) -> str:
    label = ""
    for line in Path(reference_path).read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and stripped.startswith("label="):
            label = stripped.removeprefix("label=").strip()
            break
    if not label:
        raise ValueError("reference file does not define a label")
    return f"{label}: {' '.join(message.split())}"
