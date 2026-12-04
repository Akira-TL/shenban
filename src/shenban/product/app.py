from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError

from shenban.product.access import ProductAccess
from shenban.product.adaptation.routes import mount_adaptation
from shenban.product.analysis.routes import mount_analysis
from shenban.product.assessments.routes import mount_assessments
from shenban.product.audits.routes import mount_audits
from shenban.product.avatars.routes import mount_avatars
from shenban.product.child_workspace.routes import mount_child_workspace
from shenban.product.children.routes import mount_children
from shenban.product.collaboration_tasks.routes import mount_collaboration_tasks
from shenban.product.collections.routes import mount_collections
from shenban.product.collections.samples.routes import mount_collection_samples
from shenban.product.consents.routes import mount_consents
from shenban.product.contents.routes import mount_contents
from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.deletion_requests.routes import mount_deletion_requests
from shenban.product.devices.adapter import DeviceAdapter
from shenban.product.devices.media.recording_routes import mount_device_recordings
from shenban.product.devices.routes import mount_devices
from shenban.product.errors import ErrorResponse, ProductError, handle_product_error, handle_product_validation
from shenban.product.expression_exports.routes import mount_expression_exports
from shenban.product.expression_records.routes import mount_expression_record_removals, mount_expression_records
from shenban.product.expression_sessions import mount_expression_sessions
from shenban.product.expression_sessions.recognition.models import InferenceEngine, PersonalEngine
from shenban.product.expression_sessions.recognition.routes import mount_recognition
from shenban.product.expression_sessions.recognition.service import ExpressionRecognition
from shenban.product.expression_sessions.service import ExpressionSessions
from shenban.product.families.invitation_revocations.routes import mount_family_invitation_revocations
from shenban.product.families.invitations.routes import mount_family_invitations
from shenban.product.families.members import mount_family_members
from shenban.product.families.relationships.routes import mount_family_relationships
from shenban.product.grants.routes import mount_grants
from shenban.product.identity.models import ActiveSession, IdentityResponse, LoginRequest, LogoutRequest, SessionMeta
from shenban.product.identity.store import csrf_token
from shenban.product.notifications import mount_notifications
from shenban.product.observations.routes import mount_observations
from shenban.product.ops_datasets.routes import mount_ops_datasets
from shenban.product.ops_models.routes import mount_ops_models
from shenban.product.ops_monitoring.routes import mount_ops_monitoring
from shenban.product.ops_releases.routes import mount_ops_releases
from shenban.product.ops_training.routes import mount_ops_training
from shenban.product.organization_groups.routes import mount_organization_groups
from shenban.product.organization_metrics.routes import mount_organization_metrics, mount_therapist_workspace
from shenban.product.organizations.invitations.routes import mount_member_invitations
from shenban.product.organizations.members.routes import mount_members
from shenban.product.organizations.mutations.routes import mount_member_mutations
from shenban.product.overview.routes import mount_overview
from shenban.product.personal_voice.playback import mount_voice_playback
from shenban.product.personal_voice.routes import mount_personal_voice
from shenban.product.plan_batches.routes import mount_plan_batches
from shenban.product.plans.routes import mount_plans
from shenban.product.pronunciation.routes import mount_pronunciation
from shenban.product.reading.routes import mount_reading
from shenban.product.recognition_profiles.routes import mount_profiles
from shenban.product.recognition_profiles.service import Profiles
from shenban.product.recording_uploads import mount_recording_uploads
from shenban.product.recording_uploads.service import UploadService
from shenban.product.recordings import mount_recording_media
from shenban.product.recovery.lease import store_lease
from shenban.product.recovery.ledger import initialize
from shenban.product.reports.routes import mount_reports
from shenban.product.rewards.routes import mount_rewards
from shenban.product.sample_annotations.routes import mount_sample_annotations
from shenban.product.scenes import mount_scenes
from shenban.product.training_completion.routes import mount_training_completion
from shenban.product.training_practice.routes import mount_training_practice
from shenban.product.training_tasks import mount_training_tasks
from shenban.product.trends.routes import mount_trends


