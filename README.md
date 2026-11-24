# 声伴

声伴面向构音障碍用户提供辅助沟通能力。当前阶段验证共用语音识别模型的领域适配效果，再逐步推进个人适配、发音分析、自愿练习与个人音色播报。

项目已完成数据审计、固定基线、模型与算力验证、训练配置和不更新参数的前后向预检，当前停在正式训练启动之前。完整证据与使用条件见 [训练前准备状态](docs/training-readiness.md)。

## 阅读入口

- [原始技术需求书 V3.0](docs/prd/声伴_构音障碍识别与个性化语音重建_技术需求_v3.0.md)：产品目标、阶段边界与验收要求。
- [第一阶段执行规格与议题索引](.scratch/phase-a-asr/spec.md)：A01–A08 的执行顺序、依赖和验收切片。
- [MDSC 素材盘点](docs/materials/mdsc-inventory.md)：已经核对的包结构、文本标注与评估划分事实。
- [正式数据审计](docs/data/dataset_report.md)：完整音频检查、派生处理与固定候选划分。
- [零适配基线](docs/experiments/baseline_report.md)：完整验证和测试汇总。
- [训练配置与预检](docs/training.md)：初始实验参数、零参数更新证据和后续启动入口。
- [数据目录说明](data/README.md)：原始素材位置和派生数据边界。
- [AGENTS.md](AGENTS.md)：Agent 的任务入口、工程约束和本地议题规则。
- [CONTEXT.md](CONTEXT.md)：本项目的领域用语。
- [项目技能与代码索引](docs/agents/tooling.md)：Skiloom 精确版本恢复及 CodeGraph 使用方法。

## 当前停止位置

01、02、03、06 号议题已完成；[04 — 领域适配](.scratch/phase-a-asr/issues/04-domain-adaptation.md) 仅完成训练前准备，正式训练与效果验收保持未完成。当前配置仅用于非商业研究，商业用途仍需核验授权；本轮没有执行模型参数更新。

Git 跟踪需求、规格、议题、方法和报告；约 1.5 GB 的原始语料以及本机技能投影、代码索引和大型模型产物留在本地。
