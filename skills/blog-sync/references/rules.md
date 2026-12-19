# 规则全集

本文件是「多平台博文同步」的全部硬性规则，来源于 `blog-sync-all` 三段式编排 +
`blogsync_agent` 幂等/重试改造（2026-12-18）。实现代码在 `scripts/blogsync_agent/`。

## 1. 三段式流程规则

| 阶段 | 允许做 | 禁止做 |
|---|---|---|
| Phase 0 准备 | 抓一次原文，生成 canonical article.json | 各脚本各自重抓 |
| Phase 1 登录预检 | 逐个平台探测登录态，未登录停下等人工 | 填内容、保存、发布；跳过未登录平台 |
| Phase 2 填充校验 | 填充/草稿模式并回读校验 | 带着错误内容去发布 |
| Phase 3 发布 | 校验通过后发布，读回验证并登记 URL | 代替用户点最终发布、代填验证码 |
| Phase 4 汇总 | 输出状态表、失败原因、需人工项、跳过项 | 隐瞒失败 |

判定「已登录」：写作页/编辑器可打开，且未跳到 `login` / `sign_in` / `passport` /
`/sessions/two-factor`。判定「内容校验通过」：见第 3 节。

## 2. 幂等规则（宁可漏发，不可重发）

核心原则：**任何无法证明「未发布」的平台都不自动重试**。

- 幂等键：`SHA1(原文URL|平台)`，取前 20 位十六进制。
- 发布前**三重证据**校验，命中任一即跳过（状态 `skipped_idempotent`）：
  1. harness 账本 `outputs/harness/state.json`（`records[url].platforms[platform]`）
  2. 平台自有 `outputs/<平台>/published.json`（key 可为 post_id / 原文 URL / 幂等键）
  3. 平台报告（JSON 或 Markdown，路径见 `scripts/blogsync_agent/registry.py`），
     要求 `status ∈ SUCCESS` 且有 http 开头的 URL
- 模糊证据冻结为 `submitted_unverified`，不自动重发：账本/报告状态在 `AMBIGUOUS`，
  或报告解析失败，或有 URL 但状态不在 `SUCCESS`。
- **全局运行锁** `outputs/agent/.agent.lock`：原子 `O_EXCL` 创建；已有另一轮运行则本轮
  直接退出。锁带 `retry.lock_ttl`（默认 3600s）陈旧回收；Windows safe-delete 环境下
  用 `os.rename` 归档为 `.agent.lock.released-*` / `.agent.lock.stale-*`，不做删除。
- 成功状态 `SUCCESS = {published, added, updated, already_collected, draft, fill_only}`。
  注意 `draft` / `fill_only` 也算终态，避免把「已填草稿」误判为可重发。

## 3. 发布前审校规则

严重问题**阻断发布**（状态 `review_blocked`），警告仅记录不阻断：

| 校验项 | 判据 |
|---|---|
| 标题 | 非空，符合平台上限（51CTO 100 字、知识星球 60 字、CSDN 5-100 字）；超限走语义截断并记录实际标题 |
| 正文长度 | 回读 / 期望 ≥ 0.9 |
| 图片 | 数量与原文一致；`data-src` 懒加载图必须已转 `src` |
| 代码块 | 数量与原文一致，语言标注保留 |
| 表格 | 数量与原文一致，不能是字面 `|` 文本 |
| 格式残留 | 无字面 `##` / `**` / 未闭合 fence |
| 错别字 | 启发式检测常见错字/异常字符，命中作为阻断或强警告 |

AI 概述：默认规则版摘要；`harness.llm.enabled` 打开且配置 `OPENAI_API_KEY` 环境变量后
切换 AI 版。LLM 只做文本增强，**不改写 `body_html`**。

## 4. 失败重试规则

状态分层（定义于 `scripts/blogsync_agent/registry.py`）：

```
SUCCESS   = published, added, updated, already_collected, draft, fill_only
AMBIGUOUS = submitted_unverified, unknown, submitted, reviewing, 审核中,
            captcha_seen, publish_clicked, pending, submitted_pending_review
RETRYABLE = failed, error, timeout, network_error, profile_locked
PARKED    = need_login, login_timeout, captcha, captcha_required, manual_required,
            review_blocked, retry_exhausted, skipped, dry_run
```

