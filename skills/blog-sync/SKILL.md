---
name: blog-sync
version: 1.1.0
description: 多平台博文同步统一技能包（规则 + 8 平台技能 + 可运行脚本）。当用户说“同步博客”“博客同步”“把文章同步到所有平台”“一键同步博客”“sync blog”“发到 51CTO/CSDN/知乎/简书/微信公众号/阿里云/知识星球/GitHub Wiki”或提到“博文分身 Agent”“每晚扫描发布”时使用。内含三段式编排规则、8 平台 DOM/格式知识与幂等重试规则，以及 blogsync Harness、blogsync_agent 与全部 tools 脚本，开箱即跑。
author: LuBu0505
tags: [blog, sync, cnblogs, orchestrator, playwright, all-platforms, idempotency]
---

# 博文同步（8 平台统一技能包）

本 skill 把原先分散的 **规则**（三段式流程、幂等/重试/审校/人工卡点）、
**技能**（8 个平台子 skill 的 DOM 与格式知识）、**脚本**（Harness + Agent + 发布器）
合并成一个自包含包。目录：

```
skills/blog-sync/
├── SKILL.md                 本文件：触发语义、总原则、命令注册表、流程
├── README.md                安装、目录、快速开始
├── requirements.txt         Python 依赖
├── references/
│   ├── rules.md             规则全集：三段式、审校、幂等、重试、人工卡点、统计
│   ├── platforms.md         8 平台技能速查：选择器、格式、图片、成功页、坑位
│   ├── architecture.md      Harness / Agent 架构与配置说明
│   ├── skills/              9 份原始子 skill 全文（blog-sync-all + 8 平台）
│   └── design/              PRD / REQS / TDD 设计文档（规则溯源）
└── scripts/                 可直接运行的完整代码副本
    ├── config/config.yaml
    ├── blogsync/            统一 Harness（probe / sync）
    ├── blogsync_agent/      博文分身 Agent（scan / run / preflight / stats / pending / doctor）
    ├── tools/               8 平台发布器 + clean/probe + auth_check
    └── src/                 抓取、格式转换、图片处理、适配器
```

`scripts/` 内部保持与原项目一致的目录布局，因此所有 `ROOT = 上级目录` 推导、
相对路径 `config/config.yaml`、`outputs/...`、`tools/...` 都原样有效。
**把 `scripts/` 当作项目根目录来运行命令即可。**

## 一、触发语义

用户说 **「同步博客」** = 对下列 8 个平台**全部**执行一次同步，不是只发某一个：

| # | 平台 | 平台 key | 子 skill |
|---|---|---|---|
| 1 | 51CTO | `cto51` | `51cto_skills` |
| 2 | 阿里云开发者社区 | `aliyun` | `aliyunblog_skills` |
| 3 | CSDN | `csdn` | `csdn_skills` |
| 4 | GitHub Wiki（不是 GitHub Pages） | `github` | `github_wiki_skill` |
| 5 | 微信公众号 | `wechat` | `gongzhonghao_skill` |
| 6 | 简书 | `jianshu` | `jianshu_skill` |
| 7 | 知识星球 | `xingqiu` | `xingqiu_skill` |
| 8 | 知乎 | `zhihu` | `zhihu-publish` |

用户说「同步到 XX」才单平台操作，走对应子 skill。旧的 `blog-7platform-sync` 是历史存档，不作入口。

## 二、总原则（不可跳过）

| # | 原则 |
|---|---|
| 1 | **只抓一次**：`blogsync probe` 生成 canonical `article.json`，通过 `BLOGSYNC_ARTICLE_JSON` 让 8 个脚本复用同一份正文，禁止各脚本各自重抓 |
| 2 | **先全部验登录，再开始填充**：Phase 1 没走完不进入 Phase 2 |
| 3 | **校验通过才发布**：每个平台先跑填充/草稿模式并核对内容，通过后再跑发布命令 |
| 4 | **人工操作必须等待**：扫码、2FA、滑块、确认弹窗一律停下等用户；不代填验证码、不代替用户点最终发布 |
| 5 | **单点失败不中断**：某平台失败记录原因后继续下一个，最后汇总 |
| 6 | **不碰历史数据**：不删历史草稿/文章；幂等账本命中默认跳过，除非用户明确说「重发」 |
| 7 | **宁可漏发，不可重发**：任何无法证明未发布的模糊状态一律冻结，不自动重试（见 `references/rules.md`） |
| 8 | **不并发操作共用 `browser_data` 的平台**；需要并行时用独立 profile 副本 |
| 9 | **验证阶段即时输出**：登录预检/人工验证状态一检查完就逐平台输出并提示「等待用户手动完成验证」，不得攒到最终报告才披露 |

