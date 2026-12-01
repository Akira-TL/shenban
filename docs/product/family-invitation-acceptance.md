# 家庭邀请接受事务与共享接口分派

本次实现06号的家庭邀请接受、同一接受人恢复及共享API-11分派。创建与撤销沿用各自已提交模块；没有新增预览、公开关系读取或应用挂载入口。验证使用真实 `create_app`、临时SQLite、实际登录会话及公开接口，只有受信网关的网络边界返回可辨识的受控合成回执。测试不证明真实监护资格、正式政策已批准或实际渠道已接通；Q01及65、66、77号条件保持原状。

## 对外接口

保留两个现有共享入口，由已挂载的机构邀请路由调用公共分派器：

- `POST /api/v1/invitations/{invitationId}/accept`：请求仍是 `AcceptInvitation`，仅含 `token`、`identityProofRef`，需要当前会话、CSRF及 `Idempotency-Key`。成功200。
- `GET /api/v1/invitation-acceptance-operations/{operationId}?invitationId={invitationId}`：需要原接受人的当前有效会话，必须指定唯一的邀请标识，不需要再次提交证明或令牌。

分派器查询实际 `product_family_invitations` 和 `product_member_invitations` 记录，不接收或信任客户端的角色、类型或组织选择。两表均有同一标识时409并停止；没有记录时404。机构分支继续调用原 `MemberInvitationAcceptor`、`MemberInvitationAcceptanceReads`，请求及响应字段保持原状。

家庭响应为 `ApiReply[FamilyInvitationAccepted]`；`meta.operationId` 是本次原操作或别名操作，`meta.revision` 是接受时的邀请版本，`meta.serverTime` 在事务提交完成后读取。没有分页。

| 家庭回执字段 | 类型与含义 |
| --- | --- |
| `invitationId` | 实际邀请标识 |
| `targetType` | 固定 `family` |
| `targetId`、`familyId` | 接受邀请所绑定的实际家庭标识，二者相同 |
| `childId` | 实际邀请绑定的儿童标识 |
| `relationshipId` | 本次新建的唯一共同监护关联标识 |
| `acceptedBy` | 实际接受账号标识 |
| `status` | 固定 `accepted`，表示原接受事实 |
| `acceptedAt` | 实际接受事务的时间 |
| `invitationRevision`、`relationshipRevision` | 接受事务形成的邀请及关系版本，初次分别为原邀请版本加一、1 |
| `operationId` | 原提交或新键恢复对应的操作标识 |
| `policyVersion`、`policyDigest` | 原邀请及受信政策精确匹配的版本与完整内容摘要 |
| `scopes` | 本次获准动作上限，不表示各业务服务已经单独授权 |
| `createdAt`、`updatedAt`、`createdBy` | 接受事实的时间与实际接受操作者；不改写原邀请的创建者 |
| `dataOrigin` | `synthetic` 或 `real`，始终与原邀请、儿童及证据一致 |

首次成功后可通过已有 `/me` 和儿童档案入口取得真实新关联；接受前不返回儿童姓名或未匹配对象资料。没有增加公开预览，以免尚未完成身份匹配时泄露儿童信息。完整私有证据、身份主体、联系人、准备回执、核验引用、证明引用、令牌摘要和密钥均不进入上述公开响应。

## 受信验证与提交

接受服务复用 `FamilyInvitationEvidence`、`FamilyInvitationAuthority`、`InvitationKeys`、`owner_scope` 及已有身份存储。先以当前会话重验接受人，恒定时间比较令牌安全摘要，核对原准备回执认证值及实际接收身份渠道和主体的摘要。受限儿童账号、错误接收人、停用会话、关闭合成来源或本机身份冒充正式身份均拒绝。

发起事实从数据库中当前儿童、所属家庭及已验证主监护关联重新构造，包含关联标识和版本；不依据角色名称、创建者字段或客户端缓存推断监护资格。只读这个上下文不会重新初始化身份存储，不在已持有写事务时请求外部服务。

提交前要求当前受信政策的版本与完整摘要和原邀请完全一致，原角色规则必须明确包含 `child.read`，并且整组动作与原邀请范围相同。现有儿童档案会识别已验证共同监护关联，因此缺少这项明确许可时403，不靠 `co_guardian` 名称额外开放档案。角色规则禁止原音和通配权限；其他动作仅保留为上限，后续业务服务仍独立验权。

调用既有 `families/verify` 受信操作，要求身份匹配及监护关系验证同时通过，并精确绑定邀请、家庭、儿童、原主监护事实、接受者渠道和主体、原收件准备、政策版本及摘要、期限和来源。正式政策及证明必须非暂定、有实际批准且未来有效；缺配置503失败关闭。该操作仍是接入草约，不代表已接通真实验证渠道。

外部验证完成后再次读取受信政策，然后在 `BEGIN IMMEDIATE` 中重验会话、接收主体、原邀请和完整准备、主监护关联、家庭归属、儿童状态、资料来源、政策和证明时效。实际写入前再次读取时钟，避免等待或校验期间的到期。任何已有的同人同儿童关系，包括待验证、已验证、已撤销或归档关系，都阻止另一个邀请创建或恢复关系。

单事务依次建立已验证 `co_guardian` 关联和不可变动作上限，登记证明摘要的唯一消费，按版本将邀请标记为接受，再补入实际 `guardian` 角色，写入两条真实审计、两条事务性事件及幂等回执。任一步失败全部回滚，包含角色和证明消费。创建者是实际接受人；原邀请创建者保持不变。没有新增机构成员、可选用途同意、原音授权或自动消息发送。

