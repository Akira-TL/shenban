import asyncio
import hmac
import logging
import re
import sqlite3
import tempfile
from base64 import b64decode, b64encode
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

from audio import ENGINE_TIMEOUT, EngineFailed, InvalidAudio, check_model, inspect_wave, read_audio, run_engine
from fastapi import HTTPException
from state import MAX_AUDIO_BYTES, MAX_REQUESTS, MAX_SAMPLES, MAX_STAGED_BYTES, TICKET_SECONDS, State, now

from shenban.product.expression_sessions.playback.render import MAX_WAVE_BYTES
from shenban.product.personal_voice.gateway import (
    CHUNK_BYTES,
    AudioChunk,
    AudioTicket,
    JobReceipt,
    ReadChunk,
    RenderRequest,
    RevocationReceipt,
    RevokeModel,
    StageReceipt,
    StageSample,
    SubmitJob,
    TaskRef,
    VoiceApproval,
)
from shenban.product.personal_voice.models import PREVIEW_TEXT, SafetyReceipt
from shenban.product.recordings.limits import RECOGNITION_DURATION_MS, pcm_size

LOG = logging.getLogger(__name__)
MAX_SAMPLE_BYTES = pcm_size(RECOGNITION_DURATION_MS)
SPEAKER_EVIDENCE = re.compile(r"synthetic-speaker-[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


class VoiceDemo:
    def __init__(self, data: Path, approval: VoiceApproval, digests: frozenset[str], token: bytes) -> None:
        self.data = data
        self.approval = approval
        self.digests = digests
        self.token = token
        self.state = State(data / "state.sqlite3", approval)
        self.engine = asyncio.Lock()
        self.builds: dict[UUID, asyncio.Task[None]] = {}
        self.renders: dict[UUID, tuple[UUID, asyncio.Task[AudioTicket]]] = {}

    def model_path(self, job_id: UUID) -> Path:
        return self.data / "models" / f"{job_id}.voice"

    def recover(self) -> None:
        with self.state.db:
            jobs = self.state.db.execute(
                "SELECT job_id,status FROM jobs WHERE status IN ('queued','running','validating','cancel_requested')"
            ).fetchall()
            for job in jobs:
                job_id = UUID(job["job_id"])
                self.model_path(job_id).unlink(missing_ok=True)
                if job["status"] == "cancel_requested":
                    self.finish_cancel(job_id)
                else:
                    self.fail_build(job_id, "VOICE_DEMO_INTERRUPTED")
            self.state.expire_audio()

    def authorize(self, query: TaskRef, *, disposal: bool = False) -> None:
        if query.approval_ref != self.approval.approval_ref:
            raise HTTPException(403, "批准配置不匹配")
        if not disposal and not self.approval.approved_at <= now() < self.approval.expires_at:
            raise HTTPException(403, "合成演示批准当前无效")

    def stage(self, query: StageSample) -> StageReceipt:
        self.authorize(query)
        if len(query.body) > 4 * ((MAX_SAMPLE_BYTES + 2) // 3):
            raise HTTPException(413, "录音超过样本大小上限")
        try:
            wav = b64decode(query.body, validate=True)
        except ValueError:
            raise HTTPException(422, "样本编码无效") from None
        if len(wav) > MAX_SAMPLE_BYTES:
            raise HTTPException(413, "录音超过样本大小上限")
        digest = sha256(wav).hexdigest()
        if digest not in self.digests:
            raise HTTPException(403, "录音未登记为本实例的合成演示参考音")
        job_id, sample_id = str(query.job_id), str(query.sample_id)
        result = StageReceipt(
            job_id=query.job_id, approval_ref=query.approval_ref, sample_id=query.sample_id, stored=True
        )
        with self.state.db:
            job = self.state.job(query.job_id)
            if job is not None and job["status"] in ("cancel_requested", "cancelled"):
                raise HTTPException(409, "任务已停止接收样本")
            current = self.state.db.execute(
                "SELECT digest FROM samples WHERE job_id=? AND sample_id=?", (job_id, sample_id)
            ).fetchone()
            if current is not None:
                if current["digest"] != digest:
                    raise HTTPException(409, "样本标识已绑定其他录音")
                return result
            if job is not None and job["status"] != "staging":
                raise HTTPException(409, "任务输入已经冻结")
            try:
                stats = inspect_wave(wav)
            except InvalidAudio:
                raise HTTPException(422, "样本须为有信号的单声道 16 位 PCM WAV") from None
            if stats.sample_rate != self.approval.sample_rate:
                raise HTTPException(422, "样本采样率和批准配置不匹配")
            count = self.state.db.execute("SELECT count(*) FROM samples WHERE job_id=?", (job_id,)).fetchone()[0]
            used = self.state.db.execute("SELECT coalesce(sum(length(wav)),0) FROM samples").fetchone()[0]
            if count >= MAX_SAMPLES or used + len(wav) > MAX_STAGED_BYTES:
                raise HTTPException(507, "演示样本暂存容量已满")
            if job is None:
                self.state.new_job(query.job_id, "staging")
            self.state.db.execute(
                "INSERT INTO samples VALUES (?,?,?,?,?)", (job_id, sample_id, digest, stats.duration_ms, wav)
            )
        return result

    def submit(self, query: SubmitJob) -> JobReceipt:
        self.authorize(query)
        if SPEAKER_EVIDENCE.fullmatch(query.speaker_evidence_ref) is None:
            raise HTTPException(403, "说话人证据须来自本机合成演示签发格式")
        ids = {str(sample.sample_id) for sample in query.samples}
        if (
            query.sample_rate != self.approval.sample_rate
            or not self.approval.minimum_samples <= len(query.samples) <= MAX_SAMPLES
            or len(ids) != len(query.samples)
            or len({sample.recording_id for sample in query.samples}) != len(query.samples)
            or sum(sample.duration_ms for sample in query.samples) < self.approval.minimum_duration_ms
        ):
            raise HTTPException(422, "样本数、时长或采样率不符合批准配置")
        job = self.state.require_job(query.job_id)
        submission = query.model_dump_json(by_alias=True)
        if job["submission"] is not None:
            if job["submission"] != submission:
                raise HTTPException(409, "任务标识已绑定其他生成请求")
            return self.status(query)
        if job["status"] == "cancelled":
            return self.state.receipt(query)
        staged = {sample["sample_id"]: sample for sample in self.state.sources(query.job_id)}
        if ids != staged.keys() or any(
            not (row := staged[str(sample.sample_id)])["available"]
            or row["duration_ms"] != sample.duration_ms
            or row["digest"] not in self.digests
            for sample in query.samples
        ):
            raise HTTPException(422, "暂存录音与冻结样本不一致")
        self.authorize(query)
        with self.state.db:
            binding = (query.speaker_evidence_ref, str(query.consent_id), str(query.child_id))
            self.state.db.execute("INSERT OR IGNORE INTO evidence VALUES (?,?,?)", binding)
            evidence = self.state.db.execute(
                "SELECT reference,consent_id,child_id FROM evidence WHERE reference=?", (query.speaker_evidence_ref,)
            ).fetchone()
            if evidence is None or tuple(evidence) != binding:
                raise HTTPException(409, "说话人证据已绑定其他合成同意或档案")
            self.state.db.execute(
                "UPDATE jobs SET submission=?,status='queued' WHERE job_id=?", (submission, str(query.job_id))
            )
        task = asyncio.create_task(self.build(query))
        self.builds[query.job_id] = task
        task.add_done_callback(lambda _: self.builds.pop(query.job_id, None))
        return self.state.receipt(query)

    def require_sources(self, job_id: UUID) -> None:
        sources = self.state.sources(job_id)
        if not sources or any(source["digest"] not in self.digests for source in sources):
            raise HTTPException(403, "原参考音的合成演示登记已失效")

    def status(self, query: TaskRef) -> JobReceipt:
        self.authorize(query)
        result = self.state.receipt(query)
        if result.safety is not None:
            self.require_sources(query.job_id)
        return result

    def fail_build(self, job_id: UUID, code: str) -> None:
        with self.state.db:
            self.state.db.execute(
                "UPDATE jobs SET status='failed',failed_code=? WHERE job_id=? "
                "AND status IN ('queued','running','validating')",
                (code, str(job_id)),
            )
            self.state.db.execute("UPDATE samples SET wav=NULL WHERE job_id=?", (str(job_id),))

    async def build(self, query: SubmitJob) -> None:
        try:
            async with self.engine:
                self.authorize(query)
                with self.state.db:
                    self.state.db.execute("UPDATE jobs SET status='running' WHERE job_id=?", (str(query.job_id),))
                with tempfile.TemporaryDirectory(dir=self.data / "work") as temporary:
                    scratch = Path(temporary)
                    paths = self.materialize_sources(query, scratch)
                    model = scratch / "voice.bin"
                    preview = scratch / "preview.wav"
                    await run_engine("build", model, *paths, scratch=scratch)
                    check_model(model)
                    self.authorize(query)
                    with self.state.db:
                        self.state.db.execute(
                            "UPDATE jobs SET status='validating' WHERE job_id=?", (str(query.job_id),)
                        )
                    await run_engine("render", model, preview, scratch=scratch, text=PREVIEW_TEXT)
                    wav = read_audio(preview)
                    stats = inspect_wave(wav)
                    assessed_at = now()
                    self.authorize(query)
                    report = SafetyReceipt(
                        child_id=query.child_id,
                        consent_id=query.consent_id,
                        source_sample_ids=tuple(sample.sample_id for sample in query.samples),
                        model_ref=f"synthetic-voice-{uuid4()}",
                        safety_report_id=uuid4(),
                        safety_policy_ref=self.approval.safety_policy_ref,
                        synthesis_policy_ref=self.approval.synthesis_policy_ref,
                        speaker_verification_policy_ref=self.approval.speaker_verification_policy_ref,
                        traceability_ref=f"synthetic-demo-pcm-{uuid4()}",
                        assessed_at=assessed_at,
                        expires_at=self.approval.expires_at,
                        speaker_verified=True,
                        passed=True,
                    )
                    model.replace(self.model_path(query.job_id))
                with self.state.db:
                    self.state.db.execute(
                        "UPDATE jobs SET status='succeeded',model_ref=?,safety=? WHERE job_id=?",
                        (report.model_ref, report.model_dump_json(by_alias=True), str(query.job_id)),
                    )
                    self.state.db.execute("UPDATE samples SET wav=NULL WHERE job_id=?", (str(query.job_id),))
                LOG.info(
                    "合成演示预览检查通过 job=%s trace=%s bytes=%s frames=%s rate=%s rms=%.1f",
                    query.job_id,
                    report.traceability_ref,
                    len(wav),
                    stats.frames,
                    stats.sample_rate,
                    stats.rms,
                )
        except (EngineFailed, InvalidAudio, HTTPException, OSError, sqlite3.Error) as error:
            code = "VOICE_DEMO_PREVIEW_INVALID" if isinstance(error, InvalidAudio) else "VOICE_DEMO_BUILD_FAILED"
            LOG.warning("合成演示生成失败 job=%s reason=%s", query.job_id, type(error).__name__)
            try:
                self.model_path(query.job_id).unlink(missing_ok=True)
            finally:
                self.fail_build(query.job_id, code)

    def materialize_sources(self, query: SubmitJob, scratch: Path) -> tuple[Path, ...]:
        paths: list[Path] = []
        for sample in query.samples:
            source = self.state.db.execute(
                "SELECT digest,wav FROM samples WHERE job_id=? AND sample_id=?",
                (str(query.job_id), str(sample.sample_id)),
            ).fetchone()
            if (
                source is None
                or source["wav"] is None
                or source["digest"] not in self.digests
                or sha256(source["wav"]).hexdigest() != source["digest"]
            ):
                raise HTTPException(403, "参考音与本机登记不匹配")
            path = scratch / f"{sample.sample_id}.wav"
            path.write_bytes(source["wav"])
            paths.append(path)
        return tuple(paths)

    def ready(self, query: TaskRef, model_ref: str) -> SafetyReceipt:
        self.authorize(query)
        self.require_sources(query.job_id)
        return self.state.ready(query.job_id, model_ref)

    @staticmethod
    def ticket(query: RenderRequest, row: sqlite3.Row) -> AudioTicket:
        return AudioTicket(
            job_id=query.job_id,
            approval_ref=query.approval_ref,
            model_ref=query.model_ref,
            request_id=query.request_id,
            audio_ref=row["audio_ref"],
            mime="audio/wav",
            traceability_ref=row["traceability_ref"],
            byte_size=row["size"],
        )

    async def render(self, query: RenderRequest) -> AudioTicket:
        self.ready(query, query.model_ref)
        if (
            not query.text.strip()
            or "\x00" in query.text
            or (
                query.usage == "preview"
                and (
                    query.text != PREVIEW_TEXT
                    or query.expression_id is not None
                    or query.confirmed_revision is not None
                )
            )
            or (
                query.usage == "confirmed_expression"
                and (query.expression_id is None or query.confirmed_revision is None)
            )
        ):
            raise HTTPException(422, "试听或确认文本的合成请求关联无效")
        request_id = str(query.request_id)
        binding = hmac.digest(self.token, query.model_dump_json(by_alias=True).encode("utf-8"), "sha256").hex()
        with self.state.db:
            self.state.expire_audio()
            row = self.state.db.execute(
                "SELECT binding, audio_ref, traceability_ref, length(wav) AS size FROM renders WHERE request_id=?",
                (request_id,),
            ).fetchone()
            if row is not None:
                if not hmac.compare_digest(row["binding"], binding):
                    raise HTTPException(409, "请求标识已绑定其他合成内容")
                if row["size"] is not None:
                    return self.ticket(query, row)
            else:
                if self.state.db.execute("SELECT count(*) FROM renders").fetchone()[0] >= MAX_REQUESTS:
                    raise HTTPException(507, "演示合成请求已达到实例上限")
                self.state.db.execute(
                    "INSERT INTO renders (request_id,job_id,model_ref,binding) VALUES (?,?,?,?)",
                    (request_id, str(query.job_id), query.model_ref, binding),
                )
        if query.request_id not in self.renders:
            task = asyncio.create_task(self.synthesize(query))
            self.renders[query.request_id] = (query.job_id, task)
            task.add_done_callback(lambda completed: self.render_done(query.request_id, completed))
        running = self.renders[query.request_id][1]
        try:
            return await asyncio.shield(running)
        except asyncio.CancelledError:
            if running.cancelled():
                raise HTTPException(409, "合成请求已取消") from None
            raise

    def render_done(self, request_id: UUID, task: asyncio.Task[AudioTicket]) -> None:
        self.renders.pop(request_id, None)
        if not task.cancelled():
            task.exception()

    async def synthesize(self, query: RenderRequest) -> AudioTicket:
        try:
            async with asyncio.timeout(ENGINE_TIMEOUT), self.engine:
                self.ready(query, query.model_ref)
                model = self.model_path(query.job_id)
                check_model(model)
                with tempfile.TemporaryDirectory(dir=self.data / "work") as temporary:
                    scratch = Path(temporary)
                    output = scratch / "audio.wav"
                    await run_engine("render", model, output, scratch=scratch, text=query.text)
                    wav = read_audio(output)
                    inspect_wave(wav)
        except TimeoutError:
            raise HTTPException(504, "实际合成超时") from None
        except (OSError, EngineFailed, InvalidAudio) as error:
            LOG.warning("合成演示播报失败 job=%s reason=%s", query.job_id, type(error).__name__)
            raise HTTPException(503, "实际合成未产生合格音频") from None
        self.ready(query, query.model_ref)
        receipt = AudioTicket(
            job_id=query.job_id,
            approval_ref=query.approval_ref,
            model_ref=query.model_ref,
            request_id=query.request_id,
            audio_ref=f"synthetic-audio-{uuid4()}",
            mime="audio/wav",
            traceability_ref=f"synthetic-render-pcm-{uuid4()}",
            byte_size=len(wav),
        )
        expires = min(self.approval.expires_at.timestamp(), now().timestamp() + TICKET_SECONDS)
        with self.state.db:
            self.state.expire_audio()
            used = self.state.db.execute("SELECT coalesce(sum(length(wav)),0) FROM renders").fetchone()[0]
            if used + len(wav) > MAX_AUDIO_BYTES:
                raise HTTPException(507, "演示音频暂存容量已满")
            self.state.db.execute(
                "UPDATE renders SET wav=?,audio_ref=?,traceability_ref=?,expires_at=? WHERE request_id=?",
                (wav, receipt.audio_ref, receipt.traceability_ref, expires, str(query.request_id)),
            )
        return receipt

    def chunk(self, query: ReadChunk) -> AudioChunk:
        self.authorize(query)
        if query.size > CHUNK_BYTES or query.offset + query.size > MAX_WAVE_BYTES:
            raise HTTPException(416, "音频分段超出允许范围")
        with self.state.db:
            self.state.expire_audio()
            row = self.state.db.execute(
                "SELECT model_ref,length(wav) AS size,substr(wav,?,?) AS chunk FROM renders "
                "WHERE job_id=? AND audio_ref=? AND wav IS NOT NULL",
                (query.offset + 1, query.size, str(query.job_id), query.audio_ref),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "音频票据不存在或已过期")
        self.ready(query, row["model_ref"])
        if query.offset + query.size > row["size"]:
            raise HTTPException(416, "音频分段超出实际大小")
        return AudioChunk(
            job_id=query.job_id,
            approval_ref=query.approval_ref,
            audio_ref=query.audio_ref,
            offset=query.offset,
            body=b64encode(row["chunk"]).decode("ascii"),
        )

    def finish_cancel(self, job_id: UUID) -> None:
        self.state.db.execute(
            "UPDATE jobs SET status='cancelled',safety=NULL,failed_code=NULL WHERE job_id=?", (str(job_id),)
        )

    async def cancel(self, query: TaskRef) -> JobReceipt:
        self.authorize(query, disposal=True)
        await self.retire(query.job_id)
        return self.state.receipt(query)

    async def revoke(self, query: RevokeModel) -> RevocationReceipt:
        self.authorize(query, disposal=True)
        job = self.state.require_job(query.job_id)
        if job["model_ref"] != query.model_ref or query.disposal_policy_ref != self.approval.disposal_policy_ref:
            raise HTTPException(403, "模型或处置批准不匹配")
        await self.retire(query.job_id)
        return RevocationReceipt(
            job_id=query.job_id, approval_ref=query.approval_ref, model_ref=query.model_ref, status="revoked"
        )

    async def retire(self, job_id: UUID) -> None:
        with self.state.db:
            job = self.state.job(job_id)
            if job is None:
                self.state.new_job(job_id, "cancelled")
                return
            if job["status"] == "cancelled":
                return
            self.state.db.execute("UPDATE jobs SET status='cancel_requested' WHERE job_id=?", (str(job_id),))
            self.state.db.execute("UPDATE samples SET wav=NULL WHERE job_id=?", (str(job_id),))
            self.state.clear_audio(job_id)
        tasks: list[asyncio.Task[None] | asyncio.Task[AudioTicket]] = [
            task for owner, task in self.renders.values() if owner == job_id
        ]
        if (build := self.builds.get(job_id)) is not None:
            tasks.append(build)
        await self.stop_tasks(tasks)
        self.model_path(job_id).unlink(missing_ok=True)
        with self.state.db:
            self.finish_cancel(job_id)

    @staticmethod
    async def stop_tasks(tasks: list[asyncio.Task[None] | asyncio.Task[AudioTicket]]) -> None:
        for task in tasks:
            if not task.cancelling():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self) -> None:
        await self.stop_tasks([*self.builds.values(), *(task for _, task in self.renders.values())])
        self.state.db.close()
