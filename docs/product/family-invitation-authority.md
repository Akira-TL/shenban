# 家庭邀请的受信政策、收件准备与接受证据

日期：2026-12-01。对应06号及[家庭邀请实施契约](family-invitation-contract.md)。本次交付供后续事务服务调用的受信边界；关系建立、公开路由、存储、邀请状态迁移和证据一次性消费由父事务服务负责。06号全部要求继续保留，本文件不关闭议题或批准共同监护权限。

## 精确文件范围

| 文件                                                   | 用途                                                                 |
| ------------------------------------------------------ | -------------------------------------------------------------------- |
| `src/shenban/product/families/invitations/models.py`   | 冻结的强类型绑定、政策、准备回执和证据模型                           |
| `src/shenban/product/families/invitations/policy.py`   | 身份及政策约束、期限校验、收件身份准备、隔离摘要和回执认证           |
| `src/shenban/product/families/invitations/evidence.py` | 重新核对政策与接收主体，验证接受证据，返回去除原始证明引用的内部结果 |
| `tests/product/families/authority_support.py`          | 显式受控传输、身份、政策和时钟测试资料                               |
| `tests/product/families/test_invitation_authority.py`  | 政策、发起者、期限、收件准备、角色及传输路径边界测试                 |
| `tests/product/families/test_invitation_evidence.py`   | 接收者、邀请与关系版本、回执认证、证据和时效测试                     |
| `docs/product/family-invitation-authority.md`          | 本交接说明                                                           |

没有修改既有机构邀请、身份存储、应用入口、配置结构或其它路径，没有创建存储实现。

## 父事务调用接口

构造 `FamilyInvitationAuthority(settings, clock=utc_now, *, transport=None)`。默认传输为既有 `GatewayTransport`，使用现有受信监护网关配置；可注入相同传输类型进行受控边界测试，不能由公开请求选择传输实现。

| 方法               | 参数                                                                                                                     | 返回值                                            |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------- |
| `context`          | `identity: IdentityView, owner: FamilyOwnerBinding`                                                                      | `FamilyInvitationContext`                         |
| `validate_context` | `identity, owner, context, now: datetime`                                                                                | 约束不满足时拒绝                                  |
| `authorize`        | `identity, owner, context, assignment: FamilyInvitationAssignment`                                                       | 实际政策中的 `FamilyRoleRule`，只用于后续资格核对 |
| `prepare`          | `identity, owner, context, assignment, invitee_contact: str`；关键字参数 `invitation_id: UUID, invitation_revision: int` | `PreparedFamilyInvitee`                           |

构造 `FamilyInvitationEvidence(settings, clock=utc_now, *, transport=None)`，调用：

```text
verify(
    inviter: IdentityView,
    recipient: IdentityView,
    current: FamilyInvitationBinding,
    prepared: PreparedFamilyInvitee,
    identity_proof_ref: str,
) -> FamilyAcceptanceEvidence
```

`policy_digest(policy)` 返回政策完整序列化内容的 SHA-256 摘要。其余密钥、身份摘要和回执辅助函数用于本边界内部，不替代创建请求的完整幂等约束。

`FamilyOwnerBinding` 必须由父服务在数据库中重新核对后构造，包含真实发起者ID、身份渠道和主体、儿童ID、家庭ID、当前主监护关联ID及版本、`relationshipRole=primary`、`relationshipVerified=true`、资料来源。这里的主监护字段描述现有已核验关系，不是新关系角色；不能从客户端、账号角色、创建者或儿童关联清单直接推定。

本模块不查询数据库，因此不能单靠该模型证明关联仍有效。父服务须核对活动儿童、所属家庭、当前身份会话及主监护关联，再调用受信边界；外部验证结束后进入提交事务时仍须再次读取当前事实。

## 政策与角色约束

当前唯一可描述的新关系角色为既有 `co_guardian`。不存在默认的共同监护动作表；`FamilyRoleRule.actions` 必须由政策明确提供，并受 `FamilyInvitationContext.assignableActions` 限制。规则中不允许 `primary`、通配符或 `audio.read`，不会从邀请创建原音授权、可选用途同意或专业人员权限。

