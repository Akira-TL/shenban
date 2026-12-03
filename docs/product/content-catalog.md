# 已审核内容目录与本地交付

训练中心、绘本书架、情景选择和康复师计划使用同一份内容目录。内容方先交付一个完整版本，再由受信本地操作者登记覆盖该版本的版权许可和专业审核。应用启动时创建空目录，首份合格版本上架后才产生目录条目。

来源为[24号议题](../../.scratch/all-end-integration/issues/24-content-catalog.md)、[执行规格](../../.scratch/all-end-integration/spec.md)以及[整合需求](../prd/20261129/声伴全端整合开发PRD_V1.0_20261129.md)第02、08、09、11章和 D01 至 D08、E01 至 E04、T08 的页面条目。

## 内容方交付

在项目根目录运行以下命令可获取当前导入格式的 JSON Schema。清单使用 UTF-8 和驼峰字段名。新增内容、版本、题页及素材可用 `new-id` 在本地生成 UUID 并保存供后续引用。作者、审核人及证明引用使用来源方已有标识。

```sh
scripts/product/content-catalog.sh schema package
scripts/product/content-catalog.sh schema approval
scripts/product/content-catalog.sh new-id
```

1. **准备内容包。** 清单含 `contentId`、`versionId`、正整数 `version`、`type`、`title`、`category`、`locale`、`ageBand`、`ageRange`、`createdBy` 和 `dataOrigin`。同一作品沿用 `contentId`，新版本使用新 `versionId` 和更高版本号。年龄上下限以周岁计，字段为 `minYears`、`maxYears`。内容方给出适龄分组和范围，版本审核同时覆盖这两项。
2. **绑定文件。** `files` 每项提供 `assetId`、`mime` 和相对清单目录的 `file`。封面、题目、步骤或书页引用对应标识。可导入 PNG、JPEG、WebP 和 PCM WAV，导入时实际解码图片或检查完整音频帧。当前本地传输上限为每份清单 4 MiB、单个媒体 32 MiB、单份证明 16 MiB，图片最多 2400 万像素。
3. **导入待上架版本。** `import` 校验文件、题页及完成规则，复制媒体并返回 `versionId`、`dataOrigin`、`snapshotDigest` 和 `state`。首次结果为 `staged`。摘要覆盖规范化正文、顺序、元数据和每个实际媒体的 SHA-256。源文件路径不参与内容身份，同一份交付可以搬迁后重试。
4. **取得并登记上架依据。** 审核资料须指向上述版本和摘要。受信操作者对照原件，确认版权范围覆盖该产品向已登录读者展示正文及媒体，也确认专业签署涵盖文字、适龄范围、逐项媒体和完成规则。批准清单包含 `versionId`、`snapshotDigest`、`dataOrigin`、`licenseRef`、`licenseVersion`、`licenseStatus: "granted"`、`validFrom`、`expiresAt`、`reviewRef`、`reviewVersion`、`reviewStatus: "approved"`、`reviewedBy`、`reviewedAt`，以及两份实际证明文件的相对路径 `licenseDocument`、`reviewDocument`。独立审核人须不同于作者。时间须带时区，长期许可依原件显式填 `expiresAt: null`。系统核对文件存在、绑定和期限，签署人资格及文书所授权利由受信内容方核实。
5. **发布或下架。** `publish` 保存两份证明原件、批准记录和公开快照。版本、资料来源、摘要、文件或期限不符合时，上架失败。内容下架使用精确版本、实际操作者标识和原因。下架即时作用于目录、详情和媒体，新材料重新审核并上架新版本。

命令中的路径和标识由实际交付方填写。数据库使用项目既有的 `SHENBAN_PRODUCT_DATABASE` 配置。

```sh
scripts/product/content-catalog.sh import /absolute/path/to/package.json
scripts/product/content-catalog.sh publish /absolute/path/to/approval.json
scripts/product/content-catalog.sh withdraw "$VERSION_ID" --by "$OPERATOR_ID" --reason "$REASON"
```

