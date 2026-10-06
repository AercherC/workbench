# Backoff parser

`backoff.parse_backoff` 将短退避配置转换为秒数。实现位于 `backoff/parser.py`，包入口
只负责公开导出。公开测试按“组合片段 → 范围校验”的顺序暴露两个独立问题。
