# 8 平台技能速查

本文件把 8 个子 skill 的 DOM、格式与坑位知识压缩成一页速查。
需要完整细节时读 `skills/<name>.md`。实现见 `scripts/tools/<平台>_sync.py` 与 `*_clean.py`。

## 0. 通用技术约束

- 博客园是**公开 HTTP 抓取**，不需要 MetaWeblog API；图片多为
  `<img data-src class="lazyload">`，必须先转成 `src` 再处理。
- Python 模块名不能以数字开头：`51cto` → `cto51`；f-string 嵌套引号用预提取变量。
- 富文本平台统一走 `ClipboardEvent` paste `text/html`，Markdown 模式常失效。
- 代码块语言标注写在 `<pre class="language-xxx">`；写在 `<code>` 上会退化成 plain。
- profile 被后台独占时用副本 profile；`tools/cto51_profile.py` 用纯 Win32 API 清理残留。
- 所有发布器共用 canonical 输入：`BLOGSYNC_ARTICLE_JSON` 指向 `blogsync probe` 产出的
  `article.json`（桥接模块 `tools/_blogsync_input.py`）。

## 1. 总览表

| 平台 | 编辑器 | 标题 | 正文 | 发布 | 图片处理 | 成功页 | 账本/报告 |
|---|---|---|---|---|---|---|---|
| 51CTO | 富文本 | `#container` 内标题 | `#container` | `.edit-submit` | 转 `s2.51cto.com`（PNG 加水印/GIF 不加） | `blog.51cto.com/blogger/success/<id>` | `outputs/51cto/<post_id>/report.json` |
| 阿里云 | Markdown | `#title` | `textarea.textarea` | 发布文章 | 平台处理 | `developer.aliyun.com/article/<id>`（审核中正常） | `outputs/aliyun/<post_id>/report.json` |
| CSDN | CKEditor4 | `textarea#txtTitle` | `iframe.cke_wysiwyg_frame` | 发布博客 | paste `text/html` 自动转存 `i-blog.csdnimg.cn` | `mp.csdn.net/mp_blog/creation/success/<id>` | `outputs/csdn/published.json` + `outputs/csdn/<post_id>/report.json` |
| GitHub Wiki | gollum | `input#gollum-editor-page-title` | `textarea#gollum-editor-body` | `button#gollum-editor-submit` | 保留外链，GitHub camo 代理 | Wiki 页面 URL | `outputs/github/published.json` + `outputs/github/<post_id>/report.json` |
| 微信公众号 | ProseMirror | `.ProseMirror`（标题） | `.ProseMirror`（正文） | 发表 | 自动转 `mmbiz.qlogo.cn` | `mp.weixin.qq.com/s/<id>`（从 `appmsgpublish?sub=list` 解析） | `outputs/wechat/published.json` + `outputs/wechat/<post_id>/report.json` |
| 简书 | Markdown | `input._24i7u` | `textarea#arthur-editor` | `a[data-action="publicize"]` | **必须**带 Referer 下载→`input#kalamu-upload-image` 上传 `upload-images.jianshu.io` | `jianshu.com/p/<id>` | `outputs/jianshu/<post_id>/report.json` |
| 知识星球 | Quill | 标题输入（60 字上限） | `.ql-editor` | `.post.btn` | **必须**带 Referer 下载→`button.ql-image` file chooser 上传 `article-images.zsxq.com` | `articles.zsxq.com/id_<id>.html`（域名带 s） | `outputs/xingqiu/published.json` + `outputs/xingqiu/<post_id>/report.json` |
| 知乎 | 富文本 | 编辑器标题 | 内容区 | 发布 | 平台处理 | 专栏文章 URL | `outputs/zhihu_publish/<post_id>-report.md` |

> 知识星球成功页判据必须匹配 `articles.zsxq.com/id_`，不能用 `"/article" not in url`，
> 否则把成功页误判为未发布。

## 2. 51CTO（`cto51`）

- 发布器 `tools/cto51_sync.py`，支持多 URL、`--probe`、`--draft`、`--update <blog_id>`；
  清洗器 `tools/cto51_clean.py`。
