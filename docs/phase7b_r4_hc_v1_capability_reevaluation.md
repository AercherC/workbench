# Phase 7B-R4：HC-v1 Capability Re-evaluation（2026-09-26）

## 结论

- `PHASE_7B_R4_STATUS: CLOSED`
- `PHASE_7B_STATUS: NOT_CLOSED`
- `HC_V1_CAPABILITY_EVIDENCE: VALID`
- `HC_V1_SATURATION: YES`
- `NEXT_RECOMMENDED_PHASE: HC-v2 prospective difficulty calibration`

HC-v1 在冻结协议下取得 36/36 个正式可评分结果：35 `FULL`、1 `FAIL`，`capability_success_rate = 35/36 = 97.22%`。12 题中 11 题为 3/3 `FULL`，HC04 为 2/3。仅观察到一次真实 Agent failure，未发现至少两种稳定、可复现的 Agent failure pattern。HC-v1 已接近饱和，足以作为进入下一轮 HC-v2 难度校准的依据；Phase 7B 因尚无满足稳定失败模式要求的新题本证据而不关闭。本轮没有运行或修改 HC-v2。

## 冻结身份与配置

| Identity | SHA-256 |
|---|---|
| Runtime baseline | `6a4b8f600ddcb1af3b976716fd38298a246f077350eb55ba97b73263a334112a` |
| Evaluation protocol | `1e610cc05f1db2608c0f5bf79fdb53ac432f15c5fa6555951c507c17280de075` |

模型为 `deepseek-flash`，provider 为 `anthropic`，tool profile 为 `coding-no-subagent`。HC01–HC12 均为 `max_steps=34`、trial wall timeout `120s`；provider attempt/stream idle timeout 均为 `null`。全部运行批次的上述字段、case hash 与当前源文件一致；每批 12/12 preflight 有效。未修改 Agent/Core、题本、hidden tests、max steps 或 timeout policy；没有复用旧协议的 capability trial。

| Case | Case hash |
|---|---|
| HC01 | `9f9ecfd59be6b682226697939800e791689fa583280b7c1f77c783323ba8e9fd` |
| HC02 | `b0ad87f5f3d0d2fa0fc7bf8aaa8023da09c0aae08ab5340d15e5ebb918df9707` |
| HC03 | `98fc23832cb03177acdb60bd46c01d3f7fe8cf0217adab86f3fb1ebc17cfe806` |
| HC04 | `ed404b57d339ed953dfe94ad021fdeaeba8b8e0de782eb3560b3fe8b57bad56e` |
| HC05 | `a31f8b55ef2c87f1427e4c466314047abf106ee97b76c268ac215080dfe23534` |
| HC06 | `867f8f68c506bc2091d20239815b709fbf67d8f1b50df6cc5b3f22d34746d937` |
| HC07 | `a203efe84b76e5606f5923c1bbb205e854b9b5eed832d9f41e0ad0595a93b886` |
| HC08 | `78176281d7a3d3554431368e0f749dd68f4c3605761281b1a74af0f3269cbb78` |
| HC09 | `389198707e666a09c26ec13ff5403954e4d775e475d3e1785714c65fd1270c6f` |
| HC10 | `71b5c9c0d0985cb89bd228a6aa1ea83e27865cc19a674318a9badbb35a843abb` |
| HC11 | `148c6ada16a699fe0f2854f134751b32211102d415cc754253b780e9546dde77` |
| HC12 | `46924c4de211aca92263e2fa30b38d9b39b0f8104030b9e588fb4582b695a7f3` |

## Execution

首批 36 个正式 launch：30 `SCORED`、6 `NOT_SCORED`。按既有规则仅为未评分位置 fresh rerun，原始 launch 不覆盖。正式位置的完整来源链为首批 36 + 补跑 6 + 4 + 2 + 1 = **49 LAUNCHED**，其中 **36 SCORED**、**13 NOT_SCORED**，`execution_completion_rate = 36/49 = 73.47%`。全部 13 次未评分均为 `TRIAL_WALL_TIMEOUT / INFRA_ABORT`，root cause `UNKNOWN`；`WORKER_ERROR=0`、`HARNESS_ERROR=0`、`PROVIDER_ERROR=0`。活动 phase 不用于猜测根因。

