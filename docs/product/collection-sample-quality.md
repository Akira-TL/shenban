# 采集录音质量规则

质量规则由受信本地操作者依据独立审核原件登记。采集计划绑定规则标识和版本。规则明确采集用途、资料来源、语言、采样率、时长范围、音量范围、削波上限和背景声估计上限。审核文件保存规则全文、来源引用、审核人、审核版本和有效期。已登记的规则冻结，撤回保留审核记录并阻止继续使用。

```sh
scripts/product/sample-quality.sh schema policy
scripts/product/sample-quality.sh schema approval
scripts/product/sample-quality.sh publish /absolute/path/to/policy.json /absolute/path/to/approval.json
scripts/product/sample-quality.sh withdraw "$POLICY_REF" "$POLICY_VERSION" --by "$OPERATOR_ID" --reason "$REASON"
```

登记使用应用的 `SHENBAN_PRODUCT_DATABASE` 配置。测试资料需使用合成来源和已启用合成资料的环境。录音服务当前接受单声道 16 kHz、16 位脉冲编码调制（Pulse-Code Modulation, PCM）WAV。

检查用实际帧数计算时长，测量峰值和均方根相对满量程分贝（Decibels Relative to Full Scale, dBFS）及削波比例。背景声估计使用完整的 20 毫秒窗口，取能量最低的五分之一窗口的平均功率。入选窗口不足三个时返回未知并阻止通过。没有可报告的分贝值时返回空值。逐项结果、原因和算法版本保存在质量报告中。

现有验证使用确定性合成音频与隔离审核材料。正式儿童计划的门槛及适用设备仍须由算法和专业人员校准并提供审核证据。[16 号议题](../../.scratch/all-end-integration/issues/16-sample-quality.md) · [68 号议题](../../.scratch/all-end-integration/issues/68-quality-evidence.md)
