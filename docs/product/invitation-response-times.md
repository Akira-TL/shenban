# 邀请写接口的响应时间

核查日期：2026年12月1日。实现范围为邀请路由及三项推进时钟回归。

## 问题与最小修复

创建、接受和撤销邀请三条写路由均在调用业务服务前通过 `response_meta` 生成 `meta.serverTime`。业务服务后续取得的新时间用于实际事务，因此在每次前进1毫秒的时钟下，响应时间早于响应所描述的写入时间。

| 写接口 | 原实现的真实回归结果 | 修复后的时间关系 |
| --- | --- | --- |
| `POST /api/v1/ops/members` | `updatedAt=08:00:00.027Z`，`serverTime=08:00:00.023Z` | `data.updatedAt <= meta.serverTime` |
| `POST /api/v1/invitations/{invitationId}/accept` | `acceptedAt=08:00:00.038Z`，`serverTime=08:00:00.034Z` | `data.acceptedAt <= meta.serverTime` |
| `POST /api/v1/ops/member-invitations/{invitationId}/revoke` | `updatedAt=08:00:00.034Z`，`serverTime=08:00:00.033Z` | `data.updatedAt <= meta.serverTime` |

表中原始失败时间均为2026年12月1日的协调世界时。每条路由仅在原业务服务成功返回后增加一次 `meta.server_time = access.clock()`，不重新生成整份元数据。

`requestId` 仍在写事务开始前创建，并原样传入业务服务供同事务审计使用；响应头 `X-Request-ID` 与该标识保持一致。原有操作标识、版本号、跨站请求伪造防护、身份与机构作用域、来源检查、幂等处理及错误响应路径均沿用既有逻辑。

邀请列表、上下文、详情、创建或撤销操作恢复、接受操作恢复等读取路由已在业务读取完成后生成响应元数据，本次保持原样。

## 测试与实际结果

新增文件为 `tests/product/organizations/test_invitation_response_time.py`，共三项测试。测试通过 `create_app(product_clock=self.advancing_clock)` 注入每次调用前进1毫秒的时钟，使用真实 `TestClient`、临时 SQLite 数据库、真实登录会话和防伪令牌。接受测试创建真实邀请，再签发并消费本机受控身份核验证据，不替换业务返回。

按创建、接受、撤销依次进行单项失败、最小修复和通过验证。原始失败结果追加保存在 [红灯日志](../../logs/invitation-response-time-red.log)，分别记录三项时间顺序断言失败；[绿灯日志](../../logs/invitation-response-time-green.log) 保留通过记录，最后一次完整定向执行为 `Ran 3 tests in 8.105s`、`OK`。

最终执行命令：

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync -m unittest tests.product.organizations.test_invitation_response_time
```

全部 `TestClient` 调用均通过获授权的沙箱外本机执行进行；观察超时后继续轮询原会话，没有重启测试。两个代码文件均通过 Ruff、Ruff 格式化、严格 mypy 和全部代码行不超过120列的检查，未扩大测试范围。

## 公共契约与交接

接口路径、请求与响应结构没有变化。成功写响应中的 `meta.serverTime` 改为业务服务完成后的时钟采样值，前端可据此检查本次结果的更新时间或接受时间不晚于响应时间。回执仍表示相应操作的历史事实，当前成员状态须另行读取。

创建、接受和撤销按独立接口分别修复并提交，三个定向用例通过。运行服务重载和客户端时间校验单独记录；本机证据不替代正式身份渠道验收。
