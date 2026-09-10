# KamaClaude Desktop — Design Specification

> 本文档是 Desktop 端视觉规范的权威来源。所有 UI 实现工作（含 frontend-design skill）
> 必须先读本文件，再开始编码。当 frontend-design 的默认审美倾向与本文件冲突时，
> **本文件优先**。

---

## 1. Product Character（产品气质）

**关键词：quiet / minimal / developer-tool / neutral / precise / airy / low-chrome**

KamaClaude Desktop 是一个 Agent 工作台，不是 Landing Page，不是 IDE，不是 AI SaaS 平台。
打开 App 后用户应该 3 秒内知道"我可以直接输入一个任务"。

气质参照：OpenCode Desktop — 安静、克制、轻量、开发者工具感。
大量留白、弱层级边框、内容优先。主工作区应当感觉空旷，而不是 dashboard 密集。

**Boldness 花在哪里：**
frontend-design 通常鼓励在视觉个性上大胆。本项目的"boldness"不花在装饰性视觉，
而花在 precision — 精确的间距层级、一致的字体节奏、干净的留白比例。
安静本身就是一种设计选择，需要同样刻意。

---

## 2. Reference（参考优先级）

优先级从高到低：

1. **OpenCode 风格截图**（用户提供）— 绝对权威
2. **本 DESIGN.md** — 规范层
3. **frontend-design skill** — 视觉执行质量（typography / spacing / composition 细节）
4. **web-design-guidelines skill**（如安装）— 审查层（accessibility / keyboard / focus）

frontend-design 负责视觉执行质量，不负责扩展产品需求或推翻参考方向。

---

## 3. Layout（布局）

### 3.1 整体结构

```
┌─────────────────────────────────────────────────────────────┐
│ ☰  ▦   [ Tab1   Tab2   × ]  +                    ↓  — □ ×  │  ← TitleBar + TabStrip
├─────────────────────────────────────────────────────────────┤
│                                                             │
│                                                             │
│                    （主工作区 / 会话区）                      │
│                                                             │
│                                                             │
├─────────────────────────────────────────────────────────────┤
│   @ 添加上下文…                              Model ▾    ■   │  ← Composer
└─────────────────────────────────────────────────────────────┘
```

- **自定义标题栏**：Windows 原生窗口控件（最小化 / 最大化 / 关闭），左侧图标 + 抽屉开关
- **Tab Strip**：顶部窄条，显示当前会话 Tab，可关闭、可新建
- **主工作区**：占满剩余空间，首页为 empty state + Composer，会话页为消息流
- **Composer**：底部固定，是首页最强视觉焦点
- **Sidebar**：默认收起，展开为 overlay 抽屉，不常驻占据宽度

### 3.2 首页（P01 — New Session）

