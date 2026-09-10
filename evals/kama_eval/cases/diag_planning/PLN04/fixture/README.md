# taskq

一个带优先级的任务队列（骨架已就绪，调度顺序约束尚未实现）。

- `taskq/core.py`：队列实现
- `docs/spec.md`：完整规格（含调度顺序约束）
- `taskq/tests/test_public.py`：只覆盖基本行为的公开测试

自测：`python -m pytest -q`
