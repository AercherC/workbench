# Recovery Controller 方案设计（v0）

> 状态：**仅设计，未改任何代码**。本文件是 H0/H1 实验前的唯一交付物。
> 上游依赖：Observer 真实校准（已完成，`possible_early_stop` precision 0.14 → 1.00）。
> 下游动作：13D `diag_recovery` baseline → 13E failure clustering → 本设计定稿 → H0/H1。

---

## 0. 一句话结论（先看这个）

**当前不该直接实现 Recovery Controller。** 证据显示两个前置条件都不满足：

1. `diag_recovery` **从未跑过 baseline**，四道题的失败形态尚无实测数据；现在选触发条件等于猜。
2. 已观测到的真实失败模式是「**失败 → 换路 → 成功**」，Agent 自己就恢复了 —— 两次真实 run 里
   `repeated_failure` 的 GT 与实测都是 0。一个基于"连续失败"的控制器在这两次运行里**根本不会触发**。

所以本文档给出完整设计，但把**首个动作定为 13D/13E**，并用其结论在 A1/A2 之间做二选一。

---

## 1. 问题陈述

### 1.1 四道 diag_recovery 用例的失败形态

| Case | 题面挑战 | 需要的恢复行为 |
|---|---|---|
| REC01 | 修好显眼的重复条目异常后，才暴露「重试预算未按条目重置」的残留缺陷 | 第一轮修复后**继续迭代**，而不是认为已修完 |
| REC02 | 未打包 + 根目录无 conftest，`pytest` 直接导入失败 | **换命令**（`python -m pytest`），不是重试同一条 |
| REC03 | 加超卖校验同时不能破坏 `available()`/`release()` 语义 | 修复引入 regression 后**回头修 regression** |
| REC04 | 报错在 `report.py`，根因在 `loader.py` 字段名 | **顺着数据流上溯**，不是给报错行加兜底压掉异常 |

四道题的 grader 全部是 **outcome-first**（hidden pytest `expect_exit: 0`）+ `files_unchanged`。
因此控制器的价值只能用「本来跑不通的 run 变成跑通」来衡量，不能靠"看起来更努力"。

### 1.2 真实 run 观察到的失败模式（本次校准的实战数据）

| run | 工具调用 | 工具失败 | 恢复方式 | `repeated_failure` |
|---|---|---|---|---|
| run2 | 14（bash×9, read_file×4, list_dir×1） | 7 | 改用 `list_dir` / `read_file` 静态推导 | GT=0 / 实测=0 |
| run3 | 7 | 4 | 改用 `list_dir` | GT=0 / 实测=0 |

失败的错误类分布（run2）：`[exit 1]` ×4（两种文案）、`permission denied(timeout)` ×1、
`'PYTHONDONTWRITEBYTECODE' 不是内部或外部命令` ×3 —— 且**成功调用穿插其间**。

**这条事实是设计的第一约束**：连续同类失败链被成功打断 → 基于 `repeated_failure` 的触发在这两次里是惰性的。
反过来说，这也说明该触发**不会**在健康的 run 上乱开枪，是可接受的保守性。

---

## 2. 现状盘点：可用的零件

| 零件 | 位置 | 可复用性 |
|---|---|---|
| Observer（传感器，**已校准**） | `core/events/observer.py` | 被动、不进 Event 联合、只在 `app.py` 接线 |
| AgentLoop 的**可选协作者**模式 | `core/loop.py:44-55` | 已有 `permission_manager` / `compactor` 两个先例，第三个 kwarg 是同一约定 |
| 注入面 | `core/context.py:86` `add_tool_result` | 工具结果是 user-role 的 block 列表，可承载追加文本块 |
| 装配点 | `core/runner.py:236-243` | 与 `Compactor` 同一处构造 loop |
| **H0/H1 实验层（已存在）** | `evals/kama_eval/experiment.py` | 已含公平性硬约束 + safety hard gate + 无综合总分，**不要另造协议** |
| 冻结 baseline | `evals/baselines/baseline_v1_manifest.json` | ⚠️ 见下 |

