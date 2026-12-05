import argparse
import fcntl
import io
import re
import wave
from hashlib import sha256
from pathlib import Path
from time import monotonic, sleep
from typing import Protocol
from uuid import UUID, uuid4

from access import load_access
from capture import issue_capture_approval
from client import VoiceClient
from pydantic import Field

from scripts.product.demo.ops import private_path
from shenban.product.children.models import ConsentView
from shenban.product.collections.models import CollectionDirectory, CollectionView, CreateCollection
from shenban.product.collections.samples.models import (
    CaptureContext,
    Confirmation,
    ConfirmSample,
    QualityJob,
    SampleAccepted,
    SubmitSample,
)
from shenban.product.consents.issuance.models import ConsentContext, CreateConsent
from shenban.product.consents.issuance.service import issue_synthetic_consent_permission
from shenban.product.database import ProductSettings, utc_now
from shenban.product.errors import ApiModel
from shenban.product.expression_sessions.confirmation import ConfirmationInput, ConfirmationReceipt
from shenban.product.expression_sessions.models import ExpressionSession, TextInput
from shenban.product.expression_sessions.playback.models import PlaybackInput, PlaybackReceipt
from shenban.product.personal_voice.models import (
    BuildPreview,
    BuildRequest,
    GuardianProof,
    JobCommand,
    PersonalVoice,
    SelectVoice,
    ToggleVoice,
    VoiceApproval,
    VoiceDirectory,
    VoiceJob,
    VoiceReference,
    VoiceSelection,
)
from shenban.product.recording_uploads.models import (
    CompleteUpload,
    JobAccepted,
    RecordingJob,
    ReserveUpload,
    UploadReservation,
)
from shenban.product.responses import ApiReply
from shenban.product.scenes.models import SceneView

PURPOSE = "voice_synthesis"
TEXT = "我想先休息一下。"


class Job(Protocol):
    @property
    def status(self) -> str: ...

    @property
    def error_code(self) -> str | None: ...


class ProofRequest(ApiModel):
    credential: str = Field(repr=False)
    enabled: bool
    expected_revision: int


def wait[T: Job](client: VoiceClient, model: type[ApiReply[T]], job: str) -> T:
    until = monotonic() + 145
    while monotonic() < until:
        value = client.reply(model, "GET", f"/jobs/{job}")
        if value.status == "succeeded":
            return value
        if value.status in ("failed", "cancelled", "cancel_requested"):
            raise RuntimeError(f"后台任务进入 {value.status} {value.error_code or ''}".strip())
        sleep(0.35)
    raise RuntimeError("未在预计时间内取得后台任务回执")


def allow(client: VoiceClient, settings: ProductSettings, guardian: UUID, child: UUID, approval: VoiceApproval) -> UUID:
    path = f"/children/{child}/consents"
    context = client.reply(ApiReply[ConsentContext], "GET", path + f"/context?purpose={PURPOSE}")
    if (
        context.current_consent is not None
        and context.current_consent.revoked_at is None
        and (context.current_consent.expires_at is None or context.current_consent.expires_at > utc_now())
    ):
        return UUID(context.current_consent.consent_id)
    evidence = issue_synthetic_consent_permission(
        settings, str(guardian), str(child), PURPOSE, expires_at=approval.expires_at, include_speaker_consent=True
    )
    body = CreateConsent(
        purpose=PURPOSE,
        policy_version=evidence.policy_version,
        evidence_ref=evidence.evidence_ref,
        expires_at=evidence.consent_expires_at,
    )
    consent = client.reply(ApiReply[ConsentView], "POST", path, 201, body)
    return UUID(consent.consent_id)


def duration(payload: bytes) -> int:
    with wave.open(io.BytesIO(payload), "rb") as reader:
        if (reader.getframerate(), reader.getsampwidth(), reader.getnchannels()) != (16000, 2, 1):
            raise ValueError("试听或采集返回了错误的音频格式")
        frames = reader.getnframes()
        if frames < 1600 or not any(reader.readframes(frames)):
            raise ValueError("试听或采集未返回有效音频")
    return (frames + 8) // 16