```
┌─────────────────────────────────────────────────────────────┐
│ ☰  ▦   [ ✎ 新建会话                 × ]  +          ↓  — □ × │
│                                                             │
│                                                             │
│                                                             │
│                       kamaclaude                            │
│                       淡灰水印                               │
│                                                             │
│                                                             │
│          ┌────────────────────────────────────────┐         │
│          │ 随便问点什么，@ 可添加上下文…          │         │
│          │                                        │         │
│          │                                        │         │
│          │ +      Model ▾                    ↑   │         │
│          └────────────────────────────────────────┘         │
│                                                             │
│                 ◇ Default Project ▾  /  ⑂ main            │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

- Composer width：约 56–60vw，最大宽度 ~900px
- 垂直位置：页面中心略偏下
- Logo：极低对比度水印（text-muted 级别），不抢视觉
- Composer 下方显示当前项目 + Git 状态，小字、低对比度
- 整页背景留白，不放任何装饰元素

### 3.3 会话页（P02 — Session）

```
┌─────────────────────────────────────────────────────────────┐
│ ☰  ▦   [ 修复 Session 恢复逻辑 × ]  +              — □ ×    │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│  You                                                        │
│  修复 Session 恢复后消息丢失的问题。                         │
│                                                             │
│  KamaClaude                                                 │
│  我先检查 SessionManager 和 SessionStore。                   │
│                                                             │
│  ✓ Read   src/session/manager.py                            │
│  ✓ Read   src/session/store.py                              │
│  ▸ Bash   pytest tests/session -q                           │
│                                                             │
│  ┌─────────────────────────────────────────────────────┐    │
│  │ Permission required                                 │    │
│  │ Agent wants to modify src/session/store.py          │    │
│  │ [拒绝]                  [允许一次]                  │    │
│  └─────────────────────────────────────────────────────┘    │
│                                                             │
├─────────────────────────────────────────────────────────────┤
│   @ 添加上下文…                              Model ▾    ■   │
└─────────────────────────────────────────────────────────────┘
```

- 消息流：左对齐，最大宽度 ~720px，居中
- User Message：无卡片背景，仅文字 + "You" 标签
- Assistant Message：无卡片背景，仅文字 + 流式 token 渲染
- Tool Call Card：默认折叠，紧凑单行
- Permission Dialog：内联在消息流中，轻边框 + 轻 surface 背景

### 3.4 Sidebar Drawer（P03）

默认收起。展开为 overlay，不挤压主工作区。

```
┌──────────────┐
│ New Session  │
│ ───────────  │
│ Search       │
│ ───────────  │
│ Recent       │
│  · 修复...   │
│  · 总结...   │
│ ───────────  │
│ Settings     │
└──────────────┘
```

- 宽度：~260px
- 背景与主区有轻微差异（surface-subtle）
- 不放图标网格，不放导航卡片

---

## 4. Typography（字体）

### 4.1 字体栈

**产品 UI：**
```css
font-family:
  -apple-system,
  BlinkMacSystemFont,
  "Segoe UI",
  sans-serif;
```

不引入额外 display font。对开发者工具，清晰和原生感比"特别的字体"更重要。
frontend-design 通常鼓励"选择非默认字体"——本 brief 明确覆盖此倾向：系统字体栈就是正确选择。

**代码 / 等宽：**
```css
font-family: ui-monospace, "JetBrains Mono", "Cascadia Code", monospace;
```

优先 `ui-monospace`，不新增字体文件依赖。

### 4.2 字号阶梯（Type Scale）

| Token | px | 用途 |
|-------|-----|------|
| `--font-size-xs` | 11px | 状态标签、时间戳、极小辅助文字 |
| `--font-size-sm` | 13px | Tool Card 折叠行、Composer 辅助行、项目状态 |
| `--font-size-base` | 14px | 消息正文、Composer 输入、默认正文 |
| `--font-size-md` | 15px | Assistant 消息（略大于 base 以强调内容） |
| `--font-size-lg` | 17px | 页面标题、Settings 区块标题 |
| `--font-size-xl` | 22px | Composer placeholder（首页，可选） |

行高：正文 1.6，辅助文字 1.4，标题 1.3。

### 4.3 字重

- 常规正文：`400`
- 标签 / 小字：`500`
- 标题：`600`
- 不使用 `700+`（bold），不用 ALL CAPS 做 label

### 4.4 排版禁忌

- 不在标题中单独高亮某个词（斜体 / 加粗 / 换色）— 这是 AI 生成页的典型 tell
- 不用 ALL CAPS 做 eyebrow label
- 不在内容上方加多余的 typographic label
- 不用 middle dots 拼接 meta 信息（`A · B · C`）
- 不在 link / button 文本后无意义地加 `→`

---

## 5. Colors（色彩）

### 5.1 中性灰主色板

V1 只用一套中性灰。不引入品牌色。

```css
/* 背景 */
--bg: #f7f7f6;              /* 页面底色 */
--surface: #ffffff;          /* 卡片 / Composer / Dialog 表面 */
--surface-subtle: #f1f1ef;   /* 次级表面：Sidebar、折叠区、hover 底 */

/* 文字 */
--text: #262626;             /* 主文字 */
--text-secondary: #717171;   /* 次级文字：标签、辅助说明 */
--text-muted: #9a9a96;       /* 极弱：水印、占位符、时间戳 */

/* 边框 */
--border: #e3e3e0;           /* 默认边框 */
--border-strong: #d6d6d2;    /* 强调边框：Dialog、focus ring 外圈 */

