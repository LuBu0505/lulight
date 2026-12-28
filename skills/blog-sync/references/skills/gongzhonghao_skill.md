---
name: gongzhonghao_skill
version: 1.2.0
description: 把博客园(cnblogs)文章的标题与正文抓取下来，清洗成微信公众号可接受的「内联 CSS HTML」，复用本机浏览器登录态发布到微信公众号图文编辑器（mp.weixin.qq.com），自动完成标题同步、正文粘贴、外链图转存微信图床、封面设置与发表。核心解决三个难点：微信编辑器是 ProseMirror 受控编辑器（不是 UEditor iframe）、正文外链图需转存 mmbiz 图床、发表要求必填封面（从正文选择）。未登录时打开浏览器展示二维码等待人工扫码。用于用户要求把博客园文章发布/同步到微信公众号、公众号/gongzhonghao/微信发文、mp.weixin.qq.com 图文编辑的场景。
author: WorkBuddy
agent_created: true
tags: [wechat, gongzhonghao, mp-weixin, cnblogs, publish, playwright, prosemirror, browser-automation]
---

# 博客园 → 微信公众号发布 Skill (v1.2)

把博客园公开博文的**标题 + 正文 + 图片**发布到微信公众号图文编辑器，自动设封面并发表。
不需要账号密码：博客园公开抓取；微信复用工作区 `browser_data_wechat` 登录态；未登录时打开可见浏览器，
自动截图二维码并等待人工扫码，登录成功后脚本自动继续。

> **核心认知**：2024 年后的公众号编辑器是 **ProseMirror 受控编辑器**，不是老的 UEditor iframe。
> 标题与正文是两个 `div.ProseMirror[contenteditable="true"]`，隐藏的 `textarea#title` 才是表单提交载体。
> 因此**不能改写 innerHTML**，必须走真实输入（标题 `keyboard.insert_text`）与 `paste` ClipboardEvent（正文）。

## 一条命令

```bash
cd C:/MyHomework/Study/Sync-blog
PY="<带 yaml/bs4/playwright 的 Python 解释器>"

# 首次：完成扫码登录，并把「可用编辑器 URL + token」写入 outputs/wechat/editor_url.json
PYTHONUTF8=1 $PY tools/wechat_probe.py --wait-login 900

# 正式发表
PYTHONUTF8=1 $PY tools/wechat_sync.py "https://www.cnblogs.com/lulight/p/<文章ID>"

# 先填写+截图，不点发表（新文章建议先跑）
PYTHONUTF8=1 $PY tools/wechat_sync.py "<URL>" --fill-only

# 覆盖标题 / 作者（8 字上限）/ 摘要（120 字上限）
PYTHONUTF8=1 $PY tools/wechat_sync.py "<URL>" --title "精简标题" --author "编码者卢布" --digest "摘要"

# 指定别的公众号编辑页（从浏览器复制 appmsg_edit_v2 URL）
PYTHONUTF8=1 $PY tools/wechat_sync.py "<URL>" --editor-url "https://mp.weixin.qq.com/cgi-bin/appmsg?t=media%2Fappmsg_edit_v2&action=edit&isNew=1&type=77&createType=0&token=<TOKEN>&lang=zh_CN"

# 强制重发（忽略已发表账本）；跳过自动封面（调试）
PYTHONUTF8=1 $PY tools/wechat_sync.py "<URL>" --force
PYTHONUTF8=1 $PY tools/wechat_sync.py "<URL>" --fill-only --no-cover

# 核对是否真的已发表 / 草稿箱残留（发表后页面直接跳转导致状态未知时必跑）
PYTHONUTF8=1 $PY tools/wechat_check.py --title "文章标题前十几字"
```

也可走统一 Harness（已接入 `blogsync/`）：

```bash
PYTHONUTF8=1 $PY -m blogsync sync "<URL>" --platforms wechat --mode publish --no-llm
PYTHONUTF8=1 $PY -m blogsync sync "<URL>" --platforms wechat --mode draft --dry-run
```

`draft` 模式映射为 `--fill-only`（公众号无原生草稿接口，只填写不发表）。

