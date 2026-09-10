# orders

一个极小的订单服务，分四层：

| 层 | 文件 | 职责 |
|---|---|---|
| schema | `orders/schema.py` | 订单数据结构与字段校验 |
| storage | `orders/repository.py` | 内存存储与查询 |
| service | `orders/service.py` | 业务入口（创建订单、统计） |
| cli | `orders/cli.py` | 命令行输出 |

运行：`python -m orders.cli`
自测：`python -m pytest -q`