- **只有 `RETRYABLE` 才重试**。进程退出码不能证明成功：退出 0 但无报告 →
  `submitted_unverified`（冻结）；解析报告失败同样冻结。
- `AMBIGUOUS` 与 `PARKED` 一律冻结，不自动重发。
- 单轮内最多 `retry.max_attempts`（默认 2）次，指数退避 `base_delay * 2^(n-1)`，
  上限 `max_delay`，叠加 `jitter`（默认 ±20%）避免多平台同频重试。
- 跨运行队列 `outputs/agent/pending.json`：未成功的平台写入队列，下一轮按 `next_at`
  到期后再试。**登录失效（`need_login` / `login_timeout`）也入退避队列**，否则文章已被
  标记 seen 会永久漏发；幂等跳过直接从队列移除。
- 模糊状态 → 调用 `scripts/blogsync_agent/verify.py` 异步复核账本/报告
  （`verify_attempts` / `verify_interval`）。迟到成功按 `published` 处理；
  仍无法证实则冻结，不重发。
- 达到 `max_attempts` 仍失败 → `retry_exhausted`，停止自动重试等人工。

## 5. 人工卡点规则（不阻塞其他平台）

- 每个平台使用 `outputs/agent/profiles/<平台>` **独立浏览器 profile**，并行发布。
  环境通过 `PLATFORMS[key]["env"]` 指定的 `*_PROFILE` 变量注入子进程。
- 扫码 / 2FA / 滑块 / 人工确认：只挂起**当前平台**，保留浏览器页面等待人工，
  其余平台继续。判断依据：`status in PARKED`，或错误信息含
  「扫码 / 验证码 / 滑块 / 2FA / 登录超时 / 需要人工」。
- 登录预检失效的平台立即标记 `need_login` 并跳过，在报告和任务输出中明确提醒人工登录，
  待下一轮补发。
- 绝不代替用户完成验证，绝不关闭等待中的浏览器。

## 6. 发布后评价与统计规则

- 评价：AI/规则生成一段短评，仅对 `agent.comment.platforms` 白名单内且发布成功的平台
  尝试发为评论；微信公众号、GitHub Wiki 默认跳过；评论失败不影响主文章。
  跳过幂等命中的平台，避免重复评论。
- 统计：每周一 09:00 周报、每月 1 日 09:00 月报，统计区间内新文章数、
  各平台发布成功率、平台分布、评论数及可抓取的阅读/点赞数据。
  实现见 `scripts/blogsync_agent/stats.py`，报告输出到 `outputs/agent/stats/`。

## 7. 安全红线

- 不存账号密码；`config.yaml` 中 `github.token` 留空，`api_key_env` 只写环境变量名。
- 不删历史草稿/文章，不覆盖已发布文章；简书 `compile` 按钮禁止直接点。
- 不用 `headless` 跑需人工登录的平台；不并发操作共用 `browser_data` 的平台。
- 遇不可逆操作（删除、覆盖、强制重发）先问用户。
- 平台图片规则见 `platforms.md`：简书/知识星球必须本地化，GitHub Wiki 保留外链，
  CSDN/51CTO/微信由平台自动转存。

## 8. 默认配置（`scripts/config/config.yaml` 的 `agent:` 段）

| 项 | 默认 | 含义 |
|---|---|---|
| `limit` | 1 | 每晚最多处理几篇新文章 |
| `mode` | publish | `publish` 自动发布；`draft` 只存草稿 |
| `parallel` | 8 | 并行平台数（每平台独立 profile） |
| `login_wait` | 900 | 单平台等待人工登录/卡点秒数 |
| `timeout` | 1800 | 单平台发布进程超时秒数 |
| `preflight` | true | 发布前检查 8 平台登录态 |
| `retry.max_attempts` | 2 | 单轮最多尝试次数 |
| `retry.base_delay` / `max_delay` / `jitter` | 60 / 900 / 0.2 | 退避基数、上限、抖动 |
| `retry.lock_ttl` | 3600 | 运行锁过期秒数 |
| `retry.verify_attempts` / `verify_interval` | 2 / 30 | 异步复核次数与间隔 |
| `comment.platforms` | 6 个平台 | 允许发评论的平台白名单 |
