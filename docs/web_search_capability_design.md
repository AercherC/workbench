# Web 搜索能力接入设计（2026-09-13）

> 目标：让 agent 在分析问题时能先检索外部资料再下结论，而不是依赖参数记忆臆造。
> 前提约束：**DeepSeek API 不提供内置联网搜索**（其 Anthropic 兼容端点亦无 server-side
> search tool），必须自接外部搜索源。

## 一、主流接法（调研结论）

| 接法 | 代表 | 特点 |
|---|---|---|
| 内置 tool | Claude Code `WebSearch`/`WebFetch`、OpenCode `webfetch` | 开箱即用；CC 的 search 在服务端执行、fetch "lossy by design"（抓 URL + 小模型按 prompt 提取） |
| MCP server | tavily-mcp、brave-search-mcp、官方 mcp-server-fetch | 零改码获得；本项目已有 MCP client，**今天就能挂 tavily-mcp 用** |
| 框架内置/裸 API 包装 | smolagents `WebSearchTool`（DuckDuckGo）、pydantic-ai（DDG / provider 原生 / Tavily 三条路）、LangGraph 手动包 Tool | 一个函数包成 tool，接口形态统一为 `search(query) -> [{title,url,snippet}]` + `fetch(url) -> markdown` |

结论：**就是两个普通工具**，无框架级魔法。对本项目，原生内置（对齐工具语义/权限/trace 面）
优于 MCP 挂载（多一个 Node 子进程依赖），但 MCP 可作为立即可用的过渡。

## 二、Provider 选型（用户在中国、模型走 DeepSeek）

| Provider | API 形态 | 免费额度 | 大陆可达性 | 判定 |
|---|---|---|---|---|
| **Tavily** | POST `api.tavily.com/search`，返回 answer + results(title/url/content/score)，为 agent/RAG 设计 | 1000 credits/月，$0.008/credit | 常需代理 | **首选**（结果即带 content，省一次 fetch） |
| SearXNG（自托管） | JSON API（`format=json`），可聚合必应/百度等境内源 | 无上限 | **最佳**（境内部署即无墙） | 备选（愿运维则最稳） |
| Brave | GET + token 头 | 免费档已收缩为 $5/月 credit | 不稳 | 不推荐 |
| Serper | Google SERP 代理 | 一次性 2500 次 | 需代理 | 备选 |
| DuckDuckGo | `ddgs` 库抓取（无官方 API） | 免费 | **2014 年起被墙** | 排除 |

推荐：**默认 Tavily，provider 做成可插拔**（`tavily` | `searxng` | `off`），
SearXNG 作为无代理/重度使用场景的自托管退路。

## 三、方案设计

### 3.1 工具面（两个内置工具，加入 builtin 注册表）

- `web_search(query, max_results=5)` → `{title, url, snippet, content?}[]`
  语义分类：READ + WorkspaceEffect.NONE（与 glob/grep 同类，不进文件指纹注册表）；
  可与读类工具并行。**注意**：它在 daemon 进程内执行（走宿主网络栈），
  **不经** WSL2/Docker bash 沙箱——沙箱管的是任意代码的文件/进程副作用，
  搜索 API 是受限出站调用，风险面完全不同。
- `web_fetch(url, max_chars≈20000)` → markdown/纯文本（截断 + `[truncated]` 尾注）
  实现可直接复用 MCP 官方 fetch server 的思路：httpx 拉取 → 读 HTML → 转 markdown，
  大小/超时硬限制（防 SSRF 内网地址：拒绝私网/loopback/链路本地目标）。

### 3.2 配置与开关（fail-soft，不膨胀命令面）

- `[websearch] provider = "off" | "tavily" | "searxng"`，默认 **off**；
  env：`KAMA_WEB_SEARCH_PROVIDER`、`TAVILY_API_KEY`、`KAMA_SEARXNG_URL`
- provider=off 时**工具不注册**——模型看不见一个必然失败的死工具，
  也不产生"有搜索能力"的错觉（宁可让它承认不能联网）
- key 只从进程 env / `~/.kama/.env` 读（沿用 config_loader 单一入口的安全边界，
  workspace 永远不是凭据来源）

### 3.3 权限与防滥用

- `DEFAULT_POLICIES`：`web_search = "ask"`、`web_fetch = "ask"`（ask 档下首次询问，
  沙箱/auto 档自动放行，deny 规则照常硬生效——与 bash 同一模型）
- prompt 引导写进工具 description：涉及"最新/版本号/事实核查/外部库用法"时先搜索，
  引用时给出来源 URL；这是行为引导，不是硬约束
- 每步搜索调用自然受 max_steps 与 RepetitionGuard 约束（连续同 query 重复搜索会被提醒）

### 3.4 实现落点（预估 ~250 行，零新 CLI）

```
src/kama_claude/core/tools/builtin/web_search.py   # WebSearchTool：query → provider → 结果列表
src/kama_claude/core/tools/builtin/web_fetch.py    # WebFetchTool：url → httpx → markdown（SSRF 守卫）
src/kama_claude/core/llm/../websearch/provider.py  # SearchProvider 协议 + TavilyProvider + SearxngProvider
src/kama_claude/core/config.py                     # [websearch] 节 + env 覆盖
runner._build_registry()                           # provider 启用时注册两工具
src/kama_claude/core/actions/semantics.py          # _READ_TOOLS 增补（并行安全）
src/kama_claude/core/permissions/policy.py         # DEFAULT_POLICIES 增补 ask
tests/unit/test_web_search.py                      # 假 provider 单测（不联网）
```

### 3.5 验收标准

1. provider=off：工具不出现在 tool_schemas，模型行为与现状完全一致（零漂移）
2. 配 Tavily 后真跑：goal 含"搜索并核实"类任务时模型主动调 web_search，
   引用带 URL；断网/key 错误时返回可操作错误信息而非静默编造
3. 集成测试挂假 provider 断言：SSRF 拒绝私网 URL、结果截断、权限 ask 触发

## 四、MCP 过渡路线（今天可用，不改一行核心代码）

在 `~/.kama/config.toml` 的 `[mcp]` servers 里挂 tavily-mcp（Node 子进程），
工具即以 `mcp__tavily__*` 形态进入 tool 列表，走现有 MCP 权限面。
缺点：多一个运行时依赖、工具语义未经本项目分类器标注（未知工具回退 ASK）。
建议：作为"先用起来"的过渡，原生双工具（3.4）落地后收回。
