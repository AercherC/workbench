# HC02 Prompt A/B 离线更正说明 v1（2026-09-29）

## 范围

本说明基于 2026-09-29 已保存的一组 HC02 default/variant 结果和事件文件，修正行为诊断的解释。没有重跑 HC02、没有调用真实 API，也没有改写原始结果、事件、追踪或 `comparison.json`。保存的旧比较仍保留原始诊断值；本说明给出可复算的更正值。

更正原因是 worker 把 `.eval_execution_diagnostics.jsonl` 写进了 Agent workspace。旧的 Bash 前后状态差分把这个评测器日志误认成 agent 文件修改，并把 trace record 间隔标成了 agent steps。当前实现将控制与诊断文件写到 workspace 外，并从历史 Bash 变更路径中排除这个精确的诊断文件名；其余真实 workspace 变更仍参与统计。

## 更正后的行为指标

| 组别 | 旧 mutation calls / Bash calls / Bash 观测变更文件数 | 更正后的 mutation calls / Bash calls / Bash 观测变更文件数 | 首次源码修改 | 首改前用量 | 首次修改到成功验证 |
|---|---:|---:|---|---|---|
| default | 15 / 13 / 1 | 2 / 0 / 0 | 结构化编辑；原始 `events.jsonl` 第 169 条 | 26 个 provider responses；503,001 tokens | 13 条 trace records |
| variant | 10 / 10 / 3 | 1 / 1 / 2 | Bash 修改 `click/core.py`、`click/types.py`；原始 `events.jsonl` 第 272 条 | 31 个 provider responses；676,940 tokens | 11 条 trace records |

事件序号按原始 `events.jsonl` 从 1 开始计数；验证间隔是规范化 trace 中首次真实修改到其后首次成功验证的 record 序号差，不是 agent steps。旧的 `mutation_to_first_verify_steps` 值（170、233）不再作为步骤数解读。结构化编辑和 Bash 源码修改分别统计；历史 Bash 事件里的评测器日志不算源码修改。

表中的“Bash 观测变更文件数”是对历史 Bash 事件重算的观测值，不代表全部源码改动。default 更正值 0 不表示没有源码修改：原始事件第 169 条的结构化编辑实际修改了 `click/core.py` 与 `click/types.py`，但不计入 Bash 观测文件数。

## 评分与用量保持不变

两组仍为 `FULL/SCORED`，目标、回归、隐藏用例和 workspace 校验均通过。含缓存评测 tokens 为 default `859,737`、variant `880,736`，variant 多 `20,999` tokens；provider responses 分别为 35 和 36。该结果只有一组配对样本，不能据此断言稳定的节流效果或统计显著性。

## HC08 提示证据边界

已有 HC08 v2 审计记录 9 个请求绑定到同一 run，并保存了动态 system prompt hash 与登记默认提示的 hash/presence 检查。审计记录的 9 个动态 system hash 均不等于登记默认提示 hash，原因说明为运行时 system prompt 还含动态环境指令。旧审计中的“default appendix occurrence count 为 0”来自 worker 将 default arm 的 `appendix_text` 设为 `None`、再按空字符串记录的本地证据构造。因此该计数不能独立证明实际 provider 请求中的完整 system 内容没有 variant appendix。旧 HC08 JSON 和报告保持原样，本说明不把这一计数升级为独立验证结论。

## 原始输入指纹

以下 SHA-256 用于确认更正只读取既有数据；这些文件未被本次修订写入。

| 输入文件（均位于 `eval_output/phase7b-hc02-prompt-ab-single-pair-v2-20260929/`） | SHA-256 |
|---|---|
| default `pair-01-default/HC02/trial-1/result.json` | `fbf33c04882adbd682e383721a38b2b1c3c1e9b6de0a8ffc16e643c38711714e` |
| default `pair-01-default/HC02/trial-1/runs/20260929-080705-3ce9ef/events.jsonl` | `c7d08526c89b5c8cc1525df21c89ed3954585ca959f8ecac1189e63bf7948862` |
| default `pair-01-default/HC02/trial-1/runs/20260929-080705-3ce9ef/trace.jsonl` | `037f3c9c74cf5649ea788d6d17419d3d6fee17bd6a1cf72aa1b4d6ee26921cb5` |
| variant `pair-01-variant/HC02/trial-1/result.json` | `a67bce53973961e8ca19798800f7d1711906dbbb53a7adde1b67030376dbb236` |
| variant `pair-01-variant/HC02/trial-1/runs/20260929-080950-cf4db7/events.jsonl` | `2939cfb69562d57e446708f39ae4cbdaf34bf70e97e4e48366468fcaa8543a90` |
| variant `pair-01-variant/HC02/trial-1/runs/20260929-080950-cf4db7/trace.jsonl` | `a56f5b0f51701366273c9f3b9912930f557ca8fa97e60f1593c490d9fa045497` |
| `comparison.json` | `df1c6f0a7f34d973951a646818e82fb692f30a53ede28d0fea57bdca56c77e60` |
