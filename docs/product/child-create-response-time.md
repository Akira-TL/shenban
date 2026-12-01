# 儿童建档响应时间修复

日期：2026-12-01。修复范围仅为 `src/shenban/product/children/routes.py` 的 `create_child` 处理器、新增 `tests/product/test_child_create_response_time.py` 及本文。不修改 `update_child`、归档或其它处理器，不修改业务服务、模型和幂等规则。

## 缺陷与最小修改

`POST /api/v1/children` 原先在 `registration.create()` 执行前生成响应元数据。创建事务随后生成儿童的 `updatedAt`，因此推进中的时钟会使 `meta.serverTime` 早于已经提交的业务事实。

先保留原有 `response_meta()`，以便将同一请求标识传入创建事务和审计。仅在 `registration.create()` 返回、原版本赋值完成后新增：

```python
meta.server_time = access.clock()
```

服务返回前已经退出 SQLite 事务上下文。新时间只用于本次响应，不改变儿童标识、创建时间、更新时间、版本、关联、同意、请求关联或原键重试的业务事实。

## 真实入口回归

新增测试复用 `consent-response-time` 的推进时钟技法：每次服务器取时前进1毫秒，重试前额外推进5秒；没有修改系统时钟。测试仅继承不含测试方法的 `ProductTestCase`，使用真实应用入口、独立临时 SQLite、实际 Cookie 会话、合成建档许可、必要同意准备及公开创建接口，没有模拟建档响应或直接写入儿童记录。

首先新增首次创建用例，在旧处理器上实际失败：响应时间为 `2026-12-01T08:00:00.020000Z`，公开 GET 读到的儿童更新时间为 `2026-12-01T08:00:00.024000Z`，响应早4毫秒。该差值由推进时钟产生，只用于重现取时顺序缺陷，不代表运行服务的实际延迟。

单点修复后，两个定向用例通过：

| 用例     | 独立预期与实际核对                                                                                                                                                              |
| -------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 首次创建 | POST 为201，公开 GET 读到相同完整儿童事实，创建者和版本正确，请求头与响应请求标识一致；`serverTime >= updatedAt`                                                                |
| 原键重试 | 相同确认内容和原键两次均为201；完整儿童事实、标识、创建时间、更新时间和版本保持相同；本次响应时间更新且不早于更新时间；公开 GET、儿童列表及原建档操作读取一致，列表仍只有原儿童 |

两次请求的请求标识不同，重试没有通过改写历史 `updatedAt` 来满足时间约束。测试响应均由强类型 `ApiReply` 和实际项目模型解析，不使用未结构化响应替身。

## 校验与接续

已通过新增测试文件的2项真实 `TestClient` 回归，以及指定路由文件和新增测试文件的 Ruff、格式检查、严格 mypy。测试在授权的提权环境执行，并持续轮询同一执行会话；没有运行全套测试。

复现命令：

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync \
  -m unittest tests.product.test_child_create_response_time -v
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync \
  ruff check src/shenban/product/children/routes.py tests/product/test_child_create_response_time.py
MYPYPATH=src PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync \
  mypy --strict --explicit-package-bases --cache-dir=/dev/null \
  src/shenban/product/children/routes.py tests/product/test_child_create_response_time.py
```

以上为作者通过应用入口执行的合成资料回归，不是独立验收或正式监护资格验证。没有执行 Git、启停服务、启动浏览器或修改议题。运行服务的统一重启与实际 HTTP 跟进由父 Agent 接续。