def upload(client: VoiceClient, child: UUID, consent: UUID, payload: bytes) -> UUID:
    digest = sha256(payload).hexdigest()
    body = ReserveUpload(
        child_id=child,
        consent_id=consent,
        purpose=PURPOSE,
        mime="audio/wav",
        byte_size=len(payload),
        expected_duration_ms=duration(payload),
        sha256=digest,
    )
    reserved = client.reply(ApiReply[UploadReservation], "POST", "/recordings/uploads", 201, body)
    endpoint = f"/recordings/uploads/{reserved.upload_id}"
    client.request("PUT", endpoint + "/content", 204, payload)
    queued = client.reply(ApiReply[JobAccepted], "POST", endpoint + "/complete", 202, CompleteUpload(sha256=digest))
    job = wait(client, ApiReply[RecordingJob], queued.job_id)
    if job.result_ref is None:
        raise RuntimeError("录音处理成功回执缺少录音标识")
    return UUID(job.result_ref)


def generate(client: VoiceClient, child: UUID, consent: UUID, approval: VoiceApproval, references: Path) -> VoiceJob:
    endpoint = f"/children/{child}/collections"
    directory = client.reply(ApiReply[CollectionDirectory], "GET", f"/children/{child}/collection-plans?kind=voice")
    plan = next((item for item in directory.plans if item.collection_plan_version_id == approval.plan_version_id), None)
    if plan is None:
        raise RuntimeError("站点没有发布获准的合成声线采集计划")
    batches = client.reply(ApiReply[tuple[CollectionView, ...]], "GET", endpoint + "?kind=voice")
    batch = next(
        (
            item
            for item in batches
            if (item.collection_plan_version_id, item.consent_id, item.status)
            == (approval.plan_version_id, consent, "draft")
        ),
        None,
    )
    if batch is None:
        body = CreateCollection(kind="voice", collection_plan_version_id=approval.plan_version_id, consent_id=consent)
        batch = client.reply(ApiReply[CollectionView], "POST", endpoint, 201, body)
    path = f"/collections/{batch.collection_id}"
    capture = client.reply(ApiReply[CaptureContext], "GET", path + "/capture")
    revision = capture.collection.revision
    for index, item in enumerate(plan.items, 1):
        if item.item_id in capture.collection.confirmed_item_ids:
            continue
        recording = upload(client, child, consent, (references / f"{index}.wav").read_bytes())
        body = SubmitSample(item_id=item.item_id, attempt_id=uuid4(), recording_id=recording)
        accepted = client.reply(ApiReply[SampleAccepted], "POST", path + "/samples", 202, body)
        sample = wait(client, ApiReply[QualityJob], str(accepted.quality_job_id)).sample
        if sample.status != "accepted":
            raise RuntimeError(f"参考音 {index} 未通过实际质检")
        confirm = ConfirmSample(expected_revision=sample.revision, expected_collection_revision=revision)
        confirmation = client.reply(
            ApiReply[Confirmation], "POST", f"/samples/{sample.sample_id}/confirm", 200, confirm
        )
        revision = confirmation.collection_revision
        print(f"参考音 {index} 已提交并通过录音质检", flush=True)
    build = client.reply(ApiReply[BuildPreview], "GET", path + "/voice-build")
    latest = build.latest_job
    if latest is not None and latest.status == "succeeded":
        return latest
    if latest is not None and latest.status in ("queued", "running", "validating"):
        return wait(client, ApiReply[VoiceJob], str(latest.job_id))
    if not build.available:
        raise RuntimeError(build.reason or "声线生成尚不可用")
    if latest is not None and latest.status == "failed":
        command = JobCommand(expected_revision=latest.revision)
        retried = client.reply(ApiReply[VoiceJob], "POST", f"/voice-jobs/{latest.job_id}/retry", 202, command)
        return wait(client, ApiReply[VoiceJob], str(retried.job_id))
    request = BuildRequest(purpose=PURPOSE, consent_id=consent, expected_revision=build.collection_revision)
    job = client.reply(ApiReply[JobAccepted], "POST", path + "/build", 202, request)
    print("已通过产品接口提交真实声线生成任务", flush=True)
    return wait(client, ApiReply[VoiceJob], str(job.job_id))


