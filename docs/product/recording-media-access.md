# 已有受控录音的鉴权读取

## 范围与来源

本切片为05号提供真实媒体撤回联动，依据完整执行规格、整合需求第03章、`Recording`实体、API-19的GET分支、API-20及AT-03。只读取已经安全登记的受控文件，不领取或关闭08号，不把本切片记为API-17、API-18或完整删除能力完成。

实现位于`src/shenban/product/recordings/`和`tests/product/recordings/`；当前Agent在`product/app.py`接入实际路由并补齐统一实体事实。没有新增公开上传、修改已有机构政策或关闭其他议题。

## 父智能体挂载入口

```python
from fastapi import APIRouter

from shenban.product.access import ProductAccess
from shenban.product.recordings import mount_recording_media

def mount_recording_media(router: APIRouter, access: ProductAccess) -> None:
    ...
```

当前Agent已在`mount_product`中将函数挂到既有`/api/v1`路由。测试复用实际应用的挂载入口，不再为测试另行追加同名路由。构造时初始化录音表和复用的授权检查器；请求及逐块检查中不重新初始化会写库的身份存储或模式。

## 公开读取契约

| 路径 | 返回及规则 |
| --- | --- |
| `GET /api/v1/recordings/{recordingId}` | `ApiReply[RecordingView]`；按录音原登记用途检查`audio.read`，只返回最小元数据及鉴权媒体路径 |
| `GET /api/v1/recordings/{recordingId}/media?purpose=...` | 实际WAV流；用途必填且唯一，必须与原登记用途一致；可提供一个`Range`标头 |

两条路径均使用当前真实会话Cookie及唯一的`X-Organization-ID`范围选择。主监护人可不选机构；机构成员必须明确选择。管理员标签不会授予原音权限。元数据、音频及错误均禁止缓存。

`RecordingView`保留来源字段`recordingId`、`childId`、`consentIds`、`purpose`、`mime`、`byteSize`、`durationMs`、`sampleRate`、`channels`、`sha256`、`retentionUntil`、`status`，另有`revision`、`createdAt`、`updatedAt`、`createdBy`、`dataOrigin`、`fixtureProvenance`和相对`mediaPath`。登记时间和创建者取自真实记录，更新时间取实际删除时刻或原登记时刻。没有`storageKey`、源路径、目录路径或长期签名地址。当前受控准备来源仅为`synthetic`。

每次请求经父智能体的`GrantAccess.require`核对真实会话、角色动作、当前成员、机构资源、儿童归属、对象授权、指定用途、当前用途同意及资料来源。录音还绑定原登记的同意标识；不能因后来出现一份新同意就把原录音静默换绑。

无会话返回401，无对象或来源资格返回403或404。文件缺失、已删除、保留期限结束、儿童失效及合成模式关闭都拒绝读取；已删除记录保留独立状态及墓碑字段。损坏登记不能作为正常元数据返回，路径和底层文件异常不进入响应。

范围支持`bytes=start-end`、`bytes=start-`及`bytes=-suffix`。有效范围返回206、实际`Content-Range`及`Content-Length`；完整读取返回200。多段、空段、倒序及不可满足范围返回416和`bytes */总长度`；重复范围标头返回422。范围解析不能绕过访问检查。

## 逐块读取与任务快照

流只持有安全打开的文件描述符，每次最多读取16384字节，不预读整份原音。每块读取前重新检查同一会话和原始`GrantPermit`，使用`require_task`要求原授权标识、版本、成员、关系和同意绑定全部仍一致。不会从另一份授权取得新许可后继续原流。

同一块读取还检查文件的私有模式、真实条目、设备与节点标识、修改时间和长度。授权、会话、期限或文件失效后抛出`MediaStreamAborted`并关闭文件，停止发送剩余块，不发送正常完成消息。响应已经开始时不能再改写成一个新的403，因此由不完整传输表示中断；已发出的数据不会被声称已远程收回。

`RecordingMediaAccess.authorize(session, recording_id, purpose, org_id)`返回`RecordingAuthorization`。其`permit`可交给`RecordingMediaAccess.revalidate(snapshot, session=None)`做执行前机械重验；流式读取始终传入原会话，后台任务可按原许可重验身份与权限。它不创建训练或删除任务。

ASGI传输边界测试在首块实际发送后通过真实HTTP接口撤回授权或退出会话，观察下一块被拒且没有正常结束。另有两份授权并存的用例：原个人授权撤回后原流和原任务快照拒绝，新请求可重新核对仍有效的机构授权。TestClient的完整响应内容仅用于核对实际音频，不作为真实网络在途撤回证据。真实HTTP并发和浏览器联动由父智能体继续验证。

## 私有合成资料准备

准确函数签名：

```python
def stage_synthetic_recording(
    settings: ProductSettings,
    request: SyntheticRecordingInput,
    *,
    clock: Clock = utc_now,
) -> RecordingView:
    ...
```

函数从`shenban.product.recordings.stage`导入，请求类型从`shenban.product.recordings.models`导入。六项字段全部显式：`input_path: Path`、`child_id: UUID`、`actor_id: UUID`、`purpose: ConsentPurpose`、`retention_until: AwareDatetime`、`operation_id: UUID`；其中路径不是响应字段，另由`settings.allow_synthetic_data`显式启用。

