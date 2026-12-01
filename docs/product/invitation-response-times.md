# 邀请创建与接受接口的响应时间

创建和接受接口原先在业务服务调用前生成 `meta.serverTime`，推进时钟的真实接口测试复现更新时间或接受时间晚于响应时间。两项接口现保留提前生成并用于审计的请求标识，在各自业务服务成功返回后采样响应时间；机构权限、来源、版本和幂等语义不变。

回归通过应用时钟注入，每次前进1毫秒，使用真实会话、SQLite、邀请创建和实际一次性核验证据，分别核验 `data.updatedAt <= meta.serverTime` 和 `data.acceptedAt <= meta.serverTime`。对应红绿结果记录在 `logs/invitation-response-time-red.log`、`logs/invitation-response-time-green.log`，创建与接受用例通过；类型、Ruff、格式及120列检查通过。

接受回执表示已经发生的接受事实，当前成员状态另行读取。正式身份渠道与完整页面验收仍按原议题跟踪。
