# 签发报告导出

## 获准留存期与版式

配置 `SHENBAN_REPORT_EXPORT_POLICIES_PATH` 指向服务账号可读的审批文件。服务按签发机构重新读取有效审批，采用其批准的保存时长和有效截止时刻。缺少有效审批时保持导出不可用。JSON 使用已批准的留存策略；PDF 还要求相同机构具备对应版式批准依据和可用字体。

使用 `uv run python -m shenban.product.report_exports.policy schema` 查看字段。使用 `uv run python -m shenban.product.report_exports.policy validate` 检查部署配置的结构和文件权限。该检查核对配置本身，正式批准材料与版式仍按第 76 号议题验收。

应用支持 `rehabilitation-support-v1` 的分页版式。部署启用既有 `reporting` 可选依赖，并在批准材料中填写该版式批准引用和可嵌入的中文 TrueType 字体路径。版式从签发快照读取评估范围、量表和计算来源、结论、复核与签发记录。字体缺少报告所需字形时报告生成失败，应用按实际状态显示。已有本机测试核对四页中文文本、页序及字体子集嵌入。

JSON 和 PDF 均读取所选签发版本中的分项。隔离应用实际下载了旧版和更正版 JSON，文件中的分数数组与各自签发快照一致。PDF 逐项显示分数、方法、有效题数和计算版本。较长的分项计算版本单独排版，可在文件中检索。隔离文件通过中文文本提取，并逐页核对了三个分项和签发记录。[版本导出](../../logs/report-capability-versions-export.log) · [PDF 回归](../../logs/report-capability-pdf.log)

## 申请、生成与下载

`GET /api/v1/report-versions/{reportVersionId}/export-options` 返回当前已签发版本的可用格式。`POST /api/v1/exports` 提交 `resourceType=report_versions`、儿童标识、`filters.reportVersionId`、格式及用途。申请由当前监护人或该机构内有报告读取权限的康复师发起。康复师请求携带当前 `X-Organization-ID`。同一操作者用相同幂等键重试同一请求时返回该任务，使用同一键提交不同内容或资源类型时拒绝。

任务绑定儿童、不可变版本、原授权、审批及失效时刻。新 PDF 任务保存批准的版式标识及字体路径，生成、保存附件和下载时使用当前配置核对该记录。既有任务按原审批和版式引用核对。工作进程在生成前和保存附件前重新核验。`GET /api/v1/exports/{exportId}` 和下载接口再次核验当前请求者、原授权及批准范围。读取已生成附件后，响应前再次核对原文件标识、权限和有效期。此时已到期的任务清理附件并返回到期，成功交付才记录下载审计。附件使用禁止缓存标头。结构化文件只含选中的签发快照字段及生成时间。

隔离接口测试实测了缺审批时拒绝、相同申请重试、跨类型操作编号冲突、只导出原签发版、到期后拒绝以及实际 JSON 和 PDF 下载。隔离 PDF 文件由 `pdftotext` 提取原结论和版本标识。证据见 `logs/report-export-retention-green-dec03.log`、`logs/report-export-lifecycle-dec03.log` 和 `logs/report-export-pdf-render-dec03.log`。

## 家长端和康复师端

从 H06 或 T07 的签发报告进入导出，先核对儿童和版本，再选择当前允许的格式、填写用途并确认。页面查到任务完成后才提供下载。网络结果未知时可用原操作重试。切换儿童或报告会中止在途请求并清除导出状态。

使用虚构儿童、量表与审批材料，Chromium 在 T07 实际下载了第 1 版报告 PDF，并从文件提取到所选版本编号和原结论。H06 在 390 像素宽视口下载了同一版的 JSON，文件保留签发结论和来源，键盘取消弹层后焦点返回导出按钮。证据见 `logs/report-export-browser-proof-dec03.log`，文件及截图位于 `outputs/product/report-export-browser-dec03/`。正式资料、留存期和正式版式仍需第 66、76 号议题的实际批准与验收。

## 授权撤回

机构授权版本变更或基础服务同意撤回时，在同一事务中结束该授权范围内的排队或在途任务，并清空已有报告附件。下载重新验权，后来配置和启用的新授权不会恢复旧任务。已下载到用户设备的副本按实际保留和处置规则处理。隔离接口用例核对了机构撤权、重新授权及监护人撤回服务；原 H08 的筛选、下载和幂等重试也已复验。证据见 `logs/report-export-revocation-green-dec03.log`、`logs/report-export-consent-revocation-recheck-dec03.log` 和 `logs/report-export-h08-regression-dec03.log`。

附件过期后，仍持有原报告授权的申请者可看到任务已过期，下载返回 `410 RESOURCE_EXPIRED`。留存审批随后到期也维持相同结果。证据见 `logs/report-export-policy-expiry-verified-dec03.log`。

## 整档处置与恢复

整档影响预览列出当前儿童的报告导出任务数。任务新增或修订后，旧删除确认需重新核对。处置同时清除任务及在库附件。隔离测试通过真实接口为两名虚构儿童各生成并下载一份报告，删除后只清除目标儿童的附件。旧合成备份重放也核对了相同范围，另验证了缺少导出表的旧库。证据见 `logs/report-export-erasure-proof-dec03.log`。
