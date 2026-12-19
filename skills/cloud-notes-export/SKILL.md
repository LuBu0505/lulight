---
name: cloud-notes-export
version: 1.0.0
description: 小米云笔记与苹果 iCloud 备忘录的全量导出、媒体下载、分类归档和完整性校验技能。当用户要求“导出小米笔记”“备份 iCloud 备忘录”“抓取云笔记正文和图片视频”“把手机笔记整理成可浏览归档”或需要复用 Mi Notes / iCloud Notes 导出流程时使用。
author: LuBu0505
agent_created: true
tags: [xiaomi, icloud, notes, export, backup, archive, playwright, cloudkit]
---

# 云笔记全量导出与归档

## 目标

将小米云笔记或 iCloud 备忘录导出为可长期保存、可离线浏览、可校验的本地归档。正文、图片、视频和元数据一并保留；默认输出静态 HTML 档案，不默认发布到任何外部平台。

## 安全边界

- 仅导出用户明确指定且有权访问的账户数据。
- 登录、扫码、双重认证、验证码由用户人工完成；不读取或保存账号密码。
- 登录态文件视为敏感凭据：保存在项目外置目录或工作目录隐藏目录，设置最小权限，任务结束后提醒用户清理。
- 不将 Cookie、CloudKit 查询参数中的账户标识、原始笔记或媒体文件提交到 Git。
- 只做读取和本地导出；不删除云端笔记，不更改原账户数据。
- 公开归档前先脱敏手机号、邮箱、证件号、银行卡、验证码、订单号、地址、医疗记录、未成年人信息和他人姓名。

## 工作流

### 1. 明确范围与输出

确认平台、输出目录、是否包含媒体、是否分类、是否需要时间线，以及是否允许生成公开版。缺省采用：

```text
<output>/
├── index.html                 # 总索引：搜索、分类筛选、缩略图
├── timeline.html              # 可选：按月份时间线
├── notes.json                 # 结构化元数据与正文
├── <分类>/
│   └── NNN-安全标题/
│       ├── index.html         # 单篇笔记
│       └── ...                # 该篇媒体文件
└── manifest.json              # 文件、大小、哈希、缺失附件与校验结果
```

标题去除路径控制字符并限制长度；全局序号按创建时间排序。保留原始文件扩展名，HEIC 可额外生成 JPG 预览但不得覆盖原图。

### 2. 建立登录态

优先使用有头浏览器让用户手动登录，再导出 Playwright storage state 供 Python 复用。

- 小米入口：`https://i.mi.com/note/h5#/`
- iCloud 入口：`https://www.icloud.com.cn/notes/`

要求保持同一浏览器会话直至登录验证和 state 保存完成。会话失效时重新打开浏览器等待用户登录，不尝试绕过验证码或双重认证。

### 3. 选择平台流程

#### 小米云笔记

读取 `references/xiaomi-mi-notes.md`，执行：

1. 分页拉取 `/note/full/page`，直到 `lastPage=true`，按 `id` 去重。
2. 逐篇拉取 `/note/note/{id}/` 获取正文与 `extraInfo`。
3. 从正文提取媒体 token，同时覆盖 `<img fileid="...">`、`☺ token` 和裸 token。
4. 通过 `/file/full?type=note_img&fileid={token}` 下载媒体；请求必须带 `Referer: https://i.mi.com/note/h5`。
5. 将 `<img>`、裸 token 和换行恢复为本地 HTML 引用；原始 HTML 先转义，仅恢复白名单标签。

#### iCloud 备忘录

读取 `references/apple-icloud-notes.md`，执行：

