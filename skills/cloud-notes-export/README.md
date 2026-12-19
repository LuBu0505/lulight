# cloud-notes-export

将小米云笔记和苹果 iCloud 备忘录全量导出为本地、可浏览、可校验的归档。

## 包含

- 小米笔记分页、详情、媒体 token 提取与下载流程。
- iCloud CloudKit zone 同步、笔记查询、正文解码、附件链与断点续传流程。
- 分类、静态 HTML 归档、时间线、结构化 JSON 与 manifest 规范。
- 本地链接、媒体大小、附件占位符和文件头校验方法。
- 可参数化运行的 Python 脚本。

## 快速开始

1. 阅读 `SKILL.md`，确认平台和输出范围。
2. 使用有头浏览器人工登录并导出 Playwright storage state。
3. 按平台参考文档准备参数，运行对应脚本。
4. 生成归档后运行 `validate_archive.py`，处理缺失附件和断链。
5. 公开归档前执行脱敏审查。

```bash
python scripts/xiaomi_notes.py --state mi-state.json --raw ./mi_raw --download
python scripts/icloud_notes.py --state icloud-state.json --raw ./icloud_raw --ck-base "<CloudKit base URL>" --ck-query "<current query string>" --download
python scripts/validate_archive.py ./归档目录
```

## 安全说明

本技能不包含账号、Cookie、原始笔记或媒体。登录态和导出数据均属于敏感资料，不应提交到 Git 或公开分享。所有云端操作限定为读取和下载，不删除或修改原始笔记。
