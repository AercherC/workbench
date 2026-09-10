# KamaEval — Agent 评测框架（外部测试层）

KamaClaude 的 headless Agent Eval：在隔离 workspace 中以子进程运行**真实 AgentRunner**，
用确定性 grader 判定业务成败。**不修改 Agent 核心**（`src/kama_claude` 保持 0 diff）。

- 包：`evals.kama_eval/`；用例：`cases/`；框架自测：`tests/`（pytest，不调 LLM）
- 运行入口：`evals/kama_eval/cli.py`（`python -m evals.kama_eval.cli`）
- 进度/续做追踪：见 `.workbuddy/memory/KamaEval_progress.md`

## 快速开始

```bash
# 框架自测（确定性，不调 LLM）
PYTHONPATH="src;." .venv/Scripts/python.exe -m pytest evals/tests -q

# 跑真实 LLM（repeats=1 默认；worker 子进程从项目根 .env 读取凭据）
PYTHONPATH="src;." .venv/Scripts/python.exe -m evals.kama_eval.cli [--case C06A] [--suite capability] [--output-dir eval_output]
```

## 目录职责

| 路径 | 职责 |
|---|---|
| `schema.py` | EvalCase / GraderSpec / TrialLimits / AgentRunArtifact(runtime) / TrialResult |
| `loader.py` | 按 suite/id 发现并校验 `cases/**/case.yaml`（suite 以 yaml 声明为准） |
| `environment/` | LocalEnvironment：临时 workspace + per-trial nonce（`KAMA_EVAL_TOKEN`）注入子进程 env |
| `agent/` | DirectSubprocessAgentAdapter：写 request → 拉起 worker → 读 result |
| `worker.py` | 子进程内跑真实 AgentRunner；收集 runtime 元数据（manifest） |
| `graders/` | 确定性评分器：output/file_state/json_state/command/event_policy/files_unchanged |
| `trial.py` | 单次 Trial：prepare → run → **overlay grader assets（hidden）** → grade → record |
| `recorder.py` | 落盘 manifest.json / agent_result.json / stdout / stderr / events/*.jsonl |
| `runner.py` + `cli.py` | 跨 repeats 聚合 + 报告 |

## Case 布局

```
cases/<suite>/<CASE>/case.yaml    用例声明（turns/limits/graders/fixture）
cases/<suite>/<CASE>/fixture/     agent 运行期可见的初始文件（可含 {{nonce}} 占位符）
cases/<suite>/<CASE>/grader/      hidden 测试资产：agent 跑完后才 overlay 进 workspace
```

- **Capability coding case**（C01–C05/C07/C08 等）：fixture = 小型真实 repo + 真 bug/stub；
  hidden pytest 由 `command` grader 用评分解释器（`{{python}}`）执行。
- **校准（Case Validity）**：`evals/tests/test_case_validation.py` 用人工构造的
  buggy / golden / alternative-correct 版本离线断言 grader 判定，不调 LLM。

## Benchmark 的隐私边界（重要）

- **对单次 Trial 的 Agent 是 hidden**：grading 资产（`grader/`）在 agent 跑完后才注入，
  `case.yaml` 的答案/grader 配置不进入 workspace，per-trial nonce 只存在于子进程 env。
- **但这不是真正的 private held-out benchmark**：case.yaml、fixture 与 grader 与 Agent
  源码同库可见（任何能读仓库的人都可看到题目与判据）。风险：对模型/实现"见题"后，
  分数反映记忆而非能力；一旦用例泄露到训练语料，校准即失效。
- **推论**：本仓库的 eval 分数只用于本地回归/能力探测；若未来要做严格能力宣称或
  跨团队对比，需要独立的 **private eval repo / CI**（用例与源码分离、只对 harness
  开放运行入口），并配合泄露检测（例如用 held-out 题抽查）。
