# 博文分身 Agent 工作台 · 技术设计文档 (TDD)

| 项目 | 内容 |
| --- | --- |
| 文档版本 | v0.1（对应 PRD v0.1，核心决策已定） |
| 创建日期 | 2026-12-14 |
| 前置文档 | `docs/PRD-博文分身Agent工作台.md` |
| 技术形态 | 桌面应用（WinForms / .NET 8）+ 内嵌浏览器，Python Harness 为执行底座 |
| 状态 | 设计评审中，未进入编码 |

---

## 1. 技术目标与约束

### 1.1 目标

| 编号 | 技术目标 | 对应 PRD |
| --- | --- | --- |
| T1 | 8 个平台 Tab 在工作台内可视化、可交互，人工只在认证/发布关卡介入 | G1/G2 |
| T2 | 抓取层抽象化,支持博客园以外的任意公开 HTML 文章 | G3 |
| T3 | 平台以适配器方式注册,新增平台不改工作台主体 | G4 |
| T4 | 为 AI 审核门禁预留接口(首版只留位,不实现) | G5 |
| T5 | 全面复用现有已验证脚本,不重写发布逻辑 | 复用映射 |

### 1.2 硬约束(来自现状盘点)

| 约束 | 事实 | 影响 |
| --- | --- | --- |
| C1 | 8 个脚本均为 `launch_persistent_context(user_data_dir=...)` 独立进程 | 登录态在 profile,不能被第二个浏览器同时独占 |
| C2 | 脚本内部自带 `wait_for_login` / 等滑块 / 等确认循环 | "人工关卡"逻辑已存在,只需外化为事件 |
| C3 | 3 个 profile 组:`browser_data`(主6平台)、`browser_data_wechat`、`browser_data_github` | 同组平台共享 cookie,但一个 profile 同时只能被一个浏览器进程打开 |
| C4 | `canonical.py` 强绑定 `#cnblogs_post_body` | 自定义主平台必须先做抓取抽象 |
| C5 | `ui_bridge.py` 已是 C#↔Python 的 JSON 命令桥 | 扩展它比新造 IPC 成本低 |
| C6 | 沙箱注入会破坏子进程文件操作,已有 `fsutil.py` / `CleanupChildEnvironment` 兜底 | 新进程同样要清理环境变量 |

---

## 2. 关键架构决策 D1：浏览器引擎统一（★ 必须先拍板）

### 2.1 矛盾陈述

PRD 第 11 节 T1 选定"桌面 + WebView2"。但现状是:

```
工作台 WebView2 Tab  ──显示──> 平台页面(浏览器实例 A, profile 锁)
脚本 Playwright       ──操作──> 平台页面(浏览器实例 B, profile 锁)
```

- 若 A、B 是两个 Chromium 实例:**同一 profile 无法被同时打开**(锁冲突);人工在 WebView2 里扫码登录的 cookie 不会进到 Playwright 的 context,脚本仍判定未登录。
- 若让 WebView2 承载全部自动化:需要把 8 个脚本的 Playwright API(选择器、paste 富文本、file chooser、iframe)改写成 CDP 调用,等于重写,违背 T5。

### 2.2 三个候选方案

| 方案 | 做法 | 页面真实性 | 登录态统一 | 脚本改造量 | 结论 |
| --- | --- | --- | --- | --- | --- |
| **A. Playwright 单引擎 + 窗口嵌入(推荐)** | 工作台用 WinForms 宿主;Playwright 启动的 Chromium 主窗口经 Win32 `SetParent` 嵌入 Tab 内容区,一个 context 多 page = 多 Tab | ★★★ 真实窗口,可登录/扫码/点击 | ★★★ 天然同一浏览器同一 cookie | ★ 每个脚本加 `--gate-*` 事件钩子 | ✅ 推荐 |
| B. WebView2 承载页面 + CDP 驱动 | WebView2 渲染,Playwright/自研 CDP 客户端驱动同一实例 | ★★★ | ★★ 需打通 CDP,WebView2 无标准调试端口 | ★★★★ 重写执行层 | 备选(二期评估) |
| C. WebView2 展示 + 脚本独立跑 | 双浏览器并存,截图轮询投射 | ★ 割裂 | ★ 需 cookie 同步,不可靠 | ★ | ❌ 不采用 |

### 2.3 推荐决策与对 PRD 的修正

