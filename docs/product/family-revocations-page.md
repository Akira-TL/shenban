# H09 撤回家庭邀请与撤销共同监护关系

主监护人可以撤回自己为当前孩子创建、尚未接受且未过期的邀请。撤回后，受邀人不能再凭这份邀请建立关系。服务端登记为 `invited` 但暂时禁止接受的邀请也可以撤回。

撤销已有关系时，目标必须是当前孩子的其他共同监护人，关系已验证且已到生效时间。操作终止该成员凭这项关系对孩子的访问，旧会话的后续访问也要重新验权。两个弹窗分别展示孩子和对象的称呼、操作后果、必填原因和确认框。只有填写1至2000字的原因并显式勾选，才能提交。

## 主页接线

从 [编辑器入口](../../frontend/src/grants/family-revocations/index.ts) 导入 `FamilyRevocationEditor`、`FAMILY_REVOCATION_FORM_ID` 和 `FAMILY_REVOCATION_QUERY_ACTION`。构造调用为 `new FamilyRevocationEditor(workspace, dialog, onReload, changed)`，复用主页持有的 `FamilyWorkspace` 和 `FamilyDialog`。`onReload(): Promise<void>` 刷新当前孩子的成员和邀请列表，保留当前选择及读取代次。`changed()` 触发主页渲染。

| 主页入口或事件 | 接线 |
| --- | --- |
| 成员行 `family-member-revoke` | 用 `data-child-id`、`data-relationship-id` 在当前列表找到完整的 `FamilyMember`，调用 `openMember(member)`。主监护行不提供此按钮。 |
| 邀请行 `family-invitation-revoke` | 用 `data-child-id`、`data-invitation-id` 找到完整的 `family-invitations/contracts.ts` 中的 `FamilyInvitation`，调用 `openInvitation(invitation)`。 |
| 提交与输入 | 对 `FAMILY_REVOCATION_FORM_ID`（`family-revocation-form`）阻止默认提交并调用 `await editor.submit()`。主页的 `input` 和 `change` 事件转给 `editor.input(event.target)`。 |
| 查询原操作 | `editor.pending` 非空时，主页提供 `FAMILY_REVOCATION_QUERY_ACTION`（`family-revocation-query`），调用 `await editor.queryPending()`。弹窗内同一动作查询该对象，弹窗关闭时查询当前账号、当前孩子的待核对记录。 |
| 弹窗及导航 | 主页渲染时调用 `editor.render()`。`editor.active` 为真时，`dialog-close` 调用 `editor.close()`。主页根据 `dirty` 和 `busy` 确认离开，确认后调用 `close(false)`。工作区失效调用 `suspend()`。 |

邀请弹窗标识为 `family-invitation-revocation-dialog`，关系弹窗标识为 `family-relationship-revocation-dialog`。取消或按 Escape 时优先将焦点还给触发按钮。列表重绘后按孩子及对象重新定位。原行消失时可回到 `family-members-refresh`、`family-invitations-refresh` 或 `family-invite`。切换账号、会话、孩子、主监护关联或读取代次时清空原因与确认，并中止旧请求。

## 请求及恢复

2026年12月2日，家长页面已接入上述操作。两个隔离浏览器窗口分别登录主监护人和受邀人，连接本机产品接口与合成监护验证服务。主监护人先取消再确认撤回一份待接受邀请，取消时焦点回到同一行，原链接随后返回409。另一份邀请由收件人明确接受后，主监护人先取消再确认撤销刚建立的共同监护关系。该受邀人的同一会话在接受前、接受后、撤销后读取同一儿童档案，依次返回404、200、404。撤销后再次提交原邀请与原核验编号返回409。

运行记录位于 `logs/family-invitation-ui-live.jsonl`。正式身份渠道与监护资格验证由65号议题追踪。

以下路径均以 `/api/v1/children/{childId}` 为前缀。

| 操作 | 提交 | 查询原操作 | 单独查询当前状态 |
| --- | --- | --- | --- |
| 撤回邀请 | `POST /family-invitations/{invitationId}/revoke` | `GET /family-invitation-revocation-operations/{operationId}` | `GET /family-invitations/{invitationId}` |
| 撤销关系 | `POST /guardian-relationships/{relationshipId}/revoke` | `GET /family-relationship-operations/{operationId}` | `GET /family-members?includeHistory=true&limit=100`，按游标查找指定关系 |

两种提交都复用项目的同源请求、会话验证头及幂等键，正文只有 `reason` 和 `expectedRevision`。成功响应为200。客户端分别用现有邀请校验函数和成员14字段校验函数检查结果，核对对象所属孩子、操作者、资料来源、目标标识、原操作标识、结果版本与服务端时间。回执只确认该次写入。页面另读邀请详情或成员历史页，按服务端实际返回的当前状态和版本显示。

发出写请求前，`sessionStorage` 用账号和孩子标识分隔记录，仅保存操作类型、对象标识、原操作标识和预期版本。原因留在本页草稿中，存储限制不会导致无标识发送。确定的校验失败保留草稿。遇到409版本冲突时单独读取目标，新版本仍允许操作才可重新勾选并提交。断网、中断、异常成功响应或幂等键冲突会保留原标识。

查询恢复仅执行读取。回执可核对、当前状态不可读取时，分别显示这两项结果并保留恢复入口。原操作返回404而当前记录已撤销时，页面显示当前状态，并保留原标识供以后核对。目标仍处于原版本且允许撤销时，用户可以填写原原因、重新确认，使用原键重试。

## 文件与验证

实现目录为 [family-revocations](../../frontend/src/grants/family-revocations/)。`index.ts`、`view.ts`、`view.css` 负责弹窗与事件。`flow.ts` 负责确认、提交和上下文切换。`model.ts`、`client.ts`、`current.ts`、`recovery.ts`、`pending.ts` 负责对象校验、请求、当前事实与恢复。测试位于同目录的 `tests/client.test.ts`、`tests/flow.test.ts`、`tests/fixtures.ts`。

在 `frontend/` 执行以下命令。定向测试29项通过，包括新增15项及已有邀请、成员客户端14项。受控请求响应覆盖两个写入口、两个原操作入口、版本冲突、未知结果、当前关系分页、最小存储、同键重试和迟到响应隔离。全前端类型检查通过，Vite 内存构建验证了编辑器导出及样式产物。运行中的服务与浏览器焦点、布局和跨端联动留给主页集成验收。

```sh
node --import ./src/grants/controller/test-loader.ts --test --test-isolation=none \
  src/grants/family-revocations/tests/*.test.ts \
  src/grants/family-invitations/client.test.ts src/grants/family-members/client.test.ts
npm run typecheck
```
