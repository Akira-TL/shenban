# 家庭共同监护关系撤销与原操作读取

## 范围与接线

本模块实现06号议题中的共同监护关系撤销，以及同一操作者读取原操作回执。依据为 `.scratch/all-end-integration/issues/06-family-invites.md`、该主题完整规格、源产品需求及 `docs/product/family-invitation-contract.md`。主监护转让、已撤销关系恢复的策略未获明确规定，本模块不提供这些操作。

导入入口为 `from shenban.product.families.relationships import mount_family_relationships`，调用为 `mount_family_relationships(router, access)`。主应用在家庭关系及用途、授权基础初始化后接入；本模块作者未修改该文件。

新增实现文件为 `relationships/__init__.py`、`models.py`、`schema.py`、`store.py`、`service.py`、`routes.py`，均位于 `src/shenban/product/families/` 下。测试为 `tests/product/families/test_relationship_revocations.py`，辅助夹具为同目录的 `relationship_support.py`。

## 公开接口

| 请求                                                                               | 成功状态 | `data`                                                              |
| ---------------------------------------------------------------------------------- | -------- | ------------------------------------------------------------------- |
| `POST /api/v1/children/{child_id}/guardian-relationships/{relationship_id}/revoke` | 200      | 已冻结的 `FamilyMember`                                             |
| `GET /api/v1/children/{child_id}/family-relationship-operations/{operation_id}`    | 200      | `{operationId, childId, status: "completed", result: FamilyMember}` |

撤销请求正文为 `{reason, expectedRevision}`。原因去除首尾空白并按 Unicode NFC 规范化，须为1至2000字，不接受空值、空白或空字符。版本须为大于零的严格整数，布尔值不作为版本。额外请求字段会被拒绝。

写入要求真实会话 Cookie、`X-CSRF-Token` 和 UUID 格式的 `Idempotency-Key`。UUID按标准字符串形式保存，返回 `meta.operationId` 与该提交标识一致。路径标识均由现有 UUID 参数解析验证。

`FamilyMember` 直接复用既有模型与 `member_from_row` 投影，保持14字段：

`relationshipId`、`childId`、`guardianId`、`displayName`、`accountStatus`、`role`、`relationshipStatus`、`verifiedAt`、`archivedAt`、`revision`、`createdAt`、`updatedAt`、`createdBy`、`dataOrigin`。

原因及私有验证引用不加入公开返回。两种成功响应都保留现有 `ApiReply` 元数据形状，无分页；`meta.revision` 为原操作结果的关系版本，`meta.operationId` 为原操作标识。POST先生成当前请求标识，在事务提交完成后重新读取时钟设置 `serverTime`。GET在完成读取后生成响应时间。重试使用新的 `requestId` 和当前响应时间，原操作结果保持不变。

## 当前资格与状态

每次写入、同键重试和原操作读取都先复用 `require_owner` 核对当前身份与当前关系：账号仍具备监护角色，孩子有效且资料来源适用，家庭记录中的主监护人与本人一致，本人与该孩子存在已验证、未归档、验证时间已到的 `primary` 关系。

`createdBy`、全局管理员角色、账号中保留的孩子标识，以及过去成功过的操作均不能替代这组当前事实。另一家庭的主监护人不能管理本家庭；同一操作者也不能把一个孩子的关系标识用于另一个孩子。

目标必须属于指定孩子、角色为 `co_guardian`、状态为 `verified`，并具有不晚于当前时间的验证时间。新写入的版本必须与目标当前版本一致。撤销仅把目标状态改为 `revoked`、版本加一并更新修改时间；角色、孩子归属、原验证、创建者和已有归档信息保持原样。已经自行归档但仍为 `verified` 的关系也可终止撤销。`pending`、`revoked` 或未到验证时间的关系不接受新的撤销。

撤销不依赖必要服务用途同意仍有效。它也不注销被撤销者的整个账号：既有儿童读写入口每次核对当前关系，只拒绝该已撤销关联下的访问，其他孩子及独立机构成员资格继续按各自事实判断。

## 幂等、历史与事务

幂等标识在本模块按操作者划分。同一操作者相同键、相同孩子、相同关系、相同规范化正文返回第一次的完整结果，不重新增加版本或生成第二份审计与事件。相同键换孩子、关系、原因或预期版本返回 `409 IDEMPOTENCY_MISMATCH`。重新使用新键撤销已经撤销的关系返回状态冲突。

SQLite事务采用 `BEGIN IMMEDIATE`，把关系状态变更、原操作、原因与前后完整投影、审计、事务消息表（Outbox）事件一起提交。任一部分失败会整体回滚。新增两张表：

- `product_family_relationship_operations`：操作者、孩子、目标关系、当时主监护关系与版本、提交标识、请求摘要、不可变结果。
- `product_family_relationship_revocations`：目标关系、操作者、原操作、请求标识、原因、前后投影与发生时间。

两张新表均禁止更新和删除。不会给既有关系表添加影响其他模块的触发器。公开原操作读取同时绑定当前主监护、本人、孩子和原操作标识；共同监护人或其他家庭不能读取该私有回执。账号显示名称之后改变，也不会改写原结果；当前成员列表可显示当前名称。调用者需要当前事实时应另读成员列表，不能用历史回执推断当前资格。

审计动作为 `guardian_relationship.revoked`，保留真实孩子、目标关系、操作者、请求标识及结果版本。事务消息事件同名，仅含 `relationshipId`、`childId`、`guardianId`、`status`、`revision`。事件中没有撤销原因、验证引用或删除完成信息。`completed` 仅表示本次关系撤销事务已完成，不表示实际训练任务已取消或任何数据已删除。