/* 交互态 */
--hover: #eeeeeb;            /* hover 背景 */
--active: #e5e5e1;           /* active / pressed 背景 */
```

### 5.2 功能色（仅限语义使用，不做装饰）

```css
--danger: #c94b43;           /* 错误、拒绝、failed 状态 */
--warning: #a56a16;           /* 审批等待、risk 提示 */
--success: #397a4b;           /* 成功、Tool 完成 */
```

功能色只用于：
- Tool Card 状态图标（✓ success / ✗ failed / ▸ running）
- Permission Dialog 的风险提示
- Error Notice 文字

**不用于大背景、不用于按钮填充、不做渐变。**

### 5.3 Accent

V1 不设强品牌色。未来如需品牌色，仅用于：
- selected / active 状态
- running 状态点
- link
- focus ring

不用于大背景。

### 5.4 色彩禁忌

- 不做任何渐变（linear-gradient / radial-gradient 均禁止做装饰）
- 不做玻璃拟态（backdrop-filter blur 做装饰）
- 不做大面积发光（box-shadow glow）
- 不做彩虹 accent
- 不用 tinted near-black（#0B0B0B / #111）替代纯黑——本产品是浅色主题
- 不引入 warm cream 背景（#F4F1EA）——这是 AI 生成页 tell

---

## 6. Spacing（间距）

基于 4px 网格：

```css
--space-1: 4px;    /* 最小：图标内边距、字间细调 */
--space-2: 8px;    /* 小：标签内边距、紧凑组件间距 */
--space-3: 12px;   /* 默认：组件内间距、Composer padding */
--space-4: 16px;   /* 中：消息块间距、Card padding */
--space-5: 20px;   /* 大：区块间距 */
--space-6: 24px;   /* 更大：消息流段落间距 */
--space-8: 32px;   /* 最大：主区域 padding、首页 Composer 上方留白 */
--space-10: 40px;  /* 首页垂直居中偏移 */
```

原则：
- 留白大于紧凑。宁可多一个 `--space-4`，不要塞满。
- 消息流内，User / Assistant / Tool Card 之间用 `--space-6` 分隔
- Composer 内部 padding 用 `--space-3` 水平 + `--space-4` 垂直

---

## 7. Radii（圆角）

```css
--radius-sm: 6px;    /* 小标签、chip、状态点容器 */
--radius-md: 8px;    /* 按钮、Tool Card */
--radius-lg: 12px;   /* Composer、Popover */
--radius-xl: 14px;   /* Dialog、大浮层 */
```

- 输入框 / Composer / 大浮层：12–14px
- 按钮：8–10px
- 小标签 / chip：6–8px
- **不全局使用 20–24px 大圆角**
- 不做 pill / fully-rounded 按钮

---

## 8. Surfaces & Shadows（表面与阴影）

### 8.1 阴影规则

只允许在以下元素使用阴影，且为极轻阴影：

```css
/* Composer — 页面最强视觉焦点，轻微抬起 */
--shadow-composer: 0 1px 3px rgba(0,0,0,0.04), 0 4px 12px rgba(0,0,0,0.03);

/* Popover / Dropdown */
--shadow-popover: 0 2px 8px rgba(0,0,0,0.06);

/* Dialog / Permission */
--shadow-dialog: 0 4px 16px rgba(0,0,0,0.05);
```

普通消息、Tool Card、状态标签：**不使用阴影**。
它们靠背景差异和 border 区分层级，不靠阴影。

### 8.2 表面层级

```
--bg              最底层（页面）
  └─ --surface-subtle    次级表面（sidebar、hover）
      └─ --surface       最上层（Composer、Card、Dialog）
```

- 消息正文不使用 surface 背景，直接在 `--bg` 上
- Tool Card 使用 `--surface-subtle` 背景 + `--border`
- Composer 使用 `--surface` 背景 + `--border` + 轻 shadow
- Dialog 使用 `--surface` 背景 + `--border-strong` + shadow

---

## 9. Tool Call Cards（工具调用卡片）

### 9.1 默认折叠态（紧凑单行）

```
✓ Read   src/session/manager.py              3ms
```

- 高度：约 28–32px
- 图标：✓（success）/ ✗（failed）/ ▸（running），用功能色
- 工具名：`--font-size-sm`，等宽字体，`--text-secondary`
- 参数摘要：`--font-size-sm`，等宽字体，`--text`，单行 truncate
- 耗时：右对齐，`--font-size-xs`，`--text-muted`

### 9.2 展开态

```
▾ Read   src/session/manager.py              3ms
  ┌─────────────────────────────────────┐
  │ Tool     read_file                  │
  │ Path     src/session/manager.py     │
  │ Started  10:00:00.123               │
  │ Result   (file content preview...)   │
  └─────────────────────────────────────┘
