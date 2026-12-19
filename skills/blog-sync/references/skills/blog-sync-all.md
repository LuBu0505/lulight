---
name: blog-sync-all
version: 1.0.0
description: 八平台博客同步统一入口。当用户说“同步博客”“博客同步”“把文章同步到所有平台”“一键同步博客”“sync blog”时触发——这表示对 51CTO、阿里云开发者、CSDN、GitHub Wiki、微信公众号、简书、知识星球、知乎 8 个平台依次执行三段式流程：①先逐一验证每个平台能否正常登录，未登录则停下来提示人工登录（扫码/2FA/滑块）；②逐一转换内容并填充校验，确认标题、正文、代码块、表格、图片都正确；③校验通过即发布，若发布步骤需要人工操作则等待用户完成后再继续。任一平台失败不阻断其余平台，最后汇总状态表。
author: WorkBuddy
agent_created: true
tags: [blog, sync, cnblogs, orchestrator, playwright, all-platforms]
---

# 同步博客（8 平台统一入口）

## 一、触发语义

用户说 **“同步博客”** = 对下面 8 个平台**全部**执行一次同步，不是只发某一个：

1. 51CTO
2. 阿里云开发者社区
3. CSDN
4. GitHub Wiki（不是 GitHub Pages）
5. 微信公众号
6. 简书
7. 知识星球
8. 知乎

用户说「同步博客到 XX」时才单平台操作，走对应子 skill。

**本 skill 是编排器**，不重复各平台的 DOM 细节。遇到具体平台的技术问题，读对应子 skill：
`51cto_skills`、`aliyunblog_skills`、`csdn_skills`、`github_wiki_skill`、
`gongzhonghao_skill`、`jianshu_skill`、`xingqiu_skill`、`zhihu-publish`。

旧的 `blog-7platform-sync` 是历史参考文档，**不再作为同步入口**。

## 二、总原则（不可跳过）

| # | 原则 |
|---|---|
| 1 | **只抓一次**：用 `blogsync probe` 生成 canonical article.json，通过 `BLOGSYNC_ARTICLE_JSON` 让 8 个脚本复用同一份正文，禁止各脚本自己重抓导致内容不一致 |
| 2 | **严格串行**：登录预检、填充、发布三个阶段都按平台顺序逐个执行；6 个平台共用 `browser_data` profile，并发会触发锁冲突 |
| 3 | **先全部验登录，再开始填充**：Phase 1 没走完不进入 Phase 2 |
| 4 | **校验通过才发布**：每个平台必须先跑填充/草稿模式并核对内容，通过后再跑发布命令 |
| 5 | **人工操作必须等待**：扫码、2FA、滑块、确认弹窗等一律停下等用户，不代填验证码、不代替用户点最终发布 |
| 6 | **单点失败不中断**：某平台失败记录原因后继续下一个，最后汇总 |
| 7 | **不碰历史数据**：不删除历史草稿/文章；幂等账本命中默认跳过，除非用户明确说重发 |

## 三、运行环境

```bash
cd "C:/MyHomework/Study/Sync-blog"
PY="C:/Users/lubu0/.workbuddy/binaries/python/envs/default/Scripts/python.exe"
export PYTHONUTF8=1
```

默认 Python 没有 yaml/bs4/playwright，**必须用上面的解释器**。

profile 分配：

| profile | 平台 |
|---|---|
| `browser_data` | 51CTO、阿里云、CSDN、简书、知识星球、知乎 |
| `browser_data_wechat` | 微信公众号（扫码登录） |
| `browser_data_github` | GitHub Wiki（2FA 登录） |

profile 被残留进程锁死时，用各 skill 的 `*_PROFILE` 环境变量指向副本，不要强行杀日常 Chrome。

## 四、平台命令注册表

`<URL>` = 博客园文章 URL，`JSON` = Phase 0 生成的 article.json **绝对路径**。