1. 从浏览器当前网络请求获取 CloudKit Web Services 基础 URL 与查询参数，避免硬编码账户 `dsid`。
2. 调用 `changes/zone` 分页同步 `Notes` zone，保留全部记录类型。
3. 通过 `SearchIndexes` + `indexName=recents` 查询笔记列表；不要直接假设 `Note` 类型可索引。
4. 解码正文：Base64 → gzip → protobuf；提取正文文本和附件 slot。
5. 按 `Attachment.Note → Attachment.Media → Media.Asset.downloadURL` 映射附件。
6. 下载前检查缓存大小；URL 过期时调用 `records/lookup` 批量刷新。
7. 对大文件使用 HTTP Range 分段下载、预分配文件和并发写入；失败分段单独重试。
8. 将正文中的 U+FFFC 附件占位符按顺序替换为本地媒体；未同步附件和锁定笔记明确标注，不静默忽略。

### 4. 分类与归档

- 先按内容归类，再按创建时间编号；分类映射与脚本分离，便于复跑。
- 提取标题、摘要、日期、原文件夹、标签、附件数量、正文纯文本和重复内容哈希。
- 生成总索引、分类页、单篇页和结构化 JSON。
- 使用内联 favicon 或 `data:` 图标，避免本地页面请求 `/favicon.ico` 产生 404。
- 对外链添加 `target="_blank" rel="noopener noreferrer"`。

### 5. 校验与交付

执行 `scripts/validate_archive.py`，并完成以下检查：

- 笔记数、附件数与平台返回数量对账。
- 所有本地 `src` / `href` 引用存在，0 断链。
- 已下载文件大小与平台元数据一致；至少抽样检查文件头。
- 正文附件占位符数量与成功映射数量对账，列出未同步、锁定、下载失败项。
- 浏览器打开总索引、单篇图片页、视频页和时间线，检查控制台错误。
- 输出统计表：笔记、分类、媒体、总大小、缺失附件、失败项、校验结果。

## 脚本使用

脚本仅依赖 Python 标准库，HEIC 预览转换可选安装 `Pillow` 与 `pillow-heif`。

```bash
# 小米：拉取元数据、正文并下载媒体
python scripts/xiaomi_notes.py --state mi-state.json --raw ./mi_raw --download

# iCloud：同步、解析正文并下载媒体
python scripts/icloud_notes.py \
  --state icloud-state.json \
  --raw ./icloud_raw \
  --ck-base "https://<host>/database/1/com.apple.notes/production/private/" \
  --ck-query "<当前请求的完整查询字符串>" \
  --download

# 校验归档
python scripts/validate_archive.py ./输出目录
```

CloudKit 主机、构建版本和账户参数可能变化。运行时从当前已登录会话的网络请求复制真实值，不沿用历史账户参数。

## 故障处理

| 现象 | 处理 |
|---|---|
| 小米接口返回 `result != ok` 或 `code != 0` | 检查登录态、Referer、时间戳；重新保存 state |
| 小米媒体返回 JSON 或 `10008` | 确认 `type=note_img`、token 完整、请求带 Referer |
| iCloud `401` / `421 Invalid global session` | 重新人工登录并更新 state，不无限重试 |
| iCloud `downloadURL` 过期 | 对 Media 记录调用 `records/lookup` 刷新 URL |
| 大文件超时或短读 | 使用 Range 分段、校验每段长度、只重试失败分段 |
| 正文附件占位多于媒体记录 | 标记为云端未同步；检查 iCloud 储存空间是否已满 |
| 锁定笔记无法解码 | 保留标题与锁定说明，不尝试破解 |
| 归档出现断链 | 重新生成索引或补齐媒体；未补齐项写入 manifest |

## 参考文件

- `references/xiaomi-mi-notes.md`：小米接口、正文与媒体处理细节。
- `references/apple-icloud-notes.md`：CloudKit 同步、protobuf 正文和附件链细节。
- `references/archive-and-validation.md`：归档结构、分类、脱敏和验收清单。
- `scripts/xiaomi_notes.py`：小米导出脚本。
- `scripts/icloud_notes.py`：iCloud 导出脚本。
- `scripts/validate_archive.py`：本地归档完整性校验脚本。
