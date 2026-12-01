# H09 家庭与授权纯视图交接

日期：2026-12-01。本文维护 H09 纯视图及真实家庭时区显示约定，范围为 `frontend/src/grants/view/` 和本文。参考为[H09原图](references/h09.png)，完整需求和视觉来源沿用[提示词记录](prompts.md)。05号的原有全部验收条件继续保留；本次没有修改议题状态。

## 导出与挂载

统一入口为 `frontend/src/grants/view/index.ts`，导入后加载既有 Noto Sans SC、本地 Phosphor 图标及三个按职责划分的样式文件。实际品牌资源复用 `/assets/brand/logo.png` 与 `/assets/brand/team-sidebar.png`；曲线为已有图片背景，没有把整页设计图用作背景，也没有新画图标或人物插画。

| 导出                          | 参数                                                            | 返回值                       |
| ----------------------------- | --------------------------------------------------------------- | ---------------------------- |
| `buildFamilyPage`             | `FamilyPageState`                                               | 尚未挂载的 `HTMLElement`     |
| `renderChildSelector`         | `FamilyPageState`                                               | 儿童选择入口                 |
| `renderFamilySection`         | `FamilyPageState, canManage: boolean`                           | 家庭与邀请区                 |
| `renderGrantList`             | `FamilyPageState, canManage: boolean`                           | 完整已加载授权列表及分页状态 |
| `renderGrantRow`              | 实际 `GrantView, disabled?: boolean, timezone?: string \| null` | 一条 `HTMLLIElement`         |
| `renderChildrenDialog`        | `ChildrenDialogState`                                           | `HTMLDialogElement`          |
| `renderRangeDialog`           | `RangeDialogState`                                              | `HTMLDialogElement`          |
| `renderConfirmDialog`         | `ConfirmDialogState`                                            | `HTMLDialogElement`          |
| `renderConsentEntry`          | `FamilyPageState`                                               | 用途同意入口                 |
| `renderConsentListDialog`     | `ConsentListDialogState`                                        | `HTMLDialogElement`          |
| `renderConsentDocumentDialog` | `ConsentDocumentDialogState`                                    | `HTMLDialogElement`          |

所有函数只依据参数创建本地节点，没有请求、事件监听、业务状态更新、计时器、存储写入、邀请发送或模拟成功。动态内容均通过 `textContent` 或文本节点插入，完整同意文档也不按 HTML 执行。没有注册全局入口或选择既有应用容器。

父控制器负责挂载与替换节点、委托事件、保存编辑草稿、请求和取消、版本与幂等、结果核对、返回路由及焦点恢复。弹层挂载后调用原生 `showModal()`，由原生模态行为限制背景交互和焦点范围；父控制器处理 `cancel`、`close`、关闭时的在途请求及返回后的焦点。视图不会自行调用 `showModal()` 或关闭弹层。

主标题焦点目标为 `#family-page-title`；弹层标题依次为 `#family-children-dialog-title`、`#family-range-dialog-title`、`#family-confirm-dialog-title`、`#family-consents-dialog-title`、`#family-consent-document-dialog-title`。标题均可编程聚焦。

## 契约与实际来源

本次已实际查询 CodeGraph，读取后端 `src/shenban/product/grants/models.py`、`routes.py`，以及前端授权、儿童、身份、头像和同意契约。后端提交 `a5781e4` 为任务给定的契约起点；本次未调用 Git 核查或修改提交。

授权直接使用 `../api/contracts.ts` 的 `GrantView`、`GrantContext`、`GrantConfiguration`、`GrantScope`、`ConsentPurpose` 及字段错误类型，没有另建授权业务响应结构，也没有修改正在协作的 API 目录。儿童复用 `children/contracts.ts` 的 `Child`；身份与会话从 `account/contracts.ts` 取最低投影；头像复用 `AvatarSelection` 的 `label` 和 `previewUrl`；同意与全文复用 `consents/contracts.ts` 的 `Consent` 和 `ConsentPolicySnapshot`。

`FamilyPageState` 的必需字段如下，完整定义以 `view/contracts.ts` 为准：