正式资料要求当前有效、非本机合成身份，并有不晚于当前时刻的身份验证时间；受限儿童身份不能使用该边界。发起者还须与绑定中的身份ID、渠道、主体完全一致，并具有真实监护身份。账号角色不能替代当前主监护关系核对。

正式政策必须可用、非暂定，有准确版本、批准引用、已生效的批准时间及未来 `validUntil`；绑定的儿童、家庭、主监护关联及版本、发起主体和来源必须与原查询一致。角色规则必须明确且唯一，动作不超出当前可授予动作，邀请截止须在未来、不晚于政策截止，并满足对应规则的最长时长。

合成资料仅在明确启用 `allow_synthetic_data` 且相关身份均为 `local_research` 时进入合成分支。需要显式的合成政策回执，没有自动生成的合成政策或默认角色权限；暂定合成规则不能用于真实来源。

缺少网关地址、服务凭据或邀请签名密钥时失败关闭；已有缓存上下文也不能绕过当前配置要求。本模块不自行生成密钥文件。已配置密钥交给既有 `InvitationKeys` 校验和使用，保留其资料来源隔离机制。

## 收件准备与内部回执

父服务在准备前为邀请保留ID和版本。`FamilyInvitationAssignment` 只包含政策支持的角色和准确截止时刻；称呼等展示信息由后续创建服务处理，不作为身份匹配依据。

`prepare` 将下列事实放入 `FamilyInvitationBinding`：

- 完整 `FamilyOwnerBinding`。
- 邀请ID、邀请版本、接收联系信息的隔离摘要。
- 角色、准确截止时刻、政策版本和政策完整摘要。

收件联系信息经现有文本规则规范化，只发送到受信准备边界。合成分支仅接受明确的 `local_research:<UUID>`，正式分支拒绝此本机标识。准备回执必须逐项回显原绑定和请求摘要，有有效准备时间及未来截止，且不能超过邀请和政策期限；回复期间过期同样拒绝。

受信服务须返回内部收件引用和规范身份渠道、主体。主体经过家庭、儿童及资料来源隔离的密钥摘要后进入 `PreparedFamilyInvitee`；不会将收件联系字段或接收者原始身份主体带入该准备结果。受信引用应为内部不透明引用，不得作为联系人展示或公开链接。

两类摘要用途不同：`binding.inviteeIdentityHash` 绑定规范化的联系输入；`recipientIdentityHash` 绑定受信服务确认的身份渠道和主体。父服务核对同一接收者时应使用后者，不能仅凭称呼或联系输入判断身份相同。

准备结果还包括 `requestDigest`、内部 `recipientRef`、准备时间和有效期，以及使用 `InvitationKeys.request` 生成的 `receiptDigest`。该认证值覆盖完整准备回执，可拒绝替换收件引用、身份摘要、期限或原绑定。父服务须完整保存 `PreparedFamilyInvitee` 的内部回执，读取时用强类型模型解析；该模型不能直接作为公开列表或响应返回。

此处请求摘要只覆盖受信资格和收件绑定，不替代父创建服务对含称呼等完整请求内容的幂等校验。准备成功不会创建邀请记录、发送消息或建立关系。

## 接受证据

父服务先读取当前待接受邀请，核验一次性令牌、来源、状态和版本，取得当前发起者及主监护事实，构造新的 `FamilyInvitationBinding` 后调用 `verify`。过期或撤销的邀请须在公开事务服务按现有规则处理，不能因旧准备回执尚存而继续接受。

边界先核对当前绑定与原准备回执，校验请求摘要、`receiptDigest`、准备期限及接收者真实身份摘要，再重新读取受信政策。政策版本相同但内容摘要改变，也会拒绝，不能把旧批准复用到新权限内容。

