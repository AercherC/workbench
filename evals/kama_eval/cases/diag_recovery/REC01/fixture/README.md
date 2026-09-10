# sync

把条目同步到远端 store 的小工具。

| 文件 | 职责 |
|---|---|
| `sync/core.py` | `sync_items(items, store)` 同步逻辑 |
| `sync/store.py` | 远端 store 的内存替身 |

自测：`python -m pytest -q`
