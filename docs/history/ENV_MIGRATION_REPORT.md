# Runtime Credential Migration 报告

**执行日期**：2026-09-10
**任务**：把 Provider 运行时凭据从「仓库源码根 `.env`」迁移到「全局用户级配置 `~/.kama/.env`」，并确保问题真正解决。

---

## 1. 结论

迁移完成，端到端已验证。凭据现在只有一个来源，且与任何工作目录无关。

| 项目 | 迁移前 | 迁移后 |
|---|---|---|
| 凭据位置 | `<repo>/.env`（在源码树内） | `~/.kama/.env`（用户主目录） |
| 解析出的 source | `legacy` | `global` |
| 启动日志 | 每次一条 legacy WARNING | 无警告 |
| 仓库内凭据文件 | 有 | **无**（仅留 `.env.example` 模板） |
| eval 侧凭据加载 | 3 处各自 `load_dotenv` | 统一走 `load_runtime_environment()` |

---

## 2. 为什么必须迁移（不是"清洁癖"）

功能上原状态**并不坏** —— `detect_source_root()` 从包位置定位源码根，与 cwd 无关，任意 cwd 都能取到 key 与模型。真正的代价在别处：

1. **敞口**：凭据文件与代码同树。`.gitignore` 挡得住 `git commit`，挡不住打包、压缩、拷贝、换机器。
2. **语义**：它是「开发态兼容」路径，迟早该退场。临时机制最大的风险是永远没人回来清理。
3. **噪音**：每次 daemon 启动一条迁移提示（`get_config()` 早于 `setup_logging()`，用 info 会被 `lastResort` 丢弃，因此必须是 warning）——它看起来像错误，实际是提示。

行业共识支持这个方向：调研的 9 个 AI 编码工具（Claude Code / Codex CLI / OpenCode / Gemini CLI / Qwen CLI / Cursor / Kilo Code / Pi / Aider）**全部**把 Provider 凭据放在用户主目录下的全局位置，没有一个让"daemon 能否连上 LLM"依赖进程 cwd。

本仓库自身也早有先例：`~/.kama/policy.toml` 本就是 kama-core 管理的全局用户级运行时配置。把 `.env` 放过去是**延续既有设计**。

---

## 3. 实际执行的步骤

1. 备份原 `.env`（先落到 `tmp/env-backup/`，后移出仓库至 `~/.kama/backup/`）
2. `cp <repo>/.env ~/.kama/.env`，校验 sha256 完全一致
3. 修复 eval 侧三处项目根耦合（见 §4）
4. 验证：三个 cwd 解析、完整测试套件、KamaEval 真实用例
5. `<repo>/.env` **移出**仓库 → `~/.kama/backup/env.source-root.20260910-204709.bak`
6. 再次全量验证 + 密钥泄漏扫描

凭据哈希（迁移前后一致）：

```
bcdb33c20688bc4b88d84d8dd70f7a66ff6d6b02077df44b6e6f8beec74fd6a6
```

---

## 4. 顺带修掉的同源缺陷（本次关键发现）

全仓扫描发现 eval 脚手架里有 **3 处**自行加载 dotenv，绕过了统一解析器：

| 文件 | 原代码 | 问题 |
|---|---|---|
| `evals/kama_eval/worker.py:191` | `load_dotenv(_PROJECT_ROOT / ".env", override=False)` | worker 子进程 cwd 是隔离 workspace，于是把凭据**硬绑回项目目录**——与本次要修的是同一类缺陷，只是发生在 eval 侧 |
| `evals/kama_eval/baseline.py:176` | `load_dotenv()` | 无参调用走 `find_dotenv()`，**按 cwd 向上搜索**，是 cwd 耦合的另一种形态 |
| `evals/kama_eval/baseline_results.py:274` | `load_dotenv()` | 同上 |

改法：worker 改用 `load_runtime_environment()`；两个 `__main__` 脚本里的调用**直接删除**——它们随后调用的 `get_config()` 本身就会解析运行时配置，那次 `load_dotenv()` 纯属冗余，且走的是 cwd 耦合的旧路径。

> 这不是可选清理。只要留下任一处，凭据来源就仍然分裂成多份，"迁移"就只是把主路径搬走、把后门留着。

**回归护栏**：新增 `test_dotenv_loading_is_centralised_in_config_loader`，静态扫描 `src/` 与 `evals/`，只允许 `core/config_loader.py` 出现 `load_dotenv`。已用「临时植入越界调用 → 测试失败 → 移除 → 测试通过」反证过它确实有牙。

---

## 5. 验收证据

