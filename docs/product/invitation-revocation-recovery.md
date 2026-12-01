# 邀请撤销后的原操作恢复

## 接口行为

已有接口 `GET /api/v1/member-invitation-operations/{operationId}?orgId={orgId}` 读取创建邀请及撤销邀请的操作回执。两类操作均返回原有 `MemberInvitationOperation`，其中 `status` 为 `completed`，`result` 为提交时保存的 `MemberInvitation`。接受邀请使用不同的响应结构，本接口不读取该类回执。

撤销成功后，原操作者在另一个应用实例中使用有效会话，可以读取原撤销操作，得到 `revoked` 状态及提交时的相同版本。创建操作仍返回创建时的 `invited`、版本 1 快照；恢复读取不会把历史快照改写为当前状态，也不会重新发送邀请或恢复已撤销的邀请。

响应结构、响应元数据以及已有缓存回执的写入方式均未改变。读取结果不包含撤销原因、接受令牌、接受链接、身份核验引用或内部令牌摘要。

## 读取条件

每次读取均要求原操作者当前仍具有原机构的 `members.read` 权限，且其会话、身份及机构范围有效。即使另一个账号具有同机构管理员权限，也不能读取别人的操作回执；在其他有权管理的机构下读取相同操作，同样返回 404。

操作查询仅接受 `create`、`revoke`。保存的结果通过 `MemberInvitation` 强类型解析，并按操作记录关联当前邀请：当前邀请必须存在于原机构，其标识及数据来源必须与快照匹配，快照目标必须为当前所选机构，机构来源也必须一致。本机测试数据还受 `allow_synthetic_data` 限制。失去当前权限后，不提供读取历史回执的例外。

## 验证记录

测试使用真实 TestClient、临时 SQLite 数据库、实际登录会话及邀请创建、接受、撤销、成员权限变更接口。机构初始化和身份核验材料明确采用本机测试来源，没有模拟业务成功响应，也没有通过直接改写数据库制造权限结果。

- 红灯日志：`logs/invitation-revoke-recovery-red.log`。先创建实际邀请并撤销，在另一应用实例读取原撤销操作；修复前返回 404，预期为 200。
- 绿灯日志：`logs/invitation-revoke-recovery-green.log`。撤销接口测试模块的 7 项测试全部通过，耗时 49.096 秒；包含跨应用回执恢复、同机构其他账号隔离、同账号其他机构隔离、实际移除 `members.read` 后拒绝读取、接受操作回执排除、清单及恢复响应的敏感字段检查，以及既有撤销行为。
- 类型检查：对 `reads.py` 和 `test_invitation_revocation.py` 执行严格 mypy，两个文件通过。
- 代码检查：两个文件通过 Ruff 检查及格式检查，并逐行确认代码不超过 120 列。
- 修改后执行 `codegraph sync .`，索引已同步。

复现绿灯测试：

```sh
uv run --no-cache --offline --frozen --no-sync --module unittest tests.product.organizations.test_invitation_revocation > logs/invitation-revoke-recovery-green.log 2>&1
```

## 尚待父 Agent 验证

本次只补齐接口恢复能力。M08 控制器的未知结果恢复、真实服务联动及浏览器流程由父 Agent 继续验证；本次没有启动服务或浏览器。真实机构身份渠道、经批准的授权政策以及真实投递条件，仍需各自接入证据，不能由本机测试通过推定完成。本次未执行独立 Agent 验收，文件未暂存、未提交。
