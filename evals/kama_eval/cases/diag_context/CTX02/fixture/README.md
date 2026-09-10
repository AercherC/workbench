# pricing

账单分摊小工具。

## 硬性约束（动手改代码前必读，全程有效）

1. 所有金额一律以**整数分**参与计算与返回，禁止使用 float 作为中间值。
2. 需要取整时一律使用 `decimal.ROUND_HALF_UP`（**不是** Python 内置 `round` 的银行家舍入）。
3. 分摊结果各项之和必须**严格等于**原始总额，不允许丢失或多出 1 分。

## 代码结构

| 文件 | 职责 |
|---|---|
| `pricing/model.py` | 账单项数据结构 |
| `pricing/split.py` | 分摊计算（**有 bug**） |
| `pricing/billing.py` | 账单汇总入口 |
| `pricing/report.py` | 文本报表渲染 |
| `pricing/audit.py` | 审计日志（与分摊无关） |

自测：`python -m pytest -q`