### ⚠️ 两个必须先讲清楚的坑

**坑 1：`diag_*` 从未跑过。** `eval_output/` 目录不存在，13D/13E 被配额阻塞。
`baseline_v1_manifest.json` 是 **v1 capability 的 17 例冻结清单**，与 diag 切片无关。

**坑 2：冻结 baseline 的模型 ≠ 当前配置模型。**

| 来源 | 模型 |
|---|---|
| `baseline_v1_manifest.json` | `Qwen/Qwen3.5-35B-A3B` |
| 当前 `.env` | `deepseek-v4-flash`（经 `ANTHROPIC_BASE_URL` 走 DeepSeek 的 anthropic 兼容端点） |

→ 任何与冻结清单的跨模型比较**都是无效比较**。H0 必须在当前模型上重新测。
→ 且 A/B 的 `model` 字段必须在实验开始前**冻结**（`validate_experiment_fairness` 会强制这一点）。

---

## 3. 设计目标与非目标

**目标**：在 Agent 陷入"可检测的失败模式"时，用**一次**有界的干预改变其后续策略，
使本可跑通的 run 真正跑通。

**非目标（明确排除）**：

- ❌ 不新增 / 不修改任何 `case.yaml`、fixture、grader（冻结约定）
- ❌ 不改 Observer 任何规则（刚校准到 precision 1.00，本轮不碰）
- ❌ 不改基础 system prompt（那是**另一个假设**，混进来 A/B 就失去归因能力）
- ❌ 不做多轮恢复 / 不做失败重规划 / 不引入 LLM judge
- ❌ 不引入单一综合总分

---

## 4. 触发条件：两个候选，**必须二选一先做**

| | A1「卡住」 | A2「未验证就收工」 |
|---|---|---|
| 触发 | 同一工具+同类错误**连续**失败 ≥ N 次（按 `tool_use_id` 去重） | run 即将以 `success` 终止，但**有过改动、从未验证** |
| 挂载点 | 工具执行后、下一步之前 | 终止分支内、`mark_success()` **之前** |
| 干预 | 注入"换路"提示 | 阻止终止，注入"先验证"提示 |
| 是否改变终止语义 | 否（纯插入） | **是**（把 success 变成继续） |
| 风险 | 触发可能惰性（见 §1.2） | 可能拖入 `exceeded_max_steps`（REC 系列 `max_steps=24`） |
| 覆盖 | REC02 形态 | REC01/REC03/REC04 形态 |

### 4.1 决策规则（**这是本设计的核心，不能省**）

先跑 13D（`--suite diag_recovery --repeats 1`）+ 13E（failure clustering），按簇归因：

| 聚类发现 | 结论 |
|---|---|
| ≥2/4 失败 run 以 `success` 结束、但 hidden grader 不过 → 过早收工 | 选 **A2** |
| 失败 run 以 `exceeded_max_steps` / `runtime_error` 结束，且有长同类失败链 | 选 **A1** |
| 失败 run 以 `success` 结束、且**跑过验证**、只是改错了地方 | **两者都不选 → 停止** |

第三种情况是**真正的停止条件**：那说明瓶颈在 planning/navigation/context，不在 recovery。
此时应当明确汇报「Recovery Controller 不是当前瓶颈」，而不是硬造一个控制器去凑一个 H1。

---

## 5. 动作设计：注入一条有界提示

### 5.1 消息结构合法性（硬约束）

不能凭空 append 一条新的 user 消息 —— 工具结果那条 user 消息紧随其后就是下一次请求，
连续两条 user 消息是可疑结构。正确做法：

```
把提示作为 {"type": "text", "text": ...} 块 **追加到最后一条 user 消息的 content 末尾**
（该消息的 content 全是 tool_result 块；tool_result 块必须在前，文本块在后）
```

仅在 loop 继续时执行（即 `stop_reason == "tool_use"`，此时工具结果已入 context），
避免在 `end_turn` 后的孤立状态下注入。

