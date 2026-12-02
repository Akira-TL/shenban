# 表达文本确认与记录版本

已核对的文字、短语和真实识别结果可以通过 `POST /api/v1/expression-sessions/{sessionId}/confirm` 明确确认。请求包含 `confirmedText`、`expectedRevision` 和可选 `selectedCandidateId`，并以当前会话和幂等键保护写入。文字经首尾去空和规范化后须为 1 至 500 个 Unicode 码点。候选标识绑定同一会话的实际候选及顺序。确认过的文字和原始识别各自保留。播报有独立接口。[10 号议题](../../.scratch/all-end-integration/issues/10-confirmation.md)

每次确认新增不可变的表达版本和对应记录版本。第一次确认建立唯一 `recordId`，明确再次确认沿用同一记录并新增版本。自由表达初始分类为日常，重新确认沿用记录已有类别。返回 `confirmedRevision`、`recordId` 和规范化确认文本的 `textHash`。同键同输入返回最初回执，读取该表达可核对当前版本。同键换文字或目标拒绝，旧版本未经重读无法再次确认。

识别原文、候选、已知录音时长和录音标识通过原记录保留。手动和短语的初始内容留在原表达版本，无实际录音时长为空。表达、记录、确认操作与审计同事务写入。审计只记录操作、版本和对象标识。每次写入或重放均核对当前操作者、儿童归属和必要服务同意。

2026-12-02 通过真实应用和隔离数据库核验三种来源。用例覆盖两次确认保留历史和同一记录、老键返回准确旧回执、旧版本拒绝、空白及超长拒绝、候选和儿童归属、审计故障回滚及原键恢复。使用受控识别器核验确认后原文、模型版本和原音仍对应初始证据。C04 接口联动、C05 的取消恢复及软键盘、C06 播报仍在各自议题中。

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync \
  -m unittest tests.product.expression_sessions.test_confirmation tests.product.expression_sessions.test_recognition -v
```
