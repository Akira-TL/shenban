# 逐对象授权的配置与启用

本实现对应05号议题、完整执行规格、需求书第03/05章、H09及API-09。每份当前授权以儿童、对象类型和对象标识独立保存；对象类型使用来源规定的`person`或`organization`。家庭仍是儿童资料的所有权范围，授权不改变所有权。

## 配置与实际生效

首次必须先以`configured`保存，再以`active`提交一次明确确认。保存配置不自动启用。撤回后的记录不能直接重新开启，须重新保存配置并确认新版本；到期按排他截止时刻判断。

已开启对象的修改同时保留两份有明确含义的数据。返回顶层范围、用途、期限与同意绑定是已保存配置；`authorization`是此前明确确认的生效上限。保存时立刻将生效上限收紧到新旧范围、用途、有效同意及期限的交集，新增范围或延期只存在于配置，直至再次确认。机构上下文或必要同意发生变化时，不沿用旧生效上限。`needsConfirmation`指示待确认部分；界面不能因为`status=active`就把全部新配置标成生效。

读取另提供`effectiveStatus`、`effectiveScopes`与`effectivePurposes`，反映当前对象资格、获准政策和有效同意对这份授权的约束。个人对象还按该成员当前实际动作和资源收紧；撤去原音动作或资源后，旧配置仍有记录，但不再表示当前可访问。机构对象表示组织获准上限，各成员仍需逐人核验实际动作、资源和具体资料状态。实际资料读取继续接入05号的统一交集检查，不能仅凭这份管理页投影开放访问。

`plan.read`和`plan.write`独立，确认启用包含计划修改权限时还须`confirmPlanWrite=true`。原音范围以及个人声线、模型改进用途不能从必要服务、报告或计划范围推导。用途分别绑定已存在且仍为当前版本的独立同意；必要服务的`consentId`不能替代其他用途的同意。用途撤回或替换后，旧绑定立即失效；已有配置不会自动使用新同意恢复处理。

## 公共接口

| 请求 | 用途 |
| --- | --- |
| `GET /api/v1/children/{childId}/grant-context?subjectType&subjectId[&orgId]` | 核验指定协同对象并读取当前可配置政策及该对象已有授权 |
| `GET /api/v1/children/{childId}/grants?limit&cursor` | 当前儿童的授权分页，默认20条、最大100条 |
| `GET /api/v1/children/{childId}/grants/{subjectId}?subjectType` | 读取这一对象的配置和当前状态 |
| `PUT /api/v1/children/{childId}/grants/{subjectId}` | 保存、明确启用或撤回；强类型请求及`expectedRevision` |
| `GET /api/v1/children/{childId}/grant-operations/{operationId}?subjectType&subjectId` | 本人原操作的已提交历史事实，用于查询不确定结果 |

写请求需要当前会话、来源及CSRF验证。`Idempotency-Key`使用UUID，返回的`meta.operationId`与其一致，便于断连后查询原操作。相同操作者、儿童、对象和键的相同规范化请求只提交一次；同键异载荷返回409。不同对象复用同一键仍分别隔离，不使用全局键覆盖彼此。版本冲突返回409及当前版本，不能覆盖新状态。

历史操作只说明当时已经提交的结果，不说明当前授权仍有效。前端写后和查询恢复后须再读取当前授权；不能用历史回执打开当前权限。历史回执的儿童、对象、操作者、操作标识和资料来源必须与查询关联一致，损坏返回503。

分页游标绑定当前监护人和儿童，排序使用创建时间及授权标识，不能将其他儿童的游标继续用于当前对象。后续页和读取错误均禁止缓存；没有授权时返回真实空集合，不填充示例对象。

## 对象与监护边界

每次在事务中重新检查有效会话、身份主体、主监护关系、家庭归属和儿童状态。共同监护的最高权限及移交政策尚待确定，当前不会根据角色标签向共同监护或机构管理员开放逐对象管理，也不自动接管其他主监护人创建的记录。

