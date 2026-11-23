# 声伴

声伴面向构音障碍用户提供辅助沟通能力。当前阶段验证共用语音识别模型的领域适配效果，再逐步推进个人适配、发音分析、自愿练习与个人音色播报。

项目已完成 Git、CodeGraph 和 Matt 项目技能初始化，目前处于数据审计准备阶段。

## 阅读入口

- [原始技术需求书 V3.0](docs/prd/声伴_构音障碍识别与个性化语音重建_技术需求_v3.0.md)：产品目标、阶段边界与验收要求。
- [第一阶段执行规格与议题索引](.scratch/phase-a-asr/spec.md)：A01–A08 的执行顺序、依赖和验收切片。
- [MDSC 素材盘点](docs/materials/mdsc-inventory.md)：已经核对的包结构、文本标注与评估划分事实。
- [数据目录说明](data/README.md)：原始素材位置和派生数据边界。
- [AGENTS.md](AGENTS.md)：Agent 的任务入口、工程约束和本地议题规则。
- [CONTEXT.md](CONTEXT.md)：本项目的领域用语。
- [项目技能与代码索引](docs/agents/tooling.md)：Skiloom 精确版本恢复及 CodeGraph 使用方法。

## 当前下一步

从 [01 — MDSC 数据审计](.scratch/phase-a-asr/issues/01-dataset-audit.md) 开始。后续议题依赖审计结果；本轮整理没有把素材盘点标记为完整数据审计，也没有开始模型训练。

Git 跟踪需求、规格、议题、方法和报告；约 1.5 GB 的原始语料以及本机技能投影、代码索引和大型模型产物留在本地。