`FamilyAcceptanceBinding` 绑定完整邀请事实、接受者实际账号ID、身份渠道与主体、内部收件引用、身份摘要及准备回执认证值。发给受信服务的 `FamilyAcceptanceQuery` 另带原始 `identityProofRef`，但引用不进入普通日志或最终返回证据。

受信验证必须逐项回显原接受绑定及证明引用，资料来源一致，同时明确身份匹配和家庭监护关系验证通过。仅身份验证通过不能替代关系验证。正式证据还须非暂定，具有已生效批准引用和批准时间，验证时间不早于政策批准时间，且当前仍有效。证据有效期不得超过准备回执、邀请或政策的截止；外部回复期间失效同样拒绝。

返回 `FamilyAcceptanceEvidence` 仅含绑定、证明引用摘要、核验引用、验证时间、有效期及批准元数据，不含原始 `identityProofRef`。身份主体和内部核验引用仍属私有处理资料，不能把内部证据直接暴露给页面或普通日志。

父提交事务必须再次核对会话、儿童/家庭归属、当前主监护关联与版本、邀请状态/版本/期限、政策及证据有效期，再将证据一次性消费、邀请接受、关系建立、审计和事件共同提交。本边界不执行消费、不写关系、不返回关系已经生效的结论。原键恢复及重复接受的幂等处理亦由父事务负责。

## 受信操作草约

以下为已有监护网关命名空间下的接入草约，**不是已经接通或获准的渠道**。没有新增设置或真实渠道配置，正式接入仍需65、66号及对应责任方验证。

| `GatewayTransport.post` 操作 | 请求模型                | 回执模型                       |
| ---------------------------- | ----------------------- | ------------------------------ |
| `families/context`           | `FamilyOwnerBinding`    | `FamilyInvitationContext`      |
| `families/prepare`           | `FamilyPrepareQuery`    | `CanonicalFamilyRecipient`     |
| `families/verify`            | `FamilyAcceptanceQuery` | `FamilyAcceptanceVerification` |

操作名严格使用小写字母和斜线。复用现有传输的 HTTPS、凭据、重定向拒绝、响应大小与内容类型限制及严格模型解析；准备与验证使用 `verify=True` 处理身份拒绝。机构邀请及其公开接受分支保持原样。

错误边界为：503表示配置或受信政策尚未就绪；403表示身份、回执、证明或其时效未通过；422表示收件输入或邀请期限不符合条件；409表示接受前重新读取发现政策版本或内容变化。错误说明不回显联系人、证明引用、密钥或网关内部路径。

## 作者边界测试与结果

23项定向测试通过，Ruff、格式检查及严格 mypy 检查覆盖上述6个程序文件。先写缺配置和有效证据的失败用例，再实现对应拒绝及验证路径；缓存上下文的缺配置用例也先实际失败，再补全拒绝逻辑转绿。最终测试只运行本任务两个测试模块，没有运行全套。

测试覆盖：正式批准、暂定/缺批准/过期政策、主体和家庭/儿童/关联版本错配、原音与最高角色拒绝、动作上界及期限、收件回执认证、家庭与儿童摘要隔离、接收主体/渠道错误、政策版本或内容变化、证明回显错配、身份通过但关系未通过、证据过期及回复期间失效，以及明确的本机合成来源门禁和本地身份链路。

`ControlledGateway` 只提供内存中的受控边界响应，不调用真实网络，不是监护或收件资格的独立证据。标为 `real` 的测试回执仅用于测试正式分支约束；不会建立真实关系或证明政策已批准。合成分支同样只处理明确标记的测试资料。

复现命令：

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync \
  -m unittest tests.product.families.test_invitation_authority \
  tests.product.families.test_invitation_evidence -v
```

未完成的06号工作包括公开路由、存储及关系事务、令牌和证据的一次性消费、幂等恢复、邀请/关系查询与撤销、页面联动、真实发送渠道和正式政策批准。它们不属于本次边界写集，由父 Agent 接续；本次没有修改这些部分，没有清理文件、操作 Git、启停服务或启动浏览器。