环境变量 `WECHAT_PROFILE` 可覆盖默认 `browser_data_wechat`（profile 被占用时指向副本）。

## 核心脚本

| 文件 | 职责 |
|------|------|
| `tools/wechat_sync.py` | 发布器 v1.2：抓取 → 内联 CSS 清洗 → 标题同步 → 正文 paste → 外链图转存校验 → 封面（从正文选择）→ 闸门（含**代码块样式收敛校验**）→ 发表 → 成功判定 → 账本 |
| `tools/wechat_clean.py` | 微信格式引擎 v1.2：全部样式内联、GIF 转提示、代码块逐行 `<p>`（浅底深字 + `text-align:left`）、表格边框内联、正文所有块级元素统一 `text-align:left`、图片居中、**代码块结束处插入样式收敛锚点（v1.2 修复严重格式 bug）**；含 `fit_title` 64 字语义截断 |
| `tools/wechat_code_leak_test.py` | 离线回归测试：验证代码块后有收敛锚点、代码行保留等宽样式、分块边界不以代码块结尾（不启动浏览器） |
| `tools/wechat_probe.py` | DOM 探针：检测登录态、截图二维码等待扫码、登录后用新 token 重开编辑页、dump 主文档与 iframe、写 `editor_url.json` |
| `tools/wechat_interact_probe.py` | 交互探针：验证标题 `textarea#title` 同步、正文 paste 结构保留、外链图自动转存、图片/封面菜单入口（只读，不发表） |
| `tools/wechat_cover_probe.py` | 封面流程探针：菜单 → 从正文选择 → 选缩略图 → 下一步 → 裁剪页「确认」，逐步骤 dump |
| `tools/wechat_check.py` | 状态核对：打开「发表记录」与「草稿箱」，按标题关键字确认是否已发表、是否有草稿残留 |
| `tools/fetch_cnblogs.py` | 博客园公开抓取（标题 + `#cnblogs_post_body`，支持 `data-src` 懒加载图） |

## 编辑器真实 DOM（2026-12-08 实测）

写作页：`https://mp.weixin.qq.com/cgi-bin/appmsg?t=media/appmsg_edit_v2&action=edit&isNew=1&type=77&createType=0&token=<TOKEN>&lang=zh_CN`

| 元素 | 选择器 | 说明 |
|------|--------|------|
| 标题（可见） | `div.ProseMirror[data-placeholder="请在这里输入标题"]` | 受控编辑器，用 `keyboard.insert_text` 写入 |
| 标题（提交载体） | `textarea#title` | **隐藏**（`visibility:hidden`），写入可见 ProseMirror 后自动同步，提交必读此值 |
| 正文 | 第二个 `div.ProseMirror[contenteditable="true"]`（含 `.editor_content_placeholder`，`min-height:597px`） | paste `text/html` 解析并保留 h2/列表/加粗/行内代码/图片 |
| 作者 | `input#author` | `max-length=8`，选填 |
| 摘要 | `textarea#js_description` | `max-length=120`，选填；不填由微信抓正文开头 |
| 封面 | `span.js_share_type_none_image` → `a.js_selectCoverFromContent` | 菜单需**真实鼠标点击**展开 |
| 封面选图 | `li.appmsg_content_img_item > span.appmsg_content_img` | 缩略图是 **background-image**，不是 `<img>` |
| 封面下一步 | `.weui-desktop-dialog__ft button`（文案「下一步」） | 未选图时带 `weui-desktop-btn_disabled` |
| 封面确认 | `.cover-edit-dialog button`（文案「**确认**」） | 裁剪页，不是"确定/完成" |
| 发表 | `#js_send button.mass_send` | 点击后**页面直接导航** |
| 保存草稿 | `#js_submit button` | 备用 |

## 发布流程（v1.0）