安装条件为`allow_synthetic_data=True`、有效`local_research`主监护人、其真实建档的合成儿童、当前必要服务及指定用途同意。不能使用其他家庭、共同成员身份或正式儿童来源。保留期限必须显式给出，晚于当前时刻且位于24小时内；这是本机测试上限，不是获准的正式保留政策。

为确保准备资料本身明确不是人声，本准备能力只接受约定的400Hz合成方波：单声道、16000Hz、PCM16、振幅正负1200、每半周期20个采样点。时长100至30000毫秒，输入最多1MiB。实际逐块安全解码并核对全部PCM，不以文件名或客户端声称替代。格式错误、截断、其他信号和超限均不能产生`ready`记录；不进行或宣称病毒扫描、质量评分或语音模型推理。

可用`write_synthetic_wave(path: Path, *, duration_ms: int = 1000) -> None`生成真实测试WAV，函数位于`shenban.product.recordings.wave_fixture`。目标父目录须已存在且为私有700，已有文件不覆盖。

```python
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

from shenban.product.recordings.models import SyntheticRecordingInput
from shenban.product.recordings.stage import stage_synthetic_recording
from shenban.product.recordings.wave_fixture import write_synthetic_wave

input_path = Path(private_input_path)
write_synthetic_wave(input_path, duration_ms=1000)
recording = stage_synthetic_recording(
    settings,
    SyntheticRecordingInput(
        input_path=input_path,
        child_id=UUID(child_id),
        actor_id=UUID(primary_guardian_id),
        purpose="service",
        retention_until=clock() + timedelta(hours=1),
        operation_id=uuid4(),
    ),
    clock=clock,
)
```

源文件只读，不原地改写。规范化WAV写入独立的私有700目录和600文件；所有路径分量拒绝符号链接，文件必须由当前本机用户持有，拒绝非普通文件及额外硬链接。实际登记时只为规范化媒体计算一次真实`sha256`，读取和幂等重试不重新哈希文件。

元数据、操作幂等登记和最小审计在同一事务提交。同操作同内容返回原登记，同标识异内容返回409。失败时只清理本次创建且节点身份仍匹配的候选文件，不删除已有其他文件。强制终止进程后的孤立文件不由公开路径提供；后台孤立文件清理和正式处置流程未在本切片实现。

私有CLI为：

```sh
uv run --no-cache --offline --frozen --no-sync -m shenban.product.recordings \
  --database outputs/product/state.sqlite3 \
  --allow-synthetic-data \
  --input-path "$private_synthetic_wav" \
  --child-id "$synthetic_child_id" \
  --actor-id "$primary_guardian_id" \
  --purpose service \
  --retention-until "$future_retention_with_timezone" \
  --operation-id "$recording_operation_id"
```

参数不含凭证。成功时仅输出安全的`RecordingView` JSON，不输出输入路径、存储位置或秘密。`fixtureProvenance="synthetic-square-wave-400hz-v1"`明确标记准备来源，不能作为真人采音、识别效果、个人声线或训练语料授权证明。

## 实现者自测与未完成边界

红灯日志为`logs/recording-media-red.log`：先记录入口缺失；随后用两个真实会话复现原权限快照错误地被另一会话复用。修复后结果见`logs/recording-media-green.log`。

24项不同定向用例通过：先完成23项整组运行，再补查录音存储不可用时的安全503，并回归原授权撤回的ASGI中断。存储故障先复现未处理的SQLite异常，再转为禁止缓存且不含底层路径的服务错误。当前Agent补齐元数据创建时间、更新时间及创建者，先以`logs/recording-metadata-facts-red.log`复现三个公共字段缺失，再通过实际应用挂载的全部24项回归，记录为`logs/recording-media-application-green.log`。Ruff、22个相关源码文件的严格mypy、格式及代码约束检查通过；实现目录12个源文件，测试目录9个源文件，无新增代码注释、说明性文档字符串或`Any`。

定向用例使用真实TestClient、临时SQLite、Cookie及真实WAV。组织成员通过显式合成角色政策、真实邀请、匹配证据与接受建立，再通过HTTP明确分配数据动作；对象授权由真实建档监护人先保存`configured`，再明确启用`active`。无数据库改写制造业务成功；数据库触发失败、删除墓碑及来源不一致属于单列受控拒绝测试。

测试覆盖实际WAV、元数据、范围、私有CLI、幂等、格式与完整解码、权限／用途／对象／来源缺失、对象授权撤回、可选同意撤回、成员自然到期、成员停用、文件及保留期失效、原任务快照和ASGI流中失权。执行命令：

```sh
uv run --no-cache --offline --frozen --no-sync -m unittest \
  tests.product.recordings.test_stage \
  tests.product.recordings.test_reads \
  tests.product.recordings.test_files \
  tests.product.recordings.test_grants \
  tests.product.recordings.test_purposes \
  tests.product.recordings.test_stream \
  tests.product.recordings.test_stream_grants -v
```

未实现公开上传与完成接口、麦克风、公开删除、正式保留审批与自动物理清理、正式加密存储或密钥管理。没有添加假处理任务或假扫描成功，不声明API-17、API-18、08号或05号整体完成。普通协作者完成实现及自测，当前Agent进行源码、契约和实际应用挂载核验；运行服务的真实并发及H09浏览器仍继续实施，没有启动独立验收智能体或读取个人配置。
