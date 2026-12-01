# 撤销尚未接受的家庭邀请及原操作恢复

本切片对应06号、H09及完整执行规格，只撤销尚未接受且未到期的已有家庭邀请，并提供原操作事实读取。它不建立、撤销或转移任何监护关系，不授予数据范围，不发送通知，也不代替正式共同监护政策或真实身份验证。

## 路由挂载与公共契约

从`shenban.product.families.invitation_revocations`导入`mount_family_invitation_revocations(router: APIRouter, access: ProductAccess) -> None`。本实现者没有修改`app.py`；父智能体统一完成主应用挂载，所有应用测试直接使用实际`create_app`，没有另行追加测试路由。

| 路径 | 输入与返回 |
| --- | --- |
| `POST /api/v1/children/{child_id}/family-invitations/{invitation_id}/revoke` | JSON为`reason`、`expectedRevision`；必填唯一`Idempotency-Key` UUID；返回`ApiReply[FamilyInvitationView]` |
| `GET /api/v1/children/{child_id}/family-invitation-revocation-operations/{operation_id}` | 当前主监护会话；返回`ApiReply[FamilyInvitationRevocationOperation]` |

`reason`必须是非空字符串，去除首尾空白并规范为NFC后为1至2000字；`expectedRevision`为至少1的严格整数，不接受布尔值。路径和幂等标识使用UUID。POST同样执行现有来源与CSRF核验。

原操作对象只含`operationId`、`childId`、`status="completed"`和`result`。`result`为原撤回提交后的邀请事实，使用L的完整`FamilyInvitationView`，保留真实`createdBy`、`createdAt`和`policyDigest`。原因、令牌、收件身份及前后私有历史不会出现在公开回执中。

成功与错误均禁止缓存。POST在事务完成后生成最终`meta.serverTime`，`meta.operationId`为原幂等UUID，`meta.revision`为提交后修订。GET每次有新的请求标识和服务器时间，但返回的邀请状态与更新时间仍为原撤回事实，不冒充最新业务事务。

## 当前资格及隔离

每次新撤回、原键重试和GET原操作都重新调用现有`require_family_owner`，核对真实当前会话、数据库家庭主监护字段以及当前有效的`primary`关系。随后按孩子、家庭、邀请人和资料来源绑定目标邀请，复用`read_record`及`require_record_owner`。

不从`createdBy`或全局角色标签推断管理权。原创建者失去当前主监护资格后不能再撤回或读取原操作；其他账号、孩子、家庭及资料来源也不能借操作UUID跨范围读取。关闭合成资料模式仍按现有主监护核验规则隐藏合成资料。

撤回不查询必要服务同意，不重新请求家庭政策、不准备收件人，也不生成邀请令牌。因此必要服务已撤回、政策网关暂不可用或签名密钥暂不可用，不阻断仍有效主监护人的安全撤回。

## 状态、版本与幂等

只允许`invited`且`expiresAt > 当前服务端时间`转为`revoked`。目标邀请的修订提升一次，`updatedAt`取实际提交时刻；其他不可变字段保持原值。已经过期返回410；已经接受或已经撤回的新键请求返回409；可撤回状态的版本不符返回409及`REVISION_CONFLICT`与当前修订。

幂等标识按操作者隔离。同键换孩子、邀请、规范化原因或预期修订返回409及`IDEMPOTENCY_MISMATCH`。相同键和相同内容先重验当前主监护，再返回原事实，不增加修订、审计或事件。已撤回邀请在原期限之后仍可查询、重放原撤回事实，历史回执不会恢复邀请资格。

GET原操作不要求客户端提供原因或旧请求正文。没有本人当前范围内的原操作返回404，不以404证明原请求已经取消。

撤回后，现有创建请求的旧回执仍可保留历史创建事实，但不能再次生成`acceptancePath`；独立读取当前邀请会显示`revoked`。本切片不清除或重写L的不可变令牌摘要。完整接受分支仍待统一接入，本轮没有调用尚未完成的接受接口，也没有把不支持的接受请求404当作“真实拒绝旧令牌”的通过证据。

## 同一事务及私有历史

