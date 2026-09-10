# KamaClaude Desktop — D3 执行计划

> 前置：D2 已完成（静态 UI + Mock Scenario + 79 用例测试 + 19 截图）。
> 目标：用真实 daemon 替换 MockEvent 注入，UI 保持不变。
> 截止点：能开 Desktop → auto-spawn kama-core → 新建会话 → 跑一个真实 LLM turn → 看到 run events 流过来。

## 进度（更新于 2026-09-09）

| 子阶段 | 状态 | 说明 |
|--------|------|------|
| D3.1 | ✅ 完成 | KamaClient + 自动重连 + NDJSON 编解码；9 单测通过。额外把 `onData` 改为 chunk-list 流式行读取（避免 64MB 大帧 O(n²) 内存抖动），并让超大帧在 `onData` 直接丢弃不拼接 |
| D3.2 | ✅ 完成 | DaemonManager：探测既有 daemon → 否则 spawn（python -m kama_claude.core.app）→ core.ping 轮询至 ready；4 单测通过（含"复用不 spawn""spawn 后 ready""spawn 失败 reject""探活只发 core.ping"） |
| D3.6 | ✅ 完成 | eventAdapter：daemon 事件 → MockEvent；11 种有 UI 含义的事件已映射，噪音事件返回 null。新增 `assistant.token` MockEvent + runStore 折叠（增量追加到最后一条 assistant 消息）。10 单测通过 |
| D3.3 | ⏳ 待做 | Electron main IPC handlers（12 命令）→ 建议抽 DaemonRpc 层包 KamaClient 再注册 ipcMain.handle |
| D3.4 | ⏳ 待做 | Preload `window.daemonApi` 类型化桥 |
| D3.5 | ⏳ 待做 | Renderer `App.tsx` 把 `loadScenario` 换成真 `daemonApi` 订阅 |
| D3.7 | ⏳ 待做 | 权限闭环：PermissionCard → daemonApi.permissionRespond |
| D3.8 | ⏳ 待做 | 真实 daemon smoke（需 LLM 凭据） |

> 验证现状：`npm run typecheck`（4 配置全过）、`npx vitest run`（103 用例全过）、`npm run build`（electron-vite 通过）。
> 注：D3.2/D3.6 的 main 模块尚未被 main/index.ts 引入，故未进入 electron-vite 产物；待 D3.3 接线后才会打包。


---

## D3 范围（与原始 §17 对齐 + 修订）

| 子阶段 | 内容 | 与原始规划差异 |
|--------|------|----------------|
| D3.1 | KamaClient TS 实现 + 自动重连 + NDJSON 编解码 | 同 |
| D3.2 | DaemonManager：检测 + spawn kama-core + 健康探活 | 同 |
| D3.3 | Electron main IPC handlers：12 个 RPC 命令 + 事件广播 | 同 |
| D3.4 | Preload `window.daemonApi` 类型化桥 | 同 |
| D3.5 | Renderer `App.tsx` 把 `loadScenario` 换成真 `daemonApi` 调用 | 同 |
| D3.6 | daemon events → SessionEvent 联合映射器 | 新增：协议文档不全，需写适配层 |
| D3.7 | 权限闭环：`permission.requested` 事件 → `PermissionCard` → `permission.respond` | 原属 D3.5，因代码已就绪并入 D3 |
| D3.8 | 真实 daemon smoke test（Ping → Create → Send → 看到 tool.call_started） | 新增 |
| ~~原 D3.5 协议缺口~~ | daemon 代码已含 permission.* / session.list/resume/compact，仅未文档化 | 取消 |

> 原 D4（真实 Session / Chat / Streaming）仍是 D3 之后的下一个阶段，本计划不含。

---

## 边界（明确不动）

- AgentLoop / AgentRunner / SessionManager / PermissionManager / Context / KamaEval — **不读不改**
- Daemon IPC 协议语义不变（`run.started` / `tool.call_started` / `permission.requested` 命名沿用）
- renderer UI 视觉与交互零回归（D2 所有 19 截图必须重跑过）

---

## 关键文件

### 新增
```
desktop/src/main/kamaClient.ts            # TS SocketClient 镜像，net.Socket + NDJSON
desktop/src/main/daemonManager.ts         # spawn kama-core + 健康探活
desktop/src/main/eventAdapter.ts          # daemon event → SessionEvent 联合映射
desktop/src/main/types.ts                 # 命令/事件 TS 类型（mirror WIRE_PROTOCOL.md）
desktop/src/renderer/api/daemonApi.ts     # renderer 端的类型化 RPC 包装
```

### 修改
```
desktop/src/main/index.ts                 # ipcMain.handle 注册 + 转发到 KamaClient
desktop/src/preload/index.ts              # contextBridge.expose('daemonApi', ...)
desktop/src/preload/index.d.ts            # 全局 Window 类型
desktop/src/renderer/App.tsx              # loadScenario → 真 daemon；loadScenario 仅作 D2 离线 fallback
desktop/src/renderer/stores/sessionStore.ts  # 不变（已是纯 reducer，喂真事件即可）
desktop/scripts/screenshot.cjs            # 截图脚本：自动 spawn daemon 后再截
```

---

## 验收门槛

1. `npm run build` 通过
2. `npx vitest run` 通过（新增 KamaClient + eventAdapter 单测）
3. 真实 daemon smoke：kama-core 启动 → Desktop 连接 → 创建会话 → 发"你好" → 看到 `llm.token` 事件流
4. 8 状态截图在 **真 daemon + 无 mock** 下重跑，与 D2 视觉一致
5. `PermissionCard` 收到 `permission.requested` → 点击 → `permission.respond` 发出 → run 继续

---

## 风险与兜底

| 风险 | 兜底 |
|------|------|
| 没有 LLM 凭据，daemon 起不来 | DaemonManager 启动失败时把 `core.started` 缺失当作 Disconnected，UI 走 D2 的 Disconnected 态 |
| LLM 调用很慢，截图不等 | 截图脚本仍走 mock（保留 D2 `loadScenario` 作 offline fallback）；真实流程靠手工演示 |
| kama-core spawn 端口冲突 | 起之前先 `core.ping` 一次；若已有 daemon 直接复用 |
| `permission.requested` 事件触发需要真实 policy 不允许 | `~/.kama/policy.toml` 默认 allow 列表覆盖常用工具，仅 write_file/bash 的敏感路径会触发，demo 时手动造一条 |

---

## 时间盒

8 个子任务，预计 3–4 小时编码 + 1 小时真实 daemon smoke + 报告。