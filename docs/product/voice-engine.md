# 本机普通话短句声线引擎

MeloTTS 在本机合成普通话底音。MyShell OpenVoice V2 的 `ToneColorConverter` 从参考 WAV 提取声线向量，再用目标向量转换底音。多条参考各自提取后等权平均。

## 准备和调用

需要 `uv`、项目 `.venv` 中的 PyTorch、NumPy 和 Safetensors，以及 `ffmpeg`、`curl`、`flock`、`patch` 和 GNU `timeout`。在项目根目录执行以下命令。

```bash
voice_engine="$PWD/scripts/product/voice-engine"
voice_demo="$PWD/outputs/product/voice-engine/demo"

"$voice_engine/prepare.sh"
"$voice_engine/engine.sh" build "$voice_demo/example.safetensors" \
  "$voice_demo/reference-a.wav" "$voice_demo/reference-b.wav"
printf '%s\n' '我想喝一杯温水，然后去公园走一走。' | \
  "$voice_engine/engine.sh" render "$voice_demo/example.safetensors" "$voice_demo/example.wav"
```

准备命令将固定版本的权重、源码和额外 Python 依赖放在 `outputs/product/voice-engine/`。准备完成后，建声线和渲染可以离线运行。准备失败可重试，已经下载完成的文件会复用。

建声线读取每个参考 WAV 的前 30 秒。总时长低于 0.1 秒、近静音或解码失败时会报错。声线文件是 Safetensors，渲染时校验模型版本、张量形状、类型和有限数值。

渲染读取不超过 4096 字节的 UTF-8 短句，输出 16 kHz、16 位、单声道线性脉冲编码调制（Pulse-Code Modulation, PCM）WAV。渲染进程时限为 60 秒。调用方应提前创建输出目录，工作目录和输出目录须在同一文件系统，以便发布结果时原子替换目标文件。

引擎默认在 `outputs/product/voice-engine/tmp/` 下创建每次调用的工作目录。网关可通过 `SHENBAN_VOICE_ENGINE_TMPDIR` 传入实例内已存在的私有绝对路径。该路径必须在本项目内，全路径经过真实路径解析后须与传入值一致，目录归当前执行用户所有，且只有该用户可访问。引擎在其中创建和清理每次调用的子目录，模型及共享缓存仍放在引擎产物目录。

建声线和渲染默认使用 CPU。设置 `VOICE_ENGINE_DEVICE=cuda` 可在 CUDA 可用的环境执行声线提取和转换，普通话底音仍由 CPU 合成。

## 固定版本

- OpenVoice V2 源码使用提交 `74a1d147b17a8c3092dd5430504bd83ef6c7eb23`，转换权重和配套普通话底音声线向量使用提交 `f36e7edfe1684461a8343844af60babc2efbb727`。两者采用 MIT 许可证。[MyShell 源码](https://github.com/myshell-ai/OpenVoice/tree/74a1d147b17a8c3092dd5430504bd83ef6c7eb23) · [MyShell 权重](https://huggingface.co/myshell-ai/OpenVoiceV2/tree/f36e7edfe1684461a8343844af60babc2efbb727)
- 普通话底音使用 Sherpa-ONNX 转换的 MyShell MeloTTS 中文模型，模型提交为 `a0d5c6a264c0ef92d70d8661d8cc502d79627cd6`，Sherpa-ONNX 版本为 `1.12.37`。[模型来源说明](https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/vits.html#vits-melo-tts-zh-en-chinese-english-1-speaker) · [模型与 MIT 许可证](https://huggingface.co/csukuangfj/vits-melo-tts-zh_en/tree/a0d5c6a264c0ef92d70d8661d8cc502d79627cd6)

引擎先用 FFmpeg 统一参考和底音的采样率及声道，再由 SoundFile 读取。兼容补丁调整了上游音频读入、可选依赖导入及短时傅里叶变换（Short-Time Fourier Transform, STFT）的弃用接口。官方权重以 PyTorch 的 `weights_only=True` 加载。可选的上游音频水印关闭。

## 样例证据

`outputs/product/voice-engine/demo/` 保存两份用 MeloTTS 生成的合成参考、分别建出的声线文件、同一句短句的两份 WAV 和计时结果。`measurements.json` 记录 A、B 的声线向量余弦相似度、输出波形差异和同条件复渲染对照。双参考文件 `voice-ab.safetensors` 的声线向量与 A、B 平均值一致。
