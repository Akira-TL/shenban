# 数据目录

原始素材保存在 `raw/mdsc/`，由 `.gitignore` 排除。Git 只保存数据处理方法、版本关联和不包含个人录音的报告，不保存原始录音、原始标注表或模型权重。

| 路径 | 内容 |
| --- | --- |
| `raw/mdsc/MDSC 中文构音障碍数据库.zip` | 用户提供的原始压缩包，保留原文件名和包内结构 |
| `raw/mdsc/README.txt` | 从原始包提取的数据说明 |
| `raw/mdsc/Intelligibility.xlsx` | 从原始包提取的说话者可懂度评分表 |
| `raw/mdsc/数据库介绍.png` | 从原始包提取的数据库介绍截图 |
| `raw/mdsc/metadata/Control/` | 从对照组内层压缩包提取的文本标注，保留原相对路径 |
| `raw/mdsc/metadata/Uncontrol/` | 从构音障碍组内层压缩包提取的文本标注，保留原相对路径 |

初始化只提取说明文件和文本标注；两个内层语音压缩包仍保存在原始包中，没有完整解压或转码。后续处理从原始包读取，将派生文件写入 `interim/` 或 `processed/`，保持原始素材不变。

素材盘点和已知限制见 [MDSC 素材盘点](../docs/materials/mdsc-inventory.md)。重新克隆仓库后，需要另行放回经过授权的数据；技能恢复和 Git 克隆均不包含语料。

完整音频审计和派生数据准备已形成 [正式审计报告](../docs/data/dataset_report.md)。`processed/mdsc-audit-v1/` 保存原始审计清单，`processed/mdsc-prepared-v1/` 保存受限头部修正、单声道转换后的音频和候选清单；重建命令见 [审计工具说明](../docs/data-audit.md)。
