# Atom Echo 远端固件

适用于 M5Stack Atom Echo 经典款 C008-C，处理器为 ESP32-PICO-D4，闪存为 4 MB。通过 USB 写入合并镜像并用手机浏览器配网后，可从产品网页发起物理配对、采音和确认播报。板子经 2.4 GHz Wi-Fi 主动连接 `https://babelbeast.com:7676`，运行期间可使用普通 USB 电源。

## 编译与镜像

本机使用 ESP-IDF 5.4.1、已有的 `esp-14.2.0_20241119` Xtensa 工具链和 `.espressif` 中已安装的运行环境。在仓库根目录执行下面的命令。其他主机可先用 Espressif 的 `export.sh` 启用同版本工具链，再运行 `scripts/build.sh`。

```bash
export IDF_PATH=/home/Akira/github/esp-idf
export IDF_TOOLS_PATH=/home/Akira/.espressif
export IDF_PYTHON_ENV_PATH="$IDF_TOOLS_PATH/python_env/idf5.4_py3.13_env"
export ESP_ROM_ELF_DIR="$IDF_TOOLS_PATH/tools/esp-rom-elfs/20241011"
export PATH="$IDF_PYTHON_ENV_PATH/bin:$IDF_TOOLS_PATH/tools/xtensa-esp-elf/esp-14.2.0_20241119/xtensa-esp-elf/bin:$PATH"
export PATH="$IDF_TOOLS_PATH/tools/esp32ulp-elf/2.38_20240113/esp32ulp-elf/bin:$PATH"
bash firmware/atom-echo-lab/scripts/build.sh
```

构建目录为 `outputs/product/atom-echo-lab-build/`。可刷镜像为 `outputs/product/atom-echo-lab-release/atom-echo-lab-esp32-merged.bin`，目标为 `esp32`，起始地址为 `0x0`，闪存参数为 DIO、40 MHz、4 MB。镜像内的引导程序、分区表和应用分别位于 `0x1000`、`0x8000` 和 `0x10000`。合并镜像会覆盖原有配置分区，重刷后需要重新配网。

## 现场配网

1. 首次启动会开启 `AtomEcho-Setup-XXXXXX` 热点。重新配网时按住机身正面的功能键，再上电或复位，等指示灯亮起后松开。
2. 每一轮先蓝色长亮，再依次显示八位随机热点密码。每组绿色闪烁的次数是该位数字，单次橙色闪烁代表 `0`。八组结束后停顿并重播。手机连接热点后，灯改为蓝色常亮。
3. 手机留在该热点，在 Safari 或安卓浏览器的地址栏输入 `http://192.168.4.1/`。填写现场 2.4 GHz 网络名称、网络密码和服务端签发的设备密钥。开放网络的密码可留空。
4. 看到保存成功后，板子将重启，手机可切回可访问服务端的网络。热点最多开启五分钟。过期、填错网络或更换设备密钥时，按第一步重新进入设置。

配置页通过一次性密码保护的 WPA2 热点提供。凭据只写入板载非易失性存储（Non-Volatile Storage, NVS），该固件的闪存配置未启用加密。板子联网后通过简易网络时间协议（Simple Network Time Protocol, SNTP）校时，校时成功后按系统信任根、主机名和证书有效期验证服务端。现场网络需要支持域名解析、SNTP 校时和 TCP 7676 出站连接。

## 配对、采音与播报

