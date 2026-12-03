# 合成演示采集计划

两个计划各自登记为 `synthetic`，并绑定独立的用途、计划版本和质量规则。示范音从已发布的合成内容目录读取，儿童采集音频经当前批次、题目和录音用途重新验权。[演示内容](demo-content.md) · [真实采集与检查接口](collection-samples.md)

| 入口 | 计划内容 | 从课程绑定的版本 |
| --- | --- | --- |
| B 语音档案 | 喝水、休息、帮忙三个词语及三条日常短句 | 词语 `e50bbe21-a9f2-5231-867f-51623873ad6a`，短句 `be99d856-57d3-5469-9366-abe91ec18d6f` |
| G 个人声线 | 我想喝水、我想休息一下、请帮我一下三条日常短句 | 短句 `be99d856-57d3-5469-9366-abe91ec18d6f` |

现有音节课件的发布分类为 `syllables`。采集目录接受的音节分类为 `音节`、`单音节` 或 `syllable`，因此本次 B 计划使用已匹配的词语和短句。两个计划的 1 至 17 岁范围沿用已发布合成内容的目录筛选范围。

## 合成授权与质量规则

2026 年 12 月 3 日，用户授权项目组确定本轮合成演示材料及规则。作者、审核位沿用演示内容目录的两类程序主体标识。随包审核材料适用于本机合成演示登记及结构核对，有效至北京时间 2026 年 12 月 10 日 17 时，课件许可失效时仍按内容服务的门禁处理。

两条规则都使用单声道 16 kHz、16 位脉冲编码调制（Pulse-Code Modulation, PCM）录音和服务端现有算法 `pcm16-window-rms-v1`。相对满量程分贝（Decibels Relative to Full Scale, dBFS）用于表示录音电平。

| 采集用途 | 时长 | 平均电平下限 | 峰值上限 | 背景声估计上限 | 削波比例上限 |
| --- | --- | --- | --- | --- | --- |
| 识别适配 | 350–6,000 毫秒 | −45 dBFS | −1 dBFS | −34 dBFS | 0.5% |
| 个人声线 | 700–10,000 毫秒 | −40 dBFS | −2 dBFS | −40 dBFS | 0.2% |

B 的时长范围覆盖演示短词和短句。G 采集完整短句，采用更长时段与更低的背景声和峰值上限。服务从实际帧测量平均电平、峰值、削波与时长，并以能量最低的五分之一完整 20 毫秒窗口估计背景声。窗口不足时背景声状态为未知，样本无法通过。合格录音仍须显式确认后才计入批次进度。正式门槛、设备条件和有效建模样本数须由算法和专业人员另行批准。[质检口径](collection-sample-quality.md) · [质量证据验收](../../.scratch/all-end-integration/issues/68-quality-evidence.md)

## 登记到演示实例

从仓库根目录执行。目标为已准备并完成内容上架的私有实例，资料库权限为 `0600`，实例目录权限为 `0700`。

```sh
scripts/product/demo/collections.sh --synthetic-only \
  --database outputs/family-demo/dec04-showcase/product.sqlite3
```

入口先只读核对合成库、两套清单与审核材料、课件适用范围及媒体，再调用 `sample-quality.sh publish` 登记两条质检规则，随后调用 `collection-plans.sh publish` 发布两个采集计划。各版本由既有服务事务登记。中断后使用同一份材料重试，已经取代或撤回的版本按原登记规则处理。

页面沿用 `/recognition-collection`、`/personal-voice` 和 `/personal-voice/capture`。接口由现有 `mount_collections` 与 `mount_collection_samples` 挂载。B 使用 `recognition_adaptation` 同意，G 使用 `voice_synthesis` 同意，双方录音各自在本用途下提交。操作前由主监护人分别完成有效同意。采音还须满足该儿童、操作者及用途的许可和服务端实际扫描条件。个人适配及声线生成继续核验各自获准的有效样本条件与执行服务。[演示用途同意](demo-access.md#用途与撤回) · [录音许可与扫描](recording-uploads.md) · [个人声线](personal-voice.md)