| 平台 | 子 skill | Phase 1 登录预检 | Phase 2 填充/校验（不发布） | Phase 3 发布 | 人工介入点 |
|---|---|---|---|---|---|
| 51CTO | `51cto_skills` | `$PY tools/cto51_sync.py "<URL>" --probe --login-wait 900` | `$PY tools/cto51_sync.py "<URL>" --draft` | `$PY tools/cto51_sync.py "<URL>"` | 首页滑块验证 |
| 阿里云 | `aliyunblog_skills` | `$PY tools/aliyun_probe.py --wait-login 900` | `$PY tools/aliyun_sync.py "<URL>" --fill-only`（或 `--draft`） | `$PY tools/aliyun_sync.py "<URL>"` | 扫码/密码登录 |
| CSDN | `csdn_skills` | `$PY tools/csdn_probe.py --login-wait 900` | `$PY tools/csdn_sync.py "<URL>" --fill-only` | `$PY tools/csdn_sync.py "<URL>"` | 扫码登录 |
| GitHub Wiki | `github_wiki_skill` | `$PY tools/github_probe.py --wait-login 0`，看 `auth.ok` | `$PY tools/github_sync.py "<URL>" --fill-only` | `$PY tools/github_sync.py "<URL>"` | Authenticator App 2FA |
| 微信 | `gongzhonghao_skill` | `$PY tools/wechat_probe.py --wait-login 900` | `$PY tools/wechat_sync.py "<URL>" --fill-only --no-cover` | `$PY tools/wechat_sync.py "<URL>"` | 扫码登录、封面确认 |
| 简书 | `jianshu_skill` | `$PY tools/jianshu_probe.py --wait 10 --wait-login 900` | `$PY tools/jianshu_sync.py "<URL>" --fill-only` | `$PY tools/jianshu_sync.py "<URL>" --new` | 登录、图片上传失败弹窗 |
| 知识星球 | `xingqiu_skill` | `$PY tools/xingqiu_probe.py --wait 8 --wait-login 600` | `$PY tools/xingqiu_sync.py "<URL>" --fill-only` | `$PY tools/xingqiu_sync.py "<URL>"` | App 扫码登录、专栏收录 |
| 知乎 | `zhihu-publish` | `$PY tools/zhihu_publish.py "<URL>" --probe` | `$PY tools/zhihu_publish.py "<URL>" --draft` | `$PY tools/zhihu_publish.py "<URL>"` | 登录 |

所有 Phase 2/3 命令执行前都设置：

```bash
export BLOGSYNC_ARTICLE_JSON="<JSON 绝对路径>"
```

> 简书发布**必须带 `--new`**：默认 writer 指向已发布笔记，不带 `--new` 会点「发布更新」把旧文章覆盖掉。

## 五、流程（用户签核的三步）

### Phase 0 — 准备：一次抓取，八处复用

```bash
cd "C:/MyHomework/Study/Sync-blog"
PYTHONUTF8=1 "C:/Users/lubu0/.workbuddy/binaries/python/envs/default/Scripts/python.exe" \
  -m blogsync probe "<URL>" --no-llm
```

输出里记下 `文章 JSON` 的路径，以及标题、字数、结构统计。

- 用户没给 URL → **先问 URL**，不要自己挑文章。
- 抓取失败（404/网络）→ 直接终止并说明，不进入后续阶段。
- 设置 `BLOGSYNC_ARTICLE_JSON` 指向该 JSON。

### Phase 1 — 逐一验证 8 个平台的登录态

按上面注册表的顺序，**逐个**跑登录预检命令。

判定标准：

- 平台写作页/编辑器能打开，且没有跳到 `login` / `sign_in` / `passport` / `/sessions/two-factor` 页面 → **已登录**
- 跳到登录页 → **未登录**

处理规则：

1. 未登录时**立刻停下来**，明确告诉用户「现在需要你登录 XX 平台」，说明具体动作（扫码 / 2FA 验证码 / 滑块）。
2. 浏览器窗口保持打开，等待用户完成；**不要关闭浏览器，不要跳过这个平台**。
3. 用户确认完成后，**重跑该平台的预检命令**，通过才继续下一个。
4. 8 个平台全部通过后，给用户一张登录态矩阵：

```
| 平台 | 登录态 | 备注 |
|---|---|---|
| 51CTO | OK / 待人工 / 失败 | ... |
...
```

> Phase 1 只做探测，**不填内容、不保存、不发布**。探测脚本偶尔会留下空草稿，收尾时不主动删历史草稿。

### Phase 2 — 逐一同步内容并校验（仍不发布）

登录全绿后，按顺序对每个平台执行「填充/草稿模式」命令，然后核对：

