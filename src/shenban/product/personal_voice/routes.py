from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, FastAPI, Header, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.collections.routes import operation_key
from shenban.product.collections.samples.service import Samples
from shenban.product.personal_voice.build import VoiceBuilds
from shenban.product.personal_voice.models import (
    BuildPreview,
    BuildRequest,
    GuardianProof,
    JobCommand,
    PersonalVoice,
    SelectVoice,
    ToggleVoice,
    VerifyGuardian,
    VoiceDirectory,
    VoiceJob,
    VoiceReference,
    VoiceSelection,
)
from shenban.product.personal_voice.profiles import VoiceProfiles
from shenban.product.personal_voice.reuse.routes import mount_voice_reuses
from shenban.product.personal_voice.worker import maintain
from shenban.product.responses import ApiReply, response_meta


def mount_personal_voice(router: APIRouter, samples: Samples) -> VoiceProfiles:
    builds = VoiceBuilds(samples)
    profiles = VoiceProfiles(builds)
    access = builds.access

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        worker = Thread(target=maintain, args=(builds, stop), name="personal-voice", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            builds.wake.set()
            await run_in_threadpool(worker.join)

    voice = APIRouter(lifespan=lifespan)
    mount_voice_reuses(voice, builds.reuses)

    @voice.get("/children/{child_id}/personal-voices")
    def directory(child_id: UUID, request: Request, response: Response) -> ApiReply[VoiceDirectory]:
        value = profiles.directory(access.session(request), child_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.revision))

    @voice.put("/children/{child_id}/selected-voice")
    def selection(child_id: UUID, body: SelectVoice, request: Request, response: Response) -> ApiReply[VoiceSelection]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        value = profiles.select(session, child_id, body, meta.request_id)
        meta.revision = value.revision
        return ApiReply(data=value, meta=meta)

    @voice.post("/voice-profiles/{voice_id}/guardian-proof")
    def verify(voice_id: UUID, body: VerifyGuardian, request: Request, response: Response) -> ApiReply[GuardianProof]:
        value = profiles.verify(access.write(request), voice_id, body)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @voice.patch("/voice-profiles/{voice_id}")
    def toggle(voice_id: UUID, body: ToggleVoice, request: Request, response: Response) -> ApiReply[PersonalVoice]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        value = profiles.toggle(session, voice_id, body, meta.request_id)
        meta.revision = value.revision
        return ApiReply(data=value, meta=meta)

    @voice.post("/children/{child_id}/voice-previews", response_class=Response)
    def audition(child_id: UUID, body: VoiceReference, request: Request) -> Response:
        result = profiles.preview(access.write(request), child_id, body)
        return Response(
            result.payload,
            media_type="audio/wav",
            headers={"Cache-Control": "private, no-store", "Cross-Origin-Resource-Policy": "same-origin"},
        )

    @voice.get("/collections/{collection_id}/voice-build")
    def preview(collection_id: UUID, request: Request, response: Response) -> ApiReply[BuildPreview]:
        value = builds.preview(access.session(request), collection_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.collection_revision))

    @voice.post("/collections/{collection_id}/voice-build", status_code=202)
    def start(
        collection_id: UUID,
        body: BuildRequest,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[VoiceJob]:
        session = access.write(request)
        key = operation_key(request, idempotency_key)
        meta = response_meta(response, access.clock)
        value = builds.create(session, collection_id, body, key, meta.request_id)
        meta.revision, meta.operation_id = value.revision, str(key)
        builds.wake.set()
        return ApiReply(data=value, meta=meta)

    @voice.get("/voice-jobs/{job_id}")
    def status(job_id: UUID, request: Request, response: Response) -> ApiReply[VoiceJob]:
        value = builds.read(access.session(request), job_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.revision))

    @voice.post("/voice-jobs/{job_id}/{action}", status_code=202)
    def command(
        job_id: UUID,
        action: Literal["cancel", "retry"],
        body: JobCommand,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[VoiceJob]:
        session = access.write(request)
        key = operation_key(request, idempotency_key)
        meta = response_meta(response, access.clock)
        value = builds.command(session, job_id, action, body, key, meta.request_id)
        meta.revision, meta.operation_id = value.revision, str(key)
        builds.wake.set()
        return ApiReply(data=value, meta=meta)

    router.include_router(voice)
    return profiles