**建议把 PRD 的 T1 精确化为:「WinForms 桌面宿主 + 单浏览器引擎(Playwright Chromium)窗口嵌入」;WebView2 保留用于纯展示场景(主体文章预览、P1 审核 diff),不承担平台页面。**

理由:
1. **Tab 里显示的就是脚本正在操作的那个真实窗口**,人工扫码/点确认天然生效,不存在两套页面。
2. 复用 `auth_check.py` 已验证的"一个 pw 实例 → 3 个 persistent context → 每平台一个 page"模式,正是 Tab 化雏形。
3. 脚本改造局限在"进入人工等待前发一个事件",不改核心发布逻辑,符合 T5。

> ⚠️ 这是对 PRD 已确认技术形态的实现层修正,需你最终拍板。若坚持 WebView2 承载平台页,则走方案 B,工作量与风险显著上升。

---

## 3. 总体架构

```
┌─────────────────────────────────────────────────────────────────┐
│ 表现层  WinForms StudioHost (.NET 8)                             │
│  ┌──────────┬────────────────────────┬────────────────────────┐  │
│  │ 平台中心 │ Tab 内容区             │ 右侧中枢                │  │
│  │ (导航)   │ ┌ BrowserAnchor ─────┐ │ ①主体档案 ②全局控制     │  │
│  │          │ │ 嵌入的 Chromium 窗  │ │ ③审核台(占位) ④事件流   │  │
│  │          │ └────────────────────┘ │                        │  │
│  └──────────┴────────────────────────┴────────────────────────┘  │
│  底部进度带 · 8 条阶段进度                                        │
└───────────────────────┬─────────────────────────────────────────┘
                        │ ui_bridge JSON 命令 + 事件轮询
┌───────────────────────▼─────────────────────────────────────────┐
│ 编排层  blogsync/studio.py  (长驻进程)                           │
│  ├ Manifest 管理   ├ Task 状态机   ├ Gate 信号   ├ 事件总线       │
└───────────────────────┬─────────────────────────────────────────┘
                        │ subprocess + 环境变量 + gate 信号文件
┌───────────────────────▼─────────────────────────────────────────┐
│ 执行层  8 × tools/*_sync.py (Playwright persistent context)      │
│  adapters.py 统一命令构造/报告解析                                │
└───────────────────────┬─────────────────────────────────────────┘
                        │ canonical article.json / state.json / report
┌───────────────────────▼─────────────────────────────────────────┐
│ 数据层  SourceFetcher → canonical → llm(可选) → 发布脚本 → 账本    │
└─────────────────────────────────────────────────────────────────┘
```

### 3.1 进程模型

| 进程 | 职责 | 生命周期 |
| --- | --- | --- |
| `BlogSyncUI.exe` | 界面、Tab、进度、事件轮询 | 用户开着 |
| `python -m blogsync studio --manifest <path>` | 编排器:拉起/回收脚本、维护状态机、写事件 | 一次分发一根 |
| `python tools/<p>_sync.py ...` | 单平台自动化(可并行 3 组) | 单平台任务一根 |
| CDP/窗口句柄 | Playwright Chromium 主窗口嵌入 Tab | 随脚本进程 |

---

## 4. 模块改造清单

### 4.1 新增文件

| 路径 | 职责 |
| --- | --- |
| `blogsync/studio.py` | Studio 编排器 CLI:建 manifest、起任务、状态机、gate 信号 |
| `blogsync/studio_events.py` | `events.jsonl` 追加/读取(按 offset 增量),线程安全 |
| `blogsync/source.py` | `SourceFetcher` 抽象 + `CnblogsFetcher` + `GenericHtmlFetcher` |
| `blogsync/manifest.py` | 一次分发的任务清单 schema 与读写 |
| `ui/StudioHost/` | 新 WinForms 工程(或从 `BlogSyncUI` 分支):见下表 |
| `outputs/studio/manifest.json` | 当前分发的任务清单(单数据源) |
| `outputs/studio/events.jsonl` | 事件流(UI 增量轮询) |
| `outputs/studio/gates/` | 人工关卡信号文件(`<gate_id>.approve`) |

### 4.2 UI 工程模块(`ui/StudioHost/`)

