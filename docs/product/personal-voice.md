# 个人声线

对话和伙伴从 `/personal-voice` 直接进入，本次儿童和来源随页面返回。采集、确认生成和试听设置分别使用 `/personal-voice/capture`、`/personal-voice/review` 与 `/personal-voice/selection`。

## 本机样例音色

`public-7676` 通过回环 HTTPS 网关运行 MeloTTS 和 OpenVoice V2。使用三条程序合成的普通话参考音，经产品录音上传、质量检查、样本确认和生成任务取得声线版本。儿童模式的声音选择页显示「样例克隆音色」，可试听，也可在确认文字后选择手机播报。 [引擎与版本](voice-engine.md)

已有合成实例并发布声线采集计划时，从仓库根目录运行以下命令。这里使用 `voice-check`，与公网实例分开。先运行引擎准备和实例配置，再在各自终端启动网关与应用。

```bash
bash scripts/product/voice-engine/prepare.sh
bash scripts/product/voice-demo/run.sh prepare --run voice-check --port 18826
config="$PWD/outputs/family-demo/voice-check/private/voice-gateway"
bash scripts/product/voice-gateway/start.sh "$config"
```

```bash
bash scripts/product/family-demo/demo.sh start-access --run voice-check \
  --scanner-socket /实际路径/clamd.sock
```

应用就绪后，在新终端生成并验证。

```bash
bash scripts/product/voice-demo/run.sh exercise --run voice-check --verify-playback
```

联测脚本使用产品接口签发合成用途、提交登记的合成录音、生成、启用、试听和播报。样例音频写入实例的私有目录。网关仅处理该实例登记的合成参考音，实际生成预览通过格式、电平和长度检查后签发工程回执。实例许可、录音保留期限或回执到期后，不能继续使用该次声线。真人声线质量、安全、授权及撤回全链路由 70 号议题继续记录。 [验收记录](../../.scratch/all-end-integration/issues/70-personal-voice-evidence.md)

## 声线目录

合成演示的预设目录包含标准、阳光、温柔和活力，分别绑定独立标识及确切版本。四款声音由本机 eSpeak NG 普通话合成器生成，阳光、温柔和活力各用独立的语速和音高参数。标准保留原有标识与渲染参数。试听使用同一句话，保存后儿童表达播报按所选预设版本生成。实际音色和手机或外设出声待实机确认。

G04 使用 API-36 的无参数声线目录，读取当前儿童有权查看的个人声线、预设、已保存的选择及不可用原因。尚未保存时 `selectedVoiceId` 为空。C06 主动改用标准声音时使用 `includePersonal=false` 查询预设。

个人声线采集使用独立合成用途、适用采集计划和当前有效样本。生成任务读取实际网关阶段与安全验证结果，未到可用状态时无法启用。监护人分别控制启停，服务在生成、试听和播放前重核本人、儿童、样本及用途。试听对默认声线无写入。保存默认声线后从已确认表达进入播报会读取其精确版本，遇到失效状态可以手动切换本次播报为标准音色。

生成任务成功时，声线版本和 `voice.ready` 事件由通过安全验证的实际结果同事务登记。任务和生成预览在当前儿童与合成授权能对应到原授权时返回 `readyEvent`，其中含已登记的事件标识、声线标识、版本标识和版本号。回执只提供验证历史。试听和选择继续使用当前声线状态、监护启用和用途授权校验。

G03 的生成详情在核对同一儿童、采集批次和合成同意后显示对应声线的版本号与验证事件。后续授权回执省略事件时，页面清除此两项。生成任务完成后可进入声音选择页查看启用状态。

G03 按 API-32 提交 `POST /collections/{collectionId}/build`，用途为 `voice_synthesis`。页面读取 `202` 中的任务标识，并经 API-33 的 `GET /jobs/{jobId}` 核对任务和授权范围。取消及重试使用 `/jobs/{jobId}/cancel` 与 `/retry`。重试回执须关联原任务，原操作键的重试由同一任务服务处理，可选原因参与幂等比对。既有专用路径仍指向同一后端任务。

