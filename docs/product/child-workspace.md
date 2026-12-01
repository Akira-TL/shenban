# 主监护人激活的单儿童会话

主监护人在 H02 核对孩子并明确确认后，服务端用独立的儿童账号和会话替换当前浏览器的成人会话。其他设备保有各自的会话。07 号交流场景和 32 号绘本阅读共用同一鉴权函数，账号角色、页面选择、地址中的儿童编号或匿名研究会话都不能授予儿童资料访问权。

## H02 激活与 C01 恢复

接口已使用 `mount_child_workspace(router, access)` 接入产品路由，完整地址为 `/api/v1/session/child`。请求均使用同源会话 Cookie。读、写成功响应均为 `200`，并带 `Cache-Control: no-store`。

| 场景 | 请求 | 响应与前端动作 |
| --- | --- | --- |
| 检查当前模式 | `GET`，不带查询参数 | 已登录的监护账号处于成人模式时，`data` 为 `null`。取回的元数据属于当前会话。H02 可继续选择和核对孩子 |
| 确认进入 | `POST`，正文只需 `{"childId":"所选儿童 UUID","confirmed":true}`，带当前 `X-CSRF-Token` | 返回儿童投影并替换 Cookie。H02 清空成人资料、旧请求和旧提交令牌，再进入 C01。选择卡片或改变角色标签不会执行激活 |
| 儿童页刷新 | `GET` | 返回绑定的单一儿童。C01 和阅读页从此结果取儿童编号、昵称及家庭时区，写入时使用当前会话的跨站请求伪造（Cross-Site Request Forgery, CSRF）防护令牌 |
| 激活响应丢失 | 先 `GET` | 已取得新 Cookie 时可恢复同一儿童及当前令牌。需要重复提交时，仅可用儿童会话的令牌确认原儿童。仍持旧成人 Cookie 且原事务已提交时返回 `401`，回既有账号验证。若仍是有效成人会话，`data:null` 表明本浏览器尚未进入儿童模式 |
| 退出或重新登录 | 原有 `POST /api/v1/session/logout`，正文传自己的 `sessionId`，带自己的 `X-CSRF-Token` | 服务端撤销该会话并清除 Cookie。对仍可认证的儿童会话，即使工作区权限已撤回，也可执行退出。返回成人工作区需要新的账号登录凭证。直接用新凭证重新登录成功时，服务端也会撤销本浏览器被替换的儿童会话 |

`data` 非空时仅含五个字段。儿童投影不返回监护人标识、家庭标识、联系方式、同意编号、样本或音频。

| 字段 | 取值 |
| --- | --- |
| `childId` | 当前绑定儿童的实际标识 |
| `nickname` | 该档案的当前昵称 |
| `timezone` | 所属家庭当前有效的时区 |
| `capabilities` | `["expression.text", "expression.phrase", "reading"]`，分别供文字、短语及绘本入口使用。书籍、媒体和具体业务操作还要通过相应接口校验 |
| `dataOrigin` | `synthetic` 或 `real`，沿用儿童档案和必要服务同意的来源 |

`meta` 复用既有 `SessionMeta`，含 `requestId`、`serverTime`、`sessionId`、`sessionExpiresAt`、`csrfToken`。页面从响应元数据读取令牌，避免将会话秘密放入地址、浏览器持久存储或日志。收到 `401` 时重新验证身份。收到 `403` 或 `404` 时清除当前儿童的私有页面状态。缺少明确确认或夹带额外请求字段时返回 `422`。

## 场景与阅读的共用鉴权

```python
from shenban.product.child_workspace.access import require_child_activity

activity = require_child_activity(connection, settings, identities, session, child_id, now)
```

调用方从现有 `ProductAccess.session(request)` 或 `ProductAccess.write(request)` 获取会话，在**读写业务记录的同一 SQLite 事务**内调用。传入字符串形式的儿童标识。读取使用一致的读事务，修改在写事务取得锁后重验。鉴权失败抛出既有的 `ProductError`，调用方直接结束操作。

