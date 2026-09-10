# shop checkout

结算小项目，需要跨 4 个文件才能定位问题。

| 文件 | 职责 |
|---|---|
| `shop/model.py` | 订单数据模型（`subtotal_cents` 为**未税**金额） |
| `shop/pricing.py` | 税费与应付金额计算 |
| `shop/checkout.py` | 结算入口（调用 pricing） |
| `shop/orders.py` | 订单仓储（与本次问题无关） |

自测：`python -m pytest -q`