```

- 展开后显示：Tool name / Arguments / Start time / Result / Duration
- 参数和结果使用等宽字体
- 长 output 默认截断，可点击展开全部
- 不把原始 JSON 直接铺满页面

### 9.3 状态映射（Event → UI）

内部使用 typed event，UI 显示自然语言状态。不向用户暴露 EventBus 事件名。

| Event | UI 状态 | 图标 | 颜色 |
|-------|--------|------|------|
| `tool.call_started` | Running | ▸ | `--text-secondary` |
| `tool.call_finished` | Success | ✓ | `--success` |
| `tool.call_failed` | Failed | ✗ | `--danger` |
| `permission.requested` | Awaiting permission | ! | `--warning` |
| `run.finished` (success) | Run completed | — | — |
| `run.finished` (failed) | Run failed | — | `--danger` |

### 9.4 卡片禁忌

- 不做卡片套卡片
- 不给每个 Tool Card 加 shadow
- 不用渐变背景做 Tool Card 区分
- 折叠态不显示参数详情 JSON
- 不用 ALL CAPS 做工具名 label

---

## 10. Motion（动画原则）

**核心原则：motion explains state changes, never decorates.**

### 10.1 允许的 motion

- **Composer focus**：border-color 过渡（150ms），解释"可输入"状态
- **Tool Card 展开 / 折叠**：height 过渡（120ms），解释"内容变多/变少"
- **Permission Dialog 出现**：opacity + translateY（150ms），解释"需要你注意"
- **Tab 切换**：无动画，直接切换
- **Token 流式渲染**：文字直接出现，不做 fade-in 每个字符

### 10.2 禁止的 motion

- 不做 fade-and-slide-up entrance on each section（AI 生成页典型 tell）
- 不做 hover 时每张 card 的 transform 动画
- 不做装饰性 page-load 序列
- 不做 spinner（用静态状态图标替代）
- 不做 count-up 数字动画
- 尊重 `prefers-reduced-motion`：所有过渡在 reduced-motion 下降为 0ms

### 10.3 过渡参数

```css
--transition-fast: 120ms ease-out;    /* 展开/折叠 */
--transition-base: 150ms ease-out;    /* hover、focus */
--transition-slow: 200ms ease-out;    /* Dialog 出现 */
```

---

## 11. Component Hierarchy（组件层级）

从外到内：

```
<AppShell>
  <TitleBar>              ← 自定义标题栏 + 窗口控件
    <TabStrip>            ← 会话 Tab
    <WindowControls>      ← 最小化/最大化/关闭
  </TitleBar>

  <SidebarDrawer>         ← 默认收起的 overlay 抽屉
    <NewSessionButton>
    <SessionSearch>
    <RecentSessions>
    <SettingsLink>
  </SidebarDrawer>

  <main>
    <ConversationView>    ← 首页为 EmptyState
      <UserMessage>
      <AssistantMessage>
      <AgentRunBlock>
        <ToolCallCard>    ← 默认折叠
        <ToolResultCard>
        <PermissionDialog>← 内联，不弹窗覆盖全屏
        <ErrorNotice>
      </AgentRunBlock>
      <ScrollToBottomButton>
    </ConversationView>
  </main>

  <Composer>              ← 底部固定，最强视觉焦点
    <ContextButton>       ← @ 添加上下文
    <ContextChip>         ← 已附加文件标签
    <ModelSelector>       ← 模型选择
    <SendButton / StopButton>
  </Composer>

  <StatusBar>             ← 可选，极窄，显示连接状态