## 三、运行环境

```bash
cd "<repo>/skills/blog-sync/scripts"      # 把 scripts 当项目根
PY="<带 yaml/bs4/playwright 的 Python 解释器>"   # 例：受管 Python 的 Scripts/python.exe
export PYTHONUTF8=1
"$PY" -m pip install -r requirements.txt
```

默认 Python 没有 yaml / bs4 / playwright，**必须显式指定带依赖的解释器**。

profile 分配：

| profile | 平台 |
|---|---|
| `browser_data` | 51CTO、阿里云、CSDN、简书、知识星球、知乎 |
| `browser_data_wechat` | 微信公众号（扫码登录） |
| `browser_data_github` | GitHub Wiki（2FA 登录） |

profile 被残留进程锁死时，用 `*_PROFILE` 环境变量指向副本（如 `XINGQIU_PROFILE`、
`ALIYUN_PROFILE`、`WECHAT_PROFILE`、`CTO51_PROFILE`、`GITHUB_PROFILE`、`ZHIHU_PROFILE`），
或用 `tools/cto51_profile.py` 清理 ms-playwright 残留，不要强杀日常 Chrome。

## 四、平台命令注册表

`<URL>` = 博客园文章 URL；`JSON` = Phase 0 生成的 article.json **绝对路径**。

| 平台 | Phase 1 登录预检 | Phase 2 填充/校验（不发布） | Phase 3 发布 | 人工介入点 |
|---|---|---|---|---|
| 51CTO | `tools/cto51_sync.py "<URL>" --probe --login-wait 900` | 同脚本 `--draft` | 同脚本不带 draft | 首页滑块验证 |
| 阿里云 | `tools/aliyun_probe.py --wait-login 900` | `tools/aliyun_sync.py "<URL>" --fill-only` | `tools/aliyun_sync.py "<URL>"` | 扫码/密码登录 |
| CSDN | `tools/csdn_probe.py --login-wait 900` | `tools/csdn_sync.py "<URL>" --fill-only` | `tools/csdn_sync.py "<URL>"` | 扫码登录 |
| GitHub Wiki | `tools/github_probe.py --wait-login 0`，看 `auth.ok` | `tools/github_sync.py "<URL>" --fill-only` | `tools/github_sync.py "<URL>"` | Authenticator App 2FA |
| 微信 | `tools/wechat_probe.py --wait-login 900` | `tools/wechat_sync.py "<URL>" --fill-only --no-cover` | `tools/wechat_sync.py "<URL>"` | 扫码登录、封面确认 |
| 简书 | `tools/jianshu_probe.py --wait 10 --wait-login 900` | `tools/jianshu_sync.py "<URL>" --fill-only` | `tools/jianshu_sync.py "<URL>" --new` | 登录、图片上传失败弹窗 |
| 知识星球 | `tools/xingqiu_probe.py --wait 8 --wait-login 600` | `tools/xingqiu_sync.py "<URL>" --fill-only` | `tools/xingqiu_sync.py "<URL>"` | App 扫码、专栏收录 |
| 知乎 | `tools/zhihu_publish.py "<URL>" --probe` | `tools/zhihu_publish.py "<URL>" --draft` | `tools/zhihu_publish.py "<URL>"` | 登录 |

所有 Phase 2/3 命令前设置 `export BLOGSYNC_ARTICLE_JSON="<JSON 绝对路径>"`。
统一登录预检可用 `"$PY" tools/auth_check.py`，一次检查 8 平台。

> **简书发布必须带 `--new`**：默认 writer 指向已发布笔记，不带会点「发布更新」覆盖旧文章。
> 简书的 `compile` 按钮 = 覆盖已发布文章，禁止直接点。

## 五、流程

### Phase 0 — 一次抓取，八处复用

```bash
"$PY" -m blogsync probe "<URL>" --no-llm
```

记下输出中的「文章 JSON」路径及标题/字数/结构统计。
用户没给 URL → **先问 URL**；抓取失败（404/网络）→ 直接终止。

### Phase 1 — 逐一验证 8 个平台登录态

