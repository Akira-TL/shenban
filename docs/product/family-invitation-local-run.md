# 06 号家庭邀请的本机合成演示

主监护人可以用真实页面创建邀请，指定的合成收件人可以用自己的会话和一次性证明接受邀请。浏览器连接同源的产品接口，产品中的 `GatewayTransport` 通过经过证书校验的本机加密连接，读取政策、准备收件身份并核验证明。邀请创建后仍是 `invited/not_sent`。接受事务提交后才产生共同监护关系。

## 启动交接实例

在项目根目录运行。已准备的 `family06` 有两个本机账号、一份名为“合成小星”的档案，以及一条已核验的合成主监护关系。

```sh
cd /home/Akira/Projects/shenban
scripts/product/family-demo/start.sh --run family06
```

启动脚本使用项目已有的 Node.js 和 Vite 从当前前端源码构建页面，产物写入本实例的临时目录。随后在前台同时运行页面、产品接口和网关。主监护人在独立浏览器会话打开 [家庭登录入口](http://127.0.0.1:18765/account?next=%2Ffamily)。网关监听 `https://127.0.0.1:18766`。应用进程仅为自己的网关加载本次生成的证书，系统及浏览器无需安装证书。

以下命令在第二个终端执行。一次性登录凭证有效五分钟，每个账号使用前可重新签发。命令只显示私有文件路径。

```sh
cd /home/Akira/Projects/shenban
demo=scripts/product/family-demo
instance=outputs/family-demo/family06
"$demo/demo.sh" credential --run family06 owner
"$demo/demo.sh" credential --run family06 recipient
jq '{ownerId: .owner.inviterId, recipientId, childId: .owner.childId, policyVersion: .policy.policyVersion}' \
  "$instance/manifest.json"
```

登录框分别使用 `private/owner.credential` 和 `private/recipient.credential`。人工操作可用本机编辑器读取。浏览器自动化可直接从文件读取、去掉末尾换行，再填入密码框。两个账号使用独立的浏览器上下文，关闭包含输入值和完整请求正文的跟踪与截图。会话 Cookie 名称按实例隔离。

## 创建与接受

1. 主监护人登录后，在家庭与授权页选择“合成小星”，打开邀请，称呼填写 **合成共同监护人**，收件账号填写清单中的 `recipientId`，有效期可选一小时。核对权限并创建。政策 `synthetic-family-demo-v1` 只允许 `co_guardian` 取得 `child.read`。提交使用当次接口返回的政策版本与完整摘要。
2. 在邀请详情复制分享链接。先在第二个浏览器上下文登录收件账号，再在该上下文打开此链接。令牌保留在应用生成的链接片段中。创建接口响应的 `data.invitationId` 是签发证明所需的公开标识。也可以从下面的只读查询取得标识，查询只显示当前待接受邀请的标识和版本。

   ```sh
   sqlite3 -readonly "$instance/product.sqlite3" \
     "SELECT invitation_id, revision FROM product_family_invitations
      WHERE data_origin = 'synthetic' AND status = 'invited' ORDER BY created_at DESC"
   ```

3. 将选定的公开邀请标识代入以下命令。签发时会重新核对收件账号、当前主监护关系、邀请版本、政策摘要、准备回执和有效期。

   ```sh
   invitation_id='替换为本次公开邀请标识'
   recipient_id="$(jq -r '.recipientId' "$instance/manifest.json")"
   "$demo/demo.sh" proof --run family06 --synthetic-only \
     --invitation-id "$invitation_id" --user-id "$recipient_id"
   ```

4. 从 `private/proof-<邀请标识>.json` 读取 `identityProofRef`，直接填入接受页的“本机测试核验编号”。证明文件同时列明账号、邀请、政策版本、摘要、合成来源与截止时间。该引用只通过接受请求正文提交。确认后核对回执中的 `targetType=family`、`dataOrigin=synthetic` 和关系标识。
5. 回到主监护人页面刷新成员。收件人的原会话此时可读取该档案。撤回待接受邀请或撤销已生效关系时，原因填写 **合成流程撤回**。关系撤销后可用收件人的原会话重新读取，核对访问已终止。

每次签发最多有效十五分钟，也受邀请和准备回执截止时间约束。在同一邀请仍待接受且证明有效时，重复签发取回同一份证明。网关检查证明，产品接受事务将证明摘要、邀请接受和关系建立一起提交。同键重试读取原回执。已撤回、过期、已接受或收件账号不匹配的邀请无法签发。

## 停止与复用

```sh
scripts/product/family-demo/stop.sh --run family06
```

停止命令通过实例私有的本地域套接字通知前台进程，等到两个监听端口关闭并释放实例锁后返回。正常停止会清除本次前端构建，数据库和私有交付文件保留。再次启动沿用同一家庭与政策。合成政策和本机证书的有效期均为三十天。到期或需要从尚无共同监护关系的状态重跑时，另建实例。

```sh
scripts/product/family-demo/demo.sh prepare --run family06-next --synthetic-only \
  --port 18775 --gateway-port 18776
scripts/product/family-demo/start.sh --run family06-next
```

初始化需要项目的 `.venv`、uv 和 OpenSSL。实例只使用 `outputs/family-demo/<实例名>/product.sqlite3`，新建时拒绝覆盖已有实例。两个监听地址固定为 `127.0.0.1`，端口须不同，禁止选择 8765。日志位于 `logs/family-demo/<实例名>.log`，仅记录启停、固定网关操作及状态码。私有目录权限为 `0700`，密钥、登录凭证及证明文件为 `0600`。

## 受信网关与证据范围

| 操作 | 请求模型 | 回执模型 |
| --- | --- | --- |
| `families/context` | `FamilyOwnerBinding` | `FamilyInvitationContext` |
| `families/prepare` | `FamilyPrepareQuery` | `CanonicalFamilyRecipient` |
| `families/verify` | `FamilyAcceptanceQuery` | `FamilyAcceptanceVerification` |

本机演示按既有受信协议校验服务令牌、实际账号、家庭、儿童、主监护关联与版本。政策和核验回执均为 `synthetic`、`provisional=true`，没有正式批准引用。初始化通过现有建档许可和准备事务，仅对固定合成档案建立必要服务用途。模型改进、个人声线、原始音频及真实资料录入均未开放。[受信网关协议](family-invitation-authority.md)

两项作者自测分别覆盖私有初始化和真实网络流程。后一项实际构建页面、启动两个临时回环端口、登录两个账号、创建与撤回邀请、拒绝旧证明跨邀请复用、接受并重放原回执，以及撤销关系后拒绝旧会话读取。测试检查了未受信证书、缺少网关凭据及标记为正式来源的请求均被拒绝，也检查了终端和日志未包含本次登录凭证、会话秘密、邀请令牌或证明。复现命令如下。

```sh
PYTHONDONTWRITEBYTECODE=1 TMPDIR="$PWD/outputs/family-demo/.tmp" \
  uv run --no-cache --offline --frozen --no-sync -m unittest -v tests.product.family_demo.test_local_run
```

本次两项自测均通过，运行记录在 `logs/family-demo/family06-author-http.log`。本次结果只覆盖本机受控的合成家庭。浏览器实际交互由父 Agent 在上述端口验收。正式身份与监护资格、政策批准、真实消息投递仍需对应渠道提供证据。

## 交接文件

| 位置 | 本次文件 |
| --- | --- |
| `scripts/product/family-demo/` | [准备与私有签发命令](../../scripts/product/family-demo/demo.sh)、[启动入口](../../scripts/product/family-demo/start.sh)、[停止入口](../../scripts/product/family-demo/stop.sh) |
| `tests/product/family_demo/` | [包入口](../../tests/product/family_demo/__init__.py)、[命令参数](../../tests/product/family_demo/cli.py)、[实例准备](../../tests/product/family_demo/workspace.py)、[合成证明与网关核验](../../tests/product/family_demo/authority.py)、[应用与网关路由](../../tests/product/family_demo/apps.py)、[进程生命周期](../../tests/product/family_demo/server.py)、[自测](../../tests/product/family_demo/test_local_run.py) |
| `docs/product/` | `family-invitation-local-run.md` |
