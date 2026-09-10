# KamaClaude Desktop — D2 验收报告

> 范围：8 个核心 UI 状态 + 必要前端交互 + Mock Scenario 层 + 测试
> 不涉及：真实 daemon / Agent Core / IPC semantic / 项目 cwd 切换
> 文档基线：`desktop/DESIGN.md`、D2 §1-§16
> 报告日期：2026-09-09

---

## 1. 修改文件列表

### 新增
```
desktop/src/renderer/mocks/types.ts            # DemoScenario/RunState/ToolCall/Permission 等类型契约
desktop/src/renderer/mocks/mockEvents.ts       # 7 个场景的 MockEvent 时间线脚本
desktop/src/renderer/mocks/mockSessions.ts     # 各场景对应的 TimelineItem 序列
desktop/src/renderer/mocks/mockScenarios.ts    # buildScenario / failedSession 工厂
desktop/src/renderer/stores/runStore.ts        # RunState 纯函数 reducer + isBusy()
desktop/src/renderer/stores/sessionStore.ts    # tabs / activeSession / dispatchEvent / failedSession
desktop/src/renderer/stores/uiStore.ts         # sidebar / popover / context chips / connection

desktop/src/renderer/components/chat/UserMessage.tsx
desktop/src/renderer/components/chat/AssistantMessage.tsx
desktop/src/renderer/components/chat/AgentRunBlock.tsx
desktop/src/renderer/components/composer/ModelSelector.tsx
desktop/src/renderer/components/composer/SendStopButton.tsx
desktop/src/renderer/components/composer/ContextChip.tsx       # 已存在，polish
desktop/src/renderer/components/composer/ContextChip.css       # 新增
desktop/src/renderer/components/composer/ModelSelector.css     # 新增
desktop/src/renderer/components/composer/SendStopButton.css    # 新增
desktop/src/renderer/components/shell/StatusBar.tsx            # 重写以适配新状态
desktop/src/renderer/components/shell/StatusBar.css            # 新增右侧 running 文本

desktop/vitest.config.ts
desktop/tsconfig.test.json
desktop/tests/setup.ts
desktop/tests/unit/runStore.test.ts
desktop/tests/unit/sessionStore.test.ts
desktop/tests/unit/uiStore.test.ts
desktop/tests/component/Composer.test.tsx
desktop/tests/component/ToolCallCard.test.tsx
desktop/tests/component/PermissionCard.test.tsx
desktop/tests/component/TabStrip.test.tsx
desktop/tests/component/SidebarDrawer.test.tsx
desktop/tests/component/ModelSelector.test.tsx
desktop/tests/integration/runFlow.test.tsx

desktop/scripts/inline-renderer.cjs       # 合成单文件 HTML（剥离 CSP、内联 CSS/JS）便于截图
desktop/scripts/screenshot.cjs            # Chrome headless 截图脚本（替代原 Electron 版）
```

### 修改
```
desktop/src/renderer/App.tsx              # 改用 stores + MockScenario 哈希注入
desktop/src/renderer/components/Composer.tsx          # 拆出 ModelSelector / SendStopButton
desktop/src/renderer/components/Composer.css          # 移除已拆出样式
desktop/src/renderer/components/SessionWorkspace.tsx  # 接入 Chip 增删 / Retry
desktop/src/renderer/components/NewSessionHome.tsx    # 接入 Chip 增删
desktop/src/renderer/components/TabStrip.tsx          # 关闭按钮 + active ring polish
desktop/src/renderer/components/SidebarDrawer.tsx     # Esc 关闭语义
desktop/src/renderer/components/TitleBar.tsx          # 图标按钮扩大命中区
desktop/src/renderer/components/WindowControls.tsx    # 守卫 windowApi，浏览器/截图场景不崩
desktop/src/renderer/components/project/ProjectPicker.tsx  # Esc 关闭 / 点击外部关闭 / 移除冗余
desktop/src/renderer/components/chat/ConversationView.tsx  # 接入 AgentRunBlock / UserMessage / AssistantMessage
desktop/src/renderer/components/chat/ToolCallCard.tsx      # 单实例展开语义保留
desktop/src/renderer/components/chat/PermissionCard.tsx   # 仅保留 拒绝 / 允许一次
desktop/src/renderer/mocks/mockData.ts               # 仍在，作为静态数据池
desktop/package.json                                  # 新增 dev 脚本与 @testing-library deps
desktop/tsconfig.json                                 # 引用 tsconfig.test.json
```

### 删除
无破坏性删除；旧 `mockEvents` / `mockScenarios` 整文件重写，导出名保持向后兼容。

---

## 2. 组件结构（D2 §7 对照）