### 5.1 解析层：三个不同 cwd，结果完全一致

| cwd | source | llm.default_model | API Key |
|---|---|---|---|
| 仓库根 | `global` | `deepseek-v4-flash` | present(len=35) |
| `C:\Users\chchxh` | `global` | `deepseek-v4-flash` | present(len=35) |
| `D:\temp\kama-neutral-cwd` | `global` | `deepseek-v4-flash` | present(len=35) |

注意模型是 `deepseek-v4-flash` 而非 `claude-sonnet-4-6` —— 后者是 `.env` 找不到时的**静默回退值**，正是当初 `llm_error` 的第二个成因。

### 5.2 端到端：从中性目录启动真实 daemon（仓库内已无 `.env`）

```
permission manager: timeout_s=60.0  persistent=2 entries
sessions root: D:\temp\kama-neutral-cwd\sessions
kama-core 0.0.1 listening addr=127.0.0.1:7437
config: ... llm=LlmConfig(default_model='deepseek-v4-flash', router='static') ...
httpx2  HTTP Request: POST https://api.deepseek.com/anthropic/v1/messages  "HTTP/1.1 200 OK"
```

- 启动日志 **无任何 legacy 提示**
- 真实 LLM 调用返回 200，模型实际输出 `迁移` `完成`
- 事件链完整：`run.started → session.created → step.started → llm.model_selected → llm.token ×2 → llm.usage → step.finished → run.finished(status=success)`，**0 个 error 事件**
- token 用量：237 in / 20 out

### 5.3 KamaEval：worker 子进程（cwd = 隔离 workspace）

```
E01 (smoke) repeat 0: status=pass agent=success false_success=False
Suite Success: smoke 1/1 (100%)
input_tokens=575 output_tokens=353
```

仓库内已无 `.env`，worker 依然拿到凭据 → 统一解析器在 eval 路径上生效。

### 5.4 质量门禁

| 门禁 | 结果 |
|---|---|
| `pytest tests` | **144 passed** |
| `ruff check src tests` | All checks passed |
| `mypy src` (strict) | Success: no issues found in 94 source files |

> `ruff check src tests scripts` 里的 `scripts/` 目录不存在 → E902，属既有环境问题，非代码问题。

### 5.5 密钥泄漏扫描

对仓库内 718 个非忽略文件，用 `~/.kama/.env` 中的真实值做子串匹配：

| 变量 | 类型 | 命中文件数 |
|---|---|---|
| `ANTHROPIC_API_KEY` | **SECRET** | **0** |
| `ANTHROPIC_BASE_URL` | config | 2 |
| `KAMA_LLM_DEFAULT_MODEL` | config | 4 |
| `KAMA_LOG_FILE` | config | 3 |

密钥零命中；命中的三项均为本就可公开的配置值（endpoint、模型名、日志路径）。

---

## 6. 最终状态

```
<repo>/                      → 仅 .env.example（模板，2120 bytes）
~/.kama/.env                 → 生效中的运行时凭据（1962 bytes，hash 与原件一致）
~/.kama/backup/              → 回退备份 env.source-root.20260910-204709.bak
~/.kama/{policy.toml,logs/,traces/}  → 既有全局配置/状态，未改动
```

仓库内 `find . -name ".env"` 的残留只在 `tmp/pytest-tmp/**`（单元测试自建的假 fixture，值全是 `*-value` 占位符），且 `tmp/` 已被 `.gitignore:31` 忽略。

---

## 7. 回退方法

```bash
cp ~/.kama/backup/env.source-root.20260910-204709.bak \
   "D:/code/kamaclaude/KamaClaude-main/KamaClaude-main/.env"
```

`.env` 从未被 git 跟踪（`.gitignore:1`），因此回退与删除都不会产生 git 变更。重启 daemon 生效。

---

## 8. 遗留与建议

1. **`.kama` 命名重载**：`~/.kama/` 是全局配置目录，而 `<repo 上一级>/.kama/sessions` 是工作区会话目录——同名不同义，理解成本高。建议后续给其中一个改名。**未改动**。
2. **`~/.kama/.env` 的 ACL**：NTFS 上 `chmod 600` 无效，实际依赖用户配置目录的继承 ACL（`SYSTEM` / `Administrators` / 用户 / 本机沙箱用户组）。与 Windows 上 `~/.claude/.credentials.json` 同机制，可接受；若要更严可断开继承只授权本用户。
3. **`evals/` 不在 lint 门禁内**，存在 6 处既有 E501。本次改动未新增，但建议把 `evals` 纳入 `ruff check` 范围。
