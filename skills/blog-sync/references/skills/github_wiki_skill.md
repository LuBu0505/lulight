---
name: github_wiki_skill
description: 把博客园(cnblogs)文章的标题与正文自动发布到 GitHub 仓库 Wiki（如 LuBu0505/My-Code）。博客园 HTML → GitHub Flavored Markdown 格式引擎，复用 Playwright 持久化登录态（browser_data_github），支持一次发多篇、编辑已有页面、幂等账本去重，发布后读回校验标题/代码高亮/表格/图片。当用户要求把文章同步/发布到 GitHub Wiki、GitHub wiki 写文章、发 wiki 时使用。
---

# GitHub Wiki 文章发布（博客园 → GitHub Wiki）

## 一、适用场景

- 用户说「把这篇博客园文章发到 GitHub Wiki」「同步到 github.com/xxx/xxx/wiki」
- 需要批量把博客园文章转成 GitHub Flavored Markdown 并提交到某个仓库 Wiki
- 需要修改已发布的 Wiki 页面（`--update`）

> 注意：GitHub Wiki 是**独立 git 仓库**（`<repo>.wiki.git`），不是仓库正文。Web 编辑器是 gollum（老式表单），不是 CodeMirror/富文本。

## 二、环境与前置

| 项目 | 值 |
|---|---|
| 运行解释器 | `C:/Users/lubu0/.workbuddy/binaries/python/envs/default/Scripts/python.exe`（默认 python 没有 yaml/bs4/playwright） |
| 脚本目录 | `C:/MyHomework/Study/Sync-blog/tools/` |
| 主脚本 | `tools/github_sync.py`（发布器）、`tools/github_clean.py`（格式引擎）、`tools/github_probe.py`（DOM 探针） |
| 依赖脚本 | `tools/fetch_cnblogs.py`（抓取博客园）、`tools/_blogsync_input.py`（canonical article.json 桥接，可选） |
| 登录态 profile | `C:/MyHomework/Study/Sync-blog/browser_data_github`（独立 profile，不复用日常 Chrome） |
| 环境变量 | `GITHUB_PROFILE` 可覆盖 profile 目录 |
| 目标仓库 | 默认 `https://github.com/LuBu0505/My-Code/wiki/_new`，用 `--new-url` 或改 `NEW_URL` 切换 |

先跑一次探针确认登录态与 DOM：

```bash
cd "C:/MyHomework/Study/Sync-blog"
PYTHONUTF8=1 "C:/Users/lubu0/.workbuddy/binaries/python/envs/default/Scripts/python.exe" tools/github_probe.py --wait-login 900
```

`--wait-login 0` = 只快速探测，不等待人工登录。

## 三、一条命令发布

```bash
cd "C:/MyHomework/Study/Sync-blog"
PYTHONUTF8=1 "C:/Users/lubu0/.workbuddy/binaries/python/envs/default/Scripts/python.exe" \
  tools/github_sync.py "https://www.cnblogs.com/lulight/p/23909790"
```

### 参数

| 参数 | 说明 |
|---|---|
| `--fill-only` | 只填写 + 截图，不保存（改完格式先验证用这个） |
| `--update <Wiki页URL>` | 编辑已存在页面（自动拼 `/_edit`，跳过标题写入） |
| `--force` | 忽略幂等账本强制重发 |
| `--title "..."` | 覆盖抓取到的文章标题 |
| `--page-title "..."` | 覆盖 Wiki Page name（默认 = 文章标题） |
| `--login-wait 900` | 未登录时等待人工登录的秒数（默认 900） |
| `--title-sel/--body-sel/--save-sel` | 页面改版时精确指定选择器 |
| `--out outputs/github` | 输出目录 |
| `--new-url <URL>` | 覆盖 Wiki 新建页地址（发到别的仓库时用） |

### 输出物（`outputs/github/<文章ID>/`）

`article.md`（转换后的 Markdown）、`source.json`、`dom.json`（探针快照）、
`report.json`（完整流程与校验结果）、`01_editor.png`~`04_final.png` 各阶段截图。
幂等账本在 `outputs/github/published.json`。

## 四、实测 DOM（2026-12 探针确认）

新建页 `https://github.com/LuBu0505/My-Code/wiki/_new`，标题「Create new page」：

| 元素 | 选择器 | 备注 |
|---|---|---|
| 页面名/标题 | `input#gollum-editor-page-title`（`name="wiki[name]"`） | `required`，`maxlength` 实测可放 200 字，中文/全角标点正常 |
| 正文 | `textarea#gollum-editor-body`（`name="wiki[body]"`） | 原生 textarea，`format="markdown"`，`fill()` 直接可用，无需模拟键盘 |
| 保存 | `button#gollum-editor-submit` | 文案「Save page」，`type=submit` |
| 提交说明 | `input#gollum-editor-message-field`（`name="wiki[commit]"`） | 可选，留空即可 |
| 编辑模式 | select，默认 `Markdown` | 已默认 GFM，无需切换 |
| 上传附件 | `input#wiki-fileupload` | 支持 png/jpg/gif/svg/mp4/webm，可拖拽粘贴 |
| 表单 | `form[name="gollum-editor"]` POST 到 `/LuBu0505/My-Code/wiki` | 带 `authenticity_token` |

已发布页正文容器：`.markdown-body`；代码块外层 `.highlight.highlight-source-<lang>`。

## 五、格式引擎（`tools/github_clean.py`）规则

博客园 HTML → GFM：