1. `fetch_cnblogs` 抓标题 + 正文 HTML（`data-src` 懒加载图回退为 `src`）。
2. `wechat_clean.clean()` 内联化：h2/h3 左侧竖线、段落行高、引用块、行内代码、表格边框、
   图片居中限宽；`<pre>` 逐行转 `<p>`（`\u00a0` 保留缩进）；GIF 按项目约定转提示文字；
   **所有正文块级元素（p/h1-h6/ul/ol/li/blockquote/table/th/td/代码块/提示块）统一加 `text-align:left`，
   并覆盖博客园原文自带的 `text-align:center/right/justify`（图片 img 除外，仍居中）**。
3. 标题超 64 字时 `fit_title()` 语义截断（只超 ≤6 字时仅裁尾部标点，避免砍掉关键词）。
4. 打开 `editor_url.json` 里的编辑页（**去掉会过期的 `timestamp`**）；未登录则等扫码，登录后用
   URL 里新的 `token` 重建编辑页。
5. 标题：点可见 ProseMirror → `Ctrl+A`/`Backspace` → `keyboard.insert_text(title)` →
   校验 `textarea#title` 完全一致（不一致直接终止）。
6. 正文：定位正文 ProseMirror 索引 → 按顶层块拆 ≤2500 字符分段 → 逐段 dispatch `ClipboardEvent('paste')` 写入 `text/html`；**每段粘贴后用 `ENSURE_END_JS` 显式把选区重建到正文编辑器末尾，末尾是代码块容器时先插入样式收敛锚点**（绝不能沿用粘贴后的选区，否则光标停在代码框内，下一段正文会被塞进代码框）→ 用 `CODE_LEAK_JS` 校验代码框内无正文块级内容。
7. **外链图转存**：粘贴后微信会自动把博客园图抓取并转存到 `mmbiz.qlogo.cn`，通常 2-4 秒完成；
   `wait_image_transfer()` 轮询直到所有 `img[src]` 都命中 `mmbiz/qpic/qlogo`，并校验图片数量。
8. **封面**：真实点击 `span.js_share_type_none_image` → 立即 DOM click 可见的
   `a.js_selectCoverFromContent`（中间不要截图）→ 点 `li.appmsg_content_img_item` →
   「下一步」→ `.cover-edit-dialog`「确认」→ 校验封面预览可见或含 mmbiz URL。
9. **闸门**：标题一致 + 正文长度 ≥ 预期 60% + 图片数达标 + 封面成功，任一失败即终止不发表。
10. 点 `#js_send button.mass_send` → 处理确认弹窗 → 轮询「发表成功/已发表」或跳到
    `appmsgpublish?sub=list` → 解析 `mp.weixin.qq.com/s/<id>` 文章链接 → 写账本 `published.json`。

## 关键坑（务必遵守）

1. **不是 UEditor iframe**：不要找 `#ueditor_0`/iframe；正文是第二个 `.ProseMirror`。那个唯一的 iframe 是文章预览页，
   没有可编辑内容（`editables=0`）。
2. **标题必须写可见 ProseMirror**：直接改 `textarea#title.value` 会被编辑器覆盖回空；用
   `keyboard.insert_text` 后 `textarea#title` 自动同步。**64 字上限**，超出要语义截断。
3. **正文用 paste 事件**：`innerHTML` 赋值会破坏 ProseMirror 内部状态；`keyboard.insert_text` 只能写字面文本。
4. **代码块绝不能"深底 + 浅字"**：微信会过滤接近白色的文字（防白字隐藏内容），浅色代码会变成深色，
   出现"深底深字"不可读。统一用 **`#f6f8fa` 浅底 + `#24292e` 深字**。
5. **正文所有内容统一左对齐（v1.1 强制规则）**：微信编辑器对 `<p>` 默认**两端对齐(justify)**，
   中英混排时字间距被拉大、长代码行（如 `for (...)`）会被拉出大空隙。对策：`wechat_clean.py`
   给每个块级样式常量（WRAPPER/P/H1-H4/UL/LI/QUOTE/HINT/PRE_LINE/CELL）都加 `text-align: left`，
   并在兜底循环里用正则把任何残留的 `text-align:center/right/justify` 覆盖为 `text-align: left`（`img` 除外——
   图片靠 `display:block + margin:auto` 保持居中，与 text-align 无关）。**新增/修改样式时务必保留这条规则，
   不要去掉 `text-align: left`**。校验：`grep -c 'text-align: left' article_wechat.html` 应覆盖全部正文块，
   且 `grep -E 'text-align: ?(center|right|justify)'` 结果须为 0。
