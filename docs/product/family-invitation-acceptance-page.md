# 家庭与机构邀请的受邀人页面

06 号议题的受邀人入口是 `/invitations/accept`。家庭与机构共用一个页面。打开链接只核对当前账号和已有的待查询操作。受邀人填写核验编号、勾选当前账号并点击“确认接受邀请”后，页面才提交接受请求。

## 链接与确认

分享链接保留 `#invitationId=…&token=…` 格式。旧链接仅含令牌时，受邀人可以补填邀请标识。页面读取片段后立即清除地址栏的查询参数和片段。登录跳转只带固定的站内返回路径。页面不从链接读取核验编号、邀请类型、角色、家庭、机构或孩子。

现有接口在确认前没有向受邀人提供邀请类型预览，表单因此直接说明两种后果。家庭邀请须核实身份和监护关系，通过后建立共同监护关联，可以在授权范围内查看对应孩子的档案。机构邀请建立机构成员资格，资源、动作和期限由实际分配决定，访问孩子资料还需监护授权。两类邀请都不自动开放原始录音或模型改进用途。儿童受限账号会被引导更换账号。确认页不读取儿童档案、姓名或照片。

## 共享接受与私有查询

两个调用均要求当前会话。客户端只在接受请求中发送当前会话的 `X-CSRF-Token` 和稳定的 `Idempotency-Key`。同源请求禁用缓存。

| 调用 | 绑定与回执 |
| --- | --- |
| `POST /api/v1/invitations/{invitationId}/accept` | 正文严格限于 `token`、`identityProofRef`，不发送机构选择头。成功为 200。 |
| `GET /api/v1/invitation-acceptance-operations/{operationId}?invitationId={invitationId}` | 只读本人对原邀请的原操作，使用一个邀请查询参数。请求不携带令牌、核验编号或写入请求头。成功为 200。 |

两个响应共用以 `targetType` 区分的联合类型。客户端同时匹配本人、邀请、操作、元数据中的操作与邀请版本，核对接受时间不晚于响应时间，并拒绝混入另一分支的字段。机构回执沿用原 `InvitationAccepted` 校验器。

家庭分支与后端的 `FamilyInvitationAccepted` 对齐。19 个公开字段为 `invitationId`、`targetType`、`targetId`、`childId`、`familyId`、`relationshipId`、`acceptedBy`、`status`、`acceptedAt`、`invitationRevision`、`relationshipRevision`、`operationId`、`policyVersion`、`policyDigest`、`scopes`、`createdAt`、`updatedAt`、`createdBy`、`dataOrigin`。其中 `targetId` 等于 `familyId`，创建者等于接受人，创建和更新时间对应原接受时刻，关系的初始版本为 1。原授权上限必须显式包含 `child.read`，不得携带通配范围或 `audio.read`。机构分支使用 `membershipId`。页面不向本人展示孩子或家庭标识。

## 原接受记录与当前权限

接受成功和从私有查询恢复成功后，页面再次读取 `GET /api/v1/me`。请求前后的账号、身份提供方和身份主体必须一致。换人或失权后清除表单和旧结果。已经取得接受回执、随后却读不到当前账号时，页面保留查询依据，再次核对只执行读取。

家庭结果展示关系标识、邀请、操作和接受时间。当前家庭关联依据新读取的监护身份与 `guardianChildIds` 中对应儿童的标识。该投影缺少对应项时，页面说明当前查不到有效关联，具体原因可能是撤销或归档。回执中的范围只描述当时的接受事实。机构结果按账号、机构和成员标识匹配当前 `memberships`，展示状态、角色、期限和分配数量。每个结果都附有本次核对的服务器时间。

标签页沿用私有恢复键 `shenban.invitation.acceptance.v1`，每次操作只保存账号、邀请和操作三个标识。旧版单条记录可直接读取。有多份待查询邀请时，显式打开的链接只恢复本人对这一份邀请的操作，其他待查询记录保留。没有指定邀请的返回入口读取本账号最近一笔待查询操作。

