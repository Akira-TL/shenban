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

## 前端调用与真实页面验证

`frontend/src/member-invitations/acceptance-recovery.ts` 提供 `readInvitationAcceptanceOperation`。调用不传令牌或身份核验引用，严格核对原邀请、原操作、邀请版本及接受时间与服务器时间，拒绝不一致响应。严格类型与格式检查通过。

真实运行服务和可见浏览器已接通该调用。页面先由实际邀请链接读取资料并清除地址栏片段；确认前当前账号的机构成员数量为0，按钮保持禁用。使用实际本机核验引用并明确勾选后，给真实网络请求添加延迟，再点击停止等待；页面保留结果未知及原操作，没有显示接受成功。随后查询本接口得到200，原接受请求在浏览器记录为中断，实际账号只建立一项康复师成员关系，动作权限为空。记录见 `logs/invitation-acceptance-browser-interruption.log`、`logs/invitation-acceptance-browser-recovery.log`。

再次以同一账号和同一邀请提交后中断，并真实刷新页面，新文档只从浏览器存储读取账号、邀请及操作三个标识，恢复同一成员的接受事实；没有保存或恢复令牌、核验引用。该操作标识与中断前一致，成员标识与首次接受一致，账号接口仍只有一项成员关系；成功后秘密输入和恢复标识均清空。记录见 `logs/invitation-acceptance-before-reload.log`、`logs/invitation-acceptance-browser-reload.log`。网络设置已恢复正常。

以上为明确标记的本机研究测试，未伪造业务响应，没有正式身份或消息渠道的实测证据。完整页面及57号议题继续按来源规格验收，正式渠道条件保持未完成。
