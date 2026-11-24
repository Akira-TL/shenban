# 模型与算力选型

日期：2026-11-25。本轮选择多语言 `openai/whisper-small` 作为可复现的原始识别模型，固定仓库提交 `973afd24965f72e36ca33b3055d56a652f456b4d`。配置位于 `configs/whisper-small.json`，权重与处理器位于本地 `models/whisper-small/`。

## 选择依据

[官方模型卡](https://huggingface.co/openai/whisper-small) 标记权重采用 Apache-2.0，并支持多语言语音识别。[Hugging Face 官方微调说明](https://huggingface.co/blog/fine-tune-whisper) 提供特征提取、目标文本处理和序列到序列训练方法。选用此模型是为了在已确认算力上建立可推理、可微调的完整对照路径；本轮没有对多个底座作效果排名。

后续采用低秩适应（Low-Rank Adaptation, LoRA），候选目标为注意力的 `q_proj`、`v_proj`，从秩 8、缩放系数 16、丢弃比例 0.05 的小规模方案开始。[PEFT 官方接口](https://huggingface.co/docs/peft/en/package_reference/lora) 支持明确选择目标模块和保存独立适配权重。实际加载、梯度和显存适用性还需通过训练前预检建立证据，不把方案参数当作已经取得识别提升。

模型许可与数据许可分别记录：Apache-2.0 不能替代 [MDSC 的非商业使用条件](mdsc-source-license.md)。没有发布模型权重或启动商业使用。

## 实际环境

本次宿主查询为 AMD Ryzen 9 9950X、32 个逻辑处理器；当前 Linux 环境可见约 31 GiB 内存。显卡实际报告为 NVIDIA GeForce RTX 2080 Ti、22 GiB 总显存、计算能力 7.5，驱动 617.14。这里的显存以本机查询为准，不用同名零售显卡的规格代替。

项目环境已实际运行 Python 3.14.7、PyTorch 2.9.1+cu128、CUDA 12.8、Transformers 4.57.6；其余版本由 `uv.lock` 固定。模型权重保留单精度，CUDA 计算采用半精度自动混合精度，使用 PyTorch 的注意力实现，不依赖额外的 FlashAttention 安装。

## 最小真实音频验证


模型加载耗时 1.542 秒，三条录音批次的端到端推理耗时 994.550 毫秒，峰值已分配显存 1,713,716,736 字节，约 1.60 GiB。该数值不含训练反向传播和优化器状态，不能直接作为正式训练峰值。


## 复现与降级

```sh
bash scripts/setup.sh
bash scripts/asr/setup.sh
bash scripts/asr/download-model.sh
bash scripts/asr/smoke.sh
```

下载器先固定精确提交，再下载所需文件；不运行远程仓库自定义代码。推理离线读取本地权重，不向外部识别服务发送录音。当前沙箱隐藏 GPU 设备，实际 CUDA 运行需要宿主具备显卡访问。

初始训练计划采用单条录音的微批次，通过梯度累积扩大有效批次。显存不足时优先减小微批次、使用梯度检查点，重新进行预检并记录配置；不在缺少实测时承诺离线终端部署或固定显存预算。