内部`owner_scope`复用主监护关系、家庭归属和儿童状态查询。它接受身份存储已经核对的当前身份；网页请求仍先由`require_owner`核验真实会话，内部任务调用也必须先核对当前身份，不能将客户端角色或自己构造的身份对象当作调用依据。提取用于让后续资源读取和任务重验采用相同关系规则。

对象只能来自服务器可核验的有效账号或机构。个人必须具有仍有效、可核验接受来源的机构成员资格；多机构个人需明确选择机构，不把个人在甲机构的身份用于乙机构。正式对象的选择由受信渠道确认，不开放全局账号目录。不存在或不可用的接收人返回对象不可用，不将其误报为当前监护人会话失效。

本机合成模式仅适用于显式启用合成资料、`local_research`身份及同为合成来源的对象。临时规则按需求书保留康复师及只读协同角色的上限；管理员不会自动得到儿童资料范围。正式资料使用受信监护渠道的`grants/context`响应，要求准确请求绑定、当前对象、批准引用、批准时间、明确政策版本、未来有效期及非暂定规则。缺少渠道或不一致时拒绝启用，不能用本机规则回退。

内部`grants/context`请求为`GrantPolicyQuery`；响应为`VerifiedGrantPolicy`，包括逐字段匹配的`binding`和`policy`。沿用现有HTTPS传输、凭据、响应大小及禁止重定向约束。该工程契约不代表正式渠道已经接通或政策已经获批。

## 持久化与恢复

每次有效变更在同一事务更新当前授权、递增 `revision` 及 `grantVersion`，追加不可变前后历史、最小审计和一条待发送事件。历史表禁止更新和删除，保存失败时整笔事务回滚。配置、启用、缩权及自然到期登记 `grant.changed`。首次读取到期记录时落库 `expired` 及新版本，后续读取沿用该版本。

主动撤回清除生效上限，并将 `revoked` 状态、历史、审计、原操作回执和 `grant.revoked` 一同提交。事件编号由原 `grantId` 和撤回后的 `grantVersion` 固定生成。`resourceId` 为原授权标识，`childId` 为该授权的儿童，`resourceVersion` 为撤回后的权限版本。载荷仅含 `grantId`、`childId`、`grantVersion` 和 `status`。相同提交键和内容重试返回原回执。必要服务撤回或接收方失去资格后，监护人仍可撤回对象授权。异步任务和资源处置使用各自的执行回执。媒体逐块检查、任务执行前重验及真实资源处理按 05 号议题联动验证。

授权接口沿用当前主监护人及指定儿童的读取范围，在版本、撤回时间及载荷匹配已登记事件时返回 `revocationEventId`。原操作查询保留当时的编号。已有历史记录照常读取，只有已登记 `grant.revoked` 的版本提供该编号。

H09 在已撤回行展示该事件编号。范围编辑、启用和自然到期继续按各自状态显示。

## 验证与剩余条件

`tests/product/grants/`使用真实应用入口、SQLite、会话及实际建档和机构初始化。`logs/grant-lifecycle-red.log`保留接口未实现时四项404失败；后续四项生命周期用例通过。`logs/grant-lifecycle-boundaries.log`的12项用例全部通过，覆盖当前生命周期、并发、私有恢复、独立用途、计划写权、分页、受控回执损坏、接收人错误分类和时间顺序。Ruff、格式化及16个相关源码文件的严格类型检查通过。

```sh
uv run --no-cache --offline --frozen --no-sync -m unittest tests.product.grants.test_lifecycle tests.product.grants.test_boundaries -v
uv run --no-cache --offline --frozen --no-sync ruff check src/shenban/product/grants tests/product/grants
uv run --no-cache --offline --frozen --no-sync mypy --strict src/shenban/product/grants tests/product/grants
```

这些接口验证不代替H09浏览器、实际读取者交集、原音取流、在途任务及正式身份与政策联调。05号和全量目标保持未完成，不能据配置管理接口通过勾选整票。
