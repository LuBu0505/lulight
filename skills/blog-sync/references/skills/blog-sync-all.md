---
name: blog-sync-all
version: 1.1.0
description: 八平台博客同步统一入口。当用户说“同步博客”“博客同步”“把文章同步到所有平台”“一键同步博客”“sync blog”，或“执行博文分身 Agent”“运行分身 Agent”时触发——这表示对 51CTO、阿里云开发者、CSDN、GitHub Wiki、微信公众号、简书、知识星球、知乎 8 个平台依次执行三段式流程：①先逐一验证每个平台能否正常登录，未登录则停下来提示人工登录（扫码/2FA/滑块）；②逐一转换内容并填充校验，确认标题、正文、代码块、表格、图片都正确；③校验通过即发布，若发布步骤需要人工操作则等待用户完成后再继续。任一平台失败不阻断其余平台，最后汇总状态表。自动模式（blogsync_agent run）下，认证不通过的平台不跳过、保留浏览器等待人工最长 10 分钟，与其他平台并行不阻塞汇总；预检一完成即逐平台输出登录状态并提示等待用户手动完成验证，不等最终报告。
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
| 8 | **验证阶段即时输出**：登录预检/人工验证状态一检查完就逐平台输出并提示「等待用户手动完成验证」，不得攒到最终报告才披露 |

## 三、运行环境