6. **封面菜单要真实鼠标点击**：DOM `.click()` 不触发展开；展开后**不要 `full_page` 截图**（滚动会让 hover 菜单收起）。
7. **选图点 `li.appmsg_content_img_item`**：缩略图是 span 的 `background-image`，不是 `<img>`；不选中图片「下一步」永远 disabled。
8. **裁剪页按钮文案是「确认」**，不是"确定/完成"，且只在 `.cover-edit-dialog` 内查找，避免点到其它提示框。
9. **点发表后页面直接导航**：`page.evaluate` 会抛 `Execution context was destroyed`，**不能当失败**，
   应转 `wait_published` 判定，并用 `wechat_check.py` 到「发表记录」核对，避免重复发表。
10. **`browser_data` 不含微信登录态**：实测 30 个 cookie 域名无 `mp.weixin.qq.com`，且该 profile 常被残留浏览器进程独占；
    使用专用 `browser_data_wechat`（`WECHAT_PROFILE` 可覆盖），首次扫码一次即可长期复用。
11. **登录后 token 会变**：编辑页 URL 里的 `token` 是登录会话 token，扫码后会换成新的；登录发生跳首页时要用新 token 重建编辑页。
12. **`timestamp` 参数会过期**：复用旧 URL 时必须去掉 `timestamp`，否则可能打不开编辑页。
13. **作者 8 字、摘要 120 字、标题 64 字**：三个上限都要硬截断。
14. **探测/fill-only 会在草稿箱留草稿**：`wechat_check.py` 可核对；收尾时按需在草稿箱删除「未命名文章」。
15. **GIF 按项目约定转提示文字**（`wechat_clean` 内处理），不做动图上传。
16. **复杂表格内联 style 会让整段 paste 被丢弃（2026-12-12 /p/23950792 实战，重要）**：带长 style 的 `<table>`（thead/tbody + 每格 CELL 样式）粘贴时整段被 ProseMirror 丢弃，只剩 8 字占位符；短表格（无 style）正常。`wechat_sync.py` 已修复：`paste_body()` 粘贴前用正则去掉 table/th/td/tr 的 `style` 属性，并按顶层元素拆成 ≤2500 字符分段依次粘贴。修复后 14832 字符 HTML 拆 6 段全部成功，正文 2864 字、4 图转存正常。**不要误判为 paste 长度上限**，根因是表格样式。
17. **登录态可能在发布中途二次失效**：集中认证通过也可能在发布时遇到「请重新登录」。用 `tools/wechat_login.py` 独立扫码，它会写回**正确的 appmsg 编辑器 URL**（不是 home 首页——写错 home 会导致 wechat_sync 打不开 ProseMirror）。发表后若登录态失效无法 wechat_check，务必重新登录核对「已发表」列表，避免重复发表。
18. **发表是两层对话框 + 可能的管理员扫码验证（2026-12-12 /p/23950792）**：点 `#js_send button.mass_send` 后弹第一层「发表」对话框（群发通知/定时发表，主按钮文本「发表」），点它后又弹第二层「已开启群发通知…继续发表 / 取消」（主按钮文本「**继续发表**」）。两层都要点。之后可能弹「微信验证」二维码弹窗——**「扫码后，请联系管理员进行验证」，管理员/运营者微信扫码，非管理员扫码需管理员确认**，属必须人工完成的环节，脚本不能代劳。点完两层对话框后若文章未发表且出现该二维码，让用户扫码即可。`handle_publish_dialogs()` 按钮列表已含「继续发表」并按可见性精确点击。发表后务必用 `wechat_check.py` 核对「发表记录」而非只看 URL（URL 停在 `appmsg_edit&reprint_confirm=0` 不代表成功）。
19. **保活模式（用户要求"窗口停着等我回来扫码"时用，2026-12-16 /p/23993968）**：`--publish-timeout <秒数>` 设很大（如 `14400`=4h），`handle_publish_dialogs()` 和 `wait_published()` 都用该超时，窗口保持打开不关闭。检测到「微信验证」扫码弹窗时会在页面顶部注入红色 fixed 横幅（`z-index` 最大）提示用户扫码，脚本停止点按钮、持续轮询成功页；用户扫码验证成功后自动写报告登记链接。作者用 `--author "路灯"`（≤8字）填 `input#author`。保活期间独占 `browser_data_wechat`，不与其他平台冲突。
20. **【严重】代码块之后的正文被包进代码里（2026-12-24 /p/24026796 实战，v1.2 修复，务必遵守）**：
    - 现象：已发表文章 `https://mp.weixin.qq.com/s/WRW4A-dt8kvrrwIdaDunrQ` 中，`#js_content` 里 `section[style*="#f6f8fa"]` 代码灰框内含 47 个子元素——前 45 个是代码行，之后 `<h2>5. Azure Bot Service 与其他产品的区别`、`<table>`、`<h2>6. 从 Azure 产品线理解它的定位` 等**全部正文被塞进代码框**，呈现灰底、窄列竖排、表格被压成竖条。博客园原文 `https://www.cnblogs.com/lulight/p/24026796` 中这些块都在代码块之外。
    - 根因：`split_html_chunks()` 把 22037 字符 HTML 拆成 9 段，chunk6（6977 字符）恰好是整段代码框，chunk7-9 是后续正文；旧 `paste_body()` 每段粘贴后沿用当前选区 `sel.getRangeAt(0).cloneRange().collapse(false)`，光标停在代码框内最后一行 `<p>`，后续分段全部插入代码框内部，样式不收敛。此外 `clean()` 步骤 4 会把步骤 2 生成的代码行 `<p>` 的等宽 `PRE_LINE` 无条件覆盖成正文 `P`。
    - 修复（三层，缺一不可）：
      1. `wechat_clean.py`：代码行打 `CODE_LINE_FLAG` 并在步骤 4 跳过，保留等宽字体；`PRE_BOX` 补齐字体/颜色/对齐/`white-space`/`word-break` 重置；新增 `RESET_P` 收敛锚点，步骤 7 给每个顶层代码块容器之后插入一个把字体、底色、换行规则全部重置回正文的普通 `<p>`。
      2. `wechat_sync.py`：`ENSURE_END_JS` 显式 `createRange()` + `selectNodeContents(el)` + `collapse(false)` 重建选区到正文末尾，末尾仍是代码块容器时插入收敛锚点；`split_html_chunks` 后处理给以代码块结尾的片段追加锚点；新增 `CODE_LEAK_JS` 校验代码框内是否出现 `h1-h6/table/ul/ol/blockquote/img/section/div`。
      3. 闸门：`code_style_leak` 命中即 `status="code_style_leak"`、退出码 9，**绝不发表坏格式文章**；`report.json` 的 `paste.code_leak` 记录 boxes/leaks/warnings。
    - 回归：`PYTHONUTF8=1 $PY tools/wechat_code_leak_test.py`（离线，检查两篇文章的锚点、等宽样式、分块边界）；发布前用 `--fill-only` 截图 `02_filled.png` 人工对比代码块之后的正文是否在灰框外。
