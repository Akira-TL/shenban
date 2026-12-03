# 签发报告导出

## 获准留存期与版式

配置 `SHENBAN_REPORT_EXPORT_POLICIES_PATH` 指向服务账号可读的审批文件。服务按签发机构重新读取有效审批，采用其批准的保存时长和有效截止时刻。缺少有效审批时保持导出不可用。JSON 使用已批准的留存策略；PDF 还要求相同机构具备对应版式批准依据和可用字体。

使用 `uv run python -m shenban.product.report_exports.policy schema` 查看字段。使用 `uv run python -m shenban.product.report_exports.policy validate` 检查部署配置的结构和文件权限。该检查核对配置本身，正式批准材料与版式仍按第 76 号议题验收。

应用支持 `rehabilitation-support-v1` 的分页版式。部署启用既有 `reporting` 可选依赖，并在批准材料中填写该版式批准引用和可嵌入的中文 TrueType 字体路径。版式从签发快照读取评估范围、量表和计算来源、结论、复核与签发记录。字体缺少报告所需字形时报告生成失败，应用按实际状态显示。已有本机测试核对四页中文文本、页序及字体子集嵌入。