| 文件 | 职责 |
| --- | --- |
| `StudioForm.cs` | 主窗体:三区 + 进度带布局 |
| `PipelineTabControl.cs` | 平台 Tab 栏,标题随状态变化,角标 |
| `BrowserAnchor.cs` | Win32 `SetParent` 嵌入浏览器窗口;处理焦点/Z-order/缩放 |
| `PlatformNav.cs` | 左侧平台导航与多选 |
| `ProgressBand.cs` | 8 条阶段进度条 |
| `RightHub.cs` | 右侧四面板(主体档案/控制台/审核占位/事件流) |
| `StudioEvents.cs` | Timer 轮询 `events.jsonl`,分发到 UI 线程 |
| `Theme.cs` | 复用 `ui/BlogSyncUI/Theme.cs` 的自绘控件 |

### 4.3 改造文件

| 文件 | 改造内容 | 风险 |
| --- | --- | --- |
| `blogsync/ui_bridge.py` | 增加 `probe/plan/run-one/approve/retry/auth-status/events` 命令 | 低 |
| `blogsync/adapters.py` | 增加 `csdn/github` adapter;命令注入 `--emit-events`/`--gate-publish` | 低 |
| `blogsync/config.py` | 增加 `studio` 段;平台白名单放开到 8 个 | 低 |
| `blogsync/canonical.py` | 抓取委托给 `SourceFetcher`,不再硬编码 cnblogs | 中 |
| `tools/*_sync.py`(8 个) | 进入人工等待前写 gate 事件;发布前可选等待 `.approve` 信号 | 中 |
| `tools/auth_check.py` | 复用其 `detect()` 作为 Studio 的认证检测实现 | 低 |

---

## 5. 核心接口设计

### 5.1 `ui_bridge` 新增命令(JSON 一行输出)

| 命令 | 入参 | 返回 | 用途 |
| --- | --- | --- | --- |
| `probe` | `<url>` | `{ok, article, stats, title}` | 抓取主体,不启浏览器 |
| `plan` | `<url> <platforms> <mode>` | `{ok, manifest}` | 生成任务清单并落盘 |
| `run-one` | `<manifest> <platform>` | `{ok, pid}` | 启动单平台脚本 |
| `auth-status` | `<platform>` | `{ok, logged_in, detail}` | 复用 `auth_check.detect` |
| `approve` | `<gate_id>` | `{ok}` | 写 `.approve` 信号,放行发布 |
| `retry` | `<manifest> <platform>` | `{ok, pid}` | 单平台重跑 |
| `events` | `<offset>` | `{ok, events[], next_offset}` | 增量事件 |

### 5.2 事件 Schema(`events.jsonl` 每行)

```json
{"seq": 12, "ts": "2026-12-14T23:10:05", "type": "task.state",
 "platform": "zhihu", "task_id": "z1", "state": "AUTH_REQUIRED",
 "note": "未检测到编辑器，等待登录"}
```

| type | 关键字段 | 触发点 |
| --- | --- | --- |
| `run.start` | `manifest_id`, `platforms` | 编排器启动 |
| `task.state` | `platform`,`state`,`note` | 状态机每次迁移 |
| `task.gate` | `gate_id`,`gate_type`,`platform`,`timeout` | 进入人工关卡 |
| `task.gate_done` | `gate_id`,`result` | 人工完成/超时 |
| `task.progress` | `platform`,`stage`,`pct` | 阶段内细进度(可选) |
| `task.result` | `platform`,`status`,`url`,`error` | 脚本结束 |
| `run.done` | `ok_count`,`failed_count` | 全部结束 |

### 5.3 任务状态机（单一数据源）

```
PENDING ──start──> AUTH_CHECK ──未登录──> AUTH_REQUIRED ──登录成功──> FILLING
                        │                     │(人工关卡)                │
                        └──已登录──────────────┘                        v
                                                                    FILLED
                                                                       │
                                              [P1: REVIEW 审核门禁]
                                                                       v
                                                                 AWAIT_CONFIRM ──approve──> PUBLISHING
                                                                       │ (人工关卡)              │
                                                                       v                         v
                                                                  TIMEOUT/FAILED            PUBLISHED
                                                                       │
                                                                    SKIPPED (账本命中)
```