`expiresAt` 沿用原邀请的限时接受窗口；不凭此字段发明既有监护关系模型没有的自动失效或最高管理权限。正式共同监护权限及争议规则仍需另行批准。

## 持久事实与恢复

新增的私有表均由接受模块初始化，不替换创建、机构邀请或关系撤销存储：

| 表 | 用途 |
| --- | --- |
| `product_family_invitation_acceptances` | 每邀请唯一的接受事实、每关联唯一的消费结果及全家庭接受范围内唯一的证明摘要；保存已绑定的认证证据和最初回执 |
| `product_family_relationship_permissions` | 每关联及邀请唯一的强类型 `RelationshipPermissionLimit`，保留确切动作上限和政策事实 |
| `product_family_acceptance_operations` | 按真实接受人及提交键绑定请求摘要、邀请、操作和回执；支持原操作与新键别名读取 |

三个表通过禁止更新、删除的触发器保留历史。只保存证明引用的安全摘要，不保存原始证明引用、原始令牌或联系人。关系中的核验引用及私有证据不会返回页面或事件载荷。

同键同内容返回该操作原回执；同键异内容或用于另一邀请返回409。同一实际接收人对同一已接受邀请使用新键时，只新增绑定原关系的别名回执，不再次验证或消费证明、不新建关系、不追加权限、审计或事件。并发完成时同样恢复同一关系。外部验证失败但另一同人请求已经成功时，可依据实际持久接受事实恢复。

已撤销或归档关系的重复接受返回409，不静默恢复，也不新增别名。本人仍可读取原接受回执；回执的版本、状态和范围是原历史事实，不表示当前资格。界面恢复后必须另外读取当前儿童或关系状态。其他人、其他邀请、非接受操作、重复 `invitationId` 查询参数和关闭合成来源均不能读取原操作。

待接受邀请到期返回410；撤销或提交期间变化返回409或相应的当前身份、对象拒绝。错误说明不回显私有证据。原机构恢复规则保持不变，包括读取原机构接受历史及成员停用后不恢复成员。

## 文件与调用接口

新源码位于 `src/shenban/product/families/invitation_acceptance/`：

- `models.py`：`FamilyInvitationAccepted`、`RelationshipPermissionLimit`、事件及内部提交快照。
- `schema.py`：接受事实、动作上限、原操作与不可变约束。
- `guards.py`：接收主体、准备认证、期限、实时主监护事实、政策及已有关系边界。
- `service.py`：`FamilyInvitationAcceptor(access).accept(session, invitation_id, body, key, request_id)`。
- `commit.py`：验证后的事务重验、唯一关系、证明消费及提交。
- `events.py`：`family_invitation.accepted`、`guardian_relationship.verified` 审计及事件。
- `receipts.py`：原事实校验、同键恢复及新键别名。
- `reads.py`：`FamilyInvitationAcceptanceReads(access).operation(session, invitation_id, operation_id)`。

公共 `src/shenban/product/invitations/dispatch.py` 导出 `invitation_kind`、`accept_invitation`、`read_acceptance_operation`。现有 `organizations/invitations/routes.py` 只修改共享接受及原接受操作两个处理器和必要导入；父入口已经挂载这两个处理器，无需改动 `app.py`。

专用测试位于 `tests/product/families/acceptance/`，文件为 `support.py`、`test_accept.py`、`test_recovery.py`、`test_boundaries.py`、`test_revalidation.py`、`test_dispatch.py`、`test_consumption.py`。

## 作者定向验证

初始红灯通过真实入口复现：家庭邀请进入机构接受分支，实际404，独立预期200，1项失败。事务及数据库分派实现后转绿。

最终同次运行的家庭22项定向用例全部通过，覆盖实际关系、角色及儿童访问、`child.read` 缺失、无额外同意或授权、并发与新应用恢复、原键与新键、历史绑定、撤销后不恢复、另一邀请不扩权、错误接收人及令牌、CSRF、受限儿童与来源关闭、精确到期、撤销、政策版本及同版本内容变化、证明错配及到期、原准备篡改、身份与关系双重证据、验证期间主监护变化、真实公开撤回、政策扩大及退出、审计失败回滚、真实两类记录标识冲突和跨儿童证明一次性消费。

机构接受及原操作恢复使用既有 `test_invitation_acceptance`、`test_acceptance_recovery`，15项定向回归通过，未改动这些测试或机构业务。所有用例都是作者自测，不是独立验收；没有启动浏览器或真实服务。

复现家庭用例：

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync -m unittest \
  tests.product.families.acceptance.test_accept \
  tests.product.families.acceptance.test_recovery \
  tests.product.families.acceptance.test_boundaries \
  tests.product.families.acceptance.test_revalidation \
  tests.product.families.acceptance.test_dispatch \
  tests.product.families.acceptance.test_consumption -v
```

复现机构回归：

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync -m unittest \
  tests.product.organizations.test_invitation_acceptance \
  tests.product.organizations.test_acceptance_recovery -v
```

静态检查覆盖本次新模块、共享分派文件、现有两个处理器所在文件及本次专用测试，共17个程序文件，项目Ruff检查、格式检查及严格mypy均通过。mypy使用 `MYPYPATH=src`、`--explicit-package-bases --follow-imports=silent`，正确识别现有命名空间包并不修改依赖文件。新增程序文件最高223行、单行不超过120列；新增目录不超过15项，无代码注释、说明性文档字符串或 `Any`。CodeGraph增量同步完成，未运行全套。

未完成项属于后续完整页面联动、真实身份与监护渠道、正式共同监护政策及父任务总体验证。本次没有修改创建、撤销、其他处理器或应用入口，没有清理其他路径、操作Git、启停服务或启动独立验收Agent。
