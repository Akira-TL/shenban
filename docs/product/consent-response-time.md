# 追加用途同意的响应时间

`POST /api/v1/children/{childId}/consents` 的路由实现已改为在同意服务返回、事务提交完成后重新读取服务器时钟，填入响应的 `meta.serverTime`。修改仅位于 `src/shenban/product/consents/issuance/routes.py`，没有改变同意事实、操作标识、版本、请求关联或幂等规则。

## 已复现的真实请求

此前本人授权客户端自测中的一条实际请求返回201，但响应时间早于同意记录的更新时间：

| 项目              | 实际记录                                                              |
| ----------------- | --------------------------------------------------------------------- |
| 执行标识          | `107c735f-f14f-4f0b-b20f-41a9343abd7c`                                |
| 方法及路径        | `POST /api/v1/children/71da9464-5e86-47b1-a203-a7d888cb3b89/consents` |
| 账号              | `b4ea931e-55ce-4d70-9ac9-eeadb3f4e12b`                                |
| 儿童              | `71da9464-5e86-47b1-a203-a7d888cb3b89`                                |
| 用途及资料来源    | `model_improvement`、`synthetic`                                      |
| 请求标识          | `17816744-fc02-4e4a-ae36-14b25de2eb1d`                                |
| 同意标识          | `4251193b-5878-4893-8d17-8d0ce0d145cf`                                |
| `meta.serverTime` | `2026-12-01T09:17:02.840614Z`                                         |
| `data.updatedAt`  | `2026-12-01T09:17:02.842606Z`                                         |
| 差值              | 响应时间早1.992毫秒                                                   |

来源为 `logs/grant-client-live.log` 的实际POST和“外部同意创建响应时间”记录，以及 `outputs/product/grant-client-metadata-107c735f-f14f-4f0b-b20f-41a9343abd7c.json`。此说明不保存临时凭证、Cookie、核验引用、会话验证值或完整私有响应。以上均为本机合成测试资料，不是正式身份或用途资格验证。

## 原因与单点修复

路由先调用 `response_meta()` 生成本次请求标识和响应时间，再调用同意服务。新同意的 `updatedAt` 在后续事务中取时，因此推进中的服务器时钟会使原响应时间落后于提交记录。此前固定时钟测试无法区分这两个取时位置。

请求标识仍需提前传入服务以关联事务和审计。修复保留这一步，在 `service.create()` 返回后仅重新赋值 `meta.server_time = access.clock()`，其余字段维持原有赋值。服务返回前已经退出SQLite事务上下文；相同键返回历史事实时也重新生成本次响应时间，不改写历史事实的创建时间、更新时间或版本。

## 推进时钟回归

新增测试文件为 `tests/product/consents/test_issuance_time.py`，只继承不含测试用例的 `ProductTestCase`，没有继承或重复执行既有完整同意测试类。测试使用真实 `create_app`、`TestClient`、独立临时SQLite数据库和实际Cookie会话。语音边界沿用已有的拒绝调用模型实现，同意业务没有被替换。

测试时钟每次取时推进1毫秒；相同键重试前额外推进5秒，均为注入测试时钟，没有修改系统时间。监护账号角色、身份主体、儿童、用途、资料来源、关联版本和私有测试许可逐项核对，之后通过公开POST创建同意，再通过公开GET读取实际提交结果。响应使用强类型模型解析，没有直接写数据库伪造同意。

| 回归用例   | 检查内容                                                                                                                                                                          |
| ---------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 新增同意   | 201；请求头与元数据的请求标识一致，操作标识和版本正确；公开GET与提交事实一致；响应时间不早于实际提交记录的更新时间                                                                |
| 相同键重试 | 两次均201；每次响应时间均不早于更新时间；新响应时间推进；请求标识更新而操作标识、同意标识、更新时间和原事实保持不变；当前记录及原操作回执仍为原事实，历史列表只有一项对应用途同意 |

首次先运行新增用例，在未修复路由时得到失败：响应时间为 `2026-12-01T08:00:00.043000Z`，公开GET读取的已提交更新时间为 `2026-12-01T08:00:00.051000Z`，稳定表现为响应早8毫秒。该差值由推进时钟产生，用于锁定相同的时间顺序缺陷，不冒充原运行服务的1.992毫秒。

加入单点修复后，两个回归用例均通过。失败与通过记录分别保存在 `logs/consent-response-time-red.log`、`logs/consent-response-time-green.log`。测试按要求在沙箱外运行，并持续轮询各自同一终端会话直至结束。

在仓库根目录执行：

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync -m unittest tests.product.consents.test_issuance_time -v
MYPYPATH=src PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync mypy --strict --explicit-package-bases --cache-dir=/dev/null src/shenban/product/consents/issuance/routes.py tests/product/consents/test_issuance_time.py
uv run --no-cache --offline --frozen --no-sync ruff check src/shenban/product/consents/issuance/routes.py tests/product/consents/
uv run --no-cache --offline --frozen --no-sync ruff format --check src/shenban/product/consents/issuance/routes.py tests/product/consents/
```

`MYPYPATH=src` 和 `--explicit-package-bases` 明确本仓库源码与测试包的映射，避免同一文件被识别为不同模块；没有修改全局类型检查配置。

本轮未修改其他同意、儿童、邀请或前端接口，没有更改主应用、议题、Git或服务状态。父 Agent 统一重启后仍需在运行服务上验证新创建响应的时间关系，本轮应用入口回归不记为重启后的实际HTTP验证。
