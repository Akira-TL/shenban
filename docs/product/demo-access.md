# 声伴本机合成联测账号与授权

本入口用于家长、康复师和协同工作台联测。准备命令在 `outputs/family-demo/<实例名>/product.sqlite3` 建立独立产品库。实例包含虚构儿童「合成小星」、绑定该儿童的主监护关系，以及一个获授权的机构班组。演示账号、关系、用途同意、机构成员和儿童授权均由现有产品事务建立。

## 本次已准备的演示

`dec04-showcase` 已登记「合成小星」和「合成小禾」两个虚构儿童。同一主监护人可切换两个档案，康复师和机构协同人员的班组范围是小星。另有独立的运营只读查看员。[儿童切换](demo-second-child.md) · [运营查看](demo-ops.md)

演示库已发布 13 个内容版本和 64 段普通话配音，并装入两套独立采集计划、成长规则及六张装扮和勋章素材。康复师可使用三套原创文字观察题，记录留在合成档案，评分留空。12 月 4 日，「合成小星」的家庭计划包含一项预计 5 分钟的日常词语跟读。参与者完成练习后产生本次结果。[内容](demo-content.md) · [观察题](demo-assessments.md) · [训练排程](demo-plan.md)

```sh
bash scripts/product/family-demo/demo.sh start-access --run dec04-showcase
```

