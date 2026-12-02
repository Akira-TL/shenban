# 录音上传、处理与普通删除

当前处理流程分别记录上传对象、处理任务和录音。预留上传或传输完成时尚无可以引用的录音。只有收到处理任务的成功回执后，客户端才可把 `resultRef` 作为录音标识传给表达等下游功能。[API-17 至 API-19](../prd/20261129/声伴全端整合开发PRD_V1.0_20261129.md#page-C02)

| 请求（前缀 `/api/v1`） | 实际结果 |
| --- | --- |
| `GET /children/{childId}/recording-upload-context?purpose=…` | 重新核对当前儿童、用途、同意、允许的媒体格式、字节数、时长及是否只允许指定测试音。 |
| `POST /recordings/uploads` | 使用儿童、用途、同意标识、MIME 类型、文件字节数、预期时长及 SHA-256 摘要预留一次，返回同源上传地址、对象标识和到期时间。 |
| `PUT /recordings/uploads/{uploadId}/content` | 相同会话提交音频字节。确认与原声明完全匹配后才提交暂存对象。 |
| `POST /recordings/uploads/{uploadId}/complete` | 再次核对摘要并返回 202 与处理任务标识。 |
| `GET /jobs/{jobId}` | 读取实际状态和已授权结果。处理中进度未知时返回空值。 |
| `DELETE /recordings/uploads/{uploadId}` | 取消未发布的提交，清理暂存字节。作业后续核对取消状态，不发布迟到结果。 |
| `GET /recordings/{recordingId}` | 仅提供当前授权的元数据。音频服务继续使用独立媒体地址并重验权限。 |
| `DELETE /recordings/{recordingId}` | 主监护按已核对版本和理由申请删除。事务核对真实下游引用，仍被表达或其他资料使用时返回 409；成功提交后返回 202 和删除任务标识。 |

接收固定头部的 16 kHz 单声道 16 位 PCM WAV，最长 30 秒。处理检查实际大小、摘要、帧数与声明时长，拒绝静音、伪装格式和损坏文件。解码通过后还要取得 ClamAV 的明确扫描结果。通过 `SHENBAN_RECORDING_CLAMD_SOCKET` 指定真实本机 Unix 套接字。扫描超时、失败、命中或配置缺失时无法发布。

每次请求绑定当前会话、儿童、原监护关系、目的及有效同意版本。任务在扫描前及发布事务前分别重验原授权。暂存对象在取消、终态或期限届满后清理。任务用持久化租约恢复未完成处理，重复确认或并发只登记一次。原音保存为私有文件；普通删除提交后读取失权。已有试验录音和暂存记录可继续从登记迁移。

当前运行策略面向合成儿童档案与经单独批准的本机测试录音。固定测试音的保留期限由 `SHENBAN_RECORDING_TEST_RETENTION_SECONDS` 显式设置。普通测试采音另需绑定操作者、儿童、用途及期限的本机许可，由服务端提供的 `approve_test_capture` 登记。该许可仍须同时满足有效服务同意和扫描。正式儿童录音的保留、处置、责任和真机能力仍由 66、68、72 号验收。

2026-12-02 使用正常 FastAPI 路由、实际媒体字节及独立 SQLite 运行了 15 项用例。受控扫描应答用于验证扫描成功、拒绝、失联和取消之间的业务分支。用例包括跨儿童、实际 WAV 解码、不同用途、并发重复后唯一录音、撤回授权、进程重启恢复、普通删除、已有表达引用保护和存量登记迁移。Chromium 的隔离合成输入采集及真正提交处理已联动通过。真实扫描进程、物理麦克风及正式审批期限留待相应验收。[儿童录音页验证](child-recording-page.md)

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-cache --offline --frozen --no-sync \
  -m unittest discover -s tests/product/recording_uploads -t . -v
```