判定：写作页/编辑器能打开且未跳到 `login` / `sign_in` / `passport` / `/sessions/two-factor` 即已登录。

1. 未登录时**立刻停下**，明确告知「现在需要你登录 XX 平台」及具体动作（扫码 / 2FA / 滑块）。
2. 浏览器窗口保持打开等待用户；不关闭、不跳过。
3. 用户完成后重跑该平台预检，通过才继续下一个。
4. 8 个平台全通过后给一张登录态矩阵。

Phase 1 只探测，不填内容、不保存、不发布。

### Phase 2 — 逐一同步内容并校验（仍不发布）

| 校验项 | 通过判据 |
|---|---|
| 标题 | 与原文一致（平台字数上限允许语义截断，报告需记下实际标题） |
| 正文 | 回读长度 / 期望长度 ≥ 0.9 |
| 代码块 | 数量与原文一致，语言标注保留 |
| 表格 | 数量与原文一致，渲染为真实表格而非字面 `\|` |
| 图片 | 数量与原文一致；特殊规则见 `references/platforms.md` |
| 格式残留 | 页面上没有字面的 `##` / `**` / 未闭合 fence |

校验不通过 → 记录原因，**继续下一个平台**，不带错误内容去发布。

### Phase 3 — 发布；需要人工的等待用户

发布后读回页面验证标题、关键词、代码块、表格、图片，记录最终 URL，更新幂等账本。

**遇下列情况必须暂停等用户**：扫码/2FA/滑块、脚本报「需要人工确认」或未决弹窗、
无可靠自动发布路径、需要选择封面/专栏/可见范围。
做法：浏览器留在当前页，明确告诉用户「XX 平台需要你手动完成：___」，用户回复完成后再核对并登记 URL。

### Phase 4 — 汇总报告

输出 `| 平台 | 登录 | 内容校验 | 发布 | 地址/备注 |` 表，并列出失败平台及原因、
需要手动处理的平台、跳过的平台（账本命中）及原因。

## 六、自动模式：博文分身 Agent

定时无人值守时改用编排器，不手工跑三段式：

```bash
"$PY" -m blogsync_agent doctor        # 环境检查
"$PY" -m blogsync_agent scan          # 扫描新文章（首次只播种）
"$PY" -m blogsync_agent preflight     # 8 平台登录预检
"$PY" -m blogsync_agent run --dry-run # 只生成命令与报告，不启浏览器
"$PY" -m blogsync_agent run --limit 1 --mode publish
"$PY" -m blogsync_agent pending       # 查看跨运行重试队列
"$PY" -m blogsync_agent stats --period week
"$PY" -m blogsync_agent stats --period month
```

流水线：扫描 → 登录预检 → 幂等预检 → 发布前审校 → 8 平台独立 profile 并行发布
→ 异步复核 → 评价发为评论 → 周/月统计。完整规则见 `references/rules.md`。

**认证不通过的处理规则（强制）**：预检发现平台未登录/需扫码/2FA/滑块/会话过期（如微信"请重新登录"）时，不跳过、不关浏览器窗口。该平台照常进入发布流程，发布脚本 `wait_login` 打开可见浏览器等待人工登录，成功即继续发布；等待时长由 `agent.manual_login_wait` 控制（默认 600 秒 = 10 分钟），经环境变量 `BLOGSYNC_LOGIN_WAIT` 下发（含知乎 `ensure_login`）。此等待与其他平台并行，不阻塞其他平台发布，也不阻塞结果汇总；需人工平台只等一次不重复重试；不代替用户验证，超时按 `login_timeout` 冻结不自动重发；幂等预检仍生效避免重复发布。

### 验证阶段即时输出规范（强制，2026-12-23）

**不要等最终报告才输出每个平台的登录状态。** 检查完成即输出，且必须包含明确的「等待用户手动完成验证」提示文字：

1. 预检一结束，逐平台输出 `[平台] OK / 需人工登录 <detail>`，并紧接着输出 `>>> 需要人工登录：...` 与「等待用户手动完成验证：请在可见浏览器窗口中手动完成登录/验证（扫码 / 2FA / 滑块 / 短信），脚本检测到登录成功后自动继续发布，最长 600 秒」。
2. 进入 `wait_login` / 检测到滑块时，再次即时播报「XX 平台等待用户手动完成验证，浏览器窗口保持打开，完成后自动继续」；登录成功或人工验证通过时也即时输出。
3. `run.md` 只做最终汇总，不替代阶段即时输出；人工等待与其他平台并行，汇总在全部平台结束后统一给出。