```bash
cd "C:/MyHomework/Study/Sync-blog"
PY="<带 yaml/bs4/playwright 的 Python 解释器>"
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
PYTHONUTF8=1 "$PY" \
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
2. 浏览器窗口保持打开，等待用户完成；**不要关闭浏览器，不要跳过这个平台**。等待时长上限 **10 分钟（600 秒）**，由 `agent.manual_login_wait` 控制。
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

## 五·补、博文分身 Agent 自动模式：认证不通过必须等待人工

当入口是 `python -m blogsync_agent run`（每晚 21:00 自动任务，或用户说"执行博文分身 Agent"）时，采用以下自动模式规则，与上面人工签核的 Phase 1-4 不同：

1. **认证不通过 ≠ 跳过**：预检（`auth_check.py`）发现某平台未登录、需扫码、2FA、滑块或会话过期（如微信"请重新登录"）时，**绝不能跳过该平台、绝不能关闭浏览器窗口**。
2. **保留浏览器等待人工**：该平台照常进入发布流程，各发布脚本内置的 `wait_login` 会打开可见浏览器、检测登录页后等待人工登录/验证，登录成功即自动继续发布。等待时长由 `config/config.yaml` 的 `agent.manual_login_wait` 控制，**默认 600 秒（10 分钟）**；通过环境变量 `BLOGSYNC_LOGIN_WAIT` 下发给各脚本（含知乎 `ensure_login`）。
3. **并行不阻塞**：需人工登录的平台与其他平台在线程池中并行执行；它等待人工的过程**不影响其他平台的发布**，也**不阻塞结果汇总**——汇总在所有平台结束后统一输出，包含需人工平台的最终状态。
4. **只等一次**：需人工登录的平台只等待一次，不进入自动重试，避免反复占用 10 分钟窗口。
5. **不代替验证**：绝不代填验证码、不代替用户扫码/点最终发布；超时未完成按 `login_timeout` 冻结，交由下一轮或单平台脚本补发，不自动重发。
6. **幂等仍生效**：即使进入发布流程，发布前仍做 SHA1 三重幂等预检；账本命中一律跳过，避免重复发布。

对应实现：`blogsync_agent/orchestrator.py`（失效平台纳入 `eligible`、env 下发等待时长）、`blogsync_agent/publish.py`（`build_command` 读 `BLOGSYNC_LOGIN_WAIT`）、`tools/zhihu_publish.py`（`ensure_login` 读同一变量）。

### 验证阶段即时输出规范（强制，2026-12-23）

**不要等最终报告才输出每个平台的登录状态。** 检查完成即输出，且必须包含明确的「等待用户手动完成验证」提示文字：

1. **预检完成立刻输出登录态矩阵**：逐平台输出 `[平台] OK / 需人工登录 <detail>`，紧接着输出一行汇总（如 `>>> 需要人工登录：51CTO, 微信公众号, 阿里云`）和明确的行动提示：
   - 「请在弹出的可见浏览器窗口中**手动完成登录/验证**（扫码 / 2FA / 滑块 / 短信），脚本会等待并自动继续发布，最长 600 秒。」
   - 「等待用户手动完成验证」这句话不能省略，用户看到预检输出就该知道要动手，而不是等到 10 分钟后的最终报告。
2. **进入发布等待时再次即时提示**：某平台实际调用 `wait_login` / 检测到登录页或滑块时，立刻单独输出「XX 平台等待用户手动完成验证（扫码/2FA/滑块），浏览器窗口保持打开，最长 N 秒；完成后自动继续」，不要静默轮询。
3. **登录成功/人工验证通过即时播报**：输出 `[平台] 登录成功 / 人工验证完成，继续发布`，让用户不必猜测窗口状态。
4. **最终报告只做汇总**：Phase 4 / `run.md` 汇总所有平台的最终状态；它不替代上面的阶段即时输出。
5. **不阻塞其他平台与汇总**：以上输出和人工等待都与其余平台并行，不因某个平台等待人工而推迟汇总结构，但汇总仍在全部平台结束后统一给出。

### 2026-12-23 实战问题归纳与对策

| 问题 | 现象 / 根因 | 对策（已写入规则或代码） |
|---|---|---|
| 51CTO 等待登录时崩溃 | 登录跳转瞬间 `page.evaluate(DETECT_JS)` 报 `Execution context was destroyed, most likely because of a navigation`，`wait_for_login` 直接 exit 1、无发布报告；因需人工平台只等一次不重试而落 pending | `tools/cto51_sync.py` 的 `detect()` 捕获 `Execution context was destroyed` / `Target closed` / `Cannot find context`，返回空探测结果继续轮询，**不让登录跳转打断人工等待窗口** |
| 知识星球大图上传超时 | 733KB 图片下载成功，但 3 次上传轮询均 timeout（退避 8s/16s，无 4xx 响应），`STATUS: image_failed`，Agent 两次尝试均失败 | 脚本主动不发布以避免 `disableDownload` 坏图是**正确保护**；属明确失败 `failed`，可入 pending 下一轮重试；反复超时先压缩图片再单平台补发，绝不回退 base64、绝不贴外链图 |
| 微信公众号发表后无文章直链 | 点发表后页面直接导航到 home 页，`report.json` 里 `status=published` 但 `article_link=""` | 必须用 `python tools/wechat_check.py --title "<关键字>"` **只读核对「发表记录」与「草稿箱」**，取 `mp.weixin.qq.com/s/...` 直链并确认无残留草稿，防止误判或重复发布 |
| 阿里云登录成功后仍有滑块 | 预检失效 → 等待登录成功 → 点「发布文章」后弹「请完成安全验证」滑块 | **登录成功 ≠ 无人工卡点**：滑块属 Phase 3 发布阶段人工卡点，脚本注入横幅并保留可见浏览器等待人工拖动，完成后检测 `developer.aliyun.com/article/<id>`（「审核中」为正常状态）；不要把登录等待与滑块等待合并计时 |
| 登录状态披露过晚 | 预检完成后只在最终 `run.md` 里汇总需人工平台，用户无法及时动手 | 执行上面的「验证阶段即时输出规范」：预检完即逐平台输出状态 + 等待用户手动完成验证提示 |

## 六、失败与降级

| 情况 | 处理 |
|---|---|
| 某平台登录预检超时 | 标记「待人工登录」，继续下一个；用户完成后单独重跑该平台全流程 |
| profile 被锁 | 用对应 `*_PROFILE` 指向副本，或先关闭占用该 profile 的项目浏览器（不影响日常 Chrome） |
| 填充校验失败 | 不发布，保留 `outputs/<平台>/` 下的截图和 `report.json` 供排查 |
| 发布后读回验证失败 | 不自动重发（避免重复文章），报告给用户决定 |
| 幂等账本命中 | 默认跳过并在报告里说明；用户说「重发」才加 `--force` |
| 网络超时 | 重试一次；仍失败则记录并继续 |
| 等待登录期间页面导航导致 evaluate 异常 | 捕获 `Execution context was destroyed` 类异常并继续轮询，不让人工登录窗口中断（51CTO `detect()` 已实现） |
| 知识星球 `image_failed` | 脚本已主动阻断发布；按 `failed` 入 pending 重试，连续失败时压缩图片后单平台补发 |
| 微信发布后 `article_link` 为空 | 跑 `tools/wechat_check.py` 只读核对发表记录取直链，禁止直接重发 |
| 阿里云发布时弹安全验证滑块 | 保留可见浏览器等人工拖动，检测成功页后登记；超时按人工卡点冻结 |

## 七、安全红线

- 不存储任何平台账号密码；登录一律人工完成
- 不删除历史草稿、历史文章；简书的 `compile` 按钮 = 覆盖已发布文章，**禁止直接点**
- 不把博客园外链图原样贴到简书 / 知识星球（会挂图或触发审核）
- 不用 `headless` 跑需要人工登录的平台
- 不并发操作共用 `browser_data` 的平台
- 遇到任何不可逆操作（删除、覆盖已发布文章、强制重发）先问用户

## 八、实战基线

2026-12-08：`/p/23909790` 已通过单平台 skill 分别发布到知乎、简书、51CTO、阿里云、CSDN、微信公众号、知识星球、GitHub Wiki。各平台的真实 DOM、坑点与截图路径见对应子 skill。GitHub Wiki 的具体实现见 `github_wiki_skill` 的「实战记录」。

2026-12-23：`/p/24060308`《【Azure 服务】什么是 Azure Resource Manager？》发布 6/8 平台成功（CSDN、GitHub Wiki、简书、知乎、微信公众号、阿里云）；51CTO 因等待登录期间页面导航崩溃、知识星球因大图上传超时失败，均入 pending 重试。补齐 51CTO `detect()` 导航异常兜底与验证阶段即时输出规范（v1.1.0）。
