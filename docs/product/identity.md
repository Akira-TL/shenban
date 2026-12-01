# 受控身份与会话接入

日期：2026-11-30，关联 [01号议题](../../.scratch/all-end-integration/issues/01-identity.md)。本设计定义当前本机受控身份实现，不将其等同于已经获准的监护身份渠道；后者仍须完成 [65号真实验收](../../.scratch/all-end-integration/issues/65-identity-evidence.md)。

## 接入与存储

在本机使用SQLite保存独立身份、账号角色、一次性登录凭证及可撤销的短期会话。可信运维入口创建身份并签发短期凭证，浏览器只能交换凭证，不能提交角色、验证结果或任意用户标识授予自己权限。此入口不开放为匿名HTTP注册或角色模拟切换。

凭证和会话使用32字节安全随机值，只持久保存摘要；原凭证只在受控签发时交付一次。初始工程配置为凭证5分钟、会话8小时，可配置而非已批准的生产期限。正式身份提供方以后通过同一会话边界接入，真实监护关系仍是独立验证对象。

会话通过仅限HTTP读取的Cookie携带，设置`SameSite=Strict`和根路径；正常配置使用`Secure`和`__Host-`名称。明文HTTP仅在明确本机启动模式下允许使用另一Cookie名称，不能继承到外部部署。敏感响应禁止缓存；写请求检查来源与会话防跨站请求令牌，退出在服务端撤销会话。

## 页面与接口契约

账号页面为`/account`。它提供凭证输入、读取当前账号及服务端可用身份、退出和返回表达的真实操作，不承担监护建档。初始角色由受控签发入口绑定，页面不默认选择或添加角色。

| 请求                                                                 | 结果                                                                         |
| -------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| `POST /api/v1/session/login`，正文仅`credential`                     | 交换有效且未使用的凭证，设置Cookie，返回当前身份及会话元数据；错误不回显凭证 |
| `GET /api/v1/me`                                                     | 返回真实当前账号、角色、能力、成员关系和监护儿童标识；没有会话返回401        |
| `POST /api/v1/session/logout`，正文`sessionId`，请求头`X-CSRF-Token` | 只撤销当前会话并删除Cookie；旧会话再次读取身份被拒绝                         |

成功响应为`data`与`meta`。身份数据字段为`userId`、`identityProvider`、`identitySubject`、`displayName`、`status`、`verifiedAt`、`roles`、`memberships`、`guardianChildIds`、`capabilities`。供应方与主体的组合唯一，本机受控主体稳定关联原账号，不以显示名称合并身份。会话元数据包含`requestId`、`serverTime`、`sessionId`、`sessionExpiresAt`、`csrfToken`。账号角色并不自动产生监护关系、机构资格或儿童数据权限；未建立的关系列表确实为空。

角色字面量为`child`、`guardian`、`therapist`、`collaborator`、`teacher`、`algorithm`、`annotator`、`support`、`reviewer`、`release_executor`、`admin`。前端中文展示对应儿童、监护人、康复师、协同人员、教师、算法研发、数据标注、运营支持、审核员、发布执行人及管理员。角色能力由服务端计算，机构和逐对象授权在后续明确议题中接入。

错误响应采用源规格的`error.code`、`message`、`fieldErrors`、`retryable`、`requestId`。凭证无效、过期或已使用返回401 `SESSION_EXPIRED`；非当前会话、跨站来源或缺少防跨站令牌返回403 `GRANT_DENIED`；未知字段与格式错误返回422 `VALIDATION_FAILED`；高频无效交换返回429 `RATE_LIMITED`及`Retry-After`。

前端只在内存持有会话元数据，不使用本地存储保存凭证、会话或用户资料。请求失效恢复到登录输入，退出清空当前账号；提交期间禁重入，错误保留必要输入但不写日志或回显秘密。

## 验证

通过应用HTTP入口配合真实临时数据库验证：未认证、有效交换、凭证重放、过期、角色篡改、错误来源、缺失令牌、错误会话、退出后失效与限流。浏览器另验证实际登录、可用身份展示、刷新恢复及退出。测试身份由受控入口签发，不通过修改Cookie、调试角色列表或伪造监护状态替代。

随机值与常量时间比较使用 [Python标准库文档](https://docs.python.org/3.14/library/secrets.html) 的现有能力；会话Cookie、退出撤销及缓存处理依据 [OWASP会话管理说明](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)。这些技术保护不等于正式身份、监护或保留策略已经获准。

## 本机运行与签发

构建并启动使用项目入口：

```sh
bash scripts/web/start.sh
```

此入口只绑定回环地址，明确启用本机HTTP Cookie模式。直接部署应用时默认要求安全连接，不能把本机模式转用于外部主机。数据库默认位于本机输出目录，不加入Git；正式环境使用获准的独立数据库和身份渠道。

由受控运维终端签发工程凭证：

```sh
bash scripts/product/identity.sh --name '本机研究账号' --role guardian \
  --credential-output outputs/product/private-login.txt
```

文件使用仅当前用户可读写权限，存在时拒绝覆盖；终端只显示文件路径及到期信息。凭证有效期内在`/account`输入一次，输入成功后字段清空。它只建立受控账号，不自动建立监护关系，不验证真实儿童资料。测试账号及输出目录不作为生产资料迁移。

已有账号再次登录时使用`--user-id`重新签发，不能同时传名称或角色；新凭证回到原用户标识和原角色，不会创建空账号或丢失后续关联资料。旧版本机身份表升级时补充供应方及主体字段，保持已有用户、凭证和会话关联不变。

用户已于2026年11月30日明确允许Agent仅为本机声伴测试自动输入自己签发的临时凭证。该授权不包含个人密码、其他网站、真实监护验证或扩大浏览器范围。

当前实际接口说明见 [运行中接口结构](../openapi/product-current.json)。2026年12月1日从本机运行服务的 `/openapi.json` 更新，包含40条路径、106个结构定义，覆盖已实现的身份、儿童、同意、授权、机构成员、审计和受控录音接口，以及保留的研究接口。数量按运行接口路径统计，不等同于需求书97组目标接口的完成度。受控录音读取也不代表公开录音上传、删除和训练任务接口已经完成。研究识别接口原有快照继续单独保存在 `docs/openapi/asr.json`。