### 2026-12-23 实战问题归纳与对策

| 问题 | 现象 / 根因 | 对策 |
|---|---|---|
| 51CTO 等待登录时崩溃 | 登录跳转瞬间 `page.evaluate(DETECT_JS)` 抛 `Execution context was destroyed, most likely because of a navigation`，`wait_for_login` exit 1 无报告；需人工平台只等一次不重试而落 pending | `tools/cto51_sync.py` 的 `detect()` 捕获 `Execution context was destroyed` / `Target closed` / `Cannot find context`，返回空探测结果继续轮询（已同步到 `scripts/tools/cto51_sync.py`） |
| 知识星球大图上传超时 | 733KB 图下载成功但 3 次上传轮询 timeout（退避 8s/16s，无 4xx），`STATUS: image_failed`，两次尝试均失败 | 脚本主动不发布避免 `disableDownload` 坏图是**正确保护**；按明确失败 `failed` 入 pending 重试；连续失败先压缩图片再单平台补发，绝不回退 base64 或贴外链图 |
| 微信公众号发表后无文章直链 | 点发表后导航到 home 页，`report.json` `status=published` 但 `article_link=""` | 必跑 `tools/wechat_check.py --title "<关键字>"` 只读核对「发表记录」与「草稿箱」，取 `mp.weixin.qq.com/s/...` 直链确认无残留，禁止直接重发 |
| 阿里云登录成功后仍有滑块 | 等待登录 228s 成功 → 点发布仍弹「请完成安全验证」滑块 | **登录成功 ≠ 无人工卡点**：滑块属 Phase 3 卡点，脚本注入横幅保留可见浏览器等人工拖动，成功后检测 `developer.aliyun.com/article/<id>`（「审核中」正常）；不要把两段等待合并计时 |
| 登录状态披露过晚 | 预检结果只在最终 `run.md` 汇总，用户无法及时动手 | 执行上面的「验证阶段即时输出规范」；`scripts/blogsync_agent/orchestrator.py` 已实现预检逐平台输出 + 等待手动验证提示 |
| 微信代码块之后的正文被包进代码框（2026-12-24 严重） | 分段粘贴沿用粘贴后选区，光标停在代码框内最后一行，后续 h2/table/图片全部插入 `section[style*="#f6f8fa"]`，灰底窄列竖排（样本 `/p/24026796` ↔ `mp.weixin.qq.com/s/WRW4A-dt8kvrrwIdaDunrQ`） | v1.2 三层修复：`wechat_clean.py` 代码块后插 `RESET_P` 收敛锚点 + 代码行保留等宽；`wechat_sync.py` 的 `ENSURE_END_JS` 重建选区到正文末尾、分块追加锚点、`CODE_LEAK_JS` 闸门命中即 `status=code_style_leak` 退出码 9 不发表；回归脚本 `tools/wechat_code_leak_test.py`，详见 `references/skills/gongzhonghao_skill.md` 关键坑 20 |

## 七、安全红线

- 不存储任何平台账号密码；登录一律人工完成，`config.yaml` 中 token / api_key_env 只留占位
- 不删除历史草稿、历史文章，不覆盖已发布文章
- 不把博客园外链图原样贴到简书 / 知识星球（会挂图或触发审核）
- 不用 `headless` 跑需要人工登录的平台
- 发布后读回验证失败 → 不自动重发，报告给用户决定
- 遇任何不可逆操作（删除、覆盖、强制重发）先问用户

## 八、参考索引

| 想查什么 | 去哪 |
|---|---|
| 幂等键、重试、模糊冻结、审校项、人工卡点、统计口径 | `references/rules.md` |
| 某平台编辑器选择器、格式清洗、图片转存、成功页 URL | `references/platforms.md` |
| Harness / Agent 模块划分、配置段、账本与报告路径 | `references/architecture.md` |
| 某个平台完整原始 skill 全文 | `references/skills/<name>.md` |
| 需求/设计溯源 | `references/design/` |

实战基线：2026-12-08 `/p/23909790` 已分别发布到 8 个平台；2026-12-16 上线分身 Agent；
2026-12-18 补齐幂等与异步重试；2026-12-23 `/p/24060308` 成功 6/8 平台，补齐 51CTO 导航异常兜底、
微信直链只读复核与验证阶段即时输出规范（v1.1.0）。