新表为本模块的`product_family_invitation_revocations`，不修改L的生产模式。它按操作者和操作UUID唯一，并限制每份邀请只产生一项撤回事实；UPDATE和DELETE由不可变触发器拒绝。

同一`BEGIN IMMEDIATE`事务完成以下事实：核对当前主监护及目标、查幂等记录、按状态／期限／修订比较并更新唯一目标邀请、保存私有原因及完整前后事实、保存原操作回执、追加审计和事务待发事件。任何一步失败均回滚。

目标表只更新允许变化的`status`、`revision`和`updated_at`；不修改收件人、角色、范围、期限、创建者、政策版本／摘要或令牌。不会更新`guardian_children`、儿童归属或对象授权。

审计动作及Outbox事件类型为`family_invitation.revoked`。审计只记录`status`字段名、提交后修订、操作者、孩子、目标和实际请求标识；Outbox复用L的最小`FamilyInvitationEvent`。私有原因不写入通用审计或待发事件，也不把事件入队声称为消息已投递。

原事实读取核对前后不可变内容、孩子／家庭／邀请人／来源、预期与提交后修订、更新时间、载荷绑定及当前仍撤回的目标。损坏或不一致事实返回503，不伪造空历史或成功回执。

## 文件与实现者自测

实现目录包含`models.py`、`schema.py`、`store.py`、`service.py`、`routes.py`及`__init__.py`。测试为`tests/product/families/test_invitation_revocations.py`及新辅助文件`invitation_revocation_support.py`，没有改写L的文件、已有测试辅助或主应用文件。

测试使用真实主应用、SQLite和Cookie。邀请经真实创建接口生成；政策和收件准备只在明确的网关网络边界使用受控结构化回执，业务提交、版本、幂等及状态结果均来自实际事务，没有手写假的业务成功。

覆盖：

- 正常撤回的真实终态、时间、创建者、政策摘要及原操作读取。
- 同键重试、期限之后的历史恢复、不同键终态拒绝，以及不改变关系或对象授权。
- 旧创建回执不能重新发放可用邀请路径。
- 过期、版本冲突、同键换原因／修订／邀请／孩子，以及另一邀请保持原状态。
- 必要服务撤回、网关错误及签名密钥缺失仍能撤回。
- 四路同键并发只产生一个版本、回执、审计和Outbox事件。
- 临时数据库的Outbox故障导致全部回滚，原标识可重试。
- 原因和前后事实的私有持久记录、不可变保护及通用事件不含原因。
- 跨账号拒绝、原创建者当前失权后拒绝恢复。
- UUID、CSRF、原因和严格修订校验不产生撤回副作用。

红灯日志为`logs/family-invitation-revocation-red.log`，记录实际主应用初始撤回路由404；绿灯为`logs/family-invitation-revocation-green.log`。

11项真实应用定向用例通过；最后仅修正测试变量的类型命名后，输入拒绝用例再次通过。Ruff、8个相关文件的严格mypy及格式检查通过。实现目录6个源文件，最大受检文件289行，最长120列，无代码注释、说明性文档字符串或`Any`。

命令：

```sh
uv run --no-cache --offline --frozen --no-sync -m unittest tests.product.families.test_invitation_revocations -v
uv run --no-cache --offline --frozen --no-sync ruff check src/shenban/product/families/invitation_revocations tests/product/families/test_invitation_revocations.py tests/product/families/invitation_revocation_support.py
uv run --no-cache --offline --frozen --no-sync ruff format --check src/shenban/product/families/invitation_revocations tests/product/families/test_invitation_revocations.py tests/product/families/invitation_revocation_support.py
MYPYPATH=src uv run --no-cache --offline --frozen --no-sync mypy --strict --explicit-package-bases src/shenban/product/families/invitation_revocations tests/product/families/test_invitation_revocations.py tests/product/families/invitation_revocation_support.py
```

mypy显式使用项目的包基目录，避免既有测试命名空间的重复模块解析；没有修改全局配置或其他包入口。真实接受后拒绝撤回、接受与撤回并发、正式渠道、监护政策及H09浏览器联动仍待相应实现后验证。本轮未运行全项目测试，未操作Git、服务、浏览器或独立验收智能体，不据此关闭06号或全量目标。