- **表格**要变成 `data-card-key="table"` 卡片；校验读代码卡片 `data-card-value`
  而不是 `innerText`。大文章有「继续发布」二次弹窗。
- 标题 100 字上限，超长语义截断；`report.json` 的 `title_used` 是实际使用标题，
  `title` 保留源站原标题。
- 每次打开发布页都会留草稿；探针/`--draft`/失败重试都可能留下同名草稿，
  发布成功通常自动清理。收尾先查再删，按 `blog_id` 精确删除（`.delBtn` + 确定），
  **勿动 2022/2023 年历史草稿**。
- 匿名访问公开文章 URL 会触发腾讯云 EdgeOne 验证页（正常反爬）；以登录态成功页 +
  文章管理列表 + 重新编辑页读回三者为发布依据。
- 首页可能出滑块验证，需人工。

## 3. 阿里云开发者社区（`aliyun`）

- 发布器 `tools/aliyun_sync.py`、清洗器 `tools/aliyun_clean.py`、探针 `tools/aliyun_probe.py`。
- **摘要 `#abstractContent` 必填**；正文 `textarea.textarea` 是 Markdown。
- **滑块安全验证 ≠ 普通确认弹窗**：点「发布文章」后可能弹「请完成安全验证」滑块
  （`.nc_scale` / `.btn_slide`），必须人工拖动。脚本检测到滑块立即停止自动点击、
  保持浏览器打开等待人工（默认 300s）。曾因把滑块当普通「确认」连点 24 次而卡住。
- `articleDraft/putDraft` 草稿接口曾被误判为发布成功，已从成功判据中排除。
  **判断真发布只看 success_words 或 URL 跳到 `article/<id>` 详情/审核页，不要信
  `report.status` 的 published**。
- 超时且仍在 `article/new` → `captcha_timeout_not_published`，草稿已存不丢失。

## 4. CSDN（`csdn`）

- 发布器 `tools/csdn_sync.py`、清洗器 `tools/csdn_clean.py`、探针 `tools/csdn_probe.py`。
- 标题 `textarea#txtTitle`（5-100 字）、**摘要必填**、标签必填且自动推荐 3 个。
- 正文在 `iframe.cke_wysiwyg_frame`（CKEditor4）；清空必须用选区
  `selectNodeContents` + `execCommand('delete')`，不能 `innerHTML` 清空。
- paste `text/html` 时 CSDN 自动转存外链图，博客园防盗链不再是问题。
- **成功页不是文章页**：落在 `mp.csdn.net/mp_blog/creation/success/<id>`，
  公开地址要从页面「查看文章」的 `blog.csdn.net/.../article/details/<id>` 链接取。

## 5. GitHub Wiki（`github`）

- 发布器 `tools/github_sync.py`、清洗器 `tools/github_clean.py`、探针 `tools/github_probe.py`。
- gollum 表单：`input#gollum-editor-page-title` / `textarea#gollum-editor-body` /
  `button#gollum-editor-submit`；保存用 `click(no_wait_after=True)`。
- 登录判据用 CDP `context.cookies()`；2FA（Authenticator App）需人工。
- 默认目标 `https://github.com/LuBu0505/My-Code/wiki/_new`，用 `--new-url` 切换；
  `--update <Wiki页URL>` 自动拼 `/_edit` 并跳过标题写入。
- 图片走 camo 代理，**不需要本地化**。
- `fill_gate_failed` 时对比 `report.json` 的 `before.body_len` 与 `body_expected`，
  多半是 textarea 的 `fill` 被页面 JS 重置，改用 `NATIVE_SET_JS` 兜底。

## 6. 微信公众号（`wechat`）

- 发布器 `tools/wechat_sync.py`、清洗器 `tools/wechat_clean.py`、核对 `tools/wechat_check.py`、
  探针 `tools/wechat_probe.py`、登录 `tools/wechat_login.py`。
- 编辑器是 **ProseMirror**（标题 + 正文两个 `.ProseMirror`），不是 UEditor iframe。
- 外链图自动转 `mmbiz.qlogo.cn`；GIF 需按规则替换。代码块配色浅底深字
  `#f6f8fa` / `#24292e`。