| 字段             | 约定                                                                                                                                                |
| ---------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `phase`          | `loading / ready / stale / signed-out / expired / forbidden / error`，由真实身份、读取及上下文状态决定                                              |
| `session`        | 可空；`identity` 含实际 `userId/displayName/verifiedAt/guardianChildIds`，`meta` 含 `sessionId/sessionExpiresAt/serverTime`，不把令牌或口令传给视图 |
| `children`       | `CollectionState<Child>`，允许分页                                                                                                                  |
| `selectedChild`  | 实际 `Child` 或空值；不从列表首项自行默认选中                                                                                                       |
| `timezone`       | 必需的 `string \| null`；已核验儿童的真实家庭时区；尚未核验时为 `null`                                                                              |
| `avatars`        | `ReadonlyMap<childId, AvatarPreview>`，由父控制器提供已核对的本地头像或受控预览；视图不请求或创建头像                                               |
| `family`         | 当前儿童标识、经验证的实际主监护人、可空家庭成员和邀请数组、邀请能力与原因                                                                          |
| `grants`         | `CollectionState<GrantView>`，不生成康复师、教师或机构的示例记录                                                                                    |
| `consents`       | `CollectionState<Consent>`，主界面用途入口的状态来源                                                                                                |
| `consentActions` | 当前同意标识 `currentConsentIds`、允许新增的用途 `creatablePurposes`、撤回与完整文档读取能力                                                        |
| `newGrantEntry`  | 新增协同对象入口的实际可用性与不可用原因；父控制器先取得已核对的对象，再打开配置弹层                                                                |
| `navigation`     | `back/account/home/training/reports/messages/profile` 各自的 `enabled/unavailableReason`；具体路径归父控制器                                        |
| `notice`         | 原身份提示的 `tone/message` 最低投影或空值                                                                                                          |
| `busy`           | 真实在途操作标志，不生成百分比或虚构等待进度                                                                                                        |
| `canManage`      | 父控制器依据真实监护能力提供；视图还会对当前页面、儿童与列表状态收紧操作                                                                            |

`CollectionState<T>` 包含 `phase/items/hasMore/loadingMore/error`；`phase` 为 `loading/ready/empty/error/stale/forbidden`。首次错误、失权和空列表分别呈现；追加页错误可保留 `ready` 及已读条目，并通过 `error` 提示和原分页入口重试。`hasMore` 只能来自实际分页结果，不能把部分列表当作完整记录。

加载及失权时不输出旧列表；`stale/error` 中保留的条目只读，要求重新读取。授权或同意中混入其他儿童标识时隐藏列表并要求核对。已归档或不在当前 `guardianChildIds` 的儿童不输出家庭与授权详情。会话失效、时钟更新、切换儿童时清除旧状态、终止媒体、丢弃迟到响应仍由父控制器负责。

## 家庭关系与导航

`PrimaryGuardian` 必须绑定当前孩子、真实身份投影、关系标识和 `relationshipVerified: true`。主监护人是当前操作者时，展示本次会话真实 `identity.displayName`。普通家庭成员只接受家庭关系的 `guardian/family_member` 投影，不把机构成员资格转成家庭成员。成员或邀请数据为空时不补爸爸、外婆、人数或发送记录。

06号邀请验证没有就绪时传 `canInvite: false`，邀请按钮禁用，显示“家庭邀请验证尚未就绪，暂时无法发送”。以后启用须由父控制器同时提供真实邀请能力和经过核对的主监护关系，当前操作者还须为该主监护人。若有真实邀请，单独展示其称呼、角色、期限和状态；视图不会自行创建邀请。

五项导航固定为“首页、训练、报告、消息、我的”，当前“我的”。未挂载页面传入禁用能力，标签保留，并有可见说明、辅助名称及不可用原因；没有硬编码指向儿童端的链接。

## 已保存配置、确认授权与实际范围

主行只在 `status=active`、存在 `authorization`、`effectiveStatus=active`、有实际范围且实际用途包含 `service` 时标为可访问。`effectiveStatus=blocked` 显示“当前不可访问”，仍允许撤回已经启用的记录，不能因不可访问而把撤回按钮禁用。

当前可用范围和用途使用 `effectiveScopes/effectivePurposes`；受阻时展示的历史确认范围明确标成“已确认”。顶层 `scopes/purposes/expiresAt` 属于保存配置，不当作全部生效。`needsConfirmation` 单独显示“新增配置待确认”、保存的范围、用途和期限；已有启用记录保留撤回开关，新增配置另外提供确认入口。

每行始终保留“修改”；原始音频、个人声线和模型改进分别显示开启、关闭、待确认或当前不可用。到期或已撤回记录必须先修改、重新保存，再单独启用，关闭的开关有对应说明，不能直接恢复旧记录。

## 编辑与确认状态

`RangeDialogState` 使用实际 `child/context/timezone`，草稿为 `scopes/purposes/expiresDate/confirmPlanWrite`，另传 `minimumDate/errors/notice/busy/canSave`。未配置对象可使用真实 `GrantContext` 的 `currentGrant: null`；对象查找和真实性核对归父控制器。

范围完整支持 `report.read/plan.read/plan.write/progress.read/audio.read`，用途支持 `service/recognition_adaptation/voice_synthesis/model_improvement`。未勾选的原音、声线和模型改进不会自行选中；必要服务勾选且不可取消，并有对应隐藏表单值。修改计划另有独立确认框。政策不允许的新选项禁用；已经选中的范围仍可取消以收紧。空范围不允许保存，并指引关闭该对象授权。