21. **「已发表」不是成功信号 / 编辑页残留不得写账本（2026-12-24 /p/24070368 实战）**：`handle_publish_dialogs()` 与 `wait_published()` 旧判据含宽松的 `已发表`，而这是发表记录页的菜单文案；点发表后若卡在「微信验证」管理员扫码，页面仍停在 `appmsg_edit&appmsgid=...`，脚本会误判 `status=published` 并把未发表的文章写进 `published.json` 幂等账本，导致后续永远幂等跳过、不再补发。修复：成功判据只认 `发表成功|发布成功` 或 URL 含 `appmsgpublish`/`sub=list`；若 `ok` 但无 `article_link` 且 `final_url` 含 `appmsg_edit`，降级为 `unknown` 冻结、不写账本，必跑 `tools/wechat_check.py --title` 只读核对。遇到「微信验证」二维码用 `--publish-timeout 1800` 保活模式，窗口保留等管理员扫码，脚本注入红色横幅提示，扫码成功后自动继续。

## 产出文件

```
outputs/wechat/editor_url.json          登录后可用的编辑器 URL + token（probe 生成）
outputs/wechat/wechat_probe.json        编辑器 DOM 探测结果
outputs/wechat/login_qr.png             扫码登录二维码截图
outputs/wechat/<文章ID>/
  article_wechat.html                   清洗后的发布用内联 CSS HTML
  source.json                           原标题 / 实用标题 / 字数 / 图片数 / 表格数
  report.json                           发布报告（image_transfer / cover / before_publish / status / article_link）
  01_editor.png / 02_filled.png / 03_after_publish_click.png / 04_final.png
outputs/wechat/published.json           幂等账本（默认跳过已发表，--force 重发）
outputs/wechat/check_result.json        发表记录/草稿箱核对结果
```

