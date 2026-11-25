# 第一轮共用识别模型评测协议

本协议在最终测试推理前固定。模型与解码参数由 `configs/whisper-small.json` 确定，数据与说话者由 `configs/data-splits.json` 确定，计分使用 [字符错误率规则](metrics.md) 的 `cer-zh-v2`。

## 数据和模型

仅使用构音障碍组：训练 5,265 条、13 人；验证评估 722 条、2 人；测试评估 2,177 条、6 人。全部注册录音与对照组不隐式加入本轮训练。说话者隔离按本轮训练定义，不据此保证基础模型预训练语料中从未出现过同一个人。

零适配与后续适配模型均使用相同清单、中文转写模式、单束贪心解码、最多 128 个新词元、同一随机种子、单精度权重与 CUDA 半精度计算。参考文本不作为提示输入模型，不将语言模型修正或人工纠错混入识别输出。

## 计分与选择

整体 CER 按总编辑错误数除以总参考字符数，另列逐说话者结果和完全匹配录音数。区分参考文本是否在本轮 MDSC 训练文本中出现；这一划分只反映该语料的文本覆盖，不表示是否进入过基础模型预训练。

原始预测、参考文本、样本标识、逐条计分与均摊批次耗时保存在本地 `outputs/`。出错会中止并保留已完成记录，不静默删除失败样本；恢复要求模型、数据、环境和计分协议一致。最终数量必须与固定清单一致才生成完整汇总。

模型和超参数选择使用训练与验证数据。最终测试只承担所选方案的报告用途，不根据测试结果改解码、规范化或重新选择最佳权重。未来适配效果比较沿用相同计分器，报告改善、退化及案例；需要不确定性估计时以说话者为重采样单位，避免把同一人的大量录音当作独立参与者。

当前两位验证与六位测试说话者的结果只适用于本语料覆盖范围，不作为儿童、自由对话或医学诊断的验收。

## 运行

```sh
bash scripts/asr/baseline.sh --split dev
bash scripts/asr/baseline.sh --split test
```

已有部分输出时使用同一命令追加 `--resume`。默认输出为 `outputs/whisper-small-baseline-v1/<划分>/`，日志追加到 `logs/baseline.log`。时间指标包含该批次的音频读取、特征处理与模型生成，模型加载另属于运行环境开销；它不是产品交互延迟保证。

## 已训练适配权重

正式训练结束后，`result.json` 记录训练器步数、最佳验证检查点和最终导出目录。评估加载器只接受该记录指向的最终导出或最佳验证检查点，核对底座提交、LoRA 配置与实验目录，拒绝零训练步的初始格式验证工件。

```sh
bash scripts/asr/smoke.sh --adapter models/whisper-small-lora-v1/adapter --output outputs/adapted-smoke.json
bash scripts/asr/baseline.sh --adapter models/whisper-small-lora-v1/adapter --split dev
bash scripts/asr/baseline.sh --adapter models/whisper-small-lora-v1/adapter --split test
```

适配模型默认输出到 `outputs/whisper-small-adapted-v1/<划分>/`，不会覆盖原始基线。它复用同一处理器、数据读取、生成与计分路径，只增加已训练 LoRA 层；评估时关闭随机失活。运行元数据包含实际权重来源、训练结果和选择依据。

报告中的 `optimizer_steps=0` 表示本次推理或评估不更新权重；`training_global_step` 及适配引用中的训练记录另行表达模型已经完成的训练器步骤，二者不可混淆。

## 适配差值的不确定性

比较计划在适配模型最终测试前固定于 `configs/paired-comparison.json`：以说话者为单位，有放回抽取相同数量的说话者；两模型使用完全相同的抽样索引。每次重新累计两模型错误数与参考字符数，计算“适配后 CER 减适配前 CER”，执行 10,000 次，种子 20261125，取第 2.5% 与第 97.5% 分位数。

这一配对和百分位区间的计算方式可参见 [SciPy 官方方法说明](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.bootstrap.html)。项目使用既有 NumPy 实现，独立例子校核字符加权以及两模型相同时不引入虚假差值波动，不在训练运行期间更换依赖。

差值为负表示错误减少。逐人给出点估计，总体区间按说话者而非逐条录音重采样；只有两位验证、六位测试说话者，且不是总体随机抽取，因此区间只作为本语料下的经验不确定性描述，不据此声称临床或总体人群效果。
