# 本地真实音频研究与表达演示

本轮提供品牌表达界面、原研究页面和真实模型接口，首轮试用面向喝水、休息、求助等日常短句。现有 MDSC 训练与评测偏短句、唤醒词和家电指令；日常表达的可靠性需要另行用授权录音验证，页面上的建议句子不作为模型已达到效果的证据。

## 你可以怎样试用

上传录音或主动录音可生成待确认的候选文字。


蓝白品牌界面的安装、截图和验证范围见 [前端试用说明](design/bp-aligned/implementation.md)。旧研究页面位于 `/research`，保留原模型与适配模型的上传对比，不提供确认展示或播报。

第一轮反馈只需记录想表达的原话、识别文字、哪里不方便核对。下一轮效果试用再由目标用户自愿提供少量常用短句和对应文字；录音按舒适方式完成，不以反复说清困难发音为使用门槛。

## 运行、停止与复现

```sh
bash scripts/api/setup.sh
bash scripts/web/setup.sh
bash scripts/web/start.sh
```

启动脚本以前台方式运行，仅绑定 `127.0.0.1`，日志位于 `logs/inference-api.log`，运行记录为 `logs/inference-api.pid`。模型首次使用时加载并在本进程缓存；同一服务可选择原始模型与既定 `checkpoint-660` 的正式适配导出，不接受任意权重目录或个人档案。

另一个终端可运行：

```sh
bash scripts/api/verify.sh
bash scripts/api/stop.sh
```

验证结果保存到 `outputs/api-smoke-v1/report.json`，验证日志写入 `logs/api-verification.log`。停止脚本核对项目路径与运行入口再发出终止请求，启动入口负责结束子进程和清理运行记录。需要其他空闲端口时设置 `SHENBAN_API_PORT`，同时将验证参数 `--url` 改为相同本机地址。

接口描述由服务提供 `GET /openapi.json`，可用以下静态命令导出到 [OpenAPI 文件](openapi/asr.json)：

```sh
uv run --frozen --no-sync python -m shenban.api.app --export-openapi docs/openapi/asr.json
```

直接调用示例：

```sh
curl --noproxy '*' -F 'model=adapted' \
  http://127.0.0.1:8765/v1/asr/dysarthria/transcribe
```

## 识别接口约定

`POST /v1/asr/dysarthria/transcribe` 接收 `multipart/form-data`：`audio` 为 WAV 文件，`model` 可选 `adapted` 或 `baseline`，默认使用本轮选定的适配模型。文件须为 16 kHz、单声道、16 位 PCM，最长 30 秒；整个请求限制为 1,100,000 字节。品牌界面先在浏览器内解码并转换支持的录音格式，再调用此接口；旧研究页面和直接调用仍需提交合规WAV。

成功响应沿用 [识别数据契约](contracts.md) 的 `ASRResponse`：候选文字保持 `needs_confirmation`，分数缺失时使用 `score_type=unavailable` 和 `score=null`，不生成虚构时间戳或音素判断。识别输出不产生已确认文本，也不自动进入播报。

| 情况 | HTTP 状态 | 结果 |
| --- | ---: | --- |
| 得到候选文字 | 200 | 待核对，保留模型版本与实际耗时 |
| 数字静音 | 200 | 不可用，无候选，不送入识别模型猜测 |
| 模型未产生非空文字 | 200 | 不可用，无候选，保留实际模型版本 |
| WAV 损坏、格式或时长不符 | 400 | 不可用，提示支持的录音格式 |
| 请求超过大小限制 | 413 | 请求体过大 |
| 请求字段缺失或无效 | 422 | 字段校验失败 |
| 模型或本机资源不可用 | 503 | 不可用，可稍后重试 |

数字静音检查只识别全零信号，不将一般噪声、低音量或构音障碍发音自动归为“没有语音”；复杂场景下的语音活动检测尚未单独验收。

处理时使用独立临时目录，处理结束删除该次临时录音，不把上传录音加入训练集或持久化日志。推理串行执行，防止同一显卡上的模型请求相互竞争；排队时间计入接口耗时。

## 工程验证边界

确定性接口测试在模型执行边界使用固定输出，核验待确认状态、缺失分数、无效录音、数字静音和模型不可用。此类测试不测识别质量；真实权重与录音另做运行验证，整体效果仍以固定完整评估为准。

当前受限沙箱会阻塞 AnyIO 跨线程空任务，表现为测试客户端等待不返回；相同空任务及相同接口测试在宿主运行通过。遇到该限制时在具备线程通信能力的环境运行测试，不通过修改识别逻辑绕过测试。


上传方式与大小限制分别依据 [FastAPI 文件上传文档](https://fastapi.tiangolo.com/tutorial/request-files/) 和 [请求体限制文档](https://fastapi.tiangolo.com/advanced/request-body-limits/)；项目实际依赖版本由 `uv.lock` 固定。
