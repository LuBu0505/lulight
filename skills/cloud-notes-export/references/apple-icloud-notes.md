# iCloud 备忘录导出方法

## 1. 登录态与会话

使用有头浏览器打开 `https://www.icloud.com.cn/notes/`，由用户完成 Apple 账户登录和双重认证。保存 storage state。

CloudKit 会话可能在一段时间后失效。遇到 `401` 或 `421 Invalid global session` 时重新人工登录，不循环消耗重试次数。

## 2. 获取当前 CloudKit 请求参数

在浏览器开发者工具 Network 中筛选 `ckdatabasews` 请求，复制当前：

- 完整基础 URL，至 `/database/1/com.apple.notes/production/private/`；
- 完整查询字符串。

查询字符串可能包含 `dsid`、客户端构建版本等账户或版本参数。不得硬编码历史账户值。

## 3. 全量同步 Notes zone

调用 `POST {base}changes/zone{query}`：

```json
{
  "zones": [{"zoneID": {"zoneName": "Notes"}}],
  "resultsLimit": 200
}
```

后续页在 zone 中加入 `syncToken`，直到 `moreComing=false`。保存所有记录类型，不要只保留 `Note`；附件和媒体关系可能分散在 `Attachment`、`Media` 等记录中。

## 4. 查询笔记列表

调用 `POST {base}records/query{query}`，使用：

```json
{
  "query": {
    "recordType": "SearchIndexes",
    "filterBy": [{
      "comparator": "EQUALS",
      "fieldName": "indexName",
      "fieldValue": {"value": "recents", "type": "STRING"}
    }],
    "sortBy": [{"fieldName": "modTime", "ascending": false}]
  },
  "zoneID": {"zoneName": "Notes"},
  "resultsLimit": 500
}
```

`Note` 类型可能不可直接索引；`SearchIndexes` 是已验证的列表入口。

## 5. 解码正文

对 `TextDataEncrypted.value`：

1. Base64 解码；
2. gzip 解压；
3. 按 protobuf wire format 解析；
4. 进入文档字段和 note 子消息；
5. 提取 UTF-8 正文与附件 slot。

附件 slot 中提取 UUID 和 UTI。正文中的 U+FFFC 附件占位符与 slot 顺序对应。

`TitleEncrypted` 和 `SnippetEncrypted` 通常为 Base64 编码的 UTF-8 明文，不需要 gzip 或 protobuf 解析。

## 6. 建立附件链

以 `recordName` 建立索引：

```text
Attachment.fields.Note.value.recordName   → 所属笔记
Attachment.fields.Media.value.recordName  → Media 记录
Media.fields.Asset.value.downloadURL      → 下载地址
Media.fields.Asset.value.size             → 期望大小
Media.fields.FilenameEncrypted.value      → Base64 文件名
Attachment.fields.UTI.value               → 附件类型
```

正文 slot 的 UUID 用于将占位符映射到具体附件。若正文占位符多于云端附件，记录为“云端未同步”，常见原因是 iCloud 储存空间已满。

## 7. 下载与续传

- 下载 URL 可能约 20 分钟过期；过期后调用 `records/lookup`，body 使用 `records` 数组刷新 Media 的 `Asset.downloadURL`。
- 小文件优先，使用 12–40 并发，并遵守 CDN 限速。
- 大文件使用 HTTP `Range`，例如 4 MB 一段、8 并发；先 `truncate(size)` 预分配，再 `seek(offset)` 写入。
- 每段校验返回长度；只重试失败段。
- 以 `recordName + 安全文件名` 命名缓存，文件大小等于元数据大小时视为完成。
- 下载 URL 中的 `${f}` 保持字面量；不要做 URL 模板替换。
- 已下载附件通常为明文，不需要解密。

## 8. 归档

正文占位符按顺序替换为本地图片或视频。HEIC 保留原文件，并可选生成 JPG 预览。生成：

- 单篇 `index.html`；
- 分类页与总索引；
- `notes.json`；
- `timeline.html`；
- `manifest.json`。

锁定笔记若无法解码，保留标题、日期和“已锁定，未导出正文”说明。

## 9. 校验

- 笔记数、Attachment 数、Media 数分别对账。
- 正文 U+FFFC 数、slot 数、成功附件数、缺失附件数满足恒等式。
- 每个媒体文件大小与 `Asset.size` 一致。
- 抽样检查 JPEG、PNG、HEIC、MP4、MOV 文件头。
- 本地 HTML 引用 0 断链。
- 浏览器验证总索引、图片页、视频页、时间线和搜索筛选。