def enable(client: VoiceClient, child: UUID, guardian: UUID, job: VoiceJob) -> PersonalVoice:
    names = client.reply(ApiReply[VoiceDirectory], "GET", f"/children/{child}/voices")
    voice = next(
        (item for item in names.voices if isinstance(item, PersonalVoice) and item.voice_id == job.result_ref), None
    )
    if voice is None or voice.status != "ready":
        raise RuntimeError("生成的声线未进入声音选择目录")
    if not voice.enabled:
        path = f"/voice-profiles/{voice.voice_id}"
        data = ProofRequest(enabled=True, expected_revision=voice.revision, credential=client.issue(guardian))
        proof = client.reply(ApiReply[GuardianProof], "POST", path + "/guardian-proof", 200, data)
        toggle = ToggleVoice(
            enabled=True, expected_revision=voice.revision, guardian_proof_ref=proof.guardian_proof_ref
        )
        voice = client.reply(ApiReply[PersonalVoice], "PATCH", path, 200, toggle)
    return voice


def playback(client: VoiceClient, child: UUID, voice: PersonalVoice) -> bytes:
    directory = client.reply(ApiReply[VoiceDirectory], "GET", f"/children/{child}/voices")
    reference = SelectVoice(
        voice_id=voice.voice_id, voice_version=voice.version_id, expected_revision=directory.revision
    )
    client.reply(ApiReply[VoiceSelection], "PUT", f"/children/{child}/selected-voice", 200, reference)
    scenes = client.reply(ApiReply[tuple[SceneView, ...]], "GET", f"/children/{child}/scenes")
    content = TextInput(
        source="text", scene_id=next(scene.scene_id for scene in scenes if scene.source == "system"), text=TEXT
    )
    entry = client.reply(ApiReply[ExpressionSession], "POST", f"/children/{child}/expression-sessions", 201, content)
    path = f"/expression-sessions/{entry.session_id}"
    decision = ConfirmationInput(confirmed_text=TEXT, expected_revision=entry.revision)
    confirmed = client.reply(ApiReply[ConfirmationReceipt], "POST", path + "/confirm", 200, decision)
    use = PlaybackInput(
        target="phone",
        voice_id=voice.voice_id,
        voice_version=voice.version_id,
        confirmed_revision=confirmed.confirmed_revision,
    )
    accepted = client.reply(ApiReply[PlaybackReceipt], "POST", path + "/playbacks", 202, use)
    return client.request("GET", f"/playbacks/{accepted.playback_id}/audio", 200).content


class Arguments(argparse.Namespace):
    run: str
    https_origin: str | None
    verify_playback: bool


def main() -> None:
    parser = argparse.ArgumentParser(description="在合成实例通过产品接口生成并试听实际克隆的参考声线")
    parser.add_argument("--run", required=True)
    parser.add_argument("--https-origin")
    parser.add_argument("--verify-playback", action="store_true")
    args = parser.parse_args(namespace=Arguments())
    if re.fullmatch(r"[a-z][a-z0-9-]{0,31}", args.run) is None:
        parser.error("请输入有效的本机合成实例名")
    instance, manifest = load_access(args.run)
    directory = instance.directory / "private" / "voice-gateway"
    private_path(directory, directory=True)
    approval = VoiceApproval.model_validate_json((directory / "approval.json").read_bytes())
    if approval.data_origin != "synthetic" or approval.expires_at <= utc_now():
        raise ValueError("只能使用有效的合成参考声线配置")
    with (directory / "exercise.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        client = VoiceClient(instance.manifest.http_port, instance.settings, args.https_origin)
        child, guardian = manifest.child_id, manifest.guardian_id
        try:
            client.login(guardian)
            consent = allow(client, instance.settings, guardian, child, approval)
            issue_capture_approval(instance.settings, guardian, child, PURPOSE, 24)
            client.activate(child)
            job = generate(client, child, consent, approval, directory / "references")
            print(f"生成成功，声线任务 {job.job_id}", flush=True)
            client.login(guardian)
            voice = enable(client, child, guardian, job)
            client.activate(child)
            reference = VoiceReference(voice_id=voice.voice_id, voice_version=voice.version_id)
            audio = client.request("POST", f"/children/{child}/voice-previews", 200, reference).content
            print(f"试听返回 {duration(audio)} 毫秒语音", flush=True)
            (directory / "preview.wav").write_bytes(audio)
            if args.verify_playback:
                audio = playback(client, child, voice)
                print(f"确认表达后播报返回 {duration(audio)} 毫秒语音", flush=True)
                (directory / "confirmed.wav").write_bytes(audio)
        finally:
            client.close()


if __name__ == "__main__":
    main()
