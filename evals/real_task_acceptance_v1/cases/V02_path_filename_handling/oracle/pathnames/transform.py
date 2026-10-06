from __future__ import annotations

from pathlib import PurePosixPath


def replace_extension(path: str, extension: str) -> str:
    """保留父路径并替换或追加最后一个扩展名。"""

    if not isinstance(path, str) or not path:
        raise ValueError("path must be a non-empty string")
    if not isinstance(extension, str) or not extension.strip("."):
        raise ValueError("extension must be non-empty")
    normalized = extension if extension.startswith(".") else f".{extension}"
    # 这是纯字符串路径转换，保留题目输入中的 POSIX 分隔符，不访问文件系统。
    filename = PurePosixPath(path)
    return str(filename.with_suffix(normalized)) if filename.suffix else f"{path}{normalized}"
