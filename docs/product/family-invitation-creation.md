# 家庭邀请创建与读取

日期：2026-12-01。对应06号、[实施契约](family-invitation-contract.md)及已提交的[受信边界](family-invitation-authority.md)。本次实现创建、上下文、当前单条、分页列表和原创建操作读取；接受与撤销事务由下一目的接续，不以本次交付关闭06号。

## 精确写集

| 文件                                                    | 职责                                                         |
| ------------------------------------------------------- | ------------------------------------------------------------ |
| `src/shenban/product/families/invitations/resources.py` | 创建请求、脱敏公开视图、分页及原回执模型                     |
| `src/shenban/product/families/invitations/schema.py`    | 私有邀请、政策和操作表，创建者事实、不可变约束、审计及Outbox |
| `src/shenban/product/families/invitations/ownership.py` | 通过当前会话与数据库重建主监护、儿童和家庭绑定               |
| `src/shenban/product/families/invitations/create.py`    | 完整请求幂等、政策确认、收件准备、事务内重验及真实持久创建   |
| `src/shenban/product/families/invitations/reads.py`     | 脱敏上下文、当前状态、分页及不可变原回执读取                 |
| `src/shenban/product/families/invitations/routes.py`    | `mount_family_invitations(router, access)` 与五条路由        |
| `tests/product/families/creation_support.py`            | 真实应用、会话、临时SQLite及可辨识的受控HTTP边界             |
| `tests/product/families/test_creation.py`               | 创建、创建者事实、完整幂等、重复对象、政策不可变和响应时间   |
| `tests/product/families/test_creation_reads.py`         | 上下文权限、缺配置、当前与历史、分页和跨对象读取             |
| `tests/product/families/test_creation_races.py`         | 政策变化、并发、准备期间失权和Outbox失败回滚                 |
| `tests/product/families/test_creation_schema.py`        | 旧格式创建事实迁移及缺证据时失败关闭                         |
| `docs/product/family-invitation-creation.md`            | 本交接说明                                                   |

`app.py` 已由父 Agent 挂载；本轮没有写入应用入口、受信边界旧模块、成员/关系模块或机构共享接受处理器，没有操作Git、启停服务、启动浏览器或清理其他文件。

## 最终公开契约

所有路径均位于 `/api/v1`。除创建外，路径中的儿童标识和邀请/操作标识为UUID。响应沿用 `ApiReply`，敏感读取使用 `no-store`。

| 方法与路径                                                           | 数据模型与行为                                                                 |
| -------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| `POST /family-invitations`                                           | `CreateFamilyInvitation`；201及`CreatedFamilyInvitation`，只产生真实待接受邀请 |
| `GET /children/{childId}/family-invitation-context`                  | `FamilyInvitationContextView`；当前主监护事实、家庭时区、可用性及明确政策规则  |
| `GET /children/{childId}/family-invitations`                         | `FamilyInvitationView[]`；`q/role/status/cursor/limit`分页                     |
| `GET /children/{childId}/family-invitations/{invitationId}`          | 当前`FamilyInvitationView`                                                     |
| `GET /children/{childId}/family-invitation-operations/{operationId}` | `FamilyInvitationOperation`，其中`result`为原创建事实                          |

这些补充读取路径服务于API-10及未知结果恢复，不计作额外完成的目标接口组。

创建请求的全部必需字段为：

| 字段             | 类型与含义                                     |
| ---------------- | ---------------------------------------------- |
| `childId`        | UUID；当前已核对儿童                           |
| `inviteeContact` | 收件联系输入，仅用于受信准备，不持久化明文     |
| `name`           | 1至30字符称呼；不是实名或身份匹配证据          |
| `role`           | 当前仅接受政策明确支持的`co_guardian`          |
| `expiresAt`      | 带明确时区的未来截止时刻，受实际政策期限约束   |
| `policyVersion`  | 用户核对的确切政策版本，必需                   |
| `policyDigest`   | 用户核对的完整政策摘要，必需，64位小写十六进制 |

