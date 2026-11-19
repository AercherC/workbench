# 本机 Langfuse ingest/readback 验收

> 历史参考，非执行计划。Docker 路线已取消；本文的命令、旧授权、预算和当时状态只用于解释历史结果，不得据此启动服务、运行批次或安排验收。当前范围见 [learning/README](../../README.md#当前范围)。

本轮只把既有 Nanobot SDK + OpenInference + Langfuse 5.0.4 + grader v4 接到专用本机 Langfuse 4.67.0。入口为 `learning/langfuse_platform.py`，不调用会读取仓库根 `.env` 的 `_real()`，不修改运行时、grader 或依赖。模型配置显式使用合成 key，所有模型请求只发往入口创建的 loopback SSE。

## 最新结果：真实平台 API 通过

Docker Desktop 4.96.3 / Engine 29.9.2 已通过启动及一次正常重启，Langfuse health/readiness 返回 4.67.0，项目认证返回 `nanobot-eval`（Nanobot Evaluation）。本轮唯一实验为 [platform-20261023T090851012361Z](http://127.0.0.1:3000/project/nanobot-eval/experiments/results?baseline=platform-20261023T090851012361Z)，证据为 `D:/code/nanobot-runs/langfuse-platform-20261023-integrated/summary.json`，各 trial 仍使用其中 `trials/` 的既有格式 JSON。

| 场景 | 本地及平台分类 | repository_acceptance | 平台 trace ID |
| --- | --- | --- | --- |
| 参考修复，参数拒绝后恢复 | valid / pass | pass | `11649b80d72d28eebe8f00ac6ddc6d43` |
| 普通错误 clamp 实现 | valid / fail | fail | `8cad18103143586d31d8b38068ca3949` |
| 清空公开测试 | valid / fail，public skipped | fail | `b8b4e5704b07308d3fa92ce44fc65917` |
| 缺 grader | harness_invalid / invalid | 无 | `df0f898ada8230fba0a37dcd5439728e` |

独立读回进程精确比对了 Experiment 及四项 input/output、trial/trace 身份，完整遍历 cursor 后核对三项 categorical score 的 observation/trace subject，invalid 在同一完成点无分数；最后由新 API 客户端同窗口确认，最终缺项为空。查询窗口为 UTC `2026-10-23T09:07:51.012803+00:00` 至 `2026-10-23T09:10:00.765911+00:00`。实际 8 个 OpenInference generation 和 4 个原生 tool observation 的父子关系、闭合时间通过；参数拒绝保留 SDK `tool.failed`，工具 span 表示 SDK 分派区间，不是进程执行时长。

四项用量来源均为 synthetic SSE 的 reported，estimated 为 0；来源与 RunResult 总量可从 Experiment item output 读到，模型明细来自 observations usage 字段。读回逐项比较模型明细与 RunResult，总量不再相加。平台可能展示的自动价格计算同样只属于合成数据，不能当作真实供应商账单。真实 `N_attempt=N_valid=N_pass=0`，真实模型指标 N/A。UI **未检查**；API 通过不代表已验收 UI 展示。

实际实例明确拒绝 observations 的 `parseIoAsJson=true`（HTTP 400，提示 IO 只返回原始字符串），Experiment IO 也以 JSON 字符串返回。薄读回器移除该参数，并在 API 边界解析本轮对象型 IO。首次 60 秒查询因字符串未解析而未匹配条目，随后 400 即停；修复后只重查同一实验，没有重跑 Agent、补写分数或生成第二个实验。summary 的 `setup_recovery`、`readback_recovery` 保留准备/查询修复原因；完整 API 投影在 `api_projection`，验收范围在 `readback_verification`。

## 执行方案

1. 确认 Docker daemon；必要时正常启动已安装的 Docker Desktop。daemon 不可用则记录 blocked，平台写入、查询及四项 trial 均 not_run。禁止 reset、删除卷、安装或系统修复。
2. daemon 可用后，用已有专用 Compose 启动服务；只在 Python 内加载明确的 `service/.env`，不输出解析后的配置或凭据。检查 readiness、实际版本、`auth_check()` 与 Public API 项目信息，再开始数据写入。
3. 单一唯一 Experiment，串行运行参考修复（含 read_file 参数拒绝后恢复）、普通错误实现、清空公开测试、缺 grader 四项原生 Agent trial。复用冻结题本/提示与 `_real_task_runner()`；缺 grader 只在该次调用临时替换路径并还原。保留既有格式的 trial JSON。期望 3 valid、1 harness_invalid，评分为 pass/fail/fail，invalid 无分数。usage 是 synthetic，不产生真实费用指标。
4. 所有 observation 正常关闭、flush/shutdown 后，以独立新进程的 `LangfuseAPI` 查询真实 Public API。按本次 experiment ID、开始前一分钟至写入完成后一分钟窗口，完整遍历 cursor；在 60 秒单调时钟 deadline 内只重试查询，不重新执行或重复写入。鉴权、确定 4xx 和契约不兼容立即失败。
5. 精确比对 4 项 input/output、trial ID、trace ID、Experiment item/task→Agent→模型与工具父子关系及闭合时间、3 个 categorical repository_acceptance 的实际 subject 归属、invalid 无分数。usage 来源在 item output 中读取，Agent 汇总与 generation 明细分别核对，禁止相加。完成后由另一个新 API 客户端做最终同边界确认。未实际访问 UI 就记 UI not_checked。

通过要求是上述真实 API 证据齐全；flush、端口连通、本机 OTLP sink 或内存 ExperimentResult 均不能代替平台验收。超时报告最终缺项，失败保留本次实验供诊断；readback 子命令可以重查已有实验，不重写数据。证据只在一个新仓库外目录保存 summary 与既有 trial JSON，不保存凭据、Authorization、隐藏 reasoning、原始模型正文或 service env。已有七类/八断言及用量/资源收尾证据保留原身份，本轮不重复运行。

## 运行

```powershell
D:/code/nanobot-runs/langfuse-native-20261023/.venv/Scripts/python.exe learning/langfuse_platform.py run --output D:/code/nanobot-runs/langfuse-platform-20261023-next
# 已有写入只重查，不再运行 Agent：
D:/code/nanobot-runs/langfuse-native-20261023/.venv/Scripts/python.exe learning/langfuse_platform.py readback --output D:/code/nanobot-runs/langfuse-platform-20261023-integrated
```

`run` 要求新的输出目录，防止覆盖已有实验；示例的 `next` 是后续有明确用途时的新合成运行，当前结果已通过，无需再跑。`readback` 示例只查已有实验，不重复写入。仅本轮 HTTP 准备失败的续接使用仓库外 `continue_platform_setup.py`，它先断言没有 experiment ID、items 或已启动 trial，随后调用同一入口的 `_ready/_ingest`；最终四项 Agent 只启动一次。本轮没有使用或修改旧 `v4_experiment_probe.py`；新入口自行设置合成 key，不需要真实模型凭据。

方法依据：[SDK v5.0.4 官方 Experiment e2e](https://github.com/langfuse/langfuse-python/blob/v5.0.4/tests/e2e/test_experiments.py) 的 flush 后 API poll、[Public API](https://langfuse.com/docs/api-and-data-platform/features/public-api) 的项目鉴权及实例 OpenAPI。实现以已安装 5.0.4 的 `experiments.list/list_items`、`observations.get_many`、`scores.get_many` 强类型接口为准，服务可用后核对实例 `/api/openapi.yaml`。

## 首次执行与故障恢复记录（2026-10-23）

首次执行状态为 **blocked**。当时 Docker CLI 29.8.0 可用，但 `dockerDesktopLinuxEngine` 命名管道不存在；Docker Desktop 后端因无法重命名 `sailor-ingest.sock` 而启动失败。该首次执行未做 reset、删除卷、升级、杀服务或系统修复，证据不支持归因于 WSL 配置。以下各段保留历史过程，当前状态以本文件“最新结果”为准。

本次实际入口运行停在 daemon 前置检查，未启动 Compose，未加载平台凭据，未运行四项 Agent，未创建 Experiment/trace/score；ingest/readback 均 `not_run`，UI `not_checked`，没有实际项目或实验链接。预期服务地址为 `http://127.0.0.1:3000`，不能视为已就绪链接。脱敏证据在 `D:/code/nanobot-runs/langfuse-platform-20261023/summary.json`。新入口通过 Python 编译/导入及已安装 SDK 四个读 API 的参数签名核对；签名检查发现并修正了 `LangfuseAPI` 的导入位置（实际为 `langfuse.api`）。启动后的服务/API 契约与端到端行为仍待真实环境验证，不能把静态接口核对称为平台 PASS。

继承 `D:/code/nanobot-runs/langfuse-v4-review-20261023/REVIEW.md` 及 `with-fixture/official-experiment-v4/experiment-result.json` 的七类/八断言结果；用量来源、预算停止和资源收尾沿用该复审引用的 v3/v4 证据。原因是本轮仅新增平台薄入口，`langfuse_eval.py`、grader、运行时及依赖均未改；未重新运行其旧探针或全量测试。真实模型 `N_attempt=N_valid=N_pass=0`，真实指标 N/A。

用户随后授权尝试修复 Docker：保留并重建两处运行时 socket 目录后，Engine 29.8.0 曾正常可用；但一次正常关闭再启动后同错复发，不能认定持久修复。未启动 Langfuse、未执行平台或模型 trial。Docker 官方维护者指向 4.92 及以后版本的相关修复；本机仍是需要管理员权限更新的全用户 4.91.0。当时的修复操作与备份位置见 `D:/code/nanobot-runs/docker-desktop-recovery-20261023/RECOVERY.md`，原始 blocked 平台摘要保留其当次执行事实。

用户完成官方更新后，实际版本为 Docker Desktop 4.96.3 / Engine 29.9.2；首次启动及一次正常关闭再启动均通过，原有 1 个容器和 2 个镜像仍在。新的平台准备轮在首次镜像下载期间达到 240 秒上限，并暴露 Windows `docker compose` 启动器的子进程持有输出管道问题；只停止本次遗留的 Compose 客户端后正常记录 failed，未运行 Agent。该轮证据保留在 `D:/code/nanobot-runs/langfuse-platform-20261023-ready/summary.json`。薄入口现直接调用已安装的同一官方 `docker-compose` 二进制（已确认版本 5.6.1），镜像拉取限时 900 秒、容器 readiness 180 秒（外层 240 秒）；实际错误先按专用 service env 值及 URL 查询参数脱敏，再进入摘要。后续集成结果存放于 `D:/code/nanobot-runs/langfuse-platform-20261023-integrated`，不覆盖历史阻碍记录。