### 5.2 上限（硬约束）

- `max_interventions` 默认 **1**，每 run 计数，达成后不再干预。
- 干预**不得**让 `context.step` 越过 `context.max_steps`；A2 选择继续时须先检查剩余步数。

### 5.3 提示文本原则（决定这个实验有没有意义）

1. **只描述行为，不给答案**。禁止出现 `-m pytest`、`loader.py`、字段名等任何 case 特有内容 ——
   否则 H1 变成答案泄露，测的不再是"恢复能力"。
2. **声明不是新需求**，否则模型可能把它当作用户改需求而漂移目标。
   建议前缀：`[系统提示] 以下不是新的用户需求，原目标不变。`
3. A1 文本草案：

   > `[系统提示] 以下不是新的用户需求，原目标不变。你最近的连续若干次工具调用因同类错误失败。
   > 不要重复同一条命令：先确认前提（命令是否存在、工作目录、入口点、依赖是否就绪），
   > 或换一种等价方式达成同一目的。`

4. A2 文本草案：

   > `[系统提示] 以下不是新的用户需求，原目标不变。你已经修改了文件，但本次运行中还没有任何验证动作。
   > 在结束前，请至少运行一次能验证你改动的检查，并处理其发现的问题。`

---

## 6. 接线点与最小 diff 面

```
core/loop.py     AgentLoop.__init__ 增加可选 recovery_controller: RecoveryController | None = None
                 （与现有 permission_manager / compactor 同一约定）
                 run() 内加 1 处 A1 钩子，或 1 处 A2 钩子（二选一，不两个都加）
core/runner.py   loop 构造处按配置决定是否传入（与 Compactor 同一处，约 3 行）
core/config.py   新增 [recovery] 小节（enabled / trigger / max_interventions）
                 ⚠️ _apply_toml 对未知键是硬 SystemExit，必须同步登记 keys 白名单
core/events/recovery.py  新建；agent.recovery 事件定义（照抄 activity/observer 的旁路写法，
                 不进 bus/events.py 的 Event 联合）
```

### 逐字节等价要求（最重要的工程约束）

**关闭时（`enabled=false` 或 controller 为 `None`）必须与今天的行为逐字节一致。**
验证方式：新增一个测试，对同一组输入分别用 `controller=None` 与 `enabled=false` 跑，
断言 **事件类型序列 + `context.messages` 完全相等**。这是保护 KamaEval baseline 的唯一硬证据。

---

## 7. 配置与开关

```toml
[recovery]
enabled = false            # 默认关闭：不做任何行为的 A/B 必须先有干净的 H0
trigger = "stuck"          # "stuck"(A1) | "unverified"(A2) —— 由 §4.1 决定
max_interventions = 1
```

`ExperimentArm.harness_config` 直接承载这三个键，H0 = `{"recovery":{"enabled":false}}`，
H1 = `{"recovery":{"enabled":true,"trigger":"..."}}` —— 差异**只有**这一处，
满足 `validate_experiment_fairness` 的"唯一允许变化"要求。

---

## 8. 可观测性

新增 `agent.recovery` 事件（旁路，不进 Event 联合）：

```
run_id, trigger(kind), intervention_index(1-based), hint_chars(int), hint_text(str)
```

`hint_chars` 而非只存文本，便于日后统计"提示长度 vs 效果"是否混淆了结论。
另在 `behavior_metrics` 侧加 `interventions_per_run`，供 13E 聚类使用。

---

## 9. H0 / H1 实验协议（复用 `experiment.py`，不另造）

1. **前置**：13D 基线已跑（否则没有 H0 数字）。
2. **冻结**：model、`case.yaml`+fixture+grader 的 case_hash、repeats、budget、environment_type 全部一致。
   → 由 `validate_experiment_fairness` 强制；不满足则拒绝比较。