`Idempotency-Key`和既有会话/CSRF写保护同样必需。文本按既有规则规范化，控制字符、空称呼、不支持的角色、未知字段和不符合政策的期限拒绝。请求不能提供或覆盖`createdBy`。

公开context在`available=true`时返回`policyVersion/policyDigest/validUntil/provisional/rules`；不可用时对应政策值为空、规则为空，并给出中文原因。摘要由既有`policy_digest`对完整政策内容计算，不能只对动作列表计算，也不能由客户端自行截取字段替代。

`FamilyInvitationView`包含`invitationId/childId/familyId/inviterId/name/role/scopes/expiresAt/status/effectiveStatus/revision/policyVersion/policyDigest/acceptedBy/relationshipId/createdAt/updatedAt/createdBy/dataOrigin`。创建响应继承这些字段，另有可为空的`acceptancePath`及真实的`deliveryStatus=not_sent`。原操作`result`同样包含`createdBy`与`policyDigest`。

`createdBy`独立取自提交事务中重新核验的实际创建操作者，写入专用数据库列及持久原回执，并禁止改写；它不是前端对`inviterId`的猜测。后续状态变化不会改变原创建事实。

公开模型不返回身份主体、联系人、内部收件引用、核验引用、完整准备回执、令牌摘要或密钥。context只将503转换为明确不可用，401/403/404继续按实际身份和所有权拒绝，不转为成功空态。

## 政策确认与事务顺序

创建必须同时绑定用户确认的版本和完整摘要。读取当前受信context后，版本或摘要任一不一致即409，不调用后续持久创建。即使版本相同，只要整组动作、批准元数据或其他政策内容变化，摘要变化也会拒绝。

流程为：

1. 校验写会话和提交键。在读取事务中调用既有`require_owner`，重新验证会话、活动儿童、所有家庭、当前已验证主监护关联、关联版本及资料来源；从实际家庭表补齐家庭和时区。
2. 对规范化的完整创建内容计算带密钥摘要。幂等键按操作者及创建路由作用域保存，`childId`和政策确认均在请求内容内；同键改称呼、期限、联系人、儿童、政策版本或摘要均409。
3. 若已有同键原操作，返回同一创建事实；不再准备收件人或重复写入。
4. 新创建读取受信context，精确比较用户版本和摘要，再调用已提交的`FamilyInvitationAuthority.prepare`。预留的邀请ID和版本进入完整认证准备回执。
5. 外部准备完成后再读取受信context并比较确认值。政策在准备期间变化也会409。
6. 进入`BEGIN IMMEDIATE`写事务后，再次从当前会话与数据库重建主监护和家庭事实，重查同键操作，核对关联/来源/身份验证时间/家庭时区没有变化。
7. 再次验证政策约束、用户确认值及准备回执中的确切版本、摘要、对象和期限，随后同事务保存不可变政策快照、邀请、审计、Outbox及原操作回执。
8. 事务返回后填写本次响应的`serverTime`，不改业务`updatedAt`来满足时间顺序。

外部准备在写事务外执行；复用已有身份存储实例，没有在持有写锁时重建`IdentityStore`。验证期间主监护关联撤销或版本变化不会形成邀请。

角色隐式采用政策中对应整组动作，因此提交的政策确认不可省略或自动换成服务端新版本。邀请仅保存明确政策描述，不建立监护关系、不产生原音授权，也不创建可选用途同意。

## 私有存储、幂等与事件

邀请私有表保存安全令牌摘要、完整`PreparedFamilyInvitee`认证回执及必要的创建事实；不保存明文联系人、令牌或完整创建请求JSON。接收人唯一约束使用受信规范身份摘要，绑定儿童及家庭，不能用称呼判断同一个人。

同一儿童、同一规范接收人的有效待接受邀请只能有一条。遇到既有已过期的待接受记录时，新的创建事务先记录过期状态与对应审计/事件，再创建新邀请。并发同键只提交一次；并发不同键邀请同一人只有一条成功。

