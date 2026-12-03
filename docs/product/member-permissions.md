# 机构成员权限修改

本切片实现57号议题中的API-93及两项恢复读取。来源为 `.scratch/all-end-integration/issues/57-members.md`、对应执行规格、整合需求第03、05、08、09章及M08。邀请创建、接受、清单和主动撤销继续使用现有实现；本切片不关闭57号议题，也不作独立验收结论。

## 接口

| 方法与路径 | 请求 | 返回 |
| --- | --- | --- |
| `PATCH /api/v1/ops/members/{membershipId}` | 必须明确提供唯一 `X-Organization-ID`、`Idempotency-Key` 及会话防伪标头 `X-CSRF-Token`；请求体包含 `expectedRevision` 和至少一个修改字段 | 200，`data` 为与成员清单相同的真实 `MemberView`；`meta.revision` 和 `meta.operationId` 指向本次已提交结果 |
| `GET /api/v1/ops/members/{membershipId}` | 唯一 `X-Organization-ID` | 当前成员投影；重新检查当前 `members.read`、机构、资源和期限 |
| `GET /api/v1/member-operations/{operationId}?orgId=...` | 唯一 `orgId`，当前有效账号会话及原机构的 `members.read` | 原操作者在原机构提交的 `status=completed` 回执，`result` 为提交时完整成员快照 |

成员响应保留 `displayName`、`createdAt`、`updatedAt`、`createdBy`、账号与机构标识、角色、资源、动作、状态、有效期及版本。姓名来自真实账号，创建信息来自原成员记录。请求不能修改这些账号、对象和来源字段。

修改白名单为 `role`、`resourceIds`、`actions`、`expiresAt`、`status`、`expectedRevision`。`expectedRevision` 只接受严格正整数，拒绝布尔、浮点数和数字字符串。时间必须带时区并转换为UTC；资源标识和动作集合去重、排序，动作不接受通配符。显式空值、空修改、未知字段和非约定字段名返回422。空资源或动作集合表示真实删除范围。状态只接受 `active`、`suspended`；`invited`、`expired` 由生命周期产生。提供 `If-Match` 时须与请求版本一致。

## 政策及资格

操作者由当前服务端会话确定。机构选择列表及管理请求都核对管理员的账号来源与原成员启用凭据。每次写入均在事务内重新验证会话、账号、成员动作与资源、机构状态及来源、目标成员和启用来源。原启用依据缺失、失配或无法解析时，该成员资格不可用于机构管理。

新授权、角色变化和恢复使用现有 `MemberInvitationAuthority.context`、`authorize` 及不可变政策版本。网关查询在写事务之外完成；提交时重新检查操作者、目标、身份和机构来源，并按同一政策再次验证完整结果。外部查询期间目标或操作者变化时，旧准备结果不能覆盖新状态。

当前本机虚构政策只允许本机构资源。管理员可授予 `members.read`、`members.invite`、`members.update`、`audit.read` 四项动作，其他角色默认动作集合为空。正式授予矩阵、资源继承、最长有效期及接替规则仍缺少用户审核文件；本实现没有添加数值上限或批准正式政策。管理员身份不授予儿童原音权限。

同角色且资源、动作均未增加、期限未延长的实际缩权，以及保持原配置的停用，可以在本机事务中立即提交，不依赖网关或邀请签名密钥。恢复和任何字段扩张都不能使用此通道；将停用或删动作与其他字段扩张混合提交，也必须经过完整政策验证。自身修改只允许能证明没有增加角色、资源、动作或期限的范围缩减及停用；未定义角色高低关系，因此不把自身换角色自动认作缩权。

只有已验证启用、尚未到期的有效或停用成员才能修改。`activated_at`、`activation_kind`、`activation_ref` 必须有可核验来源：初始管理员对应实际初始化回执；普通成员对应已接受邀请及消费后的身份验证证据，证据绑定同一账号身份、机构和成员。已经接受的验证凭据到期不撤销既有成员，但其接受当时必须在验证有效期内。待接受记录及缺少来源的存量停用记录不能直接恢复；到期成员也不能通过延长期限或设置状态重新启用。

## 最后管理员与停用

