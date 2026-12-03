# 声伴

声伴面向构音障碍用户提供辅助沟通能力。当前阶段验证共用语音识别模型的领域适配效果，再逐步推进个人适配、发音分析、自愿练习与个人音色播报。

项目已完成首轮非商业研究训练、最佳验证权重恢复与适配前后的完整同条件评估。测试字符错误率从 116.10% 降至 51.50%，六位测试说话者整体均改善，仍有 125 条录音退化。汇总结果和置信区间见 [完整对照报告](docs/experiments/whisper-small-lora-v1/report.md)。

## 阅读入口

- [受控账号与身份](docs/product/identity.md)：真实持久账号、一次性登录、同账号复登和退出；正式监护验证仍单独验收。
- [五端完整实施规格](.scratch/all-end-integration/spec.md)：完整压缩包目标及不能以占位或局部功能结束的完成条件。
- [全部77份实施议题与依赖](.scratch/all-end-integration/tickets.md)：持续执行清单及真实条件验收，逐条状态保存在各议题内。
- [逐条需求追溯](.scratch/all-end-integration/coverage.csv)：页面、补充状态、模块、接口及验收的负责议题与证据。
- [实机联测记录](docs/product/device-integration-checklist.md)：手机业务流程、外接设备条件与应记录的实际回执。
- [完整需求来源与73张原图](docs/prd/20261129/README.md)：整合正文和原包参考，不作为当前已实现清单。
- [蓝白品牌表达端](docs/design/bp-aligned/implementation.md)：按参赛材料重画的录音、核对与展示三页，附本机启动方法和实际截图。
- [当前能力与产品差距](docs/design/bp-aligned/capabilities.md)：区分已验证的成人构音障碍研究、第一阶段交付和参赛产品目标。
- [原始技术需求书 V3.0](docs/prd/声伴_构音障碍识别与个性化语音重建_技术需求_v3.0.md)：产品目标、阶段边界与验收要求。
- [第一阶段执行规格与议题索引](.scratch/phase-a-asr/spec.md)：A01–A08 的执行顺序、依赖和验收切片。
- [MDSC 素材盘点](docs/materials/mdsc-inventory.md)：已经核对的包结构、文本标注与评估划分事实。
- [正式数据审计](docs/data/dataset_report.md)：完整音频检查、派生处理与固定候选划分。
- [零适配基线](docs/experiments/baseline_report.md)：完整验证和测试汇总。
- [训练配置与运行](docs/training.md)：固定实验参数、历史预检证据、训练与恢复入口。
- [适配前后对照](docs/experiments/whisper-small-lora-v1/report.md)：完整验证与测试、逐人变化、置信区间和失败案例。
- [适配模型卡](docs/models/whisper-small-mdsc-lora-v1.md)：最佳权重来源、数据范围、效果与许可条件。
- [需求目标核对](docs/reviews/prd-goal-status.md)：本轮研究、第一阶段交付与最终产品目标的达成情况。
- [本地录音试用](docs/inference.md)：内置真实录音、上传页面、识别接口与启停方法。
- [数据目录说明](data/README.md)：原始素材位置和派生数据边界。
- [AGENTS.md](AGENTS.md)：Agent 的任务入口、工程约束和本地议题规则。
- [CONTEXT.md](CONTEXT.md)：本项目的领域用语。
- [项目技能与代码索引](docs/agents/tooling.md)：Skiloom 精确版本恢复及 CodeGraph 使用方法。

## 当前研究状态

01–07 号议题已完成。领域适配训练完成三轮，按验证结果选择并恢复 `checkpoint-660`；测试结果没有用于调参。本机研究演示已通过真实录音接口验证，个人适配预研和整个第一阶段的交付仍由 08、09 号议题跟踪。

本轮仅用于用户授权的非商业研究，演示仅绑定本机地址，没有发布权重或对外部署。识别仍存在个体差异和重复生成，结果应作为待确认的候选文字使用。[训练前准备状态](docs/training-readiness.md) 保留此前阶段的历史证据。

Git 跟踪需求、规格、议题、方法和报告；约 1.5 GB 的原始语料以及本机技能投影、代码索引和大型模型产物留在本地。
