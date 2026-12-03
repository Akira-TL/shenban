# 专业评估报告

## 复核和签发资格

受信部署通过 `SHENBAN_REPORT_APPROVALS_PATH` 指向已有的审批材料。文件由服务账户或系统管理员持有，需限制组写入和其他用户访问，服务进程以只读方式逐次核验。`uv run python -m shenban.product.report_authority schema` 可查看材料结构。`uv run python -m shenban.product.report_authority validate` 检查结构及文件权限。

每份当前审批对应确切机构、用途、审批标识、修订和有效期。人员资格关联服务端账号、外部身份提供方和主体、资格标识、可执行动作和有效期。报告复核和签发分别查看对应权限，审批和人员资格均要求当前有效。未配置审批时，正式复核和签发仍不可用。当前用途为康复辅助记录，正式资格、责任和版式在第 76 号议题完成实际验收。