最后管理员保护在同一个 `BEGIN IMMEDIATE` 事务中检查实际结果。计数条件同时包括同机构、账号有效、成员有效、`expiresAt > 当前时刻`、角色为 `admin`、资源包含本机构标识、动作包含 `members.update`。角色变化、删除动作、删除资源和停用均检查这一条件；失败则整个事务回滚。这是当前本机工程保护，正式接替政策仍等待用户文件。

停用事务撤销目标账号现有的全部 `identity_sessions`，并将未使用的 `identity_credentials` 标记为失效。旧Cookie随后返回401，恢复成员不会复活这些会话或凭据。该账号其他机构的成员记录保持独立；后续新登录读取真实成员记录，仍可使用其他机构当前允许的权限。

每次权限或状态实际变化都会将目标成员曾发出的所有待接受机构邀请改为 `revoked` 并提升邀请版本；其中已经自然过期但数据库仍为 `invited` 的记录也一并失效。恢复成员不会恢复这些邀请。失效与最小审计均在成员事务内完成。邀请表未初始化时返回503，不能跳过失效处理后声称成功。

成员权限修订改变时，在同一事务终止原机构与成员绑定的报告导出任务并清除本机附件。停用还会使同一机构下已生成的运营日志导出立即到期并清除本机内容。重新启用后，旧下载入口仍失效。处置范围为本机保存的导出，已下载副本按批准的处置策略管理。

## 版本、恢复及历史

成员更新使用版本比较后交换（Compare-and-Swap, CAS），所有副作用与回执同事务提交。相同操作者、机构和幂等键只能提交同一目标及同一规范化请求；同键异载荷或异成员返回409。并发重试只形成一次成员版本、权限历史和审计。版本冲突返回当前版本。

回执限定原操作者和原机构，同时重验当前原机构的 `members.read`、角色、成员资格、机构资源及期限。相同幂等键重试命中已提交回执时也执行相同读取检查。操作者后来失去原机构读取权限，即使仍有其他机构管理权或重新登录，也不能取得完整快照；自己的提交不构成继续读取其他成员资料的授权。其他管理员同样不能读取该操作者的私有操作回执。自身停用后通过新登录和 `/me` 确认自己的状态。

回执只描述已提交快照，不证明当前权限，不重新执行修改。当前状态必须重新读取成员接口或账号接口；旧快照中的 `active` 不会恢复现已停用的成员。本切片沿用已有机构读取门禁，没有增加失权后仍返回完整成员资料的例外或另一种完成状态响应。

新表 `product_member_mutation_operations` 保存强类型完成回执；`product_member_permission_history` 保存强类型权限前后值、版本、政策版本及请求标识。历史不保存姓名、邀请令牌或身份验证秘密，也不暴露通用历史读取接口。数据库沿用现有私有文件权限。通用审计复用既有 `AuditDiff` 及邀请存储的审计入口，仅包含变化字段、版本和必要对象标识。

初始化复用应用已建立的 `IdentityStore`、机构及审计结构，只创建本切片两张表和历史不可更新触发器，不复制身份或邀请表定义。

## 验证

`frontend/src/member-mutations/index.ts`提供机构分页、全机构汇总、当前成员、权限修改和私有操作恢复五个调用，严格校验机构、成员、版本、操作标识、提交字段及时间。客户端保留明确失败与结果未知的区别，不缓存失权后的成员资料。`logs/member-mutations-client-live-green.log`记录真实运行服务上的五个调用、同键及操作恢复、旧版本409、停用后有效成员减少和重新启用；实际成员版本推进至5。首次联调发现的时间契约缺陷记录在 `logs/member-mutations-client-live-red.log`，对应后端已单独修复。该验证没有替换响应，结束退出本次会话并清理已消费凭证；不代表正式机构政策或M08页面已验收。

实际TypeScript客户端联调发现更新虽已提交，响应的 `serverTime` 却在提交前生成，早于成员 `updatedAt`，完整契约校验因此正确拒绝确认成功。推进时钟的真实应用测试复现同一问题（`logs/member-response-time-red.log`），接口现于服务完成后写入响应时刻，保留原请求标识及审计关联；回归见 `logs/member-response-time-green.log`。没有为通过联调放宽客户端时间一致性校验。

