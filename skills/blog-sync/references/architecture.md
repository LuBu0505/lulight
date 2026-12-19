# 架构与配置

`scripts/` 内保持原项目布局，因此可直接当项目根目录运行。所有 Python 模块的
`ROOT = Path(__file__).resolve().parent.parent` 都指向 `scripts/`。

## 1. 两层结构

```
用户 / 定时自动化
      │
      ├── 手工三段式 ──> blogsync (Harness)
      │                  probe → canonical article.json → 8 个 tools 脚本复用
      │
      └── 无人值守 ────> blogsync_agent (分身 Agent)
                         扫描 → 预检 → 幂等 → 审校 → 并行发布 → 复核 → 评价 → 统计
                                  │
                                  └── 调用同一批 tools 脚本
```

- **Harness `blogsync/`**：统一入口 `python -m blogsync sync <URL> [--dry-run|--platforms|--force|--no-llm]`；
  `probe` 生成 canonical `article.json`，经 `BLOGSYNC_ARTICLE_JSON` 供各脚本复用。
  经典 command：`blogsync.cmd`。
- **Agent `blogsync_agent/`**：新增编排层，复用 Harness 的抓取/格式/账本，
  增加夜间扫描、登录预检、审校、并行发布、幂等重试、评价分发、周期统计。

## 2. Harness 模块

| 文件 | 职责 |
|---|---|
| `blogsync/cli.py` | 命令行入口 `probe` / `sync` |
| `blogsync/config.py` | 读 `config/config.yaml` 的 `harness` 段；`ROOT`、`resolve_path` |
| `blogsync/canonical.py` | 抓博客园文章 → canonical article.json（标题/正文/图片/统计） |
| `blogsync/adapters.py` | 把 canonical 转成各平台脚本参数 |
| `blogsync/runner.py` | 串行编排各平台发布 |
| `blogsync/state.py` | SHA1 幂等账本 `outputs/harness/state.json`；`key_for` / `load_state` / `save_state` / `update_result` |
| `blogsync/llm.py` | 规则版/AI 版标题与摘要增强，**不改写 body_html** |
| `blogsync/fsutil.py` | `native_mkdir` / `native_write`（safe-delete 环境友好写入） |
| `blogsync/ui_bridge.py` | 桌面应用桥接 |

## 3. Agent 模块

| 文件 | 职责 |
|---|---|
| `blogsync_agent/cli.py` | `run` / `scan` / `preflight` / `stats` / `pending` / `doctor` |
| `config.py` | 读 `agent` 段；`seen_path` / `run_path` / `profile_path` / `pending_path` / `article_path` / `_state_path` |
| `scanner.py` | 博客园列表页扫描，`seen.json` + harness 账本去重，首次运行只播种历史文章 |
| `preflight.py` | 调 `tools/auth_check.py` 预检 8 平台登录态 |
| `review.py` | 发布前审校 + 评价文本生成 |
| `registry.py` | 8 平台注册表（脚本/profile 组/环境变量/报告路径）与状态分层 |
| `profiles.py` | 为每个平台复制独立浏览器 profile |
| `publish.py` | 子进程并行发布；`build_command` / `parse_report` / `normalize_status` |
| `idempotency.py` | 幂等键、三重证据预检、全局运行锁 |
| `pending.py` | 跨运行退避重试队列 |
| `verify.py` | 进程退出后异步复核账本/报告 |
| `orchestrator.py` | 主编排 |
| `comments.py` | 评价发为评论 |
| `stats.py` | 周报/月报 |

状态分层常量在 `registry.py`：`SUCCESS` / `AMBIGUOUS` / `RETRYABLE` / `PARKED` / `FAILED`。

## 4. 关键路径

| 用途 | 路径（相对 `scripts/`） |
|---|---|
| 配置 | `config/config.yaml` |
| canonical 文章 | `outputs/harness/articles/` |
| 幂等账本 | `outputs/harness/state.json` |
| Harness 报告 | `outputs/harness/reports/` |
| 扫描去重 | `outputs/agent/seen.json` |
| 重试队列 | `outputs/agent/pending.json` |
| 运行锁 | `outputs/agent/.agent.lock` |
| Agent 报告 | `outputs/agent/runs/run-<时间戳>-<随机>/run.md`、`run.json`、`<平台>.log` |
| 独立 profile | `outputs/agent/profiles/<平台>/` |
| 统计报告 | `outputs/agent/stats/` |
| 平台报告 | 见 `registry.py` 的 `report` 模板，如 `outputs/csdn/<post_id>/report.json` |

## 5. profile 环境变量

| 平台 | 变量 | profile 组 |
|---|---|---|
| 知乎 | `ZHIHU_PROFILE` | main |
| 51CTO | `CTO51_PROFILE` | main |
| 简书 | `JIANSHU_PROFILE` | main |
| CSDN | `CSDN_PROFILE` | main |
| 阿里云 | `ALIYUN_PROFILE` | main |
| 知识星球 | `XINGQIU_PROFILE` | main |
| 微信公众号 | `WECHAT_PROFILE` | wechat（`browser_data_wechat`） |
| GitHub Wiki | `GITHUB_PROFILE` | github（`browser_data_github`） |

`profiles.prepare()` 会把主 profile 复制到 `outputs/agent/profiles/<平台>`，
子进程通过上表环境变量注入，避免多平台并发锁冲突。

## 6. 配置段

`config/config.yaml` 含：`cnblogs`、`bookmarks`、`github`、`browser`、`sync`、
`harness`、`platforms`、`agent`。

- `harness.platforms`：已实战跑通的平台列表；`harness.mode` 默认 `draft`。
- `harness.llm.enabled` 默认 `false`；打开后从 `api_key_env` 指定的环境变量读 Key。
- `agent.retry`：退避、锁 TTL、复核次数；`agent.comment.platforms`：评论白名单。
- `github.token` 与 `bookmarks.file_path` 在 skill 包里留空，**不存任何凭据或本机绝对路径**。

## 7. 依赖

`requirements.txt`：playwright、beautifulsoup4、lxml、pyyaml、rich、mistune、
html2text、requests、Pillow、python-frontmatter、click。

使用含 yaml/bs4/playwright 的解释器（例如 WorkBuddy 受管 Python 环境下的
`Scripts/python.exe`）；`references/skills/` 中的原始子 skill 保留了当时本机的绝对路径，
迁移到新机器时替换为本机解释器路径即可。默认 Python 缺少依赖，
**必须显式指定解释器**并设置 `PYTHONUTF8=1`。
