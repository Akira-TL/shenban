# 绘本书架、逐页阅读与草稿

E01 的封面直接打开 E02 的指定书版本。阅读者可以逐页听配音，在同一页展开或收起跟读、问答、说一说和创编。内容、图像、配音、工具提示和页数来自[已审核内容目录](content-catalog.md)。来源见[32号议题](../../.scratch/all-end-integration/issues/32-reading.md)和[整合需求](../prd/20261129/声伴全端整合开发PRD_V1.0_20261129.md)的 E01、E02、API-48 与 AT-30。

## 阅读接口

父级在产品路由挂载 `mount_reading(router, access)`。下表的路径均使用 `/api/v1` 前缀。

| 请求 | 结果 |
| --- | --- |
| `GET /children/{childId}/reading-progress/{bookVersionId}` | 返回当前读者、儿童、精确书版本、从零起的页码、页数、各页已保存的工具草稿、版本及创建和更新时间。首次读取返回第零页、版本零和空草稿，不建立书架记录。 |
| `PUT /children/{childId}/reading-progress/{bookVersionId}` | 正文为 `{pageIndex, expectedRevision, toolDraft?}`。首次写入使用版本零。成功返回 200、实际保存的阅读进度以及事务提交后的响应时间。 |
| `GET /children/{childId}/bookshelf` | 只查询这个孩子有阅读记录的书版本，按更新时间和书版本标识倒序排列。可传 `limit`、`cursor`，默认 20、最多 100 条。每条只有标题、封面引用、页码、页数、状态等摘要，草稿文字留在单书接口。 |

每次读取和写入均在同一数据库事务内通过 `require_child_activity` 重新核对当前会话、真实主监护关系和有效必要服务同意。监护人激活的受限儿童会话只能使用绑定的一个孩子。进度以儿童和书版本联合标识，该孩子的主监护和激活会话可接续阅读。`actorId` 表示本次请求确认的操作者，`createdBy` 保留首次保存人。

`toolDraft` 写入时是一次修改，含 `pageId`、`tool`、`text`。工具值为 `readAlong`、`question`、`expression` 或 `creation`。每次最多保存 2000 个 Unicode 码点。提交的页标识须与本版本实际页码匹配，页码越界或错页返回 422。省略草稿只保存页码，显式提交空文字只清除该页该项工具。读取时 `toolDraft.entries` 返回已保存项及其 `pageIndex`，全空时 `toolDraft` 为 null。

写请求使用会话 Cookie 和 CSRF 标头。网页还为每次保存提供 UUID 格式的 `Idempotency-Key`。同一操作者、儿童、书版本、键及正文在原结果仍为当前版本时返回相同版本。同键换内容、预期版本冲突、原键已有后续保存均返回 409。审计只保留字段名、版本、对象和请求标识，幂等记录只保留提交摘要和版本。

每次读写重验书版本和资产。下架或许可到期返回 410，媒体缺失或变更返回 503。书架保留原书版本和页码，并显示不可用原因，暂停提供标题、封面及草稿。原媒体修复后可再读原进度。新书版本从自己的独立进度开始。

## 后端作者验证