def mount_product(
    app: FastAPI,
    settings: ProductSettings,
    clock: Clock = utc_now,
    *,
    engine: InferenceEngine | None = None,
    personal_engine: PersonalEngine | None = None,
    device_adapter: DeviceAdapter | None = None,
) -> None:
    @asynccontextmanager
    async def storage_lifespan(_: FastAPI) -> AsyncIterator[None]:
        if settings.erasure_ledger_path is None:
            yield
        else:
            with store_lease(settings):
                initialize(settings)
                yield

    router = APIRouter(
        prefix="/api/v1",
        lifespan=storage_lifespan,
        responses={
            401: {"model": ErrorResponse, "description": "身份凭证或会话不可用"},
            403: {"model": ErrorResponse, "description": "请求来源或会话验证失败"},
            422: {"model": ErrorResponse, "description": "字段无效，不回显秘密"},
            429: {"model": ErrorResponse, "description": "请求过多，按Retry-After重试"},
            503: {"model": ErrorResponse, "description": "当前传输或接入配置不可用"},
        },
    )
    access = ProductAccess(settings, clock)

    def result(session: ActiveSession, response: Response) -> IdentityResponse:
        request_id = str(uuid4())
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Request-ID"] = request_id
        return IdentityResponse(
            data=session.identity,
            meta=SessionMeta(
                request_id=request_id,
                server_time=clock(),
                session_id=session.session_id,
                session_expires_at=session.expires_at,
                csrf_token=csrf_token(session.token),
            ),
        )

    @router.get("/me")
    def me(request: Request, response: Response) -> IdentityResponse:
        session = access.session(request)
        return result(session, response)

    @router.post("/session/login")
    def login(body: LoginRequest, request: Request, response: Response) -> IdentityResponse:
        session = access.login(request, body.credential)
        response.set_cookie(
            settings.cookie_name,
            session.token,
            max_age=settings.session_ttl_seconds,
            secure=settings.secure_cookie,
            httponly=True,
            samesite="strict",
        )
        return result(session, response)

    @router.post("/session/logout", status_code=204)
    def logout(body: LogoutRequest, request: Request) -> Response:
        access.logout(request, body.session_id)
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        response.delete_cookie(settings.cookie_name, secure=settings.secure_cookie, httponly=True, samesite="strict")
        return response

    app.add_exception_handler(ProductError, handle_product_error)
    app.add_exception_handler(RequestValidationError, handle_product_validation)
    mount_children(router, access)
    mount_organization_groups(router, access)
    mount_organization_metrics(router, access)
    mount_collaboration_tasks(router, access)
    mount_family_members(router, access)
    mount_avatars(router, access)
    expressions = ExpressionSessions(access)
    mount_expression_sessions(router, access, expressions)
    records = mount_expression_records(router, access, expressions.media)
    removals = mount_expression_record_removals(router, access, records)
    uploads = UploadService(access)
    mount_child_workspace(router, access, uploads.capture_allowed)
    mount_scenes(router, access)
    mount_contents(router, access)
    mount_plans(router, access)
    mount_plan_batches(router, access)
    collections = mount_collections(router, access)
    samples = mount_collection_samples(router, access, collections.plans, uploads)
    voice_profiles = mount_personal_voice(router, samples)
    adaptation = mount_adaptation(router, samples, voice_profiles.builds)
    profiles = Profiles(samples, inference_enabled=engine is not None and personal_engine is not None)
    mount_profiles(router, profiles)
    recognition = ExpressionRecognition(access, expressions, engine, profiles, personal_engine)
    mount_consents(router, access, recognition, removals, samples, adaptation, voice_profiles.builds)
    mount_training_tasks(router, access)
    mount_training_practice(router, access)
    mount_analysis(router, access)
    mount_observations(router, access)
    mount_assessments(router, access)
    reports = mount_reports(router, access)
    mount_trends(router, access, reports)
    mount_overview(router, access, reports)
    mount_reading(router, access)
    mount_grants(router, access)
    mount_family_invitations(router, access)
    mount_family_invitation_revocations(router, access)
    mount_family_relationships(router, access)
    mount_members(router, access)
    mount_member_invitations(router, access)
    mount_member_mutations(router, access)
    mount_audits(router, access)
    mount_recording_media(router, access)
    mount_recording_uploads(router, access)
    mount_expression_exports(router, access, records, reports)
    mount_pronunciation(router, access)
    device_bindings = mount_devices(router, access, adapter=device_adapter)
    mount_deletion_requests(router, access, device_bindings.adapter)
    mount_notifications(router, access)
    mount_device_recordings(router, device_bindings, uploads)
    mount_sample_annotations(router, access, expressions.media)
    mount_therapist_workspace(router, access, expressions.media)
    datasets = mount_ops_datasets(router, access)
    mount_ops_training(router, access, datasets)
    mount_ops_models(router, access)
    mount_ops_releases(router, access, datasets)
    mount_ops_monitoring(router, access)
    rewards = mount_rewards(router, access)
    mount_training_completion(router, access, rewards)
    mount_voice_playback(router, expressions, voice_profiles, device_bindings)
    mount_recognition(router, access, recognition)
    initialize(settings)
    app.include_router(router)
