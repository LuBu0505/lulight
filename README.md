# lulight

LLM Harness skill and use story

本仓库存放可复用的 Agent Skill 与实战记录。

## skills/

| Skill | 说明 |
|---|---|
| [`blog-sync`](skills/blog-sync/) | 多平台博文同步统一技能包：规则 + 8 平台技能知识 + 可运行脚本 |
| [`music-download`](skills/music-download/) | 音乐下载与曲库构建统一技能包：通道决策 + 4 种工作流 + 可运行脚本 |

`blog-sync` 把「同步博客」的 8 平台（51CTO、阿里云、CSDN、GitHub Wiki、微信公众号、
简书、知识星球、知乎）三段式流程、幂等/重试/审校规则、以及 `blogsync` Harness、
`blogsync_agent` 分身 Agent 与全部 `tools` 发布脚本整合为单一自包含 skill。
入口见 [`skills/blog-sync/SKILL.md`](skills/blog-sync/SKILL.md)。

`music-download` 把「找歌 → 探测通道 → 批量下载 → 质检 → 切分/统一响度 → 歌单文档」沉淀为
单一自包含 skill：单曲多通道下载（网易云 / B 站 / QQ 音乐）、B 站分 P 合集批量下载、
整段合辑按时间戳或静音切分（淡入淡出 + EBU R128 响度归一化），以及 412 / 403 / 试听片段 /
safe-delete 等实战坑位与排查手册。入口见 [`skills/music-download/SKILL.md`](skills/music-download/SKILL.md)。