### 复用已有识别录音

同一儿童的识别录音可在本人及主监护人独立同意合成用途后逐条试听、确认复用。正式资料还须在 `SHENBAN_PERSONAL_VOICE_APPROVAL` 对应的有效声线服务审批中明确设置 `recognitionReuseAllowed`，并绑定当前声线采集计划。服务核对原识别采集批次、原录音的正式采集记录、原用途许可和本次读权限。录音的题目内容版本须与声线题目匹配，采样率按原录音与现行批准核对。质量检查通过后才计入复用进度。原识别录音保持独立管理。

复用关系保存所用批准及质量规则的绑定。生成任务在冻结样本、读取原音和登记生成结果前重验同一批准、原用途、录音版本和两种用途同意。批准或质量规则变更后，可按当前条件重新逐份确认或独立采集。正式样本、声线服务和浏览器联动待验。

G03 读取新样本回执时更新录音名单。录音不再可查看或复用时停止试听并移出。仍可查看的录音保留已展开的移除原因及当前输入焦点。

G01 为当前主监护人提供启停、撤回合成用途和删除入口。个人声线管理可打开所选版本或该儿童全部声线资料的删除影响。家长处置弹层锁定原儿童与声线范围，读取影响后由监护人再次核验并主动提交。关闭弹层返回该儿童的 G01，对话或伙伴作为原来源保留。单版本删除的回执按原版本读取，全部声线资料的回执按该儿童的完整声线范围读取。[声线处置接口与回执](personal-voice-erasure.md)

同源页面确认撤回该儿童的合成用途时，个人声线页面取消在途请求和媒体，清除旧采集、试听和生成展示，提供重新核对及打开声音选择的入口。

### 个人声线启停的监护核验

页面先调用 `POST /api/v1/voice-profiles/{voiceId}/guardian-proof` 核验短期凭证，再将签发的一次性证明用于同一声线的 `PATCH` 请求。证明绑定当前会话、已验证主监护、监护关系修订、儿童、确切声线版本及修订和目标启停状态。核验后如果原监护关系或版本已变化，需要重新打开当前声线并再次核验。启用继续要求当前版本就绪且合成用途有效。

个人试听和确认文本合成绑定当次声线修订。请求发出前、逐段取音时和交付前重核相同的声线与安全回执。合成中途停用又重新启用同一声线时，旧合成结果失效，需要重新发起。

正式资料使用 `SHENBAN_GUARDIAN_GATEWAY_URL` 和 `SHENBAN_GUARDIAN_GATEWAY_TOKEN` 调用受信的 HTTPS `POST /voices/verify`。请求包含 `binding`、`challenge` 和 `credential`。`binding` 包含 `guardianId`、`identityProvider`、`identitySubject`、`sessionId`、`relationshipId`、`relationshipRevision`、`childId`、`voiceId`、`versionId`、`version`、`voiceRevision` 和 `enabled`。回执须带回原 `binding` 与 `challenge`、真实来源 `dataOrigin`、监护确认 `guardianConfirmed`、核验与到期时间和 `evidenceRef`。服务端仅保存回执引用的摘要，用于拒绝重放。明确启用的本机合成资料仍使用本机一次性凭证。正式渠道目前待联调。

受信部署使用 `SHENBAN_PERSONAL_VOICE_APPROVAL` 配置实际服务及批准材料，并用 `SHENBAN_PERSONAL_VOICE_GATEWAY_TOKEN` 安全接入。审批文件须为服务账号或系统管理员持有的普通文件，允许所有者或所属组读取，禁止组写入及其他用户访问。服务核对文件来源、读取期间的一致性以及重复字段，沿用 16 KiB 大小上限。任务、试听、结果文件和撤销使用实际网关回执。API-74 可以立即使已选声线版本失效，并记录外部模型撤销是否确认。正式本人样本、采集质量门槛、儿童录音处理与声线安全仍待相应议题核对。现有上传为 16 kHz。[声线与衍生物处置](personal-voice-erasure.md)
