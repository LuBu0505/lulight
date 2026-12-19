# 小米云笔记导出方法

## 1. 登录与请求头

使用有头浏览器打开 `https://i.mi.com/note/h5#/`，由用户完成登录。保存 Playwright storage state 后构造 Cookie。

所有 API 请求保留：

```text
Referer: https://i.mi.com/note/h5
User-Agent: 当前浏览器 UA
Accept: application/json, text/plain, */*
```

## 2. 分页拉取列表

调用 `/note/full/page`，参数：

- `limit=200`
- `ts=` 当前毫秒时间戳
- `syncTag=` 上一页返回值；首页不传

收集 `folders` 与 `entries`，仅保留 `type=="note"` 的记录，按 `id` 去重。出现 `lastPage=true` 或没有新 `syncTag` 时停止。

## 3. 拉取详情

对每个笔记 ID 调用 `/note/note/{id}/`。正文位于 `data.entry.content`；标题优先读取 `extraInfo.title`，其次 `subject`，再使用正文前若干字符。

将详情按 ID 单独保存，便于失败重跑和断点续传。

## 4. 提取媒体

同时识别三种形式：

```text
<img fileid="...">
☺ <token>
<bare token>
```

token 通常为长数字串加句点和后续字母数字串。按首次出现顺序去重，并保存每个笔记的 token 列表。

## 5. 下载媒体

请求：

```text
GET https://i.mi.com/file/full?type=note_img&fileid={token}
```

检查：

- HTTP 状态与 Content-Type；
- JSON 错误响应；
- 图片 magic bytes；
- 非空文件；
- 扩展名与 MIME 是否一致。

使用 8 并发通常足够；失败采用有限次指数退避。以 token 命名缓存文件并写入 MIME、大小元数据，避免重复下载。

## 6. 正文转 HTML

1. 先把原始内容作为纯文本转义。
2. 将完整 `<img>` 标签替换为占位符。
3. 将剩余 token 替换为本地图片占位符。
4. 仅恢复白名单格式：`<center>`、`<size>`、`<b>`、`<text>`。
5. 将换行转为 `<br>`，链接添加安全属性。
6. 将图片占位符转为 `<figure><img ... loading="lazy"></figure>`。

不要直接渲染原始 HTML，避免笔记中的脚本或事件属性注入归档页面。

## 7. 归档与校验

按内容分类、创建时间排序生成 `分类/NNN-标题/index.html`，媒体复制到同目录。生成总索引和 `notes.json`，检查：

- 笔记 ID 唯一；
- 媒体 token 全部有成功、失败或缺失说明；
- 本地图片引用 0 断链；
- 图片文件头正常；
- 总索引和单篇页面可在浏览器打开。

## 8. 常见坑

- 缺少 Referer 会导致接口拒绝或媒体下载失败。
- `type` 不是 `note_img` 时可能返回 `10008`。
- 只匹配 `<img>` 会漏掉 `☺ token` 和裸 token。
- 不能仅凭 `.jpg` 扩展名判断文件有效。
- 登录态跨进程可能失效；长任务应支持从已保存详情继续。