| 校验项 | 通过判据 |
|---|---|
| 标题 | 与原文标题一致（平台有字数上限时允许语义截断，需在报告中记下实际使用的标题） |
| 正文 | 回读长度 / 期望长度 ≥ 0.9 |
| 代码块 | 数量与原文统计一致，语言标注保留 |
| 表格 | 数量与原文一致，渲染为真实表格而非字面 `|` |
| 图片 | 数量与原文一致；特殊规则见下 |
| 格式残留 | 页面上没有字面的 `##` / `**` / 未闭合 fence |

平台特殊规则：

- **简书**：外链图必须先转存到 `upload-images.jianshu.io`，失败弹窗没处理会卡发布
- **知识星球**：外链图会变成 `disableDownload` 占位图并触发审核，必须上传到 `article-images.zsxq.com`
- **微信**：外链图由平台自动转存到 `mmbiz.qlogo.cn`，轮询确认 2-4s；GIF 需按 skill 规则替换
- **GitHub Wiki**：图片保留外链即可，GitHub camo 会代理，不需要本地化
- **CSDN / 51CTO**：粘贴后平台自动转存外链图，轮询确认

校验不通过 → 记录失败原因，**继续下一个平台**，不要带着错误内容去发布。

### Phase 3 — 发布；需要人工的等待用户

对每个 Phase 2 通过的平台，按注册表执行发布命令。

发布后：

- 读回页面验证标题、关键词、代码块、表格、图片
- 记录最终 URL（成功页/公开页）
- 更新幂等账本（各脚本自动完成）

**遇到下列情况必须暂停并等待用户，不得自行处理**：

1. 出现扫码登录 / 2FA 验证码 / 滑块验证
2. 脚本报出「需要人工确认」或停在未决弹窗
3. 平台没有可靠的自动发布路径（例如编辑器只支持手动点发布）
4. 平台要求选择封面、专栏、可见范围等需要用户决定的选项

暂停时的做法：把浏览器留在当前页面，明确告诉用户「XX 平台需要你手动完成：___」，等用户回复完成后再核对结果并登记 URL。**绝不在用户没确认的情况下代替用户点最终发布按钮。**

### Phase 4 — 汇总报告

最后输出一张表：

```
| 平台 | 登录 | 内容校验 | 发布 | 地址 / 备注 |
|---|---|---|---|---|
| 51CTO | OK | OK | OK | https://blog.51cto.com/... |
| 微信 | OK | OK | 待手动 | 浏览器已停在编辑器，等你点「发表」 |
...
```

同时列出：失败平台及原因、需要用户手动处理的平台、跳过的平台（账本命中）及原因。

## 六、失败与降级

| 情况 | 处理 |
|---|---|
| 某平台登录预检超时 | 标记「待人工登录」，继续下一个；用户完成后单独重跑该平台全流程 |
| profile 被锁 | 用对应 `*_PROFILE` 指向副本，或先关闭占用该 profile 的项目浏览器（不影响日常 Chrome） |
| 填充校验失败 | 不发布，保留 `outputs/<平台>/` 下的截图和 `report.json` 供排查 |
| 发布后读回验证失败 | 不自动重发（避免重复文章），报告给用户决定 |
| 幂等账本命中 | 默认跳过并在报告里说明；用户说「重发」才加 `--force` |
| 网络超时 | 重试一次；仍失败则记录并继续 |

## 七、安全红线

- 不存储任何平台账号密码；登录一律人工完成
- 不删除历史草稿、历史文章；简书的 `compile` 按钮 = 覆盖已发布文章，**禁止直接点**
- 不把博客园外链图原样贴到简书 / 知识星球（会挂图或触发审核）
- 不用 `headless` 跑需要人工登录的平台
- 不并发操作共用 `browser_data` 的平台
- 遇到任何不可逆操作（删除、覆盖已发布文章、强制重发）先问用户

## 八、实战基线

2026-12-08：`/p/23909790` 已通过单平台 skill 分别发布到知乎、简书、51CTO、阿里云、CSDN、微信公众号、知识星球、GitHub Wiki。各平台的真实 DOM、坑点与截图路径见对应子 skill。GitHub Wiki 的具体实现见 `github_wiki_skill` 的「实战记录」。
