# 成员页面待核对操作的会话存储

M08 使用 `sessionStorage` 的 `shenban.team.pending.v1` 键保存待核对操作。操作列表采用强类型列表，同一账号的每个机构最多一项；机构 A 的未知写入不会覆盖机构 B 的记录。它只记录恢复所需标识，不判断服务端操作是否成功。

## 公共接口

| 接口                                                                                | 行为                                                                                        |
| ----------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `loadPending(actorId: string, orgId: string \| null): PendingTeamOperation \| null` | 仅返回当前账号、选定机构的一项；未选择机构时返回 `null`。                                   |
| `savePending(operation: PendingTeamOperation): void`                                | 保留同账号其他机构，替换同机构的记录；校验及保存成功后才允许调用者发送写请求。              |
| `clearPending(operation: PendingTeamOperation): void`                               | 仅删除原账号、原机构且 `operationId` 相同的一项；旧回调不能删除同机构后续操作或新账号记录。 |
| `pendingInOtherOrganizations(actorId: string, orgId: string \| null): number`       | 统计同账号其他机构的记录；未选择机构时统计全部，返回数量而不泄露其他账号的标识。            |

`PendingTeamOperation` 保留原六字段：`actorId`、`orgId`、`operationId`、`kind`、`targetId`、`expectedRevision`。前三个字段为有效 UUID，`kind` 仅允许 `invite`、`member`、`revoke`，`targetId` 为 UUID 或 `null`，`expectedRevision` 为正安全整数或 `null`。

保存时明确投影这六个字段。结构子类型附带的 `body`、`token`、`proof`、`contact`、姓名、`identitySubject` 或其他秘密不会序列化。模块不使用 `localStorage`，不遍历或清除其他模块的存储键。

## 兼容与隔离

合法旧单对象读取为一项，后续成功保存或删除后有剩余记录时写成规范列表。无效字段、额外字段、重复机构、混杂账号或损坏的存储文本均不作为可恢复记录返回，清理范围仅限本模块的键。

当前账号执行加载、计数或保存时，如发现旧账号记录，会清理本模块旧数据。`clearPending` 的账号不匹配按延迟回调处理，保留现存新账号记录；调用者仍须在账号切换时停止旧请求及旧页面逻辑。

## 失败与调用顺序

只读接口遇到存储访问或清理失败，分别返回 `null`、`0`。这表示本地没有可用恢复信息，不能据此断言服务端未提交，也不能把页面显示为写入成功或操作已撤销。

`savePending` 不吞掉存储读取、写入或权限异常；非法待保存字段抛出 `TypeError`。调用者必须先完成保存，再发送业务写请求；保存失败时停止该请求。`clearPending` 同样保留异常，删除失败不能显示为已清除。

业务请求发出后发生中断时保留原操作标识，由页面控制器读取真实操作回执及当前资源状态。确认对应操作的结果后，使用原六字段对象调用 `clearPending`；不以读取不到本地记录作为重发新操作的依据。请求正文、邀请令牌和身份材料由调用者按原有内存生命周期处理，不写入本操作列表。

## 验证

本次测试仅替换浏览器 `Storage` 平台边界，不模拟业务接口或业务成功。17 项测试覆盖跨机构保留与删除、同机构旧回调、新旧账号隔离、旧单对象迁移、敏感字段过滤、无效操作列表、其他机构计数、配额拒绝、读写权限拒绝及非法保存输入。

在 `frontend/` 执行：

```sh
node --test --test-isolation=none tests/team-recovery.test.ts
```

逐次失败证据保存在 `logs/team-recovery-storage-red.log`，通过证据保存在 `logs/team-recovery-storage-green.log`。真实服务中断、刷新及跨机构浏览器验证由页面联动另行记录；本模块测试不替代这些验证。