`FamilyPageState.timezone` 为必需的 `string | null`，直接来自已核验儿童的 `GrantManagementContext.timezone`；尚无已核验儿童时传 `null`。`RangeDialogState`、`ConfirmDialogState`、`ConsentListDialogState`、`ConsentDocumentDialogState` 均新增必需的 `timezone: string`，父控制器核验上下文后传入相同真实值。全文弹层目前不显示日期，但也保留该上下文参数。不得从浏览器时区、创建者或关联清单推定时区或主监护关系。

日期输入仍为 `expiresDate`。`minimumDate` 和提交时间由父控制器依真实家庭时区计算，统一复用 `grants/dates.ts` 的 `familyDate/editableDate/expiryFromDate`；所选日期的下一当地零点转换为排他的世界协调时间（Coordinated Universal Time, UTC）截止。没有修改父控制器 `forms.ts` 对未改日期原始精确时间戳的保留逻辑。

视图的日期显示辅助函数签名改为 `familyDate(value: string | null, exclusive: boolean, timezone: string | null): string`，仅从 `view/presentation.ts` 导出。日期和排他截止计算复用共享模块，不再固定减去1毫秒。只有实际截止恰好是当地下一日零点时，才显示最后有效日期；其它截止显示实际当地日期和时分，有非零秒或小数时保留相应精度。缺少真实时区显示“家庭时区待核对”；时间没有明确偏移或格式无效时显示“期限待核对”，不猜测浏览器时区。

例如家庭时区为 `Europe/Paris`：`2030-01-01T23:00:00Z` 显示为最后有效日 `2030-01-01`；同日 `16:00:00Z` 显示为 `2030-01-01 17:00`；零点后一微秒 `2030-01-01T23:00:00.000001Z` 显示为 `2030-01-02 00:00:00.000001`。显示函数不改写任何实际时间戳。

`renderGrantRow` 新签名为 `renderGrantRow(grant: GrantView, disabled = false, timezone: string | null = "Asia/Shanghai"): HTMLLIElement`。第三参数默认值仅用于既有直接调用示例兼容；实际 `renderGrantList` 始终明确传入 `state.timezone`，包括 `null`，不会借用默认值。家庭邀请、授权配置、确认及同意记录的日期都使用对应状态中的真实时区。

范围编辑弹层明确展示家庭时区与已有配置的实际截止，提示新选日期按家庭时区结束计算、未修改日期保留原截止时刻。确认弹层和列表同样声明家庭时区；17:00截止不会呈现为仿佛整天有效。

`ConfirmDialogState` 传 `kind=enable/revoke`、实际 `child/grant/configuration/timezone`、`confirmed/planWriteConfirmed/notice/busy/canConfirm`。启用传保存配置；撤回传实际要撤回的确认配置或父控制器核对后的对应范围。确认前列出孩子、对象、范围、用途、期限和家庭时区；总确认框与计划写权限确认框相互独立。对到期、已撤回记录的直接启用在视图层也禁用。

完整同意文档使用真实快照全文，保留标题、用途与版本，不截断为摘要。`ConsentListDialogState.actions.currentConsentIds` 必须是实际当前同意标识；历史记录有独立标注，只有已核对的当前有效同意才显示可撤回入口。新的同意、再次验证、撤回影响确认及处置任务仍由父控制器衔接，不能将排队状态呈现为资源已经处置。

## 委托事件

所有动作名称由 `FamilyAction` 联合类型固定，按钮均显式设置 `type`。控制器对点击使用最近的 `[data-action]`，对表单处理 `submit`，对字段处理 `input/change`；先检查所属挂载根、禁用状态及当前控制器快照，再处理动作。数据属性只用于定位，不能作为身份、版本或授权的权威来源。