- **封面必填**：`span.js_share_type_none_image` → `a.js_selectCoverFromContent` →
  `li.appmsg_content_img_item` → 下一步 → 确认。
- `draft` 模式映射为 `--fill-only`（公众号无原生草稿接口，只填写不发表）；
  `--fill-only --no-cover` 可跳过封面。
- 点发表后页面导航属正常，用 `wechat_check.py` 核对防重复。
- **保活模式**：`--publish-timeout 14400`（4h）让窗口停着等扫码；检测到「微信验证」
  弹窗时注入红色 fixed 横幅提示用户扫码，脚本停止点按钮、持续轮询成功页。
  保活期间独占 `browser_data_wechat`。作者用 `--author "路灯"`（≤8 字）填 `input#author`。
- 专用 profile `browser_data_wechat`，token 会变。

## 7. 简书（`jianshu`）

- 发布器 `tools/jianshu_sync.py`（v2.1）、清洗器 `tools/jianshu_clean.py`、探针 `tools/jianshu_probe.py`。
- 标题 `input._24i7u`、正文 `textarea#arthur-editor`（Markdown）、
  发布 `a[data-action="publicize"]`；notebook 56827897。
- **发新文务必加 `--new`**：默认 writer 指向已发布笔记 notes/146913758，一旦该笔记
  已发布过，工具栏「发布文章」会消失，变成「发布更新」`a[data-action="compile"]`，
  直接点会把原已发布文章**覆盖**成新内容。`--new` 会点 `div._1GsW5`「新建文章」创建空白笔记。
- 外链图防盗链失败 → 带 Referer 下载本地 → `input#kalamu-upload-image` 上传替换外链。
  上传失败弹窗没处理会卡住发布。
- React 受控组件用原生 setter + `input`/`change`/`blur` 事件。
- `--fill-only` 对已发布笔记是安全的（只改草稿），但随后手动点「发布更新」会覆盖。

## 8. 知识星球（`xingqiu`）

- 发布器 `tools/xingqiu_sync.py`（v1.1）、探针 `tools/xingqiu_probe.py`、
  批量 `tools/xingqiu_batch.py`。
- 写作页 `https://wx.zsxq.com/article?groupId=51114241218584`（默认星球「编码者卢布博客」），
  标题 60 字上限（超长语义截断，批量时建议 `--title` 精简），正文 `.ql-editor`（Quill，10 万字），
  发布 `.post.btn`。专栏「Azure 知识专栏」默认收录。
- **图片不能贴外链**：外链会变成 `disableDownload` 占位图并触发审核。必须带 Referer
  下载原图 → `button.ql-image` file chooser 上传到 `article-images.zsxq.com` → 替换 HTML 外链。
- `clear_editor()` 须逐个点图片 blot 再 Delete。
- `--update <URL>` 改已发布文；审核中的文章不出现在「我的文章 → 已发布」，无法用
  `--update` 修复，只能重发。
- Harness 的 `draft` 模式映射为 `--fill-only`；报告解析兼容 `final_url` 字段。
- 串行发布约 40-70 秒/篇（含图片转存 + 专栏收录），5 篇约 2.5 分钟；
  跨天登录态过期需扫码一次，之后同 profile 可复用。大图上传可能短暂读回
  `data:image/png;base64` 临时地址，线上仍落地图床，以文章页 DOM 为准。

## 9. 知乎（`zhihu`）

- 发布器 `tools/zhihu_publish.py`（skill `zhihu-publish` v3.0）、`tools/zhihu_sync.py`。
- 属性白名单清理 + 嵌套 `<p>` 修复；报告是 Markdown
  `outputs/zhihu_publish/<post_id>-report.md`，状态行格式 `- 状态：xxx`，
  地址行 `- 知乎地址：xxx`（解析时只取首个状态词，忽略后面的复核说明）。
- 已支持 `ZHIHU_PROFILE` 环境变量，供 Agent 独立 profile 并行发布使用。