网络中断、停止等待及响应不一致时，页面保留结果未知。同一可见页面可用原键和原内容重试，隐藏或离开后会清除令牌、核验编号和表单。明确过期会提示重新取得有效邀请或核验编号。明确拒绝访问会提示核对受邀账号，不回显私人资料。校验期间切换账号或隐藏页面后，迟到的响应不会显示。

## 文件交接

下表的路径相对于仓库根目录。

| 文件 | 职责 |
| --- | --- |
| `frontend/invitation-acceptance.html` | 中性标题与原入口 |
| `frontend/src/invitation-acceptance/main.ts` | 页面控件、提交、可见性与焦点事件 |
| `frontend/src/invitation-acceptance/page.ts` | 主动确认、账号复核、提交与中断恢复 |
| `frontend/src/invitation-acceptance/contracts.ts` | 页面的草稿、账号、原操作与显示状态 |
| `frontend/src/invitation-acceptance/client.ts` | 两个共享接口、请求绑定与拒绝提示 |
| `frontend/src/invitation-acceptance/receipt.ts` | 家庭与机构回执的联合类型和校验 |
| `frontend/src/invitation-acceptance/recovery.ts` | 最少标识的私有恢复与旧记录读取 |
| `frontend/src/invitation-acceptance/view.ts` | 两类邀请的确认说明、历史记录与当前资格 |
| `frontend/src/invitation-acceptance/styles/form.css` | 表单中权限说明的样式 |
| `frontend/tests/invitation-acceptance.test.ts` | 共享接口、两类响应、错误和机构客户端兼容用例 |
| `frontend/src/invitation-acceptance/tests/page.test.ts` | 页面操作、隐私、资格复核和恢复用例 |
| `frontend/src/invitation-acceptance/tests/fixtures.ts` | 前端测试的合成回执与账号资料 |
| `docs/product/family-invitation-acceptance-page.md` | 本交接记录 |

## 已验证

- 19 项前端定向用例通过，包括确认前只读、旧链接、用户改动后需重新确认、家庭与机构分支、错人错操作、到期和失权、当前关联消失、机构停用和到期、限流与中断重试、隐藏后迟到响应及私有恢复。既有前端默认测试入口共 39 项通过，其中包含本次的 7 项接口用例。
- 29 项应用公开接口定向测试通过，其中 15 项来自原机构接受及恢复用例，14 项来自家庭接受、恢复、权限边界与共享路由分派。全项目前端类型检查通过。Vite 在内存中完成构建并生成受邀页面入口和对应脚本。
- 家庭链路还做了页面控制器与实际应用的联合验证。Node 运行本页的提交、重试、结果呈现和私有恢复代码，经进程私有管道把实际请求交给 FastAPI 的 `TestClient`。应用使用实际登录会话、临时 SQLite 数据库和合成资料。外部监护核验渠道使用有明确绑定的受控测试回执。
- 此次联调中，确认前接受请求为 0 次。首次接受已提交，前端丢失成功响应后仅凭三个标识恢复，私有读取返回 200。同一人以新键重复接受后，数据库只有 1 条新增关系、1 条接受事实和 2 条操作记录。主监护通过公开接口撤销关系后，本人原操作仍可读取，账号当前关联已消失，使用旧键再接受返回 409。

从仓库根目录复现定向检查。

```sh
cd frontend
node --import ./src/grants/controller/test-loader.ts --test --test-isolation=none \
  tests/invitation-acceptance.test.ts src/invitation-acceptance/tests/page.test.ts
npm run typecheck
npm test
cd ..
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync -m unittest \
  tests.product.organizations.test_invitation_acceptance \
  tests.product.organizations.test_acceptance_recovery \
  tests.product.families.acceptance.test_accept tests.product.families.acceptance.test_recovery \
  tests.product.families.acceptance.test_boundaries tests.product.families.acceptance.test_dispatch
```

## 待补真实验证

父级联调需在可见浏览器中从 H09 和 M08 分别打开真实生成的邀请链接，检查手机与桌面布局、键盘焦点、刷新恢复和撤销后的显示。正式身份渠道、获准共同监护政策及真实监护关系验证仍需相应责任方验收。此次使用合成身份，也未验证真实消息送达。既有机构页面的浏览器记录可供对照。[原机构页面验证](invitation-acceptance-page.md)
