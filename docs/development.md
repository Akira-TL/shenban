# 开发环境与提交检查

Python 依赖由 `pyproject.toml` 声明、`uv.lock` 固定，项目环境位于 `.venv`。从项目根目录执行：

```sh
bash scripts/setup.sh
```

该入口同步依赖，并为当前仓库启用可版本管理的 `.githooks/pre-commit`。新克隆需要重新执行一次；不会配置全局 Git 钩子。

Python 使用 Ruff 格式化，行宽 120；提交前钩子检查 Git 暂存区中的 Python 内容，并检查 Shell 语法。钩子不修改工作目录或自动暂存文件，因此部分暂存不会覆盖未暂存编辑。格式不符合要求时中止提交，修正后重新审查并选择性暂存。

```sh
uv run ruff format src tests
uv run ruff check src tests
uv run mypy
uv run python -m unittest discover -s tests -v
```

格式化范围只选择当前修改；不借格式化整理其他人的文件。Shell 文件使用两空格缩进，提交前按 Bash 语法校核；新增或修改代码的长度由 Guard 检查。正式提交仍使用项目 `AGENTS.md` 指定的 Guard 入口。

模型推理与训练准备额外执行 `bash scripts/asr/setup.sh` 安装已锁定的 `training` 依赖。模型下载和真实音频运行方法见 [模型与算力选型](research/model-selection.md)。基础审计工具不要求加载模型或访问显卡。

项目依赖同步不使用全局 uv 缓存，模型与 CUDA 运行缓存限定在项目 `models/` 下，便于在受限环境运行并保持产物边界。

源码包包含 `py.typed` 标记，使针对单个测试文件的类型检查和包外调用者也能读取本项目类型信息，而不是把可编辑安装误判为缺少类型的第三方包。

生成可导出的科学对照图时，安装锁定的 `reporting` 可选依赖，再执行 `bash scripts/asr/compare.sh --plot`。中文字体使用已有系统文件，可通过 `--font` 明确指定；没有复制或分发系统字体文件。绘图缓存位于项目 `outputs/matplotlib-cache/`，不改变模型训练和计分实现。