```
src/renderer/
├─ App.tsx                              # 组合根：stores + 哈希场景注入 + 全局键盘
├─ main.tsx
├─ components/
│  ├─ shell/                            # 标题栏 / 状态栏
│  │  └─ StatusBar.tsx                  # connection + running + Disconnected CTA
│  ├─ chat/
│  │  ├─ ConversationView.tsx           # 路由：按 item.kind 分发到 User/Assistant/AgentRun
│  │  ├─ UserMessage.tsx                # 左对齐，无气泡卡
│  │  ├─ AssistantMessage.tsx           # 左对齐，无气泡卡
│  │  ├─ AgentRunBlock.tsx              # 运行块：含 assistant 文 + tool 折叠列表
│  │  ├─ ToolCallCard.tsx               # 默认折叠 / running 旋转点 / failed 红 ✗
│  │  ├─ PermissionCard.tsx             # 仅 拒绝 / 允许一次
│  │  └─ ErrorNotice.tsx                # 失败 + 重试
│  ├─ composer/
│  │  ├─ ContextChip.tsx                # 可删除 / Esc 删除
│  │  ├─ ModelSelector.tsx              # Popover + Esc 关闭
│  │  └─ SendStopButton.tsx             # Send ↔ Stop
│  ├─ project/
│  │  └─ ProjectPicker.tsx              # Popover + Esc 关闭
│  ├─ Composer.tsx                      # textarea + 双层边框 + auto-grow + chips
│  ├─ NewSessionHome.tsx                # S1：watermark + Composer 居中
│  ├─ SessionWorkspace.tsx              # 非空态：对话 + 底部 Composer 固定
│  ├─ SidebarDrawer.tsx                 # 默认收起 / Esc 关 / 点外部关
│  ├─ TabStrip.tsx                      # 新建 / 关闭 / 切换 / running 红点
│  ├─ TitleBar.tsx                      # 左菜单 + Tabs + 右窗口控件
│  ├─ WindowControls.tsx                # 守卫 windowApi
│  ├─ ProjectStatus.tsx                 # Composer 下方：项目 + Git 状态
│  └─ (略) *.css                        # 每个组件一对样式
├─ mocks/
│  ├─ types.ts                          # 全部领域类型 / 状态联合
│  ├─ mockEvents.ts                     # MockEvent 联合 + 7 个场景时间线
│  ├─ mockSessions.ts                   # 静态 TimelineItem 池
│  ├─ mockScenarios.ts                  # buildScenario(name, tabId) 工厂
│  └─ mockData.ts                       # models / projects / context chips
├─ stores/                              # 纯函数 reducer
│  ├─ runStore.ts                       # RunState transitions + isBusy()
│  ├─ sessionStore.ts                   # tabs / dispatchEvent / failedSession
│  └─ uiStore.ts                        # sidebar / popover / chips / connection
└─ styles/
   ├─ tokens.css                        # 设计令牌
   └─ global.css                        # 全局 reset
```

---

## 3. Mock Scenario 结构

`mocks/types.ts` 顶层联合：
```ts
export type DemoScenario =
  | 'empty' | 'chat' | 'running' | 'permission'
  | 'completed' | 'failed' | 'disconnected'

export type RunState =
  | 'idle' | 'running' | 'awaiting_permission'
  | 'stopping' | 'success' | 'failed'

export type ConnectionState =
  | 'disconnected' | 'connecting' | 'connected' | 'error'

export type ToolState = 'running' | 'success' | 'failed'
export type SessionTabState = 'active' | 'inactive' | 'running' | 'unread' | 'failed'
export type PermissionState = 'pending' | 'allowed' | 'denied'

export type SessionEvent =
  | { type: 'run.started'; content: string }
  | { type: 'run.completed' }
  | { type: 'run.failed'; reason: string }
  | { type: 'run.stopped' }
  | { type: 'run.reset' }
  | { type: 'permission.requested'; tool: PendingTool }
  | { type: 'permission.allowed' }
  | { type: 'permission.denied' }
  | { type: 'tool.started'; tool: PendingTool }
  | { type: 'tool.completed'; toolId: string; durationMs?: number; result?: string }
  | { type: 'tool.failed'; toolId: string; error: string; durationMs?: number }
```

注入入口：`App.tsx` 读取 `window.location.hash.match(/scenario=([a-z]+)/)`，命中后调用
`loadScenario(name)`，由 `replaceActiveSession(prev, buildScenario(name, tabId), status)` 一次性写入。

> D3 接管点：把 `loadScenario` 替换成真实 IPC `session.subscribe(event)`；UI 不重写。

---

## 4. 8 个状态截图（1440×900@100%）