</AppShell>
```

---

## 12. State Indicators（状态指示）

### 12.1 连接状态（ConnectionState）

不在主界面显示技术细节。仅在 StatusBar 或 Composer 旁用极小标识：

- `connected`：不显示（正常即静默）
- `connecting`：小点 + "连接中"
- `disconnected`：Composer 禁用 + 提示"Agent 服务未启动"+ [启动服务] 按钮
- `error`：`--danger` 小点 + 错误简述

### 12.2 运行状态（RunState）

Tab 上可显示极小状态点（6px 圆点），不用大 Badge：

- `running`：`--text-secondary` 实心点（可选轻脉冲，但不用 spinner）
- `awaiting_permission`：`--warning` 点
- `failed`：`--danger` 点
- `idle` / `success`：无点

### 12.3 Session Tab 状态

- `active`：正常
- `inactive`：正常
- `running`：小点
- `unread`（有新消息但非当前 Tab）：标题颜色不变，仅小点

---

## 13. Permission Dialog（权限对话框）

内联在消息流中，不弹全屏 modal。

```
┌─────────────────────────────────────────────────────┐
│ ! Permission required                                │
│                                                     │
│ Agent wants to run:                                 │
│   Tool     write_file                               │
│   Target   src/session/store.py                     │
│   Reason   modify session persistence layer        │
│                                                     │
│   [拒绝]              [允许一次]                    │
└─────────────────────────────────────────────────────┘
```

- 背景：`--surface`
- 边框：`--border-strong`
- 左侧 3px `--warning` 竖条（标识需要关注）
- 危险操作必须明确显示 Tool / Target / Command 或 Path / Risk reason
- 按钮：拒绝用 `--text-secondary` 文字按钮，允许一次用 `--surface` + `--border` 实心按钮
- 不做"允许所有"大红色按钮——权限是克制的，不是鼓励的

---

## 14. Do / Don't

### Do

- 让主工作区保持空旷和安静
- 让 Composer 成为首页最强视觉焦点
- Tool Call 默认折叠，一行紧凑展示
- 用背景差异和 border 区分层级，不用阴影
- 系统字体栈 + ui-monospace
- 间距用 4px 网格，留白大于紧凑
- 状态用极小标识，不大 Badge
- 文字用自然语言，不暴露 EventBus 事件名
- 错误信息说清"发生了什么"和"怎么修"
- 空状态是行动邀请，不是情绪表达

### Don't

- 不做渐变背景
- 不做玻璃拟态
- 不做大面积发光
- 不做彩虹 accent
- 不做过多卡片或卡片套卡片
- 不做巨大的营销 Hero
- 不做过度圆角（全局 20–24px）
- 不做大量 icon tile
- 不做装饰性动画
- 不在标题中单独高亮某个词
- 不用 ALL CAPS 做 label
- 不用 middle dots 拼接 meta
- 不把原始 JSON 铺满页面
- 不把 Desktop 做成 VS Code 或 IDE
- 不做营销页式大标题
- 不在 link / button 后无意义加 →
- 不用 warm cream 背景（#F4F1EA）
- 不用 tinted near-black 替代黑

---

## 15. Skill 使用约束

当使用 frontend-design skill 实现 UI 时：

- 先读本 DESIGN.md
- 参考截图优先级高于 frontend-design 默认审美
- frontend-design 负责"视觉执行质量"（typography / spacing / composition 细节）
- frontend-design 不负责"扩展产品需求"或"推翻参考方向"
- frontend-design 的"distinctive / bold"倾向在本项目中被约束为"precise / quiet"
- 每完成一个页面后，可用 web-design-guidelines（如安装）做 audit

---

## 16. 实施检查清单

每个 UI 交付前自检：

- [ ] 主工作区是否感觉空旷而非密集
- [ ] Composer 是否是首页最强视觉焦点
- [ ] 是否有任何渐变 / 玻璃拟态 / 发光（应为无）
- [ ] Tool Card 是否默认折叠
- [ ] 是否有装饰性动画（应为无）
- [ ] 字体是否使用系统字体栈
- [ ] 间距是否在 4px 网格上
- [ ] 状态标识是否为极小点而非大 Badge
- [ ] 错误信息是否说明了原因和修复方式
- [ ] 空状态是否引导行动
- [ ] `prefers-reduced-motion` 是否被尊重