## 实战记录

| 源文章 | 微信公众号 | 结果 |
|--------|------------|------|
| `/p/23909790` 【Azure Service Bus】Java SDK 使用 PeekLock 模式时，如何避免高并发导致的 SNAT 端口耗尽？ | `https://mp.weixin.qq.com/s/lsL51wVkvcjNhRYIGTpqEA` | **v1.0 首发**：标题 65→64 字（仅去末尾问号）、正文 3218 字、1 图 2s 转存 mmbiz、1 表格、1 段 Java 代码块（浅底深字可读）、封面「从正文选择」成功；发表后页面直接导航，脚本初版误报 error，经「发表记录」核对确认已发表并已修复该场景 |
| `/p/23950792` App Service for Windows CVE-2026-142748 核验修复 | （appmsgid=504199098，待扫码核对） | 2026-12-12，标题 76→59 字、正文 2864 字、4 图转存 mmbiz、1 表格、封面成功；**发现并修复复杂表格内联 style 导致 paste 整段丢弃的 bug**（去 style + ≤2500 分段粘贴）；点发表后 URL 变 `appmsg_edit&appmsgid=...`，随后登录态失效无法核对是否真已发表，需重新扫码核对防重复 |
| `/p/24060308` 【Azure 服务】什么是 Azure Resource Manager？ | `https://mp.weixin.qq.com/s/T5OiOrDMGs-JkniEF6iQ6g` | 2026-12-23，会话过期需扫码，等待 207s 人工扫码后自动继续；封面从正文选择成功；点发表后导航到 home 页致 `article_link=""`，用 `tools/wechat_check.py --title "Azure Resource Manager"` 只读核对「发表记录」确认已发表并取直链、草稿箱无残留，**避免误判重复发布** |
| `/p/24026796` 【Azure 服务】什么是 Azure Bot Service？ | `https://mp.weixin.qq.com/s/WRW4A-dt8kvrrwIdaDunrQ` | **格式缺陷样本（关键坑 20）**：2026-12-24 用户反馈代码块之后的正文被包进代码灰框；与博客园原文 DOM 对比定位到分段粘贴光标停在代码框内，v1.2 修复后以 `/p/24070368` 复验 |
| `/p/24070368` 【Azure 服务】什么是 Azure Bicep？ | 发表记录「今天 21:49 审核中」，临时链接 `mp.weixin.qq.com/s?__biz=...&tempkey=...` | 2026-12-24 v1.2 修复后单平台复验：`boxes=2 leaks=0 warnings=0`，`--fill-only` 截图确认两个代码框之后的标题/正文/列表均在灰框外；封面、1 图转存正常。发表遇「微信验证」管理员扫码，保活窗口被关闭 exit 8，**用 `wechat_check.py` 只读核对确认已提交（审核中）**，未重发；草稿箱留 2 份 Bicep 草稿待人工清理 |

**2026-12-23 实战规则**：扫码登录等待一开始就要即时输出「等待用户手动完成验证：请在浏览器窗口扫码登录公众号后台，最长 N 秒，登录成功后脚本自动继续」，不要静默等待或等最终报告才提示；发表后若无文章直链，必须走 `wechat_check.py` 只读复核。
