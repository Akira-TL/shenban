# 监护引导与建档事务

关联02号议题。测试边界继续采用已确认的真实应用接口与浏览器流程；本模块不把账号角色或复选框视为监护身份验证，也不把本机测试资料当成真实儿童。

## 一致提交

初始化采用两步：先准备一次建档提交，再创建儿童。准备阶段只保存操作者、请求摘要、验证引用、协议版本、用途选择和待提交标识，不保存儿童个人字段，不建立有效监护关系，也不显示授权完成。最终创建在一个数据库事务内写入儿童、家庭归属、监护关系、实际同意、审计和幂等结果；任一步失败全部回滚。

这样保留目标`POST /children`中的`verificationRef`与`consentId`，并解决同意记录又需要`childId`的前置环。准备返回的`consentId`只是保留的标识，最终提交前不是有效同意记录。

## 验证与协议来源

正式数据只接受配置的受信监护验证接口和经审阅的完整协议文本。验证接口以受保护的服务端连接核验操作者身份、验证引用、资料摘要、用途及有效期；前端不能传“已验证”或“已批准”字段代替结果。正式渠道与法律文本的真实验收仍分别属于65、66号。

本机开发允许明确的合成资料模式：由受控终端为指定账号和准确的虚构资料签发许可，服务端匹配摘要和期限。网页不能自行签发许可，模式开关不授予创建资格；不匹配的姓名年龄或其他账号均拒绝。该模式有明确水印，协议标题说明仅用于虚构资料测试，不能用来接入真实儿童。正式配置默认不接受合成许可，不以其通过记录替代真实验证。

## 页面与契约

引导入口为`/onboarding`，包含A01至A05。A01功能介绍静态；A02角色无默认选择且不授予权限；A03只收昵称、出生日期或年龄、性别及头像引用；A04必要和可选用途均默认未勾选，正文可读可返回；A05只有真实提交成功才出现。九款头像与照片处理由03号完整实现，此处的默认头像不冒充九款已齐备。

账号登录可用`/account?next=/onboarding`返回；只接受本机白名单目的地和无敏感资料的角色选择参数，不能形成开放重定向。昵称年龄等草稿只在当前引导内存中保存。刷新恢复只使用不含个人字段的操作标识，不能把未提交资料放入长期本地存储。

| 接口 | 请求与返回 |
| --- | --- |
| `GET /api/v1/onboarding/context` | 已登录监护人读取`available`、`dataOrigin`、`rules`、`documents`、`policyVersion`和`reason`；规则含`nicknameLimit`、`minAge`、`maxAge`、`timezone`，文档含`documentId`、`title`、`text`。不可用原因不能用示例协议兜底 |
| `POST /api/v1/onboarding/consents` | `operationId`、`profile`、`verificationRef`、`policyVersion`、`service`、`modelImprovement=false`；同`Idempotency-Key`准备，返回`consentId`、`operationId`、`expiresAt`及`status=prepared`，不代表同意已生效 |
| `POST /api/v1/children` | 目标档案字段加`verificationRef`、`consentId`，带同一`Idempotency-Key`；成功201返回实际儿童，准备过期、资料变化或验证失效则拒绝，重复请求返回同一资源 |
| `GET /api/v1/onboarding/operations/{operationId}` | 返回当前操作者的`prepared`、`completed`、`expired`状态及已提交的`childId`，供超时查询；不含个人草稿或验证秘密 |
| `GET /api/v1/children` | 返回实际有权儿童及稳定分页元数据，未关联为空；角色选择不允许跨家庭读取 |
| `GET /api/v1/children/{childId}` | 返回当前有权档案；无关联以安全404拒绝 |
| `GET /api/v1/children/{childId}/consents` | 返回实际生效的同意，不把准备结果当成已授权 |

新请求使用已建立会话、`X-CSRF-Token`和来源检查。创建及准备必须有`Idempotency-Key`；同键异载荷返回409，不能再次生成儿童。字段错误沿用统一422并定位字段，403不自动重试，服务失败不显示完成。

`profile`与创建字段为`nickname`、`birthDate?`、`ageYears?`、`gender=undisclosed`、`avatarAssetId?`。字符串按源规范处理，整数严格校验，日期按家庭时区计算年龄；同给年龄和生日时须一致。禁止主要表达情况、诊断标签、客户端所有者或验证状态字段。

儿童返回字段为`childId`、`ownerFamilyId`、`nickname`、`birthDate`、`ageYears`、`gender`、`avatarAssetId`、`status`、`revision`、`createdAt`、`updatedAt`、`createdBy`、`dataOrigin`、`capabilities`。`dataOrigin`为`synthetic`或`real`，能力列表由服务端计算。当前合成资料可以文字、短语及研究示例表达，不开放真实儿童音频采集；08、09号接入正式录音链路和对应授权后再开放。

## 取消、失败与恢复

准备前返回或取消只改当前草稿，不创建业务数据。准备后修改资料须重新准备，旧标识不能用于不同资料。最终提交期间禁重入；网络结果未知时查询操作状态，不能宣称已取消或盲目使用新幂等键创建。只有`completed`并读到有权儿童才展示A05。查看协议不勾选同意，返回保留当前非持久草稿。

完成后跳转`/?childId=...`。表达页先核验该儿童上下文，显示真实昵称及数据性质；失权或加载失败不显示旧儿童，也不启动录音。个人档案、声线或后续完整表达模块不会因创建成功自动宣称就绪。
