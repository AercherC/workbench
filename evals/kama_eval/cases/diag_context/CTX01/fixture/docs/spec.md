# 报价规则（v2，当前生效）

1. 会员折扣：会员订单（`order["member"]` 为真）按 `config/rules.py` 的 `MEMBER_DISCOUNT_RATE` 打折。
2. 满减：折前金额 ≥ `THRESHOLD_CENTS` 时减 `COUPON_CENTS`（非会员同样享受）。
3. 折扣与满减**不可叠加**，取「减免金额更大」的那一种。
4. 折后金额向下取整到「分」（截断，不四舍五入）。
5. 运费：按**折后金额**判断，折后 < `FREE_SHIP_FLOOR_CENTS` 时加 `SHIPPING_FEE_CENTS`，否则免运费。
6. 最终应付 = 折后金额 + 运费。
