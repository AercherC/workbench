# KamaClaude Desktop — D4 执行计划

> 前置：D3 已完成（真实 daemon 接入 + 端到端 smoke 通过，113 用例全绿）。
> 目标：把 D3 的 one-shot `agent.run` 升级成**真实多轮会话态**：每 Tab 对应一个 daemon session，消息复用 thread；支持历史恢复、压缩、关闭。
> 截止点：开 Desktop → 新建会话 → 连发多条消息（daemon 复用同一 thread）→ 关闭再 resume 看到历史 → 压缩上下文。

## 范围与边界（明确不动）

- AgentLoop / AgentRunner / SessionManager / PermissionManager / Context — **不读不改**（同 D3）
- daemon IPC 协议语义不变；`session.*` / `run.*` / `tool.*` / `permission.*` / `llm.token` 命名沿用
- renderer UI 视觉与交互零回归（D2 的 19 截图 + D3 行为必须保留；mock 路径保持完整）
- `_matches_scope` 只支持 `global` / `run:<id>`，**无 `session:` scope** → 事件按 session 路由必须在 renderer 客户端做

## 核心架构决策

1. **每 Tab 持有一个 daemon `session_id`**（`SessionTab.daemonSessionId?`）。首次 `handleSend` 时 `createSession('chat')` 取 id 并缓存；后续消息走 `sendMessage(session_id, content)` 复用 thread。
2. **事件路由靠「sidecar」**：D3 的 `daemon:event` 只发了 `MockEvent`，丢掉了 `session_id`/`run_id`。D4 改为发 `{ event, session_id, run_id }`。renderer 用 `session_id`（优先）或 `run_id→tabId` 映射定位目标 Tab；兜底回退 activetab。
   - `run_id→tabId` 映射在 `sendMessage` 拿到 `run_id` 后立即记录（daemon 先回 JSON-RPC 响应再发 `run.started`，无竞态）。
3. **`run.started` 已承载本轮用户输入**（daemon `run.started.goal` = 该轮消息内容），eventAdapter 现有 `run.started → {type:'run.started', content: e.goal}` 已能追加 user 时间线条目，多轮天然成立，**无需乐观本地插入**。
4. **`get_history` 返回 Anthropic messages**，写 `historyToTimeline()` 转成 `TimelineItem[]`（user/assistant 文本；tool blocks 首版忽略），用于 resume 重建。

## 子阶段

| 子阶段 | 内容 |
|--------|------|
| D4.1 | 每 Tab 真实 session + 多轮 send + 事件按 session/run 路由到正确 Tab。替换 `agent.run` 为 `createSession`+`sendMessage`。 |
| D4.2 | 历史恢复：`listSessions()` 填充侧边栏；点击 → `resumeSession`+`getHistory` 重建 timeline 并绑定 `daemonSessionId`。 |
| D4.3 | 生命周期：关闭 Tab → `closeSession`（best-effort）；SessionWorkspace 头部加「压缩」→ `compactSession`。 |
| D4.4 | 验证：typecheck(4) + vitest + build + 真实 daemon 多轮 smoke（create→2×send 复用 thread；list→resume→get_history 重建；closeSession）。 |

## 关键文件

### 新增/修改
```
desktop/src/preload/index.ts              # onEvent 载荷改为 {event, session_id, run_id}
desktop/src/preload/index.d.ts            # DaemonApi.onEvent 类型同步（payload 带 meta）
desktop/src/main/index.ts                 # daemon:event 发送 sidecar {event, session_id, run_id}
desktop/src/main/eventAdapter.ts          # （可选）session.message_received 等仍转 null，不动
desktop/src/renderer/mocks/types.ts       # SessionTab.daemonSessionId?
desktop/src/renderer/api/daemonApi.ts     # 类型收窄（可选）
desktop/src/renderer/stores/sessionStore.ts  # dispatchEvent → 支持指定 tabId（dispatchToTab）
desktop/src/renderer/App.tsx              # handleSend 走 session；onEvent 按 sidecar 路由；runId→tabId ref
desktop/src/renderer/lib/history.ts       # historyToTimeline(messages) 转换器（D4.2）
desktop/src/renderer/components/SidebarDrawer.tsx  # 历史会话列表 + resume（D4.2）
desktop/src/renderer/components/SessionWorkspace.tsx  # 压缩按钮（D4.3）
```

## 验收门槛

1. `npm run build` 通过
2. `npx vitest run` 通过（含新增 D4 单测：dispatchToTab 路由、historyToTimeline、handleSend 走 session 的 fake-daemon 测试）
3. 真实 daemon 多轮 smoke：同 Tab 连发 2 条 → 第 2 条能看到第 1 条上下文（证明 thread 复用）；resume 后 timeline 重建
4. D2 mock 路径 19 截图重跑视觉一致（零回归）
5. 关闭 Tab 触发 `session.close`；压缩按钮触发 `session.compact`

## 风险与兜底

| 风险 | 兜底 |
|------|------|
| `run.started` 延迟导致用户消息晚到 | 依赖 daemon 必然回 `run.started`；首版不乐观插入，若体验差再补乐观 |
| `get_history` 的 tool blocks 无法映射到 timeline | 首版只抽 user/assistant 文本，tool 块忽略（历史视图以对话为主） |
| 多 Tab 并发 run 事件串台 | sidecar + runId→tabId 映射已隔离；极端并发场景记为已知限制 |
| resume 后 daemon 内存态与磁盘 thread 不一致 | 以 `get_history` 为准重建 renderer timeline；daemon 侧 `resume` 已载人内存 |
