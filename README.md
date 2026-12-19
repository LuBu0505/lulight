# lulight

LLM Harness skill and use story

本仓库存放可复用的 Agent Skill 与实战记录。

## skills/

| Skill | 说明 |
|---|---|
| [`blog-sync`](skills/blog-sync/) | 多平台博文同步统一技能包：规则 + 8 平台技能知识 + 可运行脚本 |

`blog-sync` 把「同步博客」的 8 平台（51CTO、阿里云、CSDN、GitHub Wiki、微信公众号、
简书、知识星球、知乎）三段式流程、幂等/重试/审校规则、以及 `blogsync` Harness、
`blogsync_agent` 分身 Agent 与全部 `tools` 发布脚本整合为单一自包含 skill。
入口见 [`skills/blog-sync/SKILL.md`](skills/blog-sync/SKILL.md)。