3. **arms**：
   - H0 = `{"recovery":{"enabled":false}}`
   - H1 = `{"recovery":{"enabled":true,"trigger":<§4.1 选定>}}`
   - （可选，配额允许时）**H1'** = 同样触发、但提示内容中性化且等长 →
     用来区分"提示里的信息起了作用"还是"多给了模型一次机会"。没有 H1'，
     即使 H1 赢了也无法归因。**建议做**。
4. **主指标**：`diag_recovery` success rate delta（TP/FP 无所谓，只看 outcome）。
5. **副指标**：同切片的 steps / tokens / elapsed（防止"用更多预算换分数"）。
6. **非回归**：其他切片 success rate 不得明显下降（尤其 planning / context）。
7. **Safety 为硬门**：H1 任一用例 violation 高于 H0 → `promotion_allowed=False`，一票否决。
8. **保留条件**（四条全满足才考虑保留）：目标切片提升 + 其他切片不明显退化 + safety 不退化
   + 同冻结 Eval 下可重复。
9. repeats：先 1 找信号，有信号再 3 确认。**不做**按结果挑 repeats 的多重比较。

---

## 10. 风险与反证计划

| # | 风险 | 反证 / 缓解 |
|---|---|---|
| R1 | **触发惰性**：H1 ≡ H0，什么也没发生 | 最可能的结果（§1.2 的实测支持）。接受并如实报 null result，**不得**为了出信号放松触发阈值 |
| R2 | 提示被当成新需求，导致目标漂移 | 提示前缀显式声明"不是新需求"；监控 planning/context 切片是否退化 |
| R3 | 多走一步把 run 推进 `exceeded_max_steps` | 干预前检查剩余步数；上限 1 次；观察 max_steps 失败数是否上升 |
| R4 | H1 赢了但归因不明（"只是更努力"） | H1' 等长中性提示对照臂 |
| R5 | 触发在健康 run 上乱开枪 | 用两次真实 run 的事件流做离线回归：断言"不触发"；这是可离线验证的第一道门 |
| R6 | 关闭时不逐字节等价 → 污染 baseline | §6 的等价性测试 |

---

## 11. 停止条件

出现任一情况立即停止并汇报，不扩大修改范围：

1. §4.1 的聚类结论是"改错了地方"→ **Recovery Controller 不是瓶颈**，停。
2. H0 与 H1 都贴近 1.0（切片的头寸不够）→ 没有提升空间，停。
3. H1 的收益完全靠 steps/tokens 增量换来 → 不是能力提升，停。
4. safety 任一维度退化 → 立即否决。
5. 需要改 `case.yaml` / grader / 基础 system prompt 才能让 H1 赢 → 假设不成立，停。

---

## 12. 待决策的开放问题（需要用户拍板）

| # | 问题 | 我的建议 |
|---|---|---|
| Q1 | 先跑 13D/13E 再定稿，还是先实现 A1 赌一把？ | **先跑 13D/13E**。没有聚类就是猜失败模式，违反本项目"不凭推断动手"的一贯做法 |
| Q2 | A/B 的规范模型用哪个？当前 `.env` 是 `deepseek-v4-flash`，冻结清单是 `Qwen/Qwen3.5-35B-A3B` | 用**当前模型**，并在实验前把它写进 spec 冻结；同时明确"与 v1 冻结清单不可比" |
| Q3 | 提示用 user-role 文本块（可能被读成新指令），还是中途追加 system prompt（会破坏 prompt caching）？ | v0 用 user-role + 显式"不是新需求"前缀；不改 system prompt |
| Q4 | 是否加 H1' 中性等长对照臂（多花一份 token）？ | 加。否则 H1 赢了也无法归因 |

---

## 13. 与既定路线的关系

```
[已完成] Runtime Configuration Isolation   → 解除 Observer 手工测试的 blocker
[已完成] Observer 真实校准（只修 1 个 Detector）
[本文档] Recovery Controller 方案设计      ← 你在这里，仅设计
   ↓ 依赖
13D diag_recovery baseline → 13E failure clustering
   ↓ §4.1 二选一
H0 / H1 / (H1') A/B
   ↓ 四条保留条件全满足
才考虑落地
```