- **代码块**：`<pre class="language-xxx">` / `<code class="lang-xxx">` → ```` ```xxx ````；无标注时按内容推断（`class`/`public static void` → java，`import`+`def` → python 等），推不出就不写语言
- **表格**：`<table>` → GFM 管道表格，保留表头与对齐
- **图片**：`data-src`/`data-original`（lazyload）优先于 `src`；**保留原始外链**，交给 GitHub camo 代理
- **链接**：链接文字等于地址时**只输出裸 URL**，避免出现 `[url](url)` 的重复
- **换行**：段落内 `<br>` → 行尾两个空格硬换行（参考资料逐条分行依赖这条）
- **标题**：`h1`~`h6` 按文章内最小标题级别做层级自适应，避免整篇从 `####` 开始
- **引用**：`<blockquote>` → `>`；列表保留有序/无序与嵌套；`<hr>` → `---`

## 六、坑点清单（实战踩过，务必先读）

1. **登录判据必须用 CDP 读 Cookie，不能读 `document.cookie`**
   GitHub 的 `logged_in` / `user_session` 都是 **HttpOnly**，`document.cookie` 读不到。
   早期版本用 JS 判断，结果把「已跳到登录页」误判成「已登录」而提前退出。
   正解：`context.cookies()`（CDP）里查 `logged_in == "yes"` 且存在 `user_session`。

2. **登录需要人工完成 2FA**
   实测账号会落到 `https://github.com/sessions/two-factor/app`（Authenticator App 验证）。
   脚本只能等，不能代填。探针会用 `--wait-login` 把窗口停在登录页，登录成功后 GitHub
   自己带 `return_to` 跳回 Wiki 新建页。判据写在 `github_probe.auth_state()`。

3. **保存按钮点击会卡在「waiting for scheduled navigations to finish」**
   gollum 表单带 `data-turbo="false"`，Playwright 等导航会一直等到 `Timeout 12000ms exceeded`，
   而**点击其实已经生效**；若此时被 `except` 捕获并 `ctx.close()`，提交会被中断，文章根本不会创建。
   正解：`locator.click(no_wait_after=True)`，成败交给 `wait_saved()` 判 URL；
   失败时若仍停在 `_new`/`_edit` 再重试点一次。

4. **成功后 URL 是 `/wiki/<百分号编码的页面名>`**
   页面名里的空格变成 `-`，中文、`【】（）？，` 等全角字符原样保留并 percent-encode。
   判成功用「不在 `_new`/`_edit` 且包含 `/wiki/`」，不要用字符串包含中文标题。

5. **图片不需要本地化，也不要转 base64**
   GitHub 渲染外链图片时会自动套 `camo.githubusercontent.com` 代理，
   博客园防盗链（Referer 校验）**不会**导致图片挂掉——实测 `naturalWidth=1809` 正常显示。
   这一点和简书/知识星球不同，别多此一举去上传。

6. **Page name 清洗**：`sanitize_page_title()` 去掉 `\x00-\x1f / \ # %` 并压缩空白。
   其余全角符号保留（用户历史 Wiki 页面名本来就带 `【Azure】` 前缀，保持一致）。

7. **不要用 `headless=False` 跑批量**：每次会弹窗。批量发布时确认 profile 未被占用
   （残留 ms-playwright 进程会导致 `TargetClosedError`），必要时先杀进程或 `GITHUB_PROFILE`
   指向副本目录。

8. **`networkidle` 在 GitHub 上永远等不到**（有持续请求）。验证/截图一律用
   `domcontentloaded` + 固定 `wait_for_timeout`。

## 七、发布后校验

`report.json` 的 `verify` 字段会自动读回页面检查：

- `title_fragment_found`：标题前 12 字是否出现在页面文本
- `keywords_found / keywords_total`：正文关键词命中数
- `table_rendered`：页面是否存在 `<table>`
- `code_rendered` + 实际检查 `.highlight-source-java`：语言高亮是否生效
- `images_total` / `image_sample` / `camo_proxy`：图片数量与是否被代理

需要人工看图时，截 `.markdown-body` 区域，而不是整页（整页缩略后看不清代码块）。

## 八、实测记录

| 日期 | 文章 | 结果 |
|---|---|---|
| 2026-12-08 | `【Azure Service Bus】Java SDK 使用 PeekLock 模式时，如何避免高并发导致的 SNAT 端口耗尽？`（cnblogs/lulight/p/23909790） | 成功，3665 字 Markdown，9 标题 / 1 Java 代码块（460 字，`highlight-source-java`）/ 7 行表格 / 1 图（camo 正常）/ 4 条参考资料；5/5 关键词校验通过 |
| 2026-12-12 | `【Azure 应用服务】App Service for Windows 如何核验和修复 CVE-2026-142748（.NET Framework）？`（cnblogs/lulight/p/23950792） | 成功，3925 字 Markdown，7 标题 / 1 代码块（178 字）/ 1 表格 4 行 / 4 图（camo 正常）/ 6 链接 / 1 引用；fill ratio 1.000 |

目标页面：
`https://github.com/LuBu0505/My-Code/wiki/【Azure-Service-Bus】Java-SDK-使用-PeekLock-模式时，如何避免高并发导致的-SNAT-端口耗尽？`

## 九、排查顺序

1. `python tools/github_probe.py --wait-login 0` → 看 `auth.ok` 是否为 true
2. `auth.ok=false` → 加 `--wait-login 900`，人工登录（含 2FA）
3. 有登录但 `SELECTORS` 为空 → 开 `outputs/github/<id>/dom.json` 找新选择器，用 `--title-sel` 等覆盖
4. `fill_gate_failed` → 对比 `report.json` 的 `before.body_len` 与 `body_expected`，多半是 textarea 的 `fill` 被页面 JS 重置，改用 `NATIVE_SET_JS` 兜底
5. `save_unverified` → 看 `03_after_save.png`，确认是否弹了额外确认或校验失败提示
