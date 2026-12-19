# blog-sync skill

多平台博文同步的**单一技能包**：把原先分散的规则、8 个平台子 skill 与全部脚本合并到一处。
适用于 WorkBuddy / 任何读取 `SKILL.md` 的 Agent Harness。

- 入口：[`SKILL.md`](SKILL.md)（触发语义、总原则、命令注册表、流程、安全红线）
- 规则：[`references/rules.md`](references/rules.md)
- 平台速查：[`references/platforms.md`](references/platforms.md)
- 架构：[`references/architecture.md`](references/architecture.md)
- 原始子 skill 全文：[`references/skills/`](references/skills/)
- 设计文档溯源：[`references/design/`](references/design/)
- 可运行代码：[`scripts/`](scripts/)

## 目录

```
skills/blog-sync/
├── SKILL.md
├── README.md
├── requirements.txt
├── .gitignore
├── references/
└── scripts/          ← 当作项目根目录运行
    ├── config/config.yaml
    ├── blogsync/         统一 Harness
    ├── blogsync_agent/   博文分身 Agent
    ├── tools/            8 平台发布器 / 清洗器 / 探针 / 登录预检
    ├── src/              抓取、格式转换、图片、适配器
    └── requirements.txt
```

## 快速开始

```bash
cd skills/blog-sync/scripts
PY="<带 yaml/bs4/playwright 的 Python 解释器>"
export PYTHONUTF8=1

"$PY" -m pip install -r requirements.txt
"$PY" -m blogsync_agent doctor
"$PY" -m blogsync_agent run --dry-run
```

手工三段式：

```bash
"$PY" -m blogsync probe "<博客园文章URL>" --no-llm
export BLOGSYNC_ARTICLE_JSON="<上一步输出的 article.json 绝对路径>"
"$PY" tools/auth_check.py
"$PY" tools/csdn_sync.py "<URL>" --fill-only
"$PY" tools/csdn_sync.py "<URL>"
```

## 8 个平台

51CTO、阿里云开发者社区、CSDN、GitHub Wiki、微信公众号、简书、知识星球、知乎。

## 设计要点

- **不存账号密码**：登录一律人工完成，配置只留占位符与环境变量名。
- **只抓一次**：canonical `article.json` 由 `BLOGSYNC_ARTICLE_JSON` 复用。
- **宁可漏发，不可重发**：`SHA1(原文URL|平台)` 幂等键 + 三重证据预检 + 全局运行锁；
  模糊状态冻结，不自动重试。
- **人工卡点不阻塞**：每平台独立 profile 并行发布，扫码/2FA/滑块只挂起当前平台。
- **失败有限重试**：明确失败才退避重试，跨运行队列 `outputs/agent/pending.json`。

详见 `references/rules.md`。

## 定时自动化（可选）

| 任务 | 周期 | 命令 |
|---|---|---|
| 扫描发布 | 每天 21:00 | `python -m blogsync_agent run --limit 1 --mode publish` |
| 周报 | 每周一 09:00 | `python -m blogsync_agent stats --period week` |
| 月报 | 每月 1 日 09:00 | `python -m blogsync_agent stats --period month` |

## 许可与来源

代码与规则来自 `Sync-blog` 项目实战沉淀（2026-12-08 八平台实战、
2026-12-16 分身 Agent、2026-12-18 幂等与异步重试）。
`outputs/`、`browser_data*` 等运行时数据不入库，见 `.gitignore`。
