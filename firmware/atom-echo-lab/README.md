# Atom Echo 远端联测固件

适用于 M5Stack Atom Echo 经典款 C008-C，处理器为 ESP32-PICO-D4，闪存为 4 MB。首次将合并镜像通过 USB 写入待联测板后，现场人员可用安卓或 iPhone 的浏览器配网，联测人员可通过服务端网页操作。板子经 2.4 GHz Wi-Fi 主动连接 `https://babelbeast.com:7676`，运行期间可使用普通 USB 电源。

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

## 录放与结果

扬声器使用标准集成电路间音频总线（Inter-IC Sound, I2S），时钟引脚为 `GPIO19` 和 `GPIO33`，数据输出为 `GPIO22`。测试音为有渐入渐出的 1 kHz 正弦波，从 24 kHz 右声道送出。麦克风使用脉冲密度调制（Pulse Density Modulation, PDM），时钟为 `GPIO33`，数据输入为 `GPIO23`。经典 ESP32 在控制器 `I2S0` 上把麦克风数据转换成脉冲编码调制（Pulse Code Modulation, PCM）。扬声器和麦克风按半双工切换。[仓库硬件记录](../../docs/materials/atom-echo-20261203.md) · [M5Stack C008-C 官方录放样例](https://github.com/m5stack/M5Atom/blob/master/examples/Echo/RecordPlay/RecordPlay.ino) · [ESP-IDF I2S 文档](https://docs.espressif.com/projects/esp-idf/en/v5.4/esp32/api-reference/peripherals/i2s.html)

设备向 `POST /api/v1/atom-lab/device/poll` 发送 `Authorization: Bearer <key>` 和 `{"runningId":null}`，有音频指令进行中时使用该指令的标识。网络等待和音频运行在不同任务中。正常网络下空闲约每 500 毫秒轮询一次，运行时约每 150 毫秒一次，实际间隔还取决于网络往返时间。播放上限为 900 毫秒的音频，采音硬时限为 4 秒。收到 `stop` 会停止当前音频任务，禁用并释放 I2S 通道，将时钟线拉低后才提交 `stopped`。`stop` 若带独立标识，以该次轮询发送的 `runningId` 定位音频任务，并在音频任务结束后附加提交该标识的结果。

设备将结果发送到 `POST /api/v1/atom-lab/device/result/{uuid}`，沿用设备密钥，设置 `X-Atom-Result: completed|stopped|failed`，以服务端 `204` 确认收件。只有采音完成才上传 `application/octet-stream`，内容为 16 kHz 单声道有符号 16 位小端原始 PCM，最多 128000 字节，停录或失败时释放采音缓冲。短暂断线时，待提交结果保存在内存中，恢复后按同一标识重试。收件确认或明确拒收后释放缓存。

## 现场核验

- 发出播放指令，在板旁确认听到约 0.9 秒的测试音，并比对服务端 `completed`。
- 发出采音指令并说话，确认收到的原始 PCM 可按 16 kHz 单声道回放。另一次采音在进行中发送 `stop`，核对 `stopped` 和空请求体，随后重新发一次播放或采音指令。
- 采音过程中断开板子的 Wi-Fi，等待超过四秒再恢复，核对晚到的结果及音频长度。两款手机分别至少用浏览器走一遍配网。
