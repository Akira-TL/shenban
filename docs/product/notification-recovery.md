# 运营日志中的通知死信处置

运营日志页面 `/ops/logs` 使用当前机构查询通知死信。页面入口沿用运行日志的 `ops.logs.read`。机构成员具备 `notifications.dead_letters.read` 时显示死信清单，另有 `notifications.dead_letters.retry` 时显示重发动作。查询和提交前重新读取当前会话及成员权限，服务端逐事件检查原业务对象的授权和收件条件。

| 操作 | 接口 | 数据来源 |
| --- | --- | --- |
| 查询和翻页 | `GET /api/v1/notifications/dead-letters` | 当前机构有权限读取的事件、业务对象版本、投递修订、失败时间与尝试次数 |
| 确认重发 | `POST /api/v1/notifications/dead-letters/{eventId}/replay` | 原事件的 `eventId` 和死信记录的 `revision`，分别用于请求路径及 `expectedRevision` |
| 显示排队回执 | 重发接口返回 `202` | 与原事件匹配的 `eventId`、`queuedAt` 和新修订。该回执确认重新排队，送达状态继续由投递服务确认 |

接口使用当前 `X-Organization-ID`。重发携带会话校验令牌和 `Idempotency-Key`。请求超时或回执无法核对时，页面保留原请求，操作人可刷新死信或使用同一键重试；仅从清单中消失无法判定送达。修订冲突后应重新读取事件。机构切换会取消页面中的旧请求，并清除旧机构的清单和回执。

62 号后端沿用既有通知挂载。前端接入仅完成语法检查，机构失权、事件版本冲突、重复重发及真实排队后的送达结果仍待 AT-39 联调。
