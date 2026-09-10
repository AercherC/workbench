# KamaEval v0 实施进度

> ⚠️ 本文件是早期实施过程稿（Phase 0–1 时代），**已过时**：其中的设计决策（如 grader
> 目录直传路径）已被实现取代。当前进度与续做入口见
> `.workbuddy/memory/KamaEval_progress.md`；框架结构与隐私边界见 `evals/README.md`。

> 中断续做入口。每次完成一个 Phase 后更新本文件。
> 续做时：读本文件 → 看「当前位置」→ 从下一个未完成的 Phase 继续。

## 环境备忘
- 无 `uv` 命令，用 `.venv/Scripts/python.exe`
- venv 内原本无 pip，已用 `python -m ensurepip --default-pip` 引导
- 已装 PyYAML 6.0.3（需同步登记到 pyproject dependencies）
- 跑脚本需 `PYTHONPATH=src`

## 当前位置
**Phase 0 — 准备（已完成）**
下一步：Phase 1 schema.py + loader.py

---

## Phase 清单

| Phase | 内容 | 状态 | 产出文件 |
|---|---|---|---|
| 0 | 环境准备 | [x] | — |
| 1 | Schema + Loader | [ ] | `schema.py` `loader.py` |
| 2 | LocalEnvironment | [ ] | `environment/base.py` `environment/local.py` |
| 3 | AgentAdapter + Worker | [ ] | `agent/base.py` `agent/direct_subprocess.py` `worker.py` |
| 4 | Recorder | [ ] | `recorder.py` |
| 5 | Graders | [ ] | `graders/*.py`（6 个 grader） |
| 6 | TrialRunner | [ ] | `trial.py` |
| 7 | EvalRunner + repeats | [ ] | `runner.py` |
| 8 | Metrics + Report | [ ] | `metrics.py` `report.py` |
| 9 | CLI | [ ] | `cli.py` |
| 10 | E01–E08 Cases | [ ] | `cases/**` |
| 11 | eval framework tests | [ ] | `evals/tests/**` |

---

## 关键设计决策（续做时勿推翻）

1. **worker 传 PYTHONPATH=repo根+src，cwd=trial workspace**
   因为 `-m evals.kama_eval.worker` 需要 repo 根在 path，而 worker cwd 必须是 workspace
   （`.kama/context.md` 按 workspace 加载）。两者靠 PYTHONPATH 解耦，不用 os.chdir。

2. **worker 一律走 session 模式**（即使单轮）
   这样 thread/events 落点统一可预测。多轮复用同一个 Session，同一 store。

3. **多轮必须先 `store.append_message(user)` 再 `run_and_capture`**
   原因：`ExecutionContext.__post_init__` 在 prefill_messages 非空时不会自动补 goal，
   第二轮若不先写 user 消息，本轮输入会丢失。

4. **session store / runs 落在 artifact 目录，不落在 workspace**
   保持 workspace 只有 fixture + agent 改动，files_unchanged 等 grader 不被污染。

5. **grader 目录不进 workspace**：case_dir/grader 由 GradingContext 直接传路径，
   command grader 用 `{grader_dir}` 占位符替换，Agent 看不到。

## 未完成 / 待确认
- [ ] pyproject 登记 pyyaml 依赖
- [ ] E07 subagent failure case 需 mock provider（归 Regression，不进 Capability 总分）
