# 外设采音与停录

声伴使用当前儿童的已认证设备绑定。服务端核对设备型号、协议、固件、绑定修订、签名遥测和专用采音能力，然后为本次采音分配独立标识。外设停录能力须同时出现在获准型号配置和实际绑定中。采音另需适配器签名声明支持有序启停、硬件截止时间、失连停录和媒体互斥。

## 应用接入

主应用通过 `mount_device_recordings(router, device_bindings, uploads)` 复用已有绑定和录音上传服务。儿童在 C02 选择「使用外接麦克风」，随后按尾号选择本人的已绑定设备。页面停止已有播报并出示物理启停回执。录音成功处理后，C02 把 `recordingId` 交给原识别入口。浏览器在离页和系统中断时尝试请求丢弃及停录，重新进入后可核对当前绑定的原任务。当前外设协议回执提供采音状态与最终片段时长，实时波形需另有设备音量数据；手机麦克风使用本机音频帧显示波形。

| 方法及路径（前缀 `/api/v1`） | 契约 |
| --- | --- |
| `GET /device-bindings/{bindingId}/recording-capability` | 核对当前设备、固件和签名能力，返回绑定修订、设备修订、本次时长上限和可用的音频格式 |
| `GET /device-bindings/{bindingId}/recordings/current` | 读取该绑定的未结录音，供恢复原停录请求 |
| `POST /device-bindings/{bindingId}/recordings` | 提交 `captureId`、`expectedBindingRevision`、`expectedDeviceRevision`。以 `captureId` 作为 `Idempotency-Key`。只保存预留 |
| `POST /device-recordings/{captureId}/start` | 使用预留返回的 `startCommandId` 和录音修订发送开始请求，幂等键等于指令标识 |
| `POST /device-recordings/{captureId}/stop` | 使用 `stopCommandId` 和原绑定修订请求停录，幂等键等于指令标识。`discard` 可立即撤销该片段在本应用的提交资格 |
| `GET /device-recordings/{captureId}` | 核对原指令签名回执。超时、网络断开和浏览器发出停录请求时，物理状态仍待核对 |
| `POST /device-recordings/{captureId}/audio` | 明确提交时使用实际停录的 `stoppedReceiptId` 及当前录音修订，读取核验过的 WAV |

## 适配器协议

复用 `SHENBAN_DEVICE_ADAPTER_URL`、`SHENBAN_DEVICE_ADAPTER_TOKEN`、`SHENBAN_DEVICE_RECEIPT_KEY` 和 `SHENBAN_DEVICE_POLICY_PATH`。外层签名沿用 `DeviceAdapter.call` 的挑战值、操作和请求载荷绑定。采音消息的 `mediaVersion` 为 `shenban-device-recording-v1`。

- `media/recording/capabilities` 回显真实绑定、设备、协议、绑定修订、设备修订和固件，提供有时效的观察时间，并声明硬件截止时间、断连停录、媒体互斥、指令顺序及仅按请求上传。可同时提供 `audioMime=audio/wav` 和有上限的 `maxChunkBytes`。
- `media/recording/start` 和 `media/recording/stop` 使用同一 `captureId`，分别采用序号 1、2 和稳定指令标识。适配器须以指令标识去重，在处理停录后阻断迟到的开始请求。运行时还须阻止该设备与播报或固件操作同时占用媒体。开始命令携带接受截止时间、硬件停止期限和音频留存上限。
- `media/recording/status` 按原指令读取签名结果。确认采音或停录须提供确切 `receiptId`、真实观察时间和 `physicalReceipt=true`。停录回执须来自对该录音的物理状态核对，并绑定原设备、协议、绑定修订、采音标识和指令序号。适配器须保留原指令的可核对状态。普通接收确认、离线状态和计时到期只提供待核对状态，该绑定须核对原录音后才能开始新采音。
- `media/recording/chunk` 在用户明确提交后，按停录回执、录音摘要和有界偏移返回签名片段。服务端逐片重验当前用途与收件绑定，核对完整字节数、摘要和标准单声道 16 kHz、16 位 PCM WAV。浏览器随后使用现有录音预留、上传、处理和任务查询接口。

无适配器认证配置、无专用能力回执或无现行录音用途和留存许可时，采音入口保持不可用。当前录音入口只接受产品已批准的合成档案采集许可，真实儿童资料仍受正式录音留存政策约束。原音在明确提交前留在设备临时缓冲区，适配器须执行丢弃及留存上限。持久化处理从现有产品上传流程开始。

本轮完成协议和代码的语法检查。目标型号、固件、实际回执格式、断连后的硬件停录及临时缓冲清理需要设备方数据和 72 号真机验收。
