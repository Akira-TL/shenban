# 表达会话与来源快照

API-21 对文字、场景短语和已处理录音建立独立的表达会话。成功后返回会话标识及第 1 版。文字和短语处于待确认，音频处于已提交。录音引用必须属于当前儿童、有有效的必要服务同意、已经可读且用途为 `service`。[C01 与 C03 的来源定义](../prd/20261129/声伴全端整合开发PRD_V1.0_20261129.md#page-C01)

| 路径（前缀 `/api/v1`） | 行为 |
| --- | --- |
| `GET /children/{childId}/scenes/{sceneId}/phrases` | 返回当前场景版本以及每条原文与稳定短语标识。短语标识绑定场景与原文，修改名称或改变顺序不重分配。 |
| `POST /children/{childId}/expression-sessions` | 提交 `sceneId` 和 `source`。文字另传 `text`，短语另传 `phraseId` 或精确原文，录音另传 `recordingId`。客户端不能提交识别、候选或确认状态。 |
| `GET /children/{childId}/expression-sessions/{sessionId}` | 读取有权访问的会话最新版本，包含创建时的场景和来源快照。 |
| `GET /children/{childId}/expression-session-operations/{operationId}` | 操作者在未收到创建应答时核对已提交的原始回执。使用原 `Idempotency-Key` 作为操作标识。 |

创建要求有效会话、CSRF 请求头及 UUID 格式的幂等键。同一操作者重复提交相同内容得到同一会话创建回执，同键修改请求内容返回 409。场景选择确认后再读取可选短语，被删除的短语无法创建新会话。已创建的会话保留当时选择的原始输入。重复请求和查询仍按儿童、家庭、当前服务同意与媒体权限重新检查。受限儿童会话只接受绑定的一个儿童。审计保留来源、版本与对象标识，不存完整原句。

录音型表达在创建事务中登记与录音的数据库关联，现有会话从第 1 版来源快照补齐同一关联。普通删除发现仍有表达引用时返回 409，保留原音与表达。录音到期与同意撤回仍由各自的授权和生命周期规则处理。

在临时 SQLite 中由真实应用验证了 12 项创建和读取用例。包括实际启用的儿童会话、跨儿童拒绝、撤回及新同意后拒绝旧资源、来源互斥、录音用途与文件检查、并发重复提交、审计插入失败回滚，以及重排和移除短语。该次联调的录音为测试用合成媒体。音频识别及确认版本已分别接线。完整编辑页面、记录查询和播报继续由对应议题完成。[表达识别任务](expression-recognition.md) [确认版本](expression-confirmation.md)

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync \
  -m unittest discover -s tests/product/expression_sessions -t . -v
```
