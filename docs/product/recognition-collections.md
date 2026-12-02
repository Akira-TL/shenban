# 语音档案采集计划与草稿

采集计划由受信操作者按审核原件发布。每个计划固定版本、识别或声线用途、适龄范围、语言、设备说明、预估用时和顺序题目，并引用独立的质量政策版本。题目、示范音和许可继承实际已发布的内容版本。申请批次时重新核对内容下架、适龄范围及当前用途同意。

| 接口（前缀 /api/v1） | 行为 |
| --- | --- |
| GET /children/{childId}/collection-plans?kind=recognition | 核对当前儿童工作区，读取适用计划和本用途的当前同意。当前有效草稿引用的旧版本仍获许可时，也返回原版本供续采。 |
| GET /children/{childId}/collections | 按当前儿童和有效同意读取实际批次。支持类型和稳定游标分页。明确查询失权用途时拒绝访问。 |
| POST /children/{childId}/collections | 提交类型、已审核的计划版本和当前用途同意。使用防跨站请求伪造标头及幂等键。相同计划返回同一当前草稿。换计划需要先确认清除原草稿。 |
| DELETE /collections/{collectionId} | 经页面明确确认后提交当前草稿版本。批次进入已清除状态，保留安全审计。已发布模型和原始录音由各自的停用或资料处置操作处理。 |

新批次的确认项为空。确认项从此批次的有效样本关联读取，计划内的题数由题目计算。识别适配与声线用途分别校验，必要服务或适配同意撤回会切断原批次的后续访问。再次签署同意后，新批次重新绑定当前版本。审核配置只引用专业质量政策，实际录音质量、最小有效样本、个人模型和正式采集期限由对应议题验收。

## 发布和下架

从项目目录输出计划清单和独立审核文书的字段定义。清单引用已发布、许可有效且适用于相同年龄和语言的实际题目。独立审核文书包含该计划的精确版本和全文，由受信操作者核对审核人身份与文书。版本发布后冻结，仅能按原标识读取或明确下架。正式资料使用 `real`，隔离联动资料使用 `synthetic`。

```sh
scripts/product/collection-plans.sh schema plan
scripts/product/collection-plans.sh schema approval
scripts/product/collection-plans.sh publish /absolute/path/to/plan.json /absolute/path/to/approval.json
scripts/product/collection-plans.sh withdraw "$VERSION_ID" --by "$OPERATOR_ID" --reason "$REASON"
```

发布使用项目的 `SHENBAN_PRODUCT_DATABASE` 配置。已发布审核文书可由受信本地操作者核对，网页接口只返回访问这个计划所需的版本和题目。

## 接口验证

2026-12-02 在隔离库真实发布带独立测试审核文书的合成计划及题目。目录确认适龄才返回，实际示范音关联已核对。页面所用接口通过无同意、同意用途不符、未审核计划、儿童会话访问兄弟档案、创建后重试、已发布新版时读取原草稿、版本冲突、确认清除、分页、撤权和重新签署后的旧批次隔离。计划目录的 12 项测试覆盖固定版本、许可期限、媒体缺失、下架和调用方事务。批次接口的 3 项测试使用主应用真实路由。

来源和完整验收见[15 号议题](../../.scratch/all-end-integration/issues/15-recognition-collection.md)、[68 号议题](../../.scratch/all-end-integration/issues/68-quality-evidence.md)及[B01 与 B02 参考](../design/child-collection/reference.md)。
