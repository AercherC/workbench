# retryflow

一个只有两个文件的小项目，用来演示「重试该加在哪一层」。

| 文件 | 职责 |
|---|---|
| `retryflow/client.py` | `Transport`（会瞬时失败）+ `send()` 发送入口 |
| `retryflow/service.py` | `place_order()` 业务入口（调用 client.send） |

当前两层都没有重试：`Transport` 前 N 次调用抛 `TransientError`，调用方会直接失败。