| 状态 | Tab 标题 | 色标 | 进度带阶段 |
| --- | --- | --- | --- |
| `PENDING` | `知乎` | 灰 | 认证 0% |
| `AUTH_CHECK` | `知乎 · 检测中` | 蓝 | 认证 30% |
| `AUTH_REQUIRED` | `知乎 · 待认证` | 橙 | 认证 60% |
| `FILLING` | `知乎 · 填充中` | 蓝 | 填充 80% |
| `FILLED` | `知乎 · 待确认` | 橙 | 发布 0% |
| `AWAIT_CONFIRM` | `知乎 · 待确认` | 橙 | 发布 30% |
| `PUBLISHING` | `知乎 · 发布中` | 蓝 | 发布 70% |
| `PUBLISHED` | `知乎 ✓` | 绿 | 完成 100% |
| `FAILED` | `知乎 · 失败` | 红 | 停在当前阶段 |
| `SKIPPED` | `知乎 · 已跳过` | 浅灰 | 完成 100% |

### 5.4 人工关卡(gate)IPC

脚本侧(以 `cto51_sync.py` 为例,伪代码):

```python
# 进入 wait_for_login 之前
emit_event("task.gate", gate_id=f"{platform}-{pid}",
           gate_type="auth", platform=platform, timeout=login_wait)
logged = wait_for_login(page, login_wait, target)   # 现有逻辑不动
emit_event("task.gate_done", gate_id=gate_id, result="ok" if logged else "timeout")
```

发布确认(可选 `--gate-publish`):

```python
if gate_publish:
    gate_id = emit_gate("confirm", platform)
    wait_for_file(ROOT / "outputs/studio/gates" / f"{gate_id}.approve", timeout)
# 现有点击确认 / 发布逻辑不动
```

UI 侧"放行"按钮 → `ui_bridge approve <gate_id>` → 写空信号文件。

> 优点:用文件信号代替 socket/CDP,零依赖、跨进程可靠、易调试;关卡事件与现有等待循环一一对应。

---

## 6. 关键流程时序

### 6.1 常规分发

```
用户粘贴 URL → UI 调 probe → 得到 canonical + 统计 → 显示主体档案卡
     ↓
UI 调 plan(8 平台, mode) → manifest.json → 状态全 PENDING
     ↓
UI 调 run-one × N(按 profile 分组,组间并行、组内串行)
     ↓
脚本 emit task.gate(auth) → Tab 变"待认证" → 用户在该 Tab 登录
     ↓
脚本检测登录成功 → emit gate_done → 状态 FILLING → 填充/传图
     ↓
脚本 emit gate(confirm) → Tab 变"待确认" → 用户核对/扫码 → UI 点放行
     ↓
脚本发布 → emit task.result → 状态 PUBLISHED → 进度带 100%
     ↓
编排器写 state.json(账本) → UI 事件流刷新
```

### 6.2 认证关卡

- 复用 `auth_check.detect()` 的判据(URL marker / 编辑器选择器 / cookie 名)。
- 未登录 → 该 Tab 加载平台登录页(脚本已 `goto` 到写文页,浏览器窗口嵌入即可见二维码)。
- 用户登录后脚本轮询 `detect()` 自动继续,UI 收到 `gate_done` 把 Tab 恢复。

### 6.3 失败隔离与重试

- 单平台失败只置该任务为 `FAILED`,`run.done` 汇总;其他平台继续。
- `retry` 复用 `--force` 覆盖账本;增量重试只跑失败平台。
- 账本命中 `SUCCESS` 集合的平台默认 `SKIPPED`,UI 显示"已跳过"。

---

## 7. 数据与状态模型

| 文件 | 格式 | 职责 | 写入方 |
| --- | --- | --- | --- |
| `manifest.json` | JSON | 一次分发的任务清单、平台、模式、状态 | `studio.plan` |
| `events.jsonl` | JSONL | 追加式事件流,UI 增量读 | 编排器 + 脚本 |
| `state.json` | JSON | 跨运行幂等账本(SHA1 源链接→平台) | `state.py` |
| `article.json` | JSON | canonical 主体(标题/正文/统计/enhanced) | `canonical.py` |
| `gates/*.approve` | 空文件 | 人工放行信号 | `ui_bridge approve` |

**关系**:manifest 是一次运行的"作战计划";state 是跨运行的"历史账本";events 是运行中的"实时心跳";三者互不替代。

### 7.1 自定义主平台(SourceFetcher)

