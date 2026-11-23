# 工作流角色映射

本文件保留 Matt 的兼容路径。项目使用本地议题，表内值对应机器可读的 `Status:` 或 `Category:` 字段，不是需要创建的远程标签。

| 角色 | 本项目字段值 | 使用技能 | 含义 |
| --- | --- | --- | --- |
| `ready-for-agent` | `ready-for-agent` | `to-tickets`、`triage` | 范围和验收信息齐备，依赖满足后可由 Agent 执行 |
| `bug` | `bug` | `triage` | 缺陷类别 |
| `enhancement` | `enhancement` | `triage` | 功能或改进类别 |
| `needs-triage` | `needs-triage` | `triage` | 尚待分诊 |
| `needs-info` | `needs-info` | `triage` | 等待补充信息 |
| `ready-for-human` | `ready-for-human` | `triage` | 需要人工处理或判断 |
| `wontfix` | `wontfix` | `triage` | 决定不实施 |

普通实现议题的领取与完成使用 `claimed` 和 `resolved`，具体操作见 [本地议题管理](issue-tracker.md)。本地决策议题采用 `wayfinder` 的 `Type:` 字段，不额外建立 `wayfinder:*` 标签映射。
