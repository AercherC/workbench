"""Catalog 的共享类型定义。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    """搜索文档构建器接收的产品模型。"""

    code: str
    title: str | None
    aliases: tuple[str, ...] = ()