扬声器使用标准集成电路间音频总线（Inter-IC Sound, I2S），时钟引脚为 `GPIO19` 和 `GPIO33`，数据输出为 `GPIO22`。测试音为有渐入渐出的 1 kHz 正弦波，从 24 kHz 右声道送出。麦克风使用脉冲密度调制（Pulse Density Modulation, PDM），时钟为 `GPIO33`，数据输入为 `GPIO23`。经典 ESP32 在控制器 `I2S0` 上把麦克风数据转换成脉冲编码调制（Pulse Code Modulation, PCM）。扬声器和麦克风按半双工切换。[仓库硬件记录](../../docs/materials/atom-echo-20261203.md) · [M5Stack C008-C 官方录放样例](https://github.com/m5stack/M5Atom/blob/master/examples/Echo/RecordPlay/RecordPlay.ino) · [ESP-IDF I2S 文档](https://docs.espressif.com/projects/esp-idf/en/v5.4/esp32/api-reference/peripherals/i2s.html)

设备向 `POST /api/v1/atom-lab/device/poll` 发送 `Authorization: Bearer <key>`，空闲时 `runningId` 为 `null`，执行时沿用当前 `commandId`。产品模式声明 `protocolVersion: "shenban-atom-workflow-v2"`。`recordingActive` 和 `playbackActive` 分别在麦克风和扬声器的 I2S 通道启用成功后为 `true`，通道释放后复位。设备检测到旧服务端因扩展字段返回 `422` 时，临时使用仅含 `runningId` 的请求，并在空闲时重新探测。正常网络下空闲约每 500 毫秒轮询一次，执行中约每 150 毫秒一次，音频通道启用会触发一次提前轮询。

- `pair` 等待 `GPIO39` 上经过消抖的新按键动作，须在 `durationMs` 内发生。配对开始前已经按住时，须松开再按。成功、超时和取消分别按原标识回报 `completed`、`failed` 和 `stopped`。
- `play_audio` 使用同一设备认证，从 `GET /api/v1/atom-lab/device/audio/{commandId}` 获取单声道 16 位小端原始 PCM。固件用指令的 `sampleRate` 设定 16 kHz 或 24 kHz，送往扬声器右声道。下载上限为 160000 字节，约为 5 秒（16 kHz）或 3.33 秒（24 kHz）。固件分块暂存，并在增加缓冲块时检查内部堆余量。下载与轮询复用一条传输层安全（Transport Layer Security, TLS）连接的内存预算，下载结束后先轮询一次处理期间收到的 `stop`。播报期间继续轮询，末尾送出并释放 I2S 后才回报完成。
- `record` 以 16 kHz 单声道采集有符号 16 位小端 PCM，硬时限为 4 秒，最多 128000 字节。`retainLocal: true` 时，正常完成或收到 `keepPcm: true` 的停录请求后，PCM 最多在板上内存暂存 120 秒，从 I2S 释放时起算。录音回执正文为空，`X-Atom-PCM-Bytes` 为原始 PCM 字节数，`X-Atom-Wav-SHA256` 为标准 44 字节 RIFF/WAVE 头加 PCM 的 SHA-256 小写十六进制值。无样本的 `stopped` 使用空正文，省略这两个头。
- `upload` 用 `sourceId` 查找暂存的原录音。设备把原始 PCM 以 `application/octet-stream` 发到 **上传指令**的回执地址，服务端返回 `204` 后擦除该片段。断线后可用同一上传指令重试，仍受暂存到期期限约束。`discard` 用 `sourceId` 擦除对应片段，回执为空。板上同时暂存一条录音，暂存期间新的采音请求会回报 `failed`。
- `stop` 优先让音频任务停止，禁用并释放 I2S 通道、拉低时钟线后再回报 `stopped`。Wi-Fi 断开事件直接通知音频任务停录，执行期间轮询失败也触发安全停止。安全停止和未要求保留的停录均擦除本次采音，回执为空。旧联测 `play` 保留最长 900 毫秒的测试音。旧联测采音省略 `retainLocal` 或设为 `false`，采音完成时仍直接上传 PCM，只有明确要求保留的停录才附带已有样本。

设备将结果发送到 `POST /api/v1/atom-lab/device/result/{commandId}`，设置 `X-Atom-Result: completed|stopped|failed`。旧协议返回单独的停录标识时，在原操作结束后额外回报该标识。待回执按原标识重试，设备在本次运行期间记录最近 64 条已处理的标识以避免重复执行。设备密钥仅经板载配网页面设置，用于已验证的 HTTPS 请求。

## 现场核验

- 在网页发出配对，再短按板上按键，核对原标识的成功回执。分别核对超时、取消及发令前已按住按键的情况。
- 用 16 kHz 和 24 kHz 各发一次确认播报，核对实际朗读、播报开始和完成。另在下载期间和出声期间各发送一次 `stop`，核对扬声器和回执。
- 分别让产品采音自然完成和提前保留式停录，核对板载片段的字节数及摘要，并确认明确提交前未上传原音。提交后用 16 kHz 单声道回放，对比同一段音频的摘要，然后验证丢弃和到期后的提交失败。
- 采音时断开板子的 Wi-Fi，核对 I2S 时钟引脚停止及重连后的无正文回执。再走一次旧联测测试音、直接采音回执和丢弃停录。安卓和 iPhone 各验证一次首次配网。