父级挂载前，已登录主监护读取已发布合成绘本进度实际为 404。正式挂载后，通过真实 `create_app`、Cookie、SQLite 和公开接口运行当时全部 6 个用例，57.977 秒通过。测试覆盖真实激活的儿童会话仅能读写一个孩子、跨家庭拒绝、撤回必要服务同意后拒绝原键、页码越界、并发写入冲突、按书版本及页工具隔离、从新应用实例恢复、书架分页与历史下架。随后增加的实际缺配音用例单独通过，8.946 秒。该用例移去临时书页音频后收到 503，按原包修复后仍为原页码、原版本。

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync python -m unittest discover -s tests/product/reading -t . -v
```

## 页面行为

- `/books` 显示绘本目录。受限儿童会话通过 `GET /session/child` 核对绑定儿童。监护人的链接可携带 `childId`，有多个关联且未明确选择时显示儿童名单。目录在展示之前查询所选儿童的一条书架记录以核对当前资格，书单本身从 API-46 读取。生活、动物、情绪、童话在原页筛选，空类显示空态。加载更多沿用服务器游标。
- 封面、主题横幅和“开始阅读”打开对应的 `/books/read?childId=…&versionId=…`。用户单独点击“我的书架”才看到自己的阅读记录，其中原书版本能接续阅读。已下架的旧书显示原因，保留既有位置。
- E02 用 API-47 的有序书页与媒体引用展示插画、正文及配音。首次成功打开一本书后记录第一页。翻页提交新位置，首末页禁用越界按钮。只有点“朗读本页”才播放该页配音，准备播放时也可以取消。换页、切工具、离开、标签页隐藏及儿童上下文变化都会停止播放并释放音源。
- 四项工具在书页内展开。按书版本、页标识和工具分开保留本次未提交的文字。点击“保存草稿”后，弹窗显示书名、页码和待保存文字，点“确认保存”才写入。离开有未保存输入的书会提示，刷新或关闭前使用浏览器离开提示。未提交输入仅在本标签页内存中保留。重新进入时核对账号、会话和儿童，服务端已保存的文字可跨应用实例读取。
- 保存应答中断时，页面保留原键并提供“核对保存结果”。当前事实相符时显示核对结果，版本有后续修改时保留本地待核对输入。仅当版本仍停留在原预期值，并由用户明确选择重试，才重新发送原键。页面隐藏或上下文更换后丢弃迟到的读取回执。

每页的跟读提示与文字笔记可用。跟读采音、训练尝试及结果同步仍待08号和 API-44，工具面板会说明这项缺口。普通配音直接使用该书页已授权的实际媒体。

## 页面验证与交接文件

E01、E02 分别参照原图和蓝白品牌页面，用内置 imagegen 生成了两张 852×1846 的页面图。参考封面和示例正文只用于布局对照。[参考图与原提示词](../design/reading/references.md)

前端 9 项定向测试通过，覆盖未知保存回执再次读取、切儿童时迟到的首次保存、书页与媒体绑定、提交所用账号与请求标头、分类请求取消、分页返回重复版本、独立路由、内存草稿隔离和朗读中止。正式 Vite 构建（含 TypeScript 全项目检查）输出到独立临时目录后，通过真实 `create_app` 读取 `/books` 与 `/books/read`，均返回 200 和 `Cache-Control: no-store`。两页各自引用的 11 个脚本与样式资源也均返回 200。

在 `frontend/` 下复用检查命令：

```sh
node --import ./src/grants/controller/test-loader.ts --test --test-isolation=none src/reading/tests/*.test.ts
./node_modules/.bin/prettier --check src/reading pages/reading/index.html
READING_BUILD=$(mktemp -d /tmp/shenban-reading-build-XXXXXXXX)
npm run build -- --outDir "$READING_BUILD"
```

2026-12-02 实际 Chromium 验证使用独立 SQLite、正常接口进程、原生浏览器登录及实际激活的单儿童会话。目录使用两本独立书版本的合成绘本。390 × 844 视口展示了独立“我的书架”、四类入口与书页正文。童话分类返回空，动物分类只有对应绘本，封面直接打开该书第 1 页。用户点按后实际浏览器媒体开始，配音读取完成并显示正在朗读。播放期间翻到第 2 页，立即停止前一页媒体，末页按钮禁用。

创编输入在换到问答并切回后仍在。取消确认时，接口草稿为空；再次核对确认后，第 2 页草稿和版本 3 从数据库读回。独立书架续读回第 2 页，首页草稿为空。取消离开提示保留未提交的当页文字，另一个书版本从第一页开始且草稿为空。第二家庭儿童的对应进度请求被拒绝。浏览器记录保存在 `logs/reading-scenes-browser-dec02.jsonl`。隔离绘本与音源是功能验证材料。正式内容、录音跟读与训练同步继续由 08、24、32、74 号及 API-44 验证。

归档目录发现可读版本的书页资源缺失时，保留原书和“重新读取资源”，暂停打开不可读封面。在隔离库暂移实际合成封面，浏览器显示锁定书封和重取操作。原文件恢复后，点按重新读取重新验证当前目录，书封解锁，“开始阅读”打开同一版本。从目录主题横幅也实测直达同一版本。验证后原文件已复位。

| 目录 | 本次交付文件 |
| --- | --- |
| `src/shenban/product/reading/` | `__init__.py`、`models.py`、`routes.py`、`schema.py`、`shelf.py`、`store.py` |
| `tests/product/reading/` | `__init__.py`、`test_progress.py` |
| `frontend/pages/reading/` | `index.html` |
| `frontend/src/reading/` | `main.ts`、`flow.ts`、`list.ts`、`reader.ts`、`styles.css` |
| `frontend/src/reading/api/` | `client.ts`、`guards.ts`、`session.ts`、`types.ts` |
| `frontend/src/reading/ui/` | `dom.ts`、`library.ts`、`reader.ts` |
| `frontend/src/reading/tests/` | `contracts.test.ts`、`deferred.ts`、`flow.test.ts` |
| `docs/design/reading/` | `references.md`、`references/E01.png`、`references/E02.png` |
| `docs/product/` | `reading.md` |

本轮使用临时合成绘本和临时数据库。正式全书内容、逐页配音、版权许可和适龄审核仍由内容方交付。真实浏览器的布局、焦点、触摸与扬声器播放由父级联动核验。
