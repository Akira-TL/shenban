# 本人邀请接受回执恢复

## 公共接口

`GET /api/v1/invitation-acceptance-operations/{operationId}?invitationId={invitationId}`

路径中的操作标识和必填查询参数 `invitationId` 均须为 UUID。重复传入 `invitationId` 返回 422，即使两次取值相同。接口使用当前登录 Cookie，不需要机构选择请求头、接受令牌或身份核验引用。

成功响应为 `ApiReply[InvitationAccepted]`，沿用实际接受接口的数据结构。`meta.operationId` 等于该回执保存的操作标识，`meta.revision` 等于其 `invitationRevision`；读取完成后生成 `meta.serverTime`。响应禁止缓存。

数据仅包含 `invitationId`、`membershipId`、`targetType`、`targetId`、`acceptedBy`、`status`、`acceptedAt`、`operationId`、`invitationRevision`、`dataOrigin`。不会返回成员完整资料、联系方式、接受链接、令牌、身份核验引用、核验回执或内部摘要。

## 读取与隔离

读取在同一 SQLite 只读事务中重新核对当前会话与身份。操作记录必须同时匹配本人、`accept` 类型、操作标识及原邀请标识；实际邀请的接受人、目标机构、成员标识、来源及接受时间必须与保存的回执一致。成员记录须确实属于该账号和机构，并关联原接受邀请。

保存的接受证据还须匹配当前身份提供方及主体、邀请、目标机构、原邀请版本、收件身份、权限政策版本和摘要。证据的有效区间仅核验接受当时是否合法；核验材料现在过期不会抹去已经发生的接受事实。

本接口不要求当前机构的 `members.read`，也不按当前成员状态授予访问权限。成员停用后，旧 Cookie 已被真实停用接口撤销，查询返回 401；本人重新完成登录后可以读取过去的接受事实，`GET /api/v1/me` 仍显示真实的 `suspended` 状态。页面应分别展示接受事实和当前成员资格。

其他账号即使是同机构管理员，也不能读取本人的操作。错误邀请、非接受操作、身份主体替换、邀请和机构来源不符，以及关闭本机测试数据后读取测试来源回执，均返回 404。普通会话失效返回 401。

读取过程不调用外部身份渠道、不签发凭证、不新增权限、不读取邀请签名密钥，也不依赖本机测试密钥作为正式来源的后备。正式渠道仍须提供真实接入与验收证据，本次本机测试不能替代该项验收。

## 验证记录

`tests/product/organizations/test_acceptance_recovery.py` 使用真实 TestClient、临时 SQLite、实际登录 Cookie、邀请创建和接受接口。核验材料由已有 `issue_synthetic_invitation_evidence` 真实签发，来源明确为本机测试。成员停用通过真实权限变更接口执行，重新登录使用已有凭证签发函数及登录接口。主体替换和来源错配通过受控测试数据库变更构造拒绝条件，没有伪造业务成功响应。

- `logs/acceptance-recovery-red.log`：首次跨应用恢复返回 404，预期为 200。
- `logs/acceptance-recovery-green.log`：8 项接口测试通过，耗时 54.661 秒。覆盖跨应用恢复、核验材料到期、缺少成员读取权限、原操作及新幂等标识对应回执、跨账号及错邀请隔离、非接受操作排除、匿名会话、真实停用及新登录、主体替换、禁用测试来源、重复查询参数和来源错配。
- 严格 mypy、Ruff、格式及 120 列检查仅针对本次三个 Python 文件执行。

复现接口测试：

```sh
uv run --no-cache --offline --frozen --no-sync --module unittest tests.product.organizations.test_acceptance_recovery > logs/acceptance-recovery-green.log 2>&1
```

## 交接范围

本次只修改接受回执读取模块、邀请路由、对应接口测试及本文档，未暂存或提交，没有启动服务、浏览器或独立验收 Agent。父 Agent 继续接入接受页：秘密清除后仅保留与原账号绑定的操作及邀请标识，通过本接口恢复回执，再单独读取 `/me` 核对当前资格，并完成真实浏览器联动。正式身份渠道验证条件继续保留。