政策以家庭、儿童和版本固定。相同版本不同内容即409，不能覆盖旧快照；原操作快照禁止更新和删除。邀请的对象、来源、角色、期限、准备回执、令牌摘要、创建时间和创建者事实均不可变。

创建与过期审计使用本次实际操作者及请求标识，差异仅保留字段名和版本。Outbox只追加内部事件，不表示消息已经发送；任一写入失败，邀请、政策、审计、事件及原操作共同回滚。

对于本轮迭代中已存在、缺少`created_by`列的旧格式表，仅从唯一的不可变创建操作`actor_id`回填创建者，绝不从`inviterId`或显示名推断；缺少唯一证据时503。旧原回执缺少新增公开字段时，读取适配只补入已持久化的创建操作者事实和原政策摘要，不改原版本、状态或时间。

## 当前状态、原回执及分享链接

原操作读取保留创建时事实；当前单条/列表会投影真实过期状态。关联绑定已变化、准备租期已过或记录版本与原准备不一致时，待接受记录的`effectiveStatus`为`blocked`，不能当作可接受。

原键重试的201表示原创建已完成，不保证现在仍有效。调用方恢复后必须再读当前邀请；不能只凭原回执的`invited`显示当前可继续。

创建返回的分享路径是固定同源相对路径：`/invitations/accept#invitationId=...&token=...`。令牌只在fragment中，不能出现在查询参数或普通日志；数据库及原操作JSON不保存该明文路径。当前记录已过期、受阻或令牌摘要不匹配时不再返回分享路径。

此路径只供用户手动分享。本轮未接家庭接受事务，不修改机构接受分支；复制或访问路径不产生关系或权限，`not_sent`不会被伪装为已送达。

## 分页与读取权限

列表默认20项、最大100项，按`createdAt`与邀请ID降序稳定排序。游标使用现有邀请密钥认证，绑定当前操作者身份、儿童、主监护关联及版本、资料来源和规范筛选条件；公开游标载荷只含排序位置，不包含身份主体。

每页、单条及原操作读取均重新验证当前会话和主监护所有权，不能跨账号或儿童复用。原操作还须与当前真实资源和来源匹配。读取不执行关系提交，也不会通过只读查询伪造过期写入、发送或接受结果。

## 实际验证

测试使用父 Agent 已挂载的真实`create_app`、实际Cookie会话、临时SQLite和真实建档。仅在`GatewayTransport`的`build_opener`网络边界提供可辨识受控HTTPS回执；请求序列化、传输解析、身份读取、事务服务、公开路由和持久后果均未替换。数据明确为合成资料，不作为真实监护资格或正式渠道验证。

实际red包括：挂载后POST仍503而非201；创建响应缺少`createdBy`；用户读取政策A后，同版本政策B扩大动作仍错误返回201。补齐事务与确认校验后转绿。

最终23项定向用例通过，包含21项创建/读取/并发应用入口回归及2项基于真实创建事实的旧格式校验。覆盖真实持久邀请、没有新增关系或原音权限、脱敏、创建者与原回执、完整请求幂等、同人重复、稳定游标及逐页失权、政策同版本变化、准备期间变化、并发、事务故障回滚及提交后响应时间。没有运行全套或父 Agent 的成员/关系测试。

Ruff、格式及严格mypy仅检查本写集11个程序文件，所有程序文件小于450行、代码不超过120列，没有新增代码注释或`Any`。

复现：

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync \
  -m unittest tests.product.families.test_creation \
  tests.product.families.test_creation_reads tests.product.families.test_creation_races \
  tests.product.families.test_creation_schema -v
```

本轮范围内无待实现项。家庭接受/撤销、一次性消费和关系建立、共享接受分支分派、真实发送及正式政策批准仍由后续目的接续，本次不声称这些能力已完成。
