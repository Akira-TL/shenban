# 邀请创建接口的响应时间

创建接口原先在业务服务调用前生成 `meta.serverTime`，推进时钟的真实接口测试复现 `updatedAt` 晚于响应时间。现保留提前生成并用于审计的请求标识，仅在创建服务成功返回后采样响应时间；机构权限、来源、版本和幂等语义不变。

`tests/product/organizations/test_invitation_response_time.py` 通过应用时钟注入，每次前进1毫秒，使用真实会话、SQLite和创建接口核验 `data.updatedAt <= meta.serverTime`。对应红绿结果记录在 `logs/invitation-response-time-red.log`、`logs/invitation-response-time-green.log`，其中创建用例通过；类型、Ruff、格式及120列检查通过。

本修复仅覆盖创建响应。正式身份渠道与完整页面验收仍按原议题跟踪。