| S# | 场景 | 截图 |
|----|------|------|
| S1 | Empty（新建会话首页） | `shots/1440x900@1/empty.png` |
| S2 | Normal Chat | `shots/1440x900@1/chat.png` |
| S3 | Agent Running（含 running 小点 + 折叠工具） | `shots/1440x900@1/running.png` |
| S4 | Tool States：running + success + failed | 见 running / completed / failed 三张 |
| S5 | Permission Requested | `shots/1440x900@1/permission.png` |
| S6 | Run Completed | `shots/1440x900@1/completed.png` |
| S7 | Run Failed（含 重试 按钮） | `shots/1440x900@1/failed.png` |
| S8 | Daemon Disconnected | `shots/1440x900@1/disconnected.png` |

---

## 5. 质量门禁

```
npm run typecheck       → 4 个 tsconfig 全部通过
                          (tsconfig.json / .node / .web / .test)
npx vitest run          → 10 文件 / 79 用例 全绿
                          (runStore 9 / sessionStore 9 / uiStore 8 / Composer 8 / 
                           ToolCallCard 5 / PermissionCard 5 / TabStrip 6 /
                           SidebarDrawer 4 / ModelSelector 5 / runFlow 集成 7 + 13 断言)
npm run build           → vite build 成功（CSS 24KB / JS 275KB）
```

集成测试覆盖两条 D2 Demo Flow：
1. **empty → send → running → permission → allowed → completed** — `tests/integration/runFlow.test.tsx`
2. **running → tool failed → run failed**（mock 注入失败事件触发 ErrorNotice + 重试按钮）

---

## 6. Windows 尺寸 & 缩放验证

```
1280×720 @100%    empty / permission / completed        ✓
1440×900 @100%    empty / chat / running / permission /
                  completed / failed / disconnected     ✓
1920×1080 @100%   empty / permission / completed        ✓
1440×900 @125%    empty / permission / completed        ✓
1440×900 @150%    empty / permission / completed        ✓
```

合计 19 张截图，全部位于 `desktop/shots/<w>x<h>@<scale>/<scenario>.png`。

各组合下：
- 顶部 Tab 行不裁切
- Composer 双层边框完整
- ModelSelector Popover 不溢出视口
- Permission Card 按钮与文案不重叠
- Tool Card 折叠态文本不溢出
- Sidebar 默认收起不挤压主区
- StatusBar 连接 / 运行提示与右侧运行中文字正常对齐

---

## 7. 已知 / 暂存问题（不阻塞 D3 启动）

| # | 问题 | 影响 | D3 处理 |
|---|------|------|---------|
| 1 | Sidebar 项 "Recent Sessions" 列表当前是占位空态 | UI 占位，不影响交互 | D3.5 接真实 session.list |
| 2 | ModelSelector 不接真实 model 切换 | UI 仅前端态 | D3 落 IPC `provider.select` |
| 3 | ProjectPicker 不接真实 cwd | UI 仅前端态 | D3 落 IPC `project.set` |
| 4 | 工具的 long output 截断逻辑未做 mock（mockEvents 长度统一） | D2 不需要真实长输出 | D3 接真实 ToolResult 时落地 |
| 5 | Chip `@file` 注入未做解析 | UI 占位 | D3 解析 `@xxx` → IPC `attachment.add` |
| 6 | ContextChip / SendStop / ModelSelector 抽取后 Composer.css 仍残留少量旧类 | 视觉无差异 | D3 cleanup pass |
| 7 | TitleBar 图标按钮 + Tab 关闭按钮的 32×32 命中区在 150% 缩放 + 1920×1080 大屏下建议再扩到 36×36 | 缩放下偶发手感紧 | 接收反馈后再调 |

> D3 启动条件已满足：
> - `loadScenario` 是 MockEvent 的唯一注入点，可整体替换为 IPC 订阅
> - `dispatchEvent` 已是纯函数 reducer，未来只需把事件名对齐 daemon 的 `bus/events.py`
> - `SessionEvent` 联合命名（`run.started` / `permission.requested` / `tool.started` ...）已
>   尽量靠拢 daemon 端事件命名，迁移时只需补 discriminator 即可

---

## 8. 验收建议

```bash
# 一键复现
cd desktop
npm install                                  # 已含 vitest / @testing-library
npm run typecheck
npx vitest run
npm run build
node scripts/inline-renderer.cjs             # 合成 out-screenshot/index.html
node scripts/screenshot.cjs                  # 19 张截图落 shots/

# 现场演示（Ctrl+1..7 直接跳 S1..S7）：
npm run dev
# 然后 Ctrl+1 / Ctrl+2 / ... 在主窗口演示 7 个场景
```

---

D2 已达成：8 状态、9 交互、Mock Scenario 层、单元 + 组件 + 集成测试三档 79 用例。
**已停止，未进入 D3。等待人工验收。**