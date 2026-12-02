# C01 交流场景与短语页面

对应 07 号议题、C01-S1、C01-S3，以及 API-15、API-16。儿童入口为 `/?childId=…`。首页使用实际系统目录与当前儿童场景，网页不内置八组词条作成功兜底。[产品需求](../prd/20261129/声伴全端整合开发PRD_V1.0_20261129.md#page-C01) [接口及内容来源](expression-scenes.md) [单页设计](../design/child-expression/reference.md)

## 选择、表达与管理

打开场景选择后可以预览每个候选场景的短语。点击“使用此场景”才切换首页，取消保持原选择。主监护或已激活的儿童会话在服务端允许的范围内可以管理自建场景。系统词条只读。保存新场景后，它是选择器中的候选项，首页仍使用原场景。删除当前场景后，首页回到清单里的日常交流。

名称和每行短语经首尾去空和 Unicode 规范化形式 C 处理，名称 1 至 12 个码点，短语 1 至 4 条，每条最多 30 个码点。前端与服务端均检查同名。编辑、删除需要原场景的版本。遇到版本冲突，页面保留用户输入，通过“核对最新版本”读取并展示最新名称、版本与短语，用户决定是否再次提交。取消填写或取消删除不会发出写请求。

儿童范围跟随现有 `ChildContext`。地址中的标识只定位请求，访问须先通过上下文核验，再通过服务端逐次鉴权。私有清单读取前后复核会话，写前取得当前账号的防跨站请求令牌。场景返回项须属于本次儿童。切换儿童、隐藏或离页会终止等待并清除场景、候选、草稿和重试材料。迟到的响应会被丢弃。个人短语不写浏览器存储。

点击儿童短语后重新读取当前场景。场景标识、版本或短语变化时，要求重新选择。核对通过才进入现有 C04 待确认页，带入原文、来源及实际场景标识。点短语不录音、不发起识别、不调用语音合成。编辑、确认、展示和用户主动播放沿用原流程。非儿童研究入口使用公开系统目录，还可展开既有四句基础表达。没有儿童权限时，不切换成匿名模式显示孩子的私人内容。

## 接口接线

| 请求 | 页面用途 |
| --- | --- |
| `GET /api/v1/scenes/system`、`GET /api/v1/scenes/basic-phrases` | 读取公开的八个系统场景与基础短语。 |
| `GET /api/v1/children/{childId}/scenes` | 读取系统场景和本人可访问的儿童自建场景，核对归属与当前版本。 |
| `POST /api/v1/children/{childId}/scenes` | 只提交 `name`、`phrases`。201 回执绑定原操作、初始版本、当前儿童、创建者及提交内容。 |
| `PATCH /api/v1/scenes/{sceneId}` | 提交名称、短语和 `expectedRevision`。200 回执须匹配原场景、创建事实和递增版本。 |
| `DELETE /api/v1/scenes/{sceneId}` | 明确确认后提交 `expectedRevision`。收到 204 后重新读取清单。 |

写入使用当前会话的 `X-CSRF-Token` 和每次操作固定的 `Idempotency-Key`。响应中断时，在同一可见工作区可用原键和原内容重试。已经收到写回执而重新读取失败时，只重读清单。刷新文档或更换儿童后，直接查服务端当前清单。页面没有把先前的成功回执当作个人场景现在仍存在的依据。

## 儿童导航和建档入口

五项导航为对话、训练、绘本、成长、我的。对话返回当前儿童表达页，绘本使用 `/books?childId=…`，仅携带当前已核对的儿童标识。绘本端自行复核访问权限。训练、成长、我的对应 D01、F05、F01，目前在本入口说明开放情况，实际业务分别由相应议题和 63 号导航联调接续。

语音档案和声线建档两张首屏卡分别直达当前儿童的 `#B01` 和 `#G01`。当前两项采集服务尚未开放，目标页分别说明原因，提供返回对话操作。从首页点入时使用实际浏览历史返回，直接到达目标时返回同一儿童的首页。页面没有推断建档进度或展示已建模状态。

## 文件交接

| 文件 | 用途 |
| --- | --- |
| `frontend/index.html` | C01 首屏、底栏、两个建档目标、场景选择及编辑对话框 |
| `frontend/src/main.ts` | 儿童上下文切换、场景与既有表达流程接线 |
| `frontend/src/state.ts` | 在待确认、已确认和重新编辑间传递实际场景标识 |
| `frontend/src/expression-scenes/contracts.ts` | 场景数据、表单规则、儿童范围和绘本路径 |
| `frontend/src/expression-scenes/client.ts` | 真实读写请求、回执解析和错误处理 |
| `frontend/src/expression-scenes/workspace.ts` | 候选与已用场景、草稿、版本冲突、重试和权限失效 |
| `frontend/src/expression-scenes/view.ts` | 原生对话框、表单、短语按钮和焦点 |
| `frontend/src/expression-scenes/navigation.ts` | 儿童导航、B01/G01 直达及来源返回 |
| `frontend/src/expression-scenes/styles.css` | C01 移动与桌面布局、选择器及表单样式 |
| `frontend/src/expression-scenes/tests/page-api.ts` | 通过实际 TypeScript 工作区执行场景和待确认流程 |
| `frontend/src/expression-scenes/tests/test_page_api.py` | 创建临时库和受限会话，向实际 FastAPI 应用转交测试请求 |
| `docs/design/child-expression/c01.png`、`docs/design/child-expression/reference.md` | 单页设计图、来源与完整提示词 |
| `docs/product/expression-scenes-page.md` | 本交接说明 |

## 验证与剩余范围

联调用例运行实际页面工作区、接口客户端、真实应用路由、临时 SQLite 和真实激活的合成儿童会话。测试通过进程管道转交请求，使用真实响应。在一次实际创建成功后主动丢弃回执，验证原键重试只得到一个场景。另一笔真实更新制造版本冲突，核对后提交至版本 3。用例还覆盖系统只读、取消候选、确认切换、新增和编辑、删除前取消、实际删除、短语进入待确认、跨儿童请求拒绝，以及原儿童的迟到响应无法恢复旧内容。

2026-12-02 作者自测通过 1 项上述跨前后端联调用例和 6 项既有表达、音频及播报回归。全项目前端类型检查通过，Vite 生产配置在内存中生成了表达页和绘本入口。静态入口检查确认控件标识唯一，表达流程和场景对话框引用的固定控件均存在。测试驱动通过 Ruff 与严格 mypy。

在仓库根目录复现应用内联调。

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync \
  -m unittest discover -s frontend/src/expression-scenes/tests -p test_page_api.py -v
```

类型检查和既有表达用例从 `frontend/` 运行。

```sh
npm run typecheck
node --test --test-isolation=none tests/state.test.ts tests/audio.test.ts tests/speech.test.ts
```

2026-12-02 在真实 Chromium 使用单儿童会话和隔离数据库完成浏览器验证。390 × 844 视口实测两个建档入口都在首屏，各约 92 CSS 像素高，无水平溢出。B01、G01 均从各自卡片直接到达，焦点落在对应标题，用键盘激活返回可回到来源首页。两项建档的业务流程仍在对应议题中。

真实接口返回八个系统场景，跨儿童请求返回 403。选择候选“在学校”再取消，首页保持“日常交流”。新增页取消后仍只有八个场景；另一次确认新增并修改后，原接口读回版本 2 和两条新短语。点击“我想先喝水”到达待核对页，未发出录音、识别或播放请求。删除前取消保留自建项，确认删除后恢复八项清单。从儿童底栏打开绘本，继续同一儿童会话。证据在 `logs/reading-scenes-browser-dec02.jsonl`。

[API-21](expression-sessions.md) 已可持久化表达会话。C01 的短语当前仍以原文进入待确认页，客户端尚未提交该会话接口。七类系统场景补写短语仍待产品确认。麦克风与设备播报继续受权限与真机能力约束，按住及中断录音由 08 号继续验证。