正式包显式填写 `dataOrigin: "real"`。合成包填写 `synthetic`，只有显式启用 `SHENBAN_ALLOW_SYNTHETIC_DATA=1` 的环境接受合成导入，网页读取还要求本地研究身份。同一作品的类型和资料来源固定。受信导入入口只在本机文件系统可调用。

## 版本内的内容

| 类型 | 交付字段及绑定 |
| --- | --- |
| `phoneme`、`word`、`sentence` | `items` 按题目顺序提供，`kind` 与目录类型一致。每题有 `itemId`、文字、拼音、音素序列、口型文字、图片及示范音，支持另外绑定口型图。句子含带独立 `blockId` 的 `wordBlocks`，可提供可接受表达。声母、韵母、音节可通过已审核分类区分。 |
| `book` | `coverAssetId` 与连续的 `pages`。每页有独立 `pageId`、从零起的 `pageIndex`、正文、本页插画、本页配音，以及跟读、问答、说一说、创编四项提示。书页数量取自实际版本，逐页插画及配音分别检查实际媒体。 |
| `scenario` | `items` 中每个步骤含 `itemId`、提问、参考表达、可接受回答的文字规则、是否允许跳过、提问配音和可选插画。分类和步骤由各情景交付，步骤数随版本确定。 |
| `avatar`、`outfit`、`badge` | 需要绑定实际展示图片。目录交付的是媒体版本。价格、解锁资格和奖励记录分别由对应业务处理。 |

训练课程须随版本提供 `completionPolicy`，含 `completionPolicyId`、`requiredItemIds`、`skippableItemIds`、内容方给出的 `condition`。两组标识无重复且覆盖本版本训练单元。情景或绘本可不提供该规则。分类、文字、规则或媒体变化时都要创建新版本。系统可检查声明与媒体的对应关系，具体发音、语义与图像是否适于儿童仍需在原专业审核中核实。

`completionPolicy.evidence` 可随课程版本明确声明。省略时沿用 `validated_attempt` 的证据要求。若专业审核批准以处理成功的准确题目录音作为完成证据，清单须写入 `processed_recording`。该字段随正文进入内容摘要和上架审核范围。改变证据条件时必须新建版本并重新审核，既有内容及其许可保持原样。

## 应用接口

三个读取入口使用当前会话 Cookie。内容目录独立于儿童档案和训练记录。

| 请求 | 返回 |
| --- | --- |
| `GET /api/v1/contents?type=book&locale=zh-CN` | `ApiReply<ContentVersion[]>`。必传 `type`、`locale`，可附 `category`、`ageBand`、`limit`、`cursor`。语言标签忽略大小写，分类与年龄分组按交付标签精确匹配。无匹配内容时返回空数组。 |
| `GET /api/v1/contents/{versionId}` | `ApiReply<ContentDetail>`，在版本字段上增加 `pages`、`items`、`assetRefs`。每个媒体引用有 `assetId`、`versionId`、`mime`、`byteSize`、`sha256` 及当前站点的 `url`。 |
| `GET /api/v1/contents/{versionId}/assets/{assetId}` | 重新核对当前会话、该版本许可、上下架和媒体绑定，返回审核时对应的字节与媒体类型。客户端直接使用详情返回的 `url`。 |

版本摘要含源数据字典的 `assets` 标识数组、`licenseRef`、`reviewStatus` 和可空 `completionPolicy`，另有许可与审核版本、有效时间、审核时间、上架时间、作者、创建/更新时间、实际页数及题目数。目录只显示每个作品当前上架且许可有效的最新发布版本。为新计划选择可用资源时读取当前目录。换版后，已有计划引用的原版本在自身许可有效且未下架时仍按原标识读取。最新版本下架或到期后，作品从目录消失，不会自动回滚旧版。

