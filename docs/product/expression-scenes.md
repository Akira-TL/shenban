# 儿童交流场景与短语接口

本模块承担07号的API-15、API-16：读取系统场景及儿童自定义场景，创建、编辑和删除自定义内容。保存场景不会录音、调用识别模型、产生确认文本、发起合成或播放；选择候选和取消仍由页面管理，未发送保存请求就没有持久化后果。

## 来源和内容

八个场景的名称和顺序来自儿童原包 C01-S1。原包 C01 的四个快捷按钮给出了“日常交流”的四句原文。其余七类在 C01 中没有逐句记录，本版按各场景编写和选用产品文案交付。表中短语按接口返回顺序列出。[C01 整合需求](../prd/20261129/声伴全端整合开发PRD_V1.0_20261129.md#page-C01) · [原包需求索引](../../outputs/requirements-20261129/声伴prd/声伴儿童端PRD_v3_完整包/声伴儿童端PRD_v3_20261129/需求索引.json) · [原包控件与短语记录](../../outputs/requirements-20261129/声伴prd/声伴儿童端PRD_v3_完整包/声伴儿童端PRD_v3_20261129/验收/当前页面观察.json)

| 系统场景 | 短语 | 选句依据 |
| --- | --- | --- |
| 日常交流 | 我想喝水、我想上厕所、我有点累、我想玩这个 | 四句均为原包 C01 按钮原文 |
| 在学校 | 老师好、我想上厕所、我没有听懂、请再说一次 | 第二句沿用原包日常短语，其余三句为学校场景产品文案 |
| 在家里 | 我回来了、我想休息、请帮帮我、我想喝水 | 第一句为家庭场景产品文案，后三句沿用既有基础表达 |
| 去购物 | 我想买这个、这个多少钱、请帮帮我、谢谢 | 第三句沿用既有基础表达，其余三句为购物场景产品文案 |
| 去医院 | 我不舒服、这里疼、我需要帮助、我有点害怕 | 第一句沿用既有基础表达，后三句为就医场景产品文案 |
| 在公园 | 我想玩这个、我想休息、请等一下、我们一起玩 | 第一句沿用原包日常短语，第二句沿用既有基础表达，后两句为公园场景产品文案 |
| 乘坐交通 | 我要下车、请等一下、我找不到路、请帮帮我 | 前三句为乘车场景产品文案，末句沿用既有基础表达 |
| 就餐 | 我饿了、我想喝水、我吃饱了、我不想吃这个 | 第二句沿用原包与既有表达共有的短语，其余三句为就餐场景产品文案 |

原表达首页的四句基础表达“我想喝水、我想休息、请帮帮我、我不舒服”现由 `BASIC_PHRASES` 保留，可通过 `GET /scenes/basic-phrases` 单独读取。[场景与基础短语目录](../../src/shenban/product/scenes/catalog.py)

## 挂载和鉴权

主应用先挂载 `mount_child_workspace(router, access)`，再挂载 `mount_scenes(router, access)`，前缀为 `/api/v1`。主监护人向 `POST /session/child` 提交目标 `childId` 与 `confirmed=true` 后，当前客户端收到绑定该儿童的新 Cookie。写场景时使用激活回执里的 `meta.csrfToken`。

儿童私有接口每次在同一读取或写入事务内调用统一入口：

```python
require_child_activity(connection, settings, identities, session, child_id, now)
```

会话从真实Cookie读取；写请求还验证来源与CSRF令牌。统一入口负责真实主监护资格、必要服务同意、资料来源及真实激活的单儿童会话；本模块使用其 `actor_id` 和 `data_origin` 形成持久事实。客户端自报的儿童、角色或机构不能替代此检查。幂等重试也先重验当前资格，历史成功不能恢复失效权限。

系统词条属于公共辅助表达内容，不绑定儿童；公开读取不要求登录、独立声线同意、模型改进同意或机构授权。关闭合成资料也不会隐藏公共词条。系统场景的 `childId=null`、`source=system`；其 `dataOrigin=real` 表示真实公共内容来源，不代表任何真实儿童资料。系统标识和内容创建主体使用稳定UUID，创建时间记录本数据库首次登记该目录版本的实际时刻。

## 对外契约

以下路径均相对 `/api/v1`。所有成功和业务错误响应禁止缓存。除DELETE外，成功响应使用 `ApiReply`，读取或提交完成后才生成 `meta.serverTime`；写响应的 `meta.operationId` 为原幂等UUID，`meta.revision` 为该次原回执版本。

| 方法与路径 | 请求 | 结果 |
| --- | --- | --- |
| GET `/scenes/system` | 无儿童标识 | 200，八个只读系统场景 |
| GET `/scenes/basic-phrases` | 无儿童标识 | 200，既有四句基础表达 |
| GET `/children/{childId}/scenes` | 真实会话 | 200，系统场景在前，再返回该儿童未删除的自定义场景 |
| POST `/children/{childId}/scenes` | `name`、`phrases` | 201，已落库场景，初始版本1 |
| PATCH `/scenes/{sceneId}` | `name?`、`phrases?`、`expectedRevision` | 200，已保存场景，版本加1 |
| DELETE `/scenes/{sceneId}` | JSON对象含 `expectedRevision` | 204，无响应正文，保留删除标记与原回执 |

三个写接口均须提供 `X-CSRF-Token` 和 `Idempotency-Key: UUID`。Scene返回 `sceneId,childId,name,phrases,source,revision,createdAt,updatedAt,createdBy,dataOrigin`；没有原音路径、令牌、姓名或联系资料。

创建和编辑都按原包 CH-C02 忽略短语列表中的空行，保留有效短语的顺序。名称和短语去除首尾空白并规范化为NFC后，按Unicode码点计数。名称1至12码点，每句1至30码点，每个场景1至4句。只有空行、超出上限或空PATCH均返回422。名称在同一儿童的现有自定义场景及八个系统名称中排重。不同儿童可以使用同名场景。儿童归属、来源、创建者和标识均由服务器确定。[原包功能规则](../../outputs/requirements-20261129/声伴prd/声伴儿童端PRD_v3_完整包/声伴儿童端PRD_v3_20261129/声伴儿童端PRD_v3.html#rules)

版本冲突返回409及 `error.currentRevision`。同账号同幂等键用于不同儿童、目标、动作或规范化载荷返回409；相同操作重试返回原事实。事务同时提交场景、不可覆盖的回执和只含字段名及版本的最小审计。删除后同名可重新创建，但旧键重试不会复活旧场景、覆盖新场景或重复删除。原回执不代表当前事实；调用方应重新GET儿童场景列表。

## 实现者验证与剩余条件

源码在 `src/shenban/product/scenes/`。场景用例在 `tests/product/scenes/`，其中 `test_child_session.py` 覆盖通过主应用激活后的儿童读写与跨儿童隔离。

定向用例直接使用真实 `create_app`、TestClient、临时SQLite和Cookie，通过既有真实建档与同意接口建立合成资料；不以修改业务表制造成功。事务故障用例只在本用例数据库安装受控失败触发器，检查回滚后同键可重试。

```sh
uv run --no-cache --offline --frozen --no-sync python -m unittest discover -s tests/product/scenes -t . -v
uv run --no-cache --offline --frozen --no-sync ruff check src/shenban/product/scenes tests/product/scenes
uv run --no-cache --offline --frozen --no-sync ruff format --check src/shenban/product/scenes tests/product/scenes
MYPYPATH=src uv run --no-cache --offline --frozen --no-sync mypy --strict --explicit-package-bases src/shenban/product/scenes tests/product/scenes
```

2026-12-02，主应用挂载场景并初始化儿童会话表后，原19项用例全部通过。新增用例按原包 CH-C02 向应用提交四句有效短语和三条空行，修复前返回422。创建和编辑现按有效短语计数，修复后重跑全部20项通过，用时209.674秒。[失败记录](../../logs/expression-scenes-red.log) · [完整通过记录](../../logs/expression-scenes-green.log)

测试验证了公共词条、主监护人持久读写、同一监护人名下两个儿童的隔离、跨家庭拒绝、必要服务同意撤回和失效会话。相同提交键并发创建得到同一个场景，两次并发修改同一版本分别得到200和409，回执写入故障会回滚变更。17个源码和测试文件通过Ruff、格式及严格mypy检查，单文件最长162行，行宽至多120列。

主应用挂载 `POST /session/child` 后，单独运行了两个儿童会话用例，2项均通过，用时21.886秒。测试从主监护人的另一客户端明确激活一个儿童，通过该客户端的 Cookie 创建、读取、编辑和删除自己的场景，核对了创建者是儿童会话中的账号。另一监护会话也能读到修改和删除后的结果。

同一监护人名下的另一位儿童已有一个自定义场景。受限会话对该儿童执行列表读取、创建、编辑、删除均返回403。监护人随后重读，原场景的内容和版本保持原值。新增测试文件通过Ruff、格式及严格mypy检查。[儿童会话用例](../../tests/product/scenes/test_child_session.py) · [两项定向测试日志](../../logs/expression-scenes-child-session.log)

```sh
uv run --no-cache --offline --frozen --no-sync python -m unittest -v tests.product.scenes.test_child_session.ChildSessionSceneTests
```

07 号的场景选择、取消与快捷短语进入真实待确认会话已通过联动。其他 C01 业务入口在各自议题继续完成。[页面联动证据](expression-scenes-page.md)