```python
class SourceFetcher(Protocol):
    def fetch(self, url: str) -> str: ...          # 原始 HTML
    def extract_title(self, html: str) -> str: ...
    def extract_body(self, html: str) -> str: ...  # 返回正文 HTML 片段
```

- `CnblogsFetcher`:沿用现有 `#cnblogs_post_body` 逻辑。
- `GenericHtmlFetcher`:基于 readability-like 启发式(最大文本密度块 + ALLOWED 白名单清洗,复用 `ZhihuHTMLCleaner`)。
- `canonical.build_article(url, ...)` 改为按 URL 选择 fetcher(可配置域名→fetcher 映射)。

---

## 8. 平台扩展规范(新增一个平台 SOP)

1. 编写 `tools/<new>_sync.py`,接口约定:位置参数 `<url>`,可选 `--title/--abstract/--draft/--login-wait/--emit-events/--gate-publish`,成功退出码 0,报告落 `outputs/<new>/<id>/report.json`。
2. 在 `adapters.py::PLATFORMS` 注册 `label/script/report_kind/profile_group`。
3. 在 `auth_check.py::PLATFORMS` 注册登录判据(url/selector/cookie/logged marker)。
4. 在 UI `PlatformMeta` 注册 Tab 标题、色标、导航图标。
5. 在 `config.yaml` 的 `platforms` 开关中启用。
6. 无需改动:状态机、事件总线、进度带、右区。

---

## 9. 非功能设计

| 维度 | 设计 |
| --- | --- |
| 安全 | 账号密码不落盘;仅复用本机浏览器 profile;gate 信号为本地空文件 |
| 并发 | 按 profile 组并行(主/微信/GitHub 三组),组内串行避免 profile 锁冲突 |
| 幂等 | SHA1(url)→平台状态命中 `SUCCESS` 默认跳过,`--force` 覆盖 |
| 异常 | 脚本超时由编排器 kill;事件流记录 timeout;UI 不因单平台崩溃卡死 |
| 兼容 | 继承 `fsutil.py` / `CleanupChildEnvironment` 的沙箱绕过;保留原 CLI 入口 |
| 可观测 | 每次 run 落 `events.jsonl` + 原 `run.md` 报告;UI 事件流可筛选 |

---

## 10. 分阶段实施计划

| 阶段 | 交付 | 验收标准 | 依赖 |
| --- | --- | --- | --- |
| S0 架构确认 | 本文档 D1 拍板 | 用户确认浏览器引擎方案 | — |
| S1 骨架 | `studio.py` + manifest + events + ui_bridge 新命令 | CLI 能 plan/run-one,事件流可查 | S0 |
| S2 抓取抽象 | `source.py` + canonical 改造 | 自定义 URL 能生成 canonical | S1 |
| S3 UI 工作台 | `StudioHost` 三区 + 进度带 + 事件轮询 | 能显示 8 Tab 与状态 | S1 |
| S4 浏览器嵌入 | `BrowserAnchor` SetParent | Tab 内可见且可交互平台页 | S3 |
| S5 关卡打通 | 8 脚本 gate 钩子 + approve | 认证/发布关卡可暂停可放行 | S1,S4 |
| S6 扩展平台 | csdn/github 接入 | 8 平台全通 | S1 |
| P1 审核台 | AI 建议 + diff + 门禁 | 复用 `llm.py`,人工采纳 | S3 |

> 建议 S1→S3→S4→S5 先跑通单平台端到端,再横向铺开 8 平台。

---

## 11. 风险与待确认

| 编号 | 风险/问题 | 影响 | 建议 |
| --- | --- | --- | --- |
| R1 | **D1 浏览器引擎方案**(Playwright 嵌入 vs WebView2 承载) | 决定整个执行层 | ★ 请拍板;推荐 Playwright 单引擎 + 窗口嵌入 |
| R2 | Win32 `SetParent` 嵌入 Chromium 的焦点/缩放/多显示器稳定性 | Tab 交互体验 | S4 做技术预研,失败则退回"外部窗口 + Tab 激活" |
| R3 | 8 脚本改 gate 钩子的工作量与回归风险 | 发布可靠性 | 先改 1 个脚本验证,再批量 |
| R4 | 自定义 HTML 抓取的正文提取准确率 | 非博客园源质量 | 先支持有限域名白名单 + 人工校对 |
| R5 | 未决细节(主平台默认源、发布模式默认值、首版平台清单) | 配置层 | 开发前一次性定完 |