桌面本机通过 [账号入口](http://127.0.0.1:18785/account) 打开。为所需角色签发凭证时使用同一个实例名。手机联测须使用设备能够访问的 HTTPS 测试地址，外设由实际型号和回执配置。[实机联测清单](device-integration-checklist.md)

演示服务接入本机缓存的真实识别后端。识别任务仍须有当前儿童上下文和主动提交的录音。正式端的个人资料、模型发布和真实身份授权继续沿用生产门禁。

演示入口启动时给临时构建的页面加入「合成演示」标记。儿童、家长、康复师、机构协同和运营页面共享同一标记，截图也保留演示来源。

### 从手机进入

让同机反向代理用手机信任的证书提供专用 HTTPS 地址，并限制访问范围到联测人员。代理上游仍指向 `http://127.0.0.1:18785`。在该 HTTPS 站点的转发位置设置以下字段，把 `demo.example.net` 换成批准的实际域名。使用其他端口时，`Host` 和启动来源都带同一个端口。

```nginx
proxy_pass http://127.0.0.1:18785;
proxy_set_header Host demo.example.net;
proxy_set_header X-Forwarded-Proto https;
proxy_buffering off;
client_max_body_size 2m;
```

```sh
bash scripts/product/family-demo/demo.sh start-access --run dec04-showcase \
  --https-origin https://demo.example.net
```

手机在该域名的 `/account` 登录。应用核对代理从本机发来的固定站点和 HTTPS 标记，并在此模式中启用安全会话。录音与外设接入可在同一命令里叠加对应参数。当前未部署联测代理，原有本机入口可单独使用。

### 录音联测接入

录音使用 `dec04-showcase` 的现有隔离库 `outputs/family-demo/dec04-showcase/product.sqlite3`。用实际 ClamAV 守护进程提供的 Unix 套接字绝对路径启动。基础表达和训练录音可签发 `service` 用途许可。

```sh
bash scripts/product/family-demo/demo.sh approve-capture --run dec04-showcase \
  --synthetic-only --purpose service
bash scripts/product/family-demo/demo.sh start-access --run dec04-showcase \
  --scanner-socket /absolute/path/to/clamd.sock
```

签发命令复核此实例的主监护关系和所选用途的当前同意。儿童受限主体沿用产品的儿童模式身份，签发时只准备主体和许可，联测仍由监护人进入同一儿童的受限会话。小星本次基础录音许可已签至北京时间 12 月 4 日 20:18。有效期与保留期默认同为 24 小时，遇到同意较早到期时相应缩短。用 `--hours` 可选 1 至 24 小时。

康复师主动录音使用同一库里已接受邀请的登记账号。在 T03 为合成小星新建并开始评估，进入 T04。从现有评估详情接口 `GET /assessments/{assessmentId}` 的 `data.assessment` 读取 `assessmentId` 和 `cursor`，后者是当前题目的标识。在同一主机用实际值签发必要服务许可。

```sh
bash scripts/product/family-demo/demo.sh approve-capture --run dec04-showcase \
  --synthetic-only --purpose service --hours 24 \
  --assessment-id "$assessment_id" --question-id "$question_id"
```

签发时核对登记机构和班组、已接受的邀请、儿童级 `assessment.write`、有效服务同意、进行中的任务及当前量表题目。有效期和保留期同时受成员资格、儿童授权和服务同意到期时间约束，最长 24 小时。许可按康复师账号、儿童和 `service` 用途生效，签发所用任务和题目写入许可依据。每次录音仍由 T04 服务重新校验会话、机构、儿童、任务和当前题目。签发后刷新 T04，再由康复师主动录制，提交的音频继续由实际 ClamAV 扫描。麦克风不可用时可保存文字观察。[评估录音契约](assessment-tasks.md)

识别适配与个人声线默认关闭。需要联测时先分别取得 `recognition_adaptation` 或 `voice_synthesis` 的有效同意，再显式选择该用途签发。基础服务录音许可只用于 `service`。

`start-access` 在启动前静态核对套接字的类型、归属及权限，将合格路径交给录音服务。安全扫描在处理主动提交的录音时执行，回执来自 ClamAV。缺少扫描路径或有效许可时，录音保持不可用。台架同时使用外设时，可在同一启动命令中提供下述 `--device-config`。 [录音服务契约](recording-uploads.md)

### 外设台架接入

外设方提供测试地址、令牌和回执密钥后，把它们写入当前用户独占的私有 JSON，文件权限为 `0600`，并引用正式获准的设备策略文件。字段为 `adapterUrl`、`adapterToken`、`receiptKeyHex`、`policyFile` 和带时区的 `validUntil`。策略文件同样须为私有文件，由型号、协议和固件的获准数据填写。演示进程核对并接入这些配置。

```sh
bash scripts/product/family-demo/demo.sh start-access --run dec04-showcase --device-config /absolute/private/device-access.json
```

手机、真实录音和外设同时联测时，用下列命令启动一次。把三个示例值换成联测地址、实际扫描套接字和私有设备接入文件。

```sh
bash scripts/product/family-demo/demo.sh start-access --run dec04-showcase \
  --https-origin https://demo.example.net \
  --scanner-socket /absolute/path/to/clamd.sock \
  --device-config /absolute/private/device-access.json
```

## 准备与启动

在项目根目录执行。准备命令只接受新实例名。每次撤回演练可使用新的独立实例。

```sh
bash scripts/product/family-demo/demo.sh prepare-access --run dec04-access --synthetic-only
bash scripts/product/family-demo/demo.sh start-access --run dec04-access
```

默认入口为 [本机账号页](http://127.0.0.1:18785/account)。如端口已占用，准备新实例时显式传入 `--port`。启动时使用已安装的前端工具，将构建结果写入该实例的临时目录。服务只监听本机回环地址，数据库、凭证及清单均保存在该实例内。

启动日志记录在 `logs/family-demo/<实例名>.access.log`。联测实例对应 `logs/family-demo/dec04-showcase.access.log`，用于查看前端构建错误及服务启动和停止记录。

```sh
bash scripts/product/family-demo/stop.sh --run dec04-access
```

## 台架联测的内容与奖励

同一轮联测始终使用同一个 `--run`。以 `dec04-access` 为例，产品库为 `outputs/family-demo/dec04-access/product.sqlite3`。内容方通过现有内容目录命令向此库导入并发布合成版本。导入与发布分别显式指定库路径及合成资料开关。 [内容导入与发布](content-catalog.md)

```sh
instance="$PWD/outputs/family-demo/dec04-access"
SHENBAN_PRODUCT_DATABASE="$instance/product.sqlite3" SHENBAN_ALLOW_SYNTHETIC_DATA=1 \
  bash scripts/product/content-catalog.sh import /absolute/path/to/package.json
SHENBAN_PRODUCT_DATABASE="$instance/product.sqlite3" SHENBAN_ALLOW_SYNTHETIC_DATA=1 \
  bash scripts/product/content-catalog.sh publish /absolute/path/to/approval.json
bash scripts/product/demo/rewards.sh --synthetic-only "$instance"
```

奖励准备命令将规则与素材复制到同一实例的 `rewards/policy.json` 和 `rewards/assets/`。启动前备齐两者。`start-access` 核对实例、目录和文件的归属及权限，在服务进程内把这对路径分别传给 `SHENBAN_REWARD_APPROVALS_PATH` 与 `SHENBAN_REWARD_ASSETS_DIR`。已准备的目录须为私有实际目录，策略与素材须为当前用户独占的普通文件。缺任一路径时，奖励服务保持未配置。启动命令沿用隔离环境，奖励文件由服务端继续按规则核验。 [演示奖励规则与课程绑定](demo-rewards.md)

## 签发一次性凭证

使用独立的浏览器会话分别操作三个账号。每次登录前，在第二个终端为对应角色签发一次性凭证。实际凭证写入权限为 `0600` 的私有文件，命令只显示文件路径。凭证有效期为五分钟。请通过本机编辑器读取并填入登录框，关闭会记录输入的截图、录屏和请求跟踪。

```sh
bash scripts/product/family-demo/demo.sh access-credential --run dec04-access guardian
bash scripts/product/family-demo/demo.sh access-credential --run dec04-access therapist
bash scripts/product/family-demo/demo.sh access-credential --run dec04-access collaborator
```

| 角色 | 私有文件 | 登录后入口与范围 |
| --- | --- | --- |
| 主监护人 | `private/guardian.credential` | `/parent`、`/children`、`/family`。只管理自己的合成儿童，可查看和撤回已建立的同意 |
| 康复师 | `private/therapist.credential` | `/therapist`。仅处理本班获授权儿童，可读取进度、计划和报告，并拥有计划与评估写权限 |
| 协同人员 | `private/collaborator.credential` | `/collaboration`。仅在合成演示班读取获授权儿童的进度、计划及报告 |

实际机构、班组、儿童和授权编号见私有清单 `outputs/family-demo/dec04-access/access.json`。工作人员的成员资格和机构授权在实例准备两天后到期。协同账号采用现有合成权限政策的只读范围，K03 分发需要额外的受支持写权限。

## 用途与撤回

准备阶段只建立必要服务同意。机构授权只绑定这一用途。进入 `/family` 后，由主监护人打开该儿童的授权记录，选择需要撤回的同意并按页面确认。服务端回执区分撤回和后续处置状态。必要服务同意撤回后，新签发的登录凭证仍受当前用途授权约束。

识别适配、模型改进和个人声线各自默认关闭。要联测某一用途，先按实际目的签发对应的合成证明，再用主监护人完成该用途的页面确认。用途在同意事务提交后生效。

```sh
bash scripts/product/family-demo/demo.sh purpose-evidence --run dec04-access recognition_adaptation
```

其他用途的参数分别是 `model_improvement` 和 `voice_synthesis`。个人声线的本人同意由操作者独立确认，对应参数为 `--include-speaker-consent`，只适用于此合成实例。证明只写入实例的私有文件。

## 演示展示范围

账号、班组、对象授权和撤回状态以实际服务回执为准。训练历史、评估报告、识别模型和个人声线随真实业务处理结果呈现，首次创建的实例相应页面可以为空。外设绑定、灯效、出声和固件状态以实际设备回执为准，接入条件待明天联测。正式身份提供方、真实监护核验、法律文本及生产数据使用门禁沿用产品现有规则。

原有家庭邀请演示继续使用 `prepare`、`start`、`credential` 与 `proof` 命令。多端联测使用本页的命令。