返回的 `ChildActivity` 含 `child_id`、`family_id`、`primary_guardian_id`、`actor_id`、`data_origin`、`timezone`。成人操作的 `actor_id` 是实际主监护账号。儿童操作的 `actor_id` 是该儿童的独立受限账号，同一儿童在不同设备上的合法激活沿用这个账号，各设备分别持有自己的会话。

未激活时，只有当前有效主监护人可以为该儿童使用这两个模块。检查涵盖当前账号与会话、活动儿童档案、所属家庭、已验证且未归档的主监护关联和当前有效的必要服务同意。合成来源须显式启用并匹配 `local_research`。正式来源还要求经过核验的正式监护身份。旧的普通账号和档案继续依照持久化事实判断。旧账号单有儿童角色时不能进入儿童工作区。

## 激活、失权与并发

激活在单个写事务内建立或读取该儿童的受限账号，创建独立会话，绑定发起的成人会话、儿童、所属家庭、主监护关联及版本、必要同意及版本，并撤销该成人会话。受限账号仅有 `child` 角色，不继承组织成员资格、其他儿童或成人登录凭证。数据库保存随机会话令牌的摘要。重复确认同一儿童直接读取现有绑定，既不签发新令牌，也不从数据库恢复明文。

儿童会话的期限取原成人会话与当前必要服务同意的较早截止时间。到期时刻即拒绝。每次访问重新核验账号、会话、原主监护关系和同意。监护人停用、关联归档或版本变化、同意撤回、替换、到期或来源不符，都会阻断旧儿童会话。关联或同意换成新版本后，需要主监护人重新确认激活。退出只撤销指定会话，持有同一份旧 Cookie 的客户端也会失效。

同一成人 Cookie 并发激活时，最多一个事务能替换它。已经撤销的成人 Cookie 不能再创建或恢复儿童会话。共享场景目录只提供系统内容，儿童私有场景与书架独立鉴权。研究页地址和外观上的角色切换均不会取得产品会话。

## 作者验证

以下命令使用真实 `create_app` 和进程内请求，每例使用独立的合成 SQLite 库。

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync -m unittest -v \
  tests.product.child_workspace.test_session \
  tests.product.child_workspace.test_authority \
  tests.product.child_workspace.test_consumers
```

覆盖双设备、并发激活、响应丢失、旧 Cookie、同会话重复与跨儿童拒绝、退出与重新登录，以及同意撤回、主关联归档、账号停用、期限、来源、旧角色和未绑定账号。场景写入核对实际操作者，书架读取保留真实空结果。验证范围是会话与访问权限。H02、C01 和阅读页的实际浏览器交互及正式身份渠道另行验收。

2026-12-02 在正式挂载的应用入口验证通过 15 项儿童会话用例，另通过既有账号登录恢复、退出时的会话与令牌匹配、登录禁止自授角色这 3 项回归。缩短既有同意期限后，`/me` 和儿童投影均返回新的较早截止时间，到达该时刻后都拒绝访问。11 个本次 Python 文件通过 Ruff、格式检查和严格 mypy 检查。

## 交接文件

| 目录 | 文件 |
| --- | --- |
| `src/shenban/product/child_workspace/` | [挂载入口](../../src/shenban/product/child_workspace/__init__.py)、[共用鉴权](../../src/shenban/product/child_workspace/access.py)、[会话及账号绑定表](../../src/shenban/product/child_workspace/schema.py)、[激活事务](../../src/shenban/product/child_workspace/service.py)、[路由和响应](../../src/shenban/product/child_workspace/routes.py) |
| `src/shenban/product/` | [既有会话读写接线](../../src/shenban/product/access.py) |
| `tests/product/child_workspace/` | [包入口](../../tests/product/child_workspace/__init__.py)、[测试准备](../../tests/product/child_workspace/support.py)、[会话与并发](../../tests/product/child_workspace/test_session.py)、[失权和旧库](../../tests/product/child_workspace/test_authority.py)、[场景与书架](../../tests/product/child_workspace/test_consumers.py) |
| `docs/product/` | `child-workspace.md` |
