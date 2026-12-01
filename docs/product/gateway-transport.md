# 受信网关共同传输层

`shenban.product.gateway.GatewayTransport` 通过HTTPS向受信服务发送`POST`请求，使用JSON传输结构化数据，复用监护网关既有的传输限制。监护建档、用途同意及后续调用方继续各自核验来源、身份绑定、用途、版本和证据期限；传输成功只表示响应符合传输及模型约束。

## 接口

```text
GatewayTransport(
    root: str | None,
    token: str | None,
    *,
    failure: Callable[[], ProductError],
    denied: Callable[[], ProductError],
)

post[Model: ApiModel](
    operation: str,
    query: ApiModel,
    model: type[Model],
    *,
    verify: bool = False,
) -> Model
```

调用方提供根地址、服务凭据，以及生成本领域不可用和核验拒绝错误的两个函数；错误函数不得包含凭据、响应正文或原始地址。每次调用传入固定操作路径、强类型请求和响应模型，使用字段别名序列化并严格校验响应。

操作路径必须匹配 `[a-z]+(?:/[a-z]+)*`，允许 `context`、`verify`、`consents/context`、`consents/verify` 等仅含小写字母的段。拒绝完整地址、绝对路径、空段、点段、转义、查询、片段及控制字符；不得从用户输入拼接操作路径。根地址必须使用 HTTPS，具有主机及合法端口，不得含用户信息、查询、片段、空白或不可打印字符。末尾斜杠规范化后再追加操作路径，重定向一律拒绝。

## 传输与错误约束

- 单次请求保持 10 秒超时，不自动重试或跟随重定向。
- 服务令牌必须非空、仅含可打印的美国信息交换标准代码（American Standard Code for Information Interchange, ASCII）字符且不含空白，放在 `Authorization: Bearer ...` 标头；请求明确使用 JSON 并只接受未经内容编码的响应。
- 响应只接受成功状态及 `application/json` 或 `application/*+json` 媒体类型；`Content-Encoding` 缺省或 `identity` 才可读取。
- 响应体最多 1 MiB；拒绝重复、非 ASCII 十进制、超过上限或与实读长度不一致的 `Content-Length`，满额读取后仍未关闭的响应同样拒绝。
- `verify=True` 时，401、403 映射到 `denied()`；其他状态、地址或凭据错误、连接及协议错误、响应大小或格式错误、模型校验失败映射到 `failure()`。远端错误响应会关闭，不读取或转发正文；底层异常不作为对外错误链输出。

`GuardianGateway._post` 保留原签名，四个固定操作经共同层发送，只有 `verify` 与 `consents/verify` 设置 `verify=True`。原来的 `GUARDIAN_GATEWAY_UNAVAILABLE`、`GUARDIAN_VERIFICATION_DENIED`、不可用上下文以及真实来源与证据核验逻辑保持原样。

## 验证边界

验证使用既有建档与用途测试，以及只替换 `urllib.request.HTTPSHandler.https_open` 外部连接边界的传输检查，同时阻断明文连接；真实的请求构造、响应解析、重定向处理和业务核验继续运行，不替换业务网关方法、授权结果或数据库结果，不进行真实网络外发。迁移后若测试补丁仍指向 `shenban.product.children.gateway.build_opener`，应由测试维护方将补丁迁移到 `shenban.product.gateway.build_opener`，不放宽业务断言。

这些检查不证明真实身份服务、协议批准或机构邀请渠道已完成接入；相应真实条件继续由原议题验收。

## 本轮验证记录

2026-12-01：两个源码文件的 Ruff 格式检查、120 列规则及严格 mypy 检查通过，记录位于 `logs/gateway-transport-static.log`。

既有建档、用途签发、用途分页、建档许可入口和用途许可入口共 47 项测试通过，使用需要沙箱外执行的本机 `TestClient`，记录位于 `logs/gateway-transport-regression.log`。复现命令：

```sh
uv run --no-cache --offline --frozen --no-sync -m unittest \
  tests.product.test_onboarding \
  tests.product.test_consent_issuance \
  tests.product.test_consent_paging \
  tests.product.test_onboarding_cli \
  tests.product.test_consent_permission_cli -v
```

另通过标准输入运行 15 项临时传输检查，未新增或修改测试文件，记录位于 `logs/gateway-transport-boundaries.log`。检查覆盖四个操作的路径和请求、危险路径及配置拒绝、重定向无第二次连接、401/403 分类、媒体类型和内容编码、声明长度及 1 MiB 边界、严格 JSON 校验、安全错误，以及监护和用途证据的身份、来源、批准、暂定规则、确认与有效期约束。既有测试未发现指向旧连接工厂的补丁。