| 动作                                           | 数据或事件                                                | 父控制器职责                                                        |
| ---------------------------------------------- | --------------------------------------------------------- | ------------------------------------------------------------------- |
| `back/account/navigate`                        | `navigate` 附 `data-destination`                          | 走已存在且允许的家长路径                                            |
| `page-retry/notice-dismiss`                    | 点击                                                      | 真实重新读取或清除提示                                              |
| `children-open/children-retry/children-more`   | 点击                                                      | 打开选择器、重新读取或取下一页                                      |
| `children-select`                              | `data-child-id`                                           | 核对目标、清理旧上下文并切换                                        |
| `family-invite/family-invitation`              | 后者附 `data-invitation-id`                               | 只有真实能力就绪时进入对应流程                                      |
| `grants-refresh/grants-more/grant-add`         | 点击                                                      | 重新读取、分页或选择真实协同对象                                    |
| `grant-edit/grant-enable/grant-revoke`         | `data-child-id/grant-id/subject-id/subject-type/revision` | 读最新对象上下文、编辑或打开确认；不直接提交                        |
| `grant-scope/grant-purpose`                    | 复选框 `name=scopes/purposes`，`value` 为原业务枚举       | 更新控制器草稿，必要服务始终保留                                    |
| `grant-date/grant-plan-write`                  | `expiresDate/confirmPlanWrite`                            | 更新日期或独立写权限确认                                            |
| `grant-save`                                   | `#family-range-form` 的 `submit`                          | 立即 `preventDefault()`，只在此提交一次，不能同时在按钮点击再次提交 |
| `grant-confirm-check/grant-confirm-plan-write` | `authorizationConfirmed/confirmPlanWrite`                 | 更新确认草稿                                                        |
| `grant-confirm-enable/grant-confirm-revoke`    | 对象数据属性                                              | 再验当前快照后提交对应真实事务                                      |
| `consents-open/consents-refresh/consents-more` | 点击                                                      | 读取当前儿童同意与实际分页                                          |
| `consent-create`                               | `data-purpose/data-child-id`                              | 读取对应政策和验证能力，衔接独立同意流程                            |
| `consent-document/consent-revoke`              | `data-consent-id/data-purpose/data-child-id`              | 读取完整快照或确认单项撤回                                          |
| `consent-document-retry`                       | 当前文档弹层快照                                          | 使用控制器持有的真实同意标识重读                                    |
| `dialog-close`                                 | 点击或原生 `cancel/close`                                 | 处理取消、在途操作、返回与焦点恢复                                  |

保存表单另带 `data-org-id`，已有记录带版本；新配置的预期版本、实际组织、同意引用、独立写权限确认及幂等键仍由父控制器按最新契约构造。视图不重建业务请求 JSON。

## 视觉差异和验证边界

以390×844为移动基准，保留蓝白品牌、页首柔和曲线、开放家庭区、一个完整协同列表、独立用途入口和家长导航。320像素使用更紧凑边距；698像素扩大留白；960像素以上家庭与用途在左，授权列表在右，供1280/1440/1920桌面使用。

与参考截图的有意差异：删去示例人物及日期；真实家庭和邀请缺失时显示原因；新增对象验证入口；每对象补充真实用途、个人声线状态、受阻与待确认配置。真实长姓名、错误和待确认内容自然增高，允许滚动，不为塞进单一首屏缩小全文。页面采用三行网格，内容区单独滚动，底部导航按实际高度占位；字体使用相对单位，按钮和选择标签至少44像素，文字放大时可换行。

定向严格类型检查通过。`presentation.test.ts` 的9项独立期望检查通过；原6项展示用例中只调整了日期参数及实际时间显示预期，四用途和授权状态规则保持原样。新增3项用例覆盖非默认家庭时区及夏令时、日内17:00截止、当地零点前后一微秒与带偏移时间，以及未核验时区和缺少时间偏移时不推断浏览器时区。非默认时区用例先实际重现旧实现把巴黎午夜截止误记到次日的失败，再修正转绿。没有新增 DOM 结构镜像测试。

视图目录仍为14个文件，每个小于450行，代码行未超过120列；没有新增注释、`any`、请求、存储、事件监听或计时器。协同对象链接与纯弹层的前一项交接见[协同对象链接](../../product/recipient-links.md)，其8项边界测试结果仍适用，本轮没有修改链接模块。

定向测试命令与本项目执行方式保持一致：

```sh
cd /home/Akira/Projects/shenban/frontend
node --test --test-isolation=none --test-reporter=spec src/grants/view/presentation.test.ts
```

类型检查只以新增 `view/index.ts` 和 `view/presentation.test.ts` 为入口，使用项目的严格编译选项及实际依赖契约；没有运行或修补其他协作者未完成模块的全项目检查。CodeGraph已自动索引新增视图，实际查询返回了本次导出及调用关系。

没有启动服务、浏览器、Git或独立验收 Agent。父控制器挂载后仍需构建并实际核对320/390/430/698、1280/1440/1920视口、200%文字、键盘操作、弹层焦点和真实接口交互。没有把本次静态检查写成这些条件已经通过。

控制器实际进入构建后发现图标包的内部`src`导入不在公开导出路径内。已按本机安装包的`exports`改为`@phosphor-icons/web/regular/style.css`；`logs/family-page-build.log`记录完整构建通过。此修复不把未执行的浏览器交互记为通过。

首轮真实数据首屏观察发现浏览器默认正文边距导致双重滚动，邀请不可用原因也被重复拼接。已限定家庭页面清除默认边距并使内容区内部滚动，说明只显示一次。`logs/family-layout-first.log`记录320/390/430/698/1280/1440/1920宽的页面尺寸均无横向或整页纵向外溢；实际390与1440截图已查看，分别位于`outputs/product/family-390-layout.png`、`family-1440-layout.png`。这只证明本次首屏和滚动修整，完整交互仍继续验证。