当前Agent复查发现，最后管理员保护原先只统计状态、期限、账号和动作，未重新核对接替者的启用依据。受控损坏第二管理员的接受引用后，停用首位管理员曾错误返回200；记录见 `logs/member-administrator-activation-red.log`。现按同事务的实际成员和启用来源逐一核验候选者，损坏或不匹配的来源不能充当接替者。修复用例、动作/资源不足和合法双管理员自停用三项通过，见 `logs/member-administrator-activation-green.log`。

测试边界为真实应用公开接口，使用临时SQLite和真实Cookie会话。第二位管理员通过实际创建邀请、本机身份匹配证据和API-11接受形成。身份替换、缺少启用来源、存储缺失和提交故障使用明确标记的受控故障或存量资料，不把直接构造有效成员当作接口证据。

首次红灯为API-93尚不存在，记录在 `logs/member-mutations-red.log`。身份替换用例曾发现接受证据缺少对当前目标身份的绑定重验，红灯记录在 `logs/member-mutations-identity-red.log`；随后增加同事务证据绑定校验。

根据补充读取边界，操作恢复及命中回执的重试统一要求当前原机构成员读取权。另一目标快照在失权后曾返回200的红灯记录于 `logs/member-mutations-read-boundary-red.log`；收紧后的接口拒绝和新登录行为另有针对性验证。

最终19个接口测试分批运行并通过；自身停用用例在补充读取边界后另行重验，因此下表共20次测试执行。此前一次长批次在结束前收到终止信号，其未完成记录不作为整批通过证据。有效完成日志如下。

| 日志 | 完成测试数 | 主要行为 |
| --- | --- | --- |
| `logs/member-mutations-policy.log` | 6 | 资格来源和当前身份绑定、角色及动作政策、严格字段和版本、到期与未接受拒绝、最后管理员保护 |
| `logs/member-mutations-transaction.log` | 4 | 混合扩权不能绕过政策、旧Cookie和凭据失效、其他机构隔离、邀请失效、完整回滚及缺表拒绝 |
| `logs/member-mutations-isolation.log` | 5 | 停用账号不计入管理员、不同键竞争、跨机构与无成员账号拒绝、过期邀请失效；其中自身停用恢复读取的旧预期已由下一项重验替代 |
| `logs/member-mutations-self-suspension.log` | 1 | 自停用后旧Cookie为401，新登录的历史恢复为404，`/me` 返回自身真实停用状态 |
| `logs/member-mutations-read-boundary-green.log` | 4 | 原操作者失去原机构读取权后拒绝完整快照及缓存重试、新登录不能绕过、有权时跨应用恢复、并发同键只提交一次 |

六个实现文件、应用注册及新增测试共八个文件通过Ruff检查、120列限制、格式检查及mypy严格检查。记录分别为 `logs/member-mutations-ruff.log`、`logs/member-mutations-format-check.log`、`logs/member-mutations-mypy.log`。

接口测试通过 `uv run --no-sync --offline -m unittest -v <具体用例>` 执行；本次所有实际使用 `TestClient` 的命令均申请并使用沙箱外执行权限，没有在观察超时时另启同一运行。静态检查使用以下命令，缓存位于日志目录，不改依赖或锁文件。

```sh
uv --cache-dir logs/uv-member-mutations run --no-sync --offline ruff check --no-cache \
  src/shenban/product/organizations/mutations src/shenban/product/app.py \
  tests/product/organizations/test_member_mutations.py
uv --cache-dir logs/uv-member-mutations run --no-sync --offline ruff format --no-cache --check \
  src/shenban/product/organizations/mutations src/shenban/product/app.py \
  tests/product/organizations/test_member_mutations.py
uv --cache-dir logs/uv-member-mutations run --no-sync --offline mypy --follow-imports=silent \
  --cache-dir=logs/mypy-member-mutations src/shenban/product/organizations/mutations \
  src/shenban/product/app.py tests/product/organizations/test_member_mutations.py
```

本批资料为虚构机构与账号，没有接入正式外部机构网关。第二管理员的建立和会话、邀请、审计后果均由真实应用接口执行。文件仅说明本切片实现及机械验证；正式机构政策、M08页面、真实身份渠道及独立复核由父任务继续处理。