## 错误边界

| 情况                                                             | 响应                                          |
| ---------------------------------------------------------------- | --------------------------------------------- |
| 缺少有效会话                                                     | 401                                           |
| 会话写入校验失败，或当前身份无监护角色                           | 403                                           |
| 当前主监护事实不可用、孩子或关系不属于当前范围、原操作不属于本人 | 404                                           |
| 版本过时                                                         | `409 REVISION_CONFLICT`，含 `currentRevision` |
| 同键异对象或异内容                                               | `409 IDEMPOTENCY_MISMATCH`                    |
| 主监护关系、不可撤销状态或未到验证时间                           | `409 STATE_TRANSITION_INVALID`                |
| 非法字段、版本、UUID提交标识                                     | 422                                           |
| 数据库事务或原操作资料当前不可核对                               | 503                                           |

503或传输结果不确定时保留原UUID，先通过原操作读取核对，再读取当前成员事实；不要用新键重复发起撤销。当前主监护资格消失时，即使过去已成功，原键重试和原操作读取仍会拒绝，账号会话本身可继续有效。

## 作者自测证据

测试使用真实 `create_app`、`TestClient`、临时SQLite、HTTP登录得到的Cookie与CSRF，以及每次推进1毫秒的受控时钟。主监护建档和必要服务撤回均调用公开接口。共同监护关系通过明确标记的合成夹具准备；该夹具不代表邀请接受链路或真实监护证明。独立机构仅由既有合成机构准备函数建立。故障、显示名改变、主监护失效等SQL只作用于每个测试独立的临时数据库。

| 轮次                                   | 实际结果                                                             |
| -------------------------------------- | -------------------------------------------------------------------- |
| 最初失败用例                           | 1项失败，6.732秒；共同监护GET孩子为200，撤销POST为404，独立预期为200 |
| 父级挂载后的首项验证                   | 1项通过，8.272秒                                                     |
| 该模块当时全部10项                     | 10项通过，76.601秒                                                   |
| 并发幂等重跑及新增关闭合成模式用例     | 2项通过，13.413秒                                                    |
| 新增先前成功写入在撤销后的原键重试用例 | 1项通过，8.709秒                                                     |

当前共12个测试用例，覆盖结果由上述10项完整运行和随后新增的2项定向运行组成，未把它们称为一次12项全量运行。之后源码未改变；仅测试辅助返回值增加了 `object` 到 `httpx.Response` 的运行时校验，并已通过受影响定向测试。

关键实际结果：

- 首次撤销返回 `revoked`、版本1到2；重试及原操作仍为同一结果，时间均不早于结果修改时间，四类副作用各一次。
- 同键异内容、换关系、换孩子均409；原操作跨本人或孩子读取404。当前主监护关系失效后，重试和原操作读取均404，`/me`仍200。
- 旧共同监护会话读取被撤销孩子从200变404；普通资料修改原先因缺少该操作者的必要服务同意为403，撤销后为当前关系不可见的404。这项没有被记为“撤销前具备全部写权限”。
- 另一个用例先由共同监护会话成功公开归档自己的关联，返回200；主监护随后按关系版本2撤销，返回 `revoked`、版本3并保留归档事实。旧会话使用原归档键重试及读取原归档操作均404，证明过去成功的写回执也不能绕过当前关系重验。
- 同一家庭另一个未撤销关联的读取仍200；该账号另一家庭孩子的读取、修改仍200；独立机构成员读取及 `/me`仍200。
- 公开撤回必要服务同意后，关系撤销与原操作读取仍200。关闭合成模式后的原键重试与原操作读取均404。
- 并发同键两请求均200，结果一致、版本只增加一次；向事务消息表注入失败时503，关系仍 `verified` 版本1、四类副作用全零，移除故障后原键成功一次。历史更新被SQLite触发器拒绝。

Ruff格式化、Ruff检查和严格mypy仅覆盖本模块及两个测试文件。格式化报告8个文件无需修改，Ruff无错误；严格mypy报告 `Success: no issues found in 8 source files`。机械检查确认8个代码文件均小于450行、代码行不超过120列，没有代码注释、说明性文档字符串或 `Any`；新源码目录有6个文件。CodeGraph增量同步报告已是最新。

### 可复用命令

在项目根目录执行：

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync python -m unittest tests.product.families.test_relationship_revocations -v
uv run --no-cache --offline --frozen --no-sync ruff format --check src/shenban/product/families/relationships/ tests/product/families/relationship_support.py tests/product/families/test_relationship_revocations.py
uv run --no-cache --offline --frozen --no-sync ruff check src/shenban/product/families/relationships/ tests/product/families/relationship_support.py tests/product/families/test_relationship_revocations.py
MYPYPATH=src PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync mypy --strict --explicit-package-bases --cache-dir=/dev/null src/shenban/product/families/relationships/ tests/product/families/relationship_support.py tests/product/families/test_relationship_revocations.py
```

本执行环境的TestClient需要沙箱外权限，执行测试后持续轮询同一进程会话直至退出。已有Starlette关于httpx适配器的弃用提示，不影响本次通过结果，未安装或更换依赖。

## 保留未实施或未核验的条件

未提供关系恢复、主监护转让、变更家庭归属接口。未执行运行中服务或浏览器联动，没有验证真实共同监护人的接受、证据资格及实际训练任务取消或数据删除。上述合成测试不升级为正式监护验证。父级可在统一集成后继续真实条件核验；本次作者未启停服务、操作Git或清理其他路径。
