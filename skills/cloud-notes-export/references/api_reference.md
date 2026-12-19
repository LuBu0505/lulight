# 平台接口速查

本文件只保留接口结构，不包含账户标识、Cookie 或真实笔记数据。

## 小米云笔记

基础站点：`https://i.mi.com`

| 用途 | 方法与路径 | 关键点 |
|---|---|---|
| 分页列表 | `GET /note/full/page?limit=200&ts={毫秒时间戳}&syncTag={可选}` | 循环直到 `lastPage=true`；按 `id` 去重；收集 `folders` |
| 笔记详情 | `GET /note/note/{id}/?ts={毫秒时间戳}` | 正文在 `data.entry.content`，标题可在 `extraInfo.title` |
| 媒体下载 | `GET /file/full?type=note_img&fileid={token}` | 必须带 `Referer: https://i.mi.com/note/h5` |

媒体 token 可能出现在 `<img fileid="...">`、`☺ token` 或裸文本中。下载响应可能是 JSON 错误体，不能仅凭 HTTP 200 判定成功；应检查 Content-Type、文件头和实际大小。

## iCloud 备忘录

基础路径：`https://{当前CloudKit主机}/database/1/com.apple.notes/production/private/`

| 用途 | 方法与路径 | 关键点 |
|---|---|---|
| 全量 zone 同步 | `POST /changes/zone` | body 使用 `zones`、`zoneID.zoneName="Notes"`、`resultsLimit`；循环 `syncToken` |
| 笔记列表 | `POST /records/query` | 使用 `recordType="SearchIndexes"`，过滤 `indexName="recents"` |
| 刷新附件 URL | `POST /records/lookup` | body 使用 `records`，不是 `lookupList` |

查询字符串包含客户端构建版本和账户参数，必须从当前会话网络请求获取，不能复用其他账户的值。

### 正文与附件

- `TextDataEncrypted`：Base64 → gzip → protobuf。
- 正文文本位于文档结构的 note 字段中；附件 slot 含 UUID 与 UTI。
- 正文 U+FFFC 与附件 slot 顺序对应。
- `TitleEncrypted` / `SnippetEncrypted`：Base64 明文。
- 附件链：`Attachment.Note` → `Attachment.Media` → `Media.Asset.downloadURL`。
- `FilenameEncrypted`：Base64 明文文件名。
- 下载 URL 中的 `${f}` 保持字面量；附件文件本身为明文。
- URL 有效期较短，过期后按 Media recordName 批量 lookup 刷新。

## 错误与恢复

- 登录失效：重新人工登录并更新 storage state。
- 下载 URL 过期：刷新 lookup，不重复同步全部笔记。
- 大文件：HTTP Range 分段、预分配、并发写入、按段重试。
- 附件缺失：区分云端未同步、锁定笔记、下载失败，写入 manifest。
- 接口字段变化：先保存少量样本，比较字段结构，再批量执行。
