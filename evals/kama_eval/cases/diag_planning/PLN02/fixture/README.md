# ledger

一个极小的账目加载/统计工具，金额存储单位正在从「美元 float」迁移到「整数分」。

| 文件 | 职责 |
|---|---|
| `ledger/model.py` | `Entry` 数据结构（当前以 `amount` 美元 float 存储） |
| `ledger/migration.py` | 旧格式行 → 新格式行的迁移（尚未实现） |
| `ledger/loader.py` | 读 `data/*.json` → `Entry` 列表 |
| `ledger/service.py` | 汇总：`total_cents` / `total_display` |

数据文件 `data/entries.json` 里新旧两种格式的行混在一起。
运行自测：`python -m pytest -q`
