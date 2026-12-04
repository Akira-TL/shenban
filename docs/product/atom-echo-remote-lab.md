# Atom Echo 远程真机联测

手机从[声伴账号入口](https://babelbeast.com:7676/account)进入产品。经典款 Atom Echo 连接现场无线网络，主动轮询声伴服务。设备和手机可以位于不同网络，操作与回执都通过同一站点处理。

## 产品联测

独立公网合成库已发布 13 项演示内容，包括练习、绘本和情景。家长账号可进入家长首页并从儿童管理切换到儿童受限会话。康复师、协同和运营分别使用各自账号进入工作台。训练计划、采集计划和伙伴素材使用此库的实际记录。

1. 监护账号登录后，从[设备搜索](https://babelbeast.com:7676/device-search)选中「合成小星」并搜索联网设备。选择在线的 Atom Echo，按板上功能键完成物理确认，再绑定设备。
2. 在设备管理中查看连接与固件。进入儿童表达页面，使用外接麦克风录音，停录后明确提交。音频经原录音处理流程进入表达识别。
3. 核对并确认表达，在播放页选择外设播报。板子接收本次确认文字的实际合成音频，页面读取板端事件。录音在板上暂存，收到提交请求才上传。

家长、康复师和协同凭证以 `access-credential --run public-7676` 加对应角色签发。运营只读账号可通过 `bash scripts/product/demo/ops.sh --synthetic-only --run public-7676` 签发凭证。[演示账号说明](demo-access.md)

## 联测入口

设备诊断页只在配置了 `private/atom-lab-token` 的合成演示实例开放。文件须为当前用户独占的普通文件，内容为该台设备的专用密钥。页面使用该实例主监护账号的登录会话，设备使用自己的密钥。需要定位采播故障时可打开[设备诊断](https://babelbeast.com:7676/atom-lab)。

在项目根目录签发一次性联测凭证。

```sh
bash scripts/product/family-demo/demo.sh access-credential --run public-7676 guardian
```

## 实物验证

使用 ESP-IDF 5.4.1 编译的 [经典 Atom Echo 产品联测镜像](../../outputs/product/atom-echo-lab-release/atom-echo-workflow-v2-esp32.bin)，写入起始地址为 `0x0`。现场完成一次固件更新后，可用手机浏览器配网。配网时通过私密渠道向设备负责人提供 `outputs/family-demo/public-7676/private/atom-lab-token` 中的专用设备密钥。[编译与配网步骤](../../firmware/atom-echo-lab/README.md)

- 设备发起有效轮询后，页面才显示在线。
- 点击「播放测试音」后核对设备结束回执，并由设备旁人员确认实际听到测试音。
- 点击「录音」后对板子说「我想喝水」。设备采音最多四秒，回传 16 kHz 单声道样本。页面显示实际样本数并支持回听。当前录音的回听窗口为两分钟。
- 录音过程中点击「停止」。页面在收到同一操作号的设备停止回执后显示停止。超时保留未确认状态。

隔离应用测试已核对监护会话、写入保护、设备独立验证、实际 HTTP 采音回传及状态更新，并覆盖超时、重复回执和录音过期。远端实机证据以设备上线后的回执和现场观察为准。[接口测试记录](../../logs/atom-lab-api-tests.log)

2026-12-04，已部署到公网 `7676`。使用 Android 与 iPhone Chrome 的标识请求均返回联测页，未登录的状态查询返回 401。[公网核对记录](../../logs/atom-lab-public.log)
