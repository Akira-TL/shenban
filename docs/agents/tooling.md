# 项目技能与代码索引

## Matt 项目技能

本项目通过 Skiloom 的 `workspace` 作用范围安装技能，目标目录为项目根目录的 `.agents/skills/`。工程入口是 `ask-akira`，默认经 `ask-matt` 进入标准工程流程；安装依赖由包声明决定，不在项目中手工维护技能列表。

初始化使用 Skiloom 0.8.15，安装了 27 个 Matt 技能和 5 个 Skiloom 技能。精确来源和依赖以公开导出产物 [skills.skiloom](skills.skiloom) 为准。该文件是 Skiloom 专用二进制导出包，不是 JSON，也不是手工维护的锁文件；应通过 Skiloom 导入或重新导出。

在项目根目录检查安装事实：

```sh
skiloom status --scope workspace --json
```

新克隆的仓库需要先具备 Skiloom CLI，再审查并导入已记录的版本：

```sh
skiloom import docs/agents/skills.skiloom --scope workspace --plan --json
skiloom import docs/agents/skills.skiloom --scope workspace --yes --json
```

先检查计划中的来源、包变化、投影冲突和警告，再接受计划。已有技能目标不自动合并、覆盖或升级。此导出不含语音数据；恢复目标状态也不代表当前 Agent 会话已经重新发现全部技能，必要时由宿主重新加载项目技能。

受管技能及其目标状态由 Skiloom 维护；`.agents/skills/` 不纳入 Git。需要更新或定制时，先使用 `akira` 与 `skiloom-manage`，不直接编辑受管目录。接受版本变化后，通过公开 `export` 命令重新生成导出包并审查提交。

## CodeGraph

本项目已经使用 CodeGraph 1.6.2 初始化 `.codegraph/`。初始化时没有程序源码，因此索引文件数、符号数和关系数均为零；这不代表语音识别代码已经实现。索引属于本机派生产物，不纳入 Git。

2026-11-25 本地演示完成后已增量同步 53 个 Python 文件，新增接口、评估与绘图模块实际查询正常。此前全量重建遇到数据库锁，未声称完成该次重建；既有索引和增量查询可继续使用。

理解或定位代码前，先实际调用 `codegraph_explore`，并传入当前项目路径。没有可用 MCP 工具时，在项目根目录执行：

```sh
codegraph explore "要定位的符号、文件名或问题"
```

查询为空或文件类型不受支持时，再使用常规文件工具。新增或修改程序源码后执行增量同步；新克隆则先初始化：

```sh
codegraph init --yes .
codegraph sync .
codegraph status --json .
```

## 当前工程边界

仓库已包含数据审计、真实模型训练与评估实现，使用 `uv` 和项目 `.venv`，运行入口维护在 `scripts/`。研究状态与报告从 [项目入口](../../README.md) 阅读，本地录音试用见 [演示说明](../inference.md)；08、09 号后续议题继续跟踪个人适配预研和整个第一阶段交付，当前未发布权重或对外部署。
