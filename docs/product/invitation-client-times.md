# 邀请客户端的响应时间检查

## 实现范围

三个公开客户端沿用现有 `noLaterThan`，按完整时区和微秒精度核对写入事实与服务器响应时间：

| 修改目的 | 文件与函数 | 必须满足的关系 |
| --- | --- | --- |
| 创建邀请 | `frontend/src/member-invitations/api.ts`：`createMemberInvitation` | `data.updatedAt <= meta.serverTime` |
| 撤销邀请 | `frontend/src/member-invitations/lifecycle.ts`：`revokeMemberInvitation` | `data.updatedAt <= meta.serverTime` |
| 接受邀请 | `frontend/src/member-invitations/lifecycle.ts`：`acceptMemberInvitation` | `data.acceptedAt <= meta.serverTime` |

新增检查均置于原有响应一致性判断内。时间不符合约定时仍调用 `invalidMemberInvitationResponse(reply, true)`，错误类型为 `contract`，`outcomeUnknown` 为 `true`。客户端不会把异常响应解释为写入失败或成功；调用方应保留原操作标识与原载荷，查询原操作或按既有流程恢复。机构、对象、动作、资源、期限、版本、状态及操作标识等既有检查保持有效。

## 已执行的真实 HTTP 自测

执行时间为2026年12月1日07:23协调世界时，目标服务为 `http://127.0.0.1:8765`。本次运行标识为 `f33613d0-583e-405a-940c-23b7ab5b6f59`。

脚本直接导入上述前端公开客户端和现有账号客户端，仅为 Node 请求补充本机地址及两个相互独立的内存 Cookie。底层使用原生 `fetch` 发出真实 HTTP 请求，没有替换、修改或模拟业务响应。可信入口仅调用现有 `IdentityStore.issue`、`IdentityStore.provision` 和 `issue_synthetic_invitation_evidence`；凭证和证据使用既有 Pydantic 数据契约，落盘时独占创建且权限为0600。

| 真实操作 | HTTP 状态 | 事实时间 | 响应时间 |
| --- | --- | --- | --- |
| 首次创建邀请 | 201 | `07:23:28.133097Z` | `07:23:28.228969Z` |
| 撤销首次邀请 | 200 | `07:23:28.239812Z` | `07:23:28.334935Z` |
| 重新创建邀请 | 201 | `07:23:28.349286Z` | `07:23:28.434129Z` |
| 实际接受再次邀请 | 200 | `07:23:28.884032Z` | `07:23:28.973775Z` |

四次时间断言全部通过。测试另行断言机构、身份来源、数据来源、邀请与操作标识、当前成员归属、角色、动作、资源及成员期限；邀请状态经真实详情接口读回为 `accepted`。

- 机构仅为A：`8ac573bc-691a-4781-a47d-a6793a17480d`。
- 根管理员：`2285e8a2-4312-4fb8-8eea-284e99e81ce7`。
- 新建“时间契约联动测试”账号：`402c0411-4c49-4ca7-b170-c65523d3a62a`，初始全局角色仅为 `guardian`。
- 最终成员：`34ef7d46-2ae5-4d84-84fe-03b66087ca7a`，`support`、`active`，动作为空，资源仅为机构A，没有儿童访问范围。成员期限为 `2026-12-01T08:23:26.877Z`，即北京时间16:23:26.877。
- 首次邀请 `8120913c-82bc-4d67-9de5-dff737b82554` 保留真实撤销历史；再次邀请 `cb1b755a-ce6c-479f-a803-237f0c92a9b4` 已被上述新账号实际接受。
- 两次登录均为200；结束时两个自建会话的退出均返回204。已消费凭证文件及核验证据文件已经删除；数据库历史保留。

本次没有操作既有只读账号 `f5224a9a-b692-4071-872c-f180629d5112`、机构B或浏览器 Cookie，没有启动、停止或重载服务。新成员会计入机构A的真实汇总，页面应以接口当前结果显示。全部资料明确为本机测试来源，正式身份渠道验收仍须另行完成。

## 产物与检查

- 已执行脚本：`outputs/product/invitation-client-times-live.ts`。
- 可信入口：`outputs/product/invitation-client-times-trusted.py`。
- 既有工具链加载适配：`outputs/product/invitation-client-times-loader.ts`，复用项目安装的 Rolldown，不安装其他依赖。
- 公开结果：`outputs/product/invitation-client-times-metadata-f33613d0-583e-405a-940c-23b7ab5b6f59.json`。
- 公开计划、创建请求及账号资料分别位于同目录的 `invitation-client-times-plan-`、`invitation-client-times-request-`、`invitation-client-times-fixture-` 同运行标识文件。
- 实际日志：`logs/invitation-client-times-live.log`。日志开头保留 Node 原生类型擦除不支持账号客户端参数属性的首次加载错误；该次停止于模块加载，尚未创建账号或发出 HTTP 请求。适配后一次完整执行成功，没有因网络或业务异常更换标识重试。

两个客户端、实际调用脚本及加载适配通过严格 TypeScript 检查；可信入口通过严格 mypy、Ruff及格式检查。所写代码使用 Prettier 100列或既有 Python 格式，并检查不超过120列。未扩大到后端全套测试；此记录为实现者自测，不属于独立智能体验收。

实际调用命令通过获授权的 `require_escalated` 执行：

```sh
node --import ./outputs/product/invitation-client-times-loader.ts \
  outputs/product/invitation-client-times-live.ts >> logs/invitation-client-times-live.log 2>&1
```

该脚本每次会新建测试账号和一小时成员资格。本次直接使用已保存的通过结果；代码或契约变化后再按实际需要重验。创建、撤销和接受检查按独立修改目的提交，M08完整联动继续由57号议题记录。