每页默认 20 条，最多 100 条，按上架时间、版本标识倒序。游标绑定当前账号、筛选和首次查询时的发布序号。翻页期间新增版本需刷新才能进入，已失效或被替代的版本即时移出。调用方依 `meta.hasMore` 和 `meta.nextCursor` 继续查询。成功元数据使用实际请求标识和服务端时间，详情的 `meta.revision` 等于该内容版本号。

完成媒体校验后，目录在新读取事务内重核本页版本。校验期间发生到期、下架或换版时，按同一游标和发布序号范围重读一页。详情和媒体交付前也重核对应版本的当前许可，三个入口重新核对原会话。上架时在校验导入媒体后再次核对许可期。

| 条件 | 目录、详情或媒体的可见结果 |
| --- | --- |
| 未登录、会话失效 | 401 |
| 未上架、未知版本、资料来源不可见、媒体不属于指定版本 | 详情或媒体 404 |
| 版本已下架、版权到达截止时刻 | 从列表移出，原详情及媒体 410。错误文字区分下架与版权失效。 |
| 已许可版本的媒体缺失，或实际字节与审核摘要不符 | 列表条目标记 `available: false` 并列出 `unavailableAssetIds`。详情或该损坏媒体返回可重试的 503。以原包再次导入可恢复审核过的相同字节。 |
| 非法类型、重复参数、超出分页范围或不匹配的游标 | 422 |

## 持久保存与恢复

SQLite 保存版本、资产标识、批准及原文证明、带原因和时间的下架记录。数据库触发器保护追加记录。媒体对象保存在数据库同目录下的私有 `content-media/`，Web 只提供版本内的鉴权地址。同一资产标识永久指向相同媒体类型和字节。原包移走或应用进程更换后，均可从导入后的资源读取。

备份和恢复须同时包含数据库与 `content-media/`。元数据事务提交后版本才可见。文件系统中断可能留下尚未被数据库引用的媒体对象，读取接口仅处理已批准快照内的标识。目录按文件身份、大小和变更时间复用完整性检查结果，每次媒体交付仍核对实际字节摘要。重试相同导入或上架不新建版本，已发布版本的正文、批准记录和证明不能就地替换。

## 验证与真实内容缺口

定向测试使用父级已经挂载的 `create_app`、真实 Cookie 会话、临时 SQLite 以及临时生成的 PNG、PCM WAV 和标明合成的证明。命令行用例启动独立导入进程，在移除临时源媒体后，用另一个应用实例读取原字节，然后执行下架并再次取流。

接线前，首项测试实际收到 404，预期未登录为 401。父级挂载后，该测试读到 401，登录后目录返回 200 和空数组。目录当时的 9 项应用测试整轮通过，含翻页之间插入上架时间相同的版本、全部筛选、旧版本读取、许可截止、媒体缺失或同长度变更、用原包恢复、跨进程导入与下架。补测发现两个不同发音目标可以共用同一示范音。修复后，包含该新增用例的 3 项受影响测试全部通过，覆盖不同发音共用音频、不同词条共用图片的拒绝，以及正确题目、情景和绘本的绑定。共验证 10 个不同用例。

最终 Ruff 检查及格式检查通过，严格 mypy 检查 15 个 Python 文件无错误。`bash -n` 通过，命令行能输出两种导入资料的字段定义。

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync python -m unittest discover -s tests/product/contents -t . -v
uv run --no-cache --offline --frozen --no-sync ruff check --no-cache src/shenban/product/contents tests/product/contents
uv run --no-cache --offline --frozen --no-sync ruff format --check --no-cache src/shenban/product/contents tests/product/contents
MYPYPATH=src PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync mypy --strict --explicit-package-bases --cache-dir=/dev/null src/shenban/product/contents tests/product/contents
bash -n scripts/product/content-catalog.sh
```

原包资产、文字草稿和现有许可的实际范围见[内容来源盘点](../materials/full-content-inventory.md)。本次没有导入正式业务内容。正式课程、完整绘本和五类情景仍需内容方交付独立媒体、适用范围、版权及专业签署，由24号与74号的后续联动核验。
