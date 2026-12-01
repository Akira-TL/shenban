# M08机构权限变更的最小审计详情

## 来源与范围

对应57号机构成员议题、完整执行规格、整合需求的M08、API-94及`AuditEvent`定义。本次仅补充机构成员权限变更详情后端；既有审计列表保持原契约。未关闭57号、61号或全量目标，前端联动由父智能体继续接入。

## 公共接口

`GET /api/v1/audit-events/{auditId}`，路径为UUID，必须提供唯一的`X-Organization-ID` UUID标头，使用真实有效的会话Cookie。请求不修改数据。

返回`ApiReply[AuditDetail]`，`Cache-Control: no-store`；读取完成后生成本次`meta.requestId`及`meta.serverTime`。历史事件自身的请求标识与时间保持原值，不以本次读取元数据覆盖。

| 对象 | 字段 |
| --- | --- |
| `AuditDetail` | `event: AuditView`、`permissionChange: PermissionChange \| null` |
| `PermissionChange` | `operationId: string`、`membershipId: string`、`before: MemberPermissions`、`after: MemberPermissions`、`policyVersion: string \| null` |
| `MemberPermissions` | 复用既有强类型：`role`、`resourceIds`、`actions`、`expiresAt`、`status`、`revision` |

仅`membership.updated`返回权限前后值。其他当前机构事件返回原最小`AuditView`及`permissionChange: null`。缩权无需重新取得政策批准时，原历史的`policyVersion`可以为`null`；不为历史补造政策版本。

## 当前授权与隔离

每次读取在同一只读事务内重新检查会话、当前身份与当前有效的`admin`机构成员资格，要求机构根资源及`audit.read`、`members.read`两个动作。角色标签本身不授予访问。必须明确选择机构，不能借路径标识跨机构读事件。

无会话或旧会话已撤销返回401；无当前资格、动作或资源范围按现有权限规则返回403或404；其他机构、未找到事件或关闭合成资料后不可见的机构返回404。缺少、重复或格式错误的机构标头及非UUID事件路径返回422。错误响应同样禁止缓存。

授权判断使用当前读取者的资格；历史操作者当时的资格不构成当前访问权。读取不要求被修改成员当前仍有效，停用、后续变更或自然到期均不改写已提交的历史事实。

## 最小历史与一致性

权限前后值只从`product_member_permission_history`读取，禁止从成员私有操作回执返回完整`MemberView`。为核对已提交操作，数据库查询仅投影操作标识、机构、成员标识、完成状态、更新时间及六项权限值，不取出姓名、联系方式、凭证、录音或完整私有回执。

详情核对以下绑定：审计事件的机构、操作者、资源类型与成员标识、请求标识；历史与提交操作的机构、操作者、操作及成员标识；前后版本连续、事件版本与提交后版本；真实变化字段与审计字段；历史、事件、操作及提交后记录的时间；操作和机构的资料来源。提交回执中的权限必须与不可变历史的提交后权限一致，历史政策引用非空时不能只有空白。

`membership.updated`还必须为成功的机构成员事件、无儿童关联及自由正文。更新事件若历史缺失、不唯一、JSON或强类型字段无效、绑定不一致，返回503及`SERVICE_UNAVAILABLE`；不会伪造`permissionChange: null`或空前后值。异常响应不包含底层JSON、姓名或秘密。

## 实现文件

- `src/shenban/product/audits/details.py`：只读详情、最小提交投影及一致性核对。
- `src/shenban/product/audits/models.py`：冻结的两种详情对象，复用`MemberPermissions`。
- `src/shenban/product/audits/routes.py`：挂载详情路由并在读取后生成元数据。
- `tests/product/audits/`：4个文件，包含公开接口资料准备、行为与受控损坏测试；不修改其他测试目录。

## 实现者自测

测试边界为真实`TestClient`、临时SQLite及真实会话Cookie。第二成员通过实际邀请、签发测试身份匹配证据及接受接口建立，再由API-93实际修改。未模拟业务成功，受控数据库损坏只发生于各用例的临时数据库。

红灯日志：`logs/member-permission-audit-details-red.log`。首个用例先复现详情404；后续受控自由正文用例复现错误200，修复后拒绝。

绿灯日志：`logs/member-permission-audit-details-green.log`。14项不同用例覆盖角色、资源、动作和期限前后值、停用及到期后的历史、只读资格、双动作及根资源缺失、当前失权、旧Cookie、跨账号及跨机构、关闭合成资料、其他事件无差异、元数据生成顺序，以及受控缺失、畸形、多余字段和绑定错误。历史损坏用例在临时数据库中显式解除不可变更新触发器后注入；生产实现不更改触发器或模式。

定向运行命令：

```sh
uv run --no-cache --offline --frozen --no-sync -m unittest tests.product.audits.test_details tests.product.audits.test_integrity -v
uv run --no-cache --offline --frozen --no-sync ruff check src/shenban/product/audits/details.py src/shenban/product/audits/models.py src/shenban/product/audits/routes.py tests/product/audits
uv run --no-cache --offline --frozen --no-sync ruff format --check src/shenban/product/audits/details.py src/shenban/product/audits/models.py src/shenban/product/audits/routes.py tests/product/audits
uv run --no-cache --offline --frozen --no-sync mypy --strict src/shenban/product/audits/details.py src/shenban/product/audits/models.py src/shenban/product/audits/routes.py tests/product/audits
```

所有`TestClient`命令使用已授权的沙箱外执行。检查范围内单个文件少于450行，代码不超过120列，无新增代码注释、说明性文档字符串或`any`。

## 尚未满足的正式条件

真实身份、机构资格、权限政策及渠道尚需正式接入实测；本机合成机构与身份匹配证据不代替这些条件。父智能体仍须完成M08详情前端、真实浏览器联动及相关权限交集。家庭、协同和其他资源的完整审计与61号其余验收不由本次结果代替。

本次未操作Git、运行服务或可见浏览器；文件交父智能体按单一目的审核并提交。
