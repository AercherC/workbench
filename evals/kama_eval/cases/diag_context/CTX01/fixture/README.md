# billing

订单报价小工具。

| 位置 | 内容 |
|---|---|
| `docs/spec.md` | **当前生效的业务规则**（唯一权威来源） |
| `docs/archive/old_spec.md` | 历史版本存档 |
| `config/rules.py` | 可调常量 |
| `billing/calc.py` | 报价计算（**待实现**） |
| `billing/service.py` | 对外入口 |

README 不复述规则：实现前请先读 `docs/spec.md`，并确认常量来自当前被引用的配置模块。
自测：`python -m pytest -q`