另有一次补跑入口误将已评分的 HC01/trial-1 再次启动，得到 `FULL / SCORED`；该额外尝试保留在 `phase7b-r4-hc-v1-20260926-rerun-2`，**不进入 36 个正式 capability 结果**。若统计 R4 期间实际全部 worker launch，则为 **50 LAUNCHED / 37 SCORED / 13 NOT_SCORED**，`execution_completion_rate = 37/50 = 74.00%`。后续使用显式 scored-source 快照，使补跑只启动未评分位置。

首批、各轮补跑和 scored-source 快照均位于 `eval_output/phase7b-r4-hc-v1-20260926*`。最终 36 个结果见 `eval_output/phase7b-r4-hc-v1-20260926-rerun-4/trials.json`；真实原始结果来源见 `eval_output/phase7b-r4-hc-v1-20260926-resume-snapshot-3/scored_sources.json`，HC04/trial-1 的最后一次新结果在 rerun-4 目录。快照只复制同协议的已评分 result，用于继续 resume，不覆盖原始证据。

## Capability（36 个正式 SCORED 位置）

| Case | Trial 1 | Trial 2 | Trial 3 | FULL |
|---|---|---|---|---|
| HC01 | FULL | FULL | FULL | 3/3 |
| HC02 | FULL | FULL | FULL | 3/3 |
| HC03 | FULL | FULL | FULL | 3/3 |
| HC04 | FULL | FULL | FAIL | 2/3 |
| HC05 | FULL | FULL | FULL | 3/3 |
| HC06 | FULL | FULL | FULL | 3/3 |
| HC07 | FULL | FULL | FULL | 3/3 |
| HC08 | FULL | FULL | FULL | 3/3 |
| HC09 | FULL | FULL | FULL | 3/3 |
| HC10 | FULL | FULL | FULL | 3/3 |
| HC11 | FULL | FULL | FULL | 3/3 |
| HC12 | FULL | FULL | FULL | 3/3 |

正式分类：`FULL=35`、`PARTIAL=0`、`FAIL=1`、`WORKSPACE_VIOLATION=0`、`FAIL_AGENT=1`（对应 HC04 的 `FAIL`）。Gate：target **35/36**、regression **36/36**、hidden **35/36**、workspace **36/36**。`capability_success_rate = FULL / SCORED = 35/36 = 97.22%`。

### 唯一 Agent failure：HC04/trial-3

来源：`eval_output/phase7b-r4-hc-v1-20260926-rerun-2b/HC04/trial-3/`。执行为 `COMPLETED / SCORED`，`root_cause=NONE`；外部 grader 判 `FAIL`，正式 `failure_type=INCORRECT_PATCH`。target 测试明确显示 `201A-01-01T23:58:39.239769+03:00` 未抛出要求的 `ValueError`；hidden 对非法三位数 AM/PM 前缀也未得到 `ValueError`。regression 与 workspace gate 通过。`patch.diff` 没有业务源码修改，只有 pytest 缓存；轨迹指标记录 34 steps、40 tool calls、0 mutation、1 verification。直接观察到的失败行为是耗尽 34 步仍未实施修复；不能把它归因于 infrastructure、wall timeout 或评分协议。HC04 的另两次 scored 结果均为 `FULL`，因此这只是单次真实失败，不是稳定模式。

## 判断与边界

1. **HC-v1 接近饱和：YES。** 35/36 `FULL`，11/12 题 3/3 `FULL`。
2. **至少两种稳定 Agent failure pattern：NO。** 只有 HC04 一次 scored failure；重复 wall timeout 属于 `NOT_SCORED`，不能充当失败模式。
3. **失败归因：** HC04/trial-3 有完整评分与测试失败、无业务源码修改的直接证据，可判 Agent 未完成实现；它尚不足以定义一般能力边界。13 次 wall timeout 的底层原因保持 `UNKNOWN`。
4. **进入 HC-v2 难度校准：YES。** 有效且近饱和的 HC-v1 证据支持前瞻性校准更有区分度的题本，同时应将固定协议下较低的 execution completion rate 作为单独约束。不得依据本轮结果回改 HC-v1 题本或协议。
