# Atom Echo 远程真机联测

手机通过公网 HTTPS 打开 `/atom-lab`。经典款 Atom Echo 连接现场无线网络，主动轮询声伴服务。设备和手机可以位于不同网络，操作与回执都通过同一站点处理。

## 联测入口

联测页只在配置了 `private/atom-lab-token` 的合成演示实例开放。文件须为当前用户独占的普通文件，内容为该台设备的专用密钥。页面使用该实例主监护账号的登录会话，设备使用自己的密钥。部署使用独立 `public-7676` 实例，公网入口为 [远程设备联测](https://babelbeast.com:7676/atom-lab)。

在项目根目录签发一次性联测凭证。

```sh
bash scripts/product/family-demo/demo.sh access-credential --run public-7676 guardian
```

## 实物验证

使用 ESP-IDF 5.4.1 编译的 [经典 Atom Echo 合并镜像](../../outputs/product/atom-echo-lab-release/atom-echo-lab-esp32-merged.bin)，写入起始地址为 `0x0`。现场完成一次固件更新后，可用手机浏览器配网。配网时通过私密渠道向设备负责人提供 `outputs/family-demo/public-7676/private/atom-lab-token` 中的专用设备密钥。[编译与配网步骤](../../firmware/atom-echo-lab/README.md)

- 设备发起有效轮询后，页面才显示在线。
- 点击「播放测试音」后核对设备结束回执，并由设备旁人员确认实际听到测试音。
- 点击「录音」后对板子说「我想喝水」。设备采音最多四秒，回传 16 kHz 单声道样本。页面显示实际样本数并支持回听。当前录音的回听窗口为两分钟。
- 录音过程中点击「停止」。页面在收到同一操作号的设备停止回执后显示停止。超时保留未确认状态。

隔离应用测试已核对监护会话、写入保护、设备独立验证、实际 HTTP 采音回传及状态更新，并覆盖超时、重复回执和录音过期。远端实机证据以设备上线后的回执和现场观察为准。[接口测试记录](../../logs/atom-lab-api-tests.log)

2026-12-04，已部署到公网 `7676`。使用 Android 与 iPhone Chrome 的标识请求均返回联测页，未登录的状态查询返回 401。[公网核对记录](../../logs/atom-lab-public.log)
