# 授权管理上下文

日期：2026-12-01。05号议题的只读辅助接口，为 H09 提供实际主监护关系和家庭时区。本文不改变05号的完整范围，也不新增06号的家庭邀请或共同监护能力。

## 接口与冻结契约

`GET /api/v1/children/{childId}/grant-management-context` 使用当前身份会话，路径标识必须是有效 UUID；不需要对象标识、同意标识、写入凭证或分页参数。

响应为 `ApiReply<GrantManagementContext>`，`data` 只包含以下字段：

| 字段 | 类型及含义 |
| --- | --- |
| `childId` | 字符串；实际儿童标识 |
| `guardianId` | 字符串；本次重新核验的当前身份标识 |
| `relationshipId` | 字符串；服务器实际主监护关系的标识 |
| `relationshipRevision` | 大于等于1的整数；实际关系版本 |
| `relationshipRole` | 固定为 `primary` |
| `relationshipVerified` | 固定为 `true`，仅在当前主监护关系核验通过后返回 |
| `timezone` | 实际所有家庭记录中的时区，经标准库 `ZoneInfo` 验证 |
| `dataOrigin` | `synthetic` 或 `real`；来自已核验儿童的资料来源 |

`meta` 使用只读上下文约定：`revision=null`、`operationId=null`、`nextCursor=null`、`hasMore=false`。`serverTime` 在服务方法完成读取并退出事务后生成；响应使用既有 `no-store` 及请求标识头。

不返回监护验证引用、同意证据、口令、令牌、文件路径、邀请数据或机构成员数据。

## 实现与权限

新增模型位于 `src/shenban/product/grants/models.py`；读取入口为 `GrantService.management_context(session, child_id)`，位于同目录 `service.py`；路由在既有 `mount_grants` 中注册。

方法开启同一连接上的只读事务，首先调用既有 `GrantService.owner(connection, session, child_id)`。该调用通过既有身份存储重新核验当前会话，再经 `owner_scope` 验证监护角色、家庭主监护人、实际已验证主监护关系、验证时刻、未归档关系、活动儿童和资料来源。没有重新构造 `IdentityStore`，也没有在读取事务中运行身份存储初始化或建立新的写事务。

关系标识和关系版本直接取自上述核验结果。既有 `createdBy`、`guardianChildIds` 或账号角色标签都不能替代主监护事实。随后通过儿童的实际 `owner_family_id` 读取 `product_families.timezone`，与关系核验共享同一事务快照；不使用默认时区，不从创建者或前端状态推定家庭。

时区值缺失、不是字符串，或不能被 `ZoneInfo` 识别时返回503及可操作的中文说明，不回显非法时区值或底层文件路径。不存在有效归属关系时仍由原所有权检查拒绝，不把无权对象转换为时区配置错误。

本接口不要求必要服务同意仍有效。主监护人撤回服务后仍可读取管理事实，并通过原接口撤回对象授权。对象配置创建、扩展和启用仍使用原方法的用途同意和政策检查，没有因此获得豁免。

前端可将本响应与同一次有效身份会话及所选儿童关联，取得主监护关系后使用身份接口的实际 `displayName` 呈现主监护人。关系版本用于辨认读取事实；后续读取和写入仍由服务器实时重验，客户端不能凭旧上下文自授权限。

## 响应边界

| 状态 | 情形 |
| --- | --- |
| 200 | 当前会话、主监护关系、家庭归属、儿童状态、资料来源及家庭时区通过核验 |
| 401 | 会话无效、已退出、过期或账号停用 |
| 403 | 当前身份不具备监护管理角色 |
| 404 | 跨账号、非主监护、未验证或已撤销/归档关系、未到验证时刻、非活动儿童、家庭归属不符或合成资料关闭 |
| 422 | 路径儿童标识格式无效，沿用既有参数校验 |
| 503 | 已通过所有权核验，但家庭时区缺失或无效 |

共同监护关系即使仍出现在儿童关联清单中，也不能调用本主监护管理入口。接口不建立新关系或家庭邀请。

## 实际验证

测试文件为 `tests/product/grants/test_management_context.py`。全部请求通过真实 `TestClient`、临时 SQLite 和现有真实建档接口执行；资料为明确标记的合成测试资料，没有伪造上下文响应或模拟授权成功。测试请求按任务要求使用提权执行，并持续轮询原执行会话。

先写正常读取用例，红阶段实际因新路由不存在返回404而失败；最小实现后通过。随后补写时区边界，空时区、未知时区和非法绝对路径实际因返回200而失败，再加入 `ZoneInfo` 校验转绿。

最终10项测试通过，覆盖：

1. 同一会话身份、实际建档儿童和数据库随机关系标识一致；关系版本随服务器事实返回，非默认 `Europe/Paris` 家庭时区原样返回。独立严格响应模型禁止额外字段，并核对只读元数据和缓存头。
2. 空时区、未知时区、非法绝对路径返回503，不暴露输入中的路径。
3. 没有对应主监护关系的监护角色返回404，只有管理员角色返回403；角色标签不产生监护权。
4. 共同监护、待验证、已撤销、缺少验证时刻、验证时刻在未来及已归档关系拒绝读取；其中共同监护仍可出现在身份关联清单，但不能获得主监护管理事实。
5. 归档儿童和家庭主监护人改变后拒绝读取，即使儿童创建者和身份关联清单仍指向原操作者。
6. 现有会话对应账号停用后返回401。
7. 真实退出会话后返回401。
8. 同一测试会话在关闭合成资料的应用配置下返回404。
9. 使用推进时钟，响应时间等于读取完成后最后一次服务器时刻；若先生成元数据再读取，断言会失败。
10. 必要服务撤回后仍可读取相同管理上下文并真实撤回对象授权；重新启用仍被原同意规则拒绝。

作为随机关系标识和异常状态的独立证据，测试按任务约定直接读取或调整临时数据库中的关系和家庭记录；对外行为始终通过实际接口断言。没有接入正式身份渠道或验证家庭邀请能力。

日志为 `logs/grant-management-context-red.log` 与 `logs/grant-management-context-green.log`。最终绿阶段为10项通过；Ruff 与严格 mypy 仅检查指定三个生产文件及新增测试文件，没有修改其它模块。

复现命令：

```sh
uv run --no-cache --offline --frozen --no-sync -m unittest tests.product.grants.test_management_context -v
uv run --offline --no-sync ruff check src/shenban/product/grants/models.py \
  src/shenban/product/grants/service.py src/shenban/product/grants/routes.py \
  tests/product/grants/test_management_context.py
uv run --offline --no-sync mypy --strict --no-incremental --cache-dir=/dev/null \
  src/shenban/product/grants/models.py src/shenban/product/grants/service.py \
  src/shenban/product/grants/routes.py tests/product/grants/test_management_context.py
```

没有修改原有模型或方法、前端、应用挂载入口、所有权检查、其它协作者模块或议题状态；没有调用 Git、启停服务或启动浏览器。父 Agent 后续统一重启并接入 H09 与客户端。
