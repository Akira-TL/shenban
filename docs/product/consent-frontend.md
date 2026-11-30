# 用途同意前端接口与历史文档组件

关联05号完整议题。客户端入口为`frontend/src/consents/api.ts`，所有请求使用真实`/api/v1`接口、同源会话、禁止缓存及重定向，并支持外部取消信号和15秒超时。请求和响应均有明确类型；不接收页面自行声明的监护角色或授权成功状态。

## 接口调用

| 函数 | 结果与页面责任 |
| --- | --- |
| `readConsentContext(childId,purpose,signal)` | 校验儿童、用途、来源及当前关联版本；`available`表示可以进入确认流程，不能用作已同意标志 |
| `createConsent(childId,body,key,csrf,signal)` | 只提交指定用途、政策、证据和期限；201与完整回执通过后仍重新读取当前状态，不根据历史回执重新启用用途 |
| `readConsentOperation(operationId,childId,signal)` | 始终绑定原儿童，检查响应操作及儿童标识；恢复不改写原请求键或原对象 |
| `readConsentPolicy(consentId,signal)` | 读取原同意的完整历史文档与原儿童标识，供只读查看 |
| `revokeConsent(consentId,reason,expectedRevision,key,csrf,signal)` | 按原同意版本及稳定键提交撤回，检查版本增加与回执；处置入队不表示清理完成 |
| `listConsents(childId,includeHistory,signal)` | 当前实现读取完整当前或历史列表；不把带后续游标的部分结果当成完整清单，游标分页由对应后续实现接通 |

页面应从实时账号响应取得操作者与防跨站请求令牌，并检查返回的监护人标识。跨儿童或账号切换先停止媒体、取消旧读取、清空旧视图；读请求使用各自的取消信号。已发送写入遇到中断、超时或不明确响应时，`ConsentError.outcomeUnknown`提示结果未知，页面必须查询原操作或同键重试，不展示已取消或换键新建。

不把账号资料、完整文档、证据或交易正文存入浏览器长期存储。恢复标识按账号隔离，至少保留原儿童与操作标识；退出或切换账号清掉内存正文。字段错误、版本冲突、权限失效与限流分别显示，403不自动重试。

## 当前验证边界

后端12项新增与续签业务及1项本机命令检查通过；原建档18项、档案及头像26项回归通过。前端客户端的类型及格式检查通过，并通过真实本机HTTP登录会话读取用途上下文和当前列表，记录在`logs/consent-client-wire.log`。该检查使用实际响应及服务器签发的会话，角色与关联以服务端记录为准；退出的是本次单独创建的测试会话，原浏览器会话保留，已消费临时凭证文件已清理。

实际分页标识`hasMore`为布尔值，未分页时为false，客户端契约与真实响应一致；没有把它放宽为空值。上述网络检查只证明读取契约，不替代创建、撤回的页面操作或H09完整验收。

已有本机监护测试账号及虚构儿童后，可签发一份新的临时登录凭证并运行真实网络检查：

```sh
bash scripts/product/identity.sh --user-id <测试账号标识> \
  --credential-output outputs/product/check-login.txt
bash scripts/product/check-consent-client.sh \
  --credential-file outputs/product/check-login.txt \
  --child-id <本人的虚构儿童标识>
```

检查仅接受回环地址、本机测试身份和虚构资料，使用登录响应中的实际会话；只读取用途和列表，不创建或撤回用途。结束时退出本次测试会话，原有浏览器会话保留。输入凭证文件不会自动删除，调用者完成消费后清理自己签发的文件。`SHENBAN_API_BASE`可指定其他本机端口，工具拒绝外部主机、凭证型网址、重定向及带路径的服务地址。

历史文档弹窗、H09入口与完整交互仍须集成及真实浏览器检查。正式身份、协议、本人同意、原音撤权与实际处置保持原议题未通过状态。
