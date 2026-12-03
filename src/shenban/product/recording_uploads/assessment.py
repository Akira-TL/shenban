import sqlite3
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.assessment_scales.catalog import AssessmentScales
from shenban.product.assessments.authority import AssessmentAuthority, TherapistScope
from shenban.product.assessments.models import Assessment
from shenban.product.assessments.repository import StoredAssessment, stored
from shenban.product.child_workspace.access import guardian_authority
from shenban.product.deletion_requests.whole_child import require_open
from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource, GrantPermit
from shenban.product.identity.models import ActiveSession, IdentityView, Role
from shenban.product.recording_uploads.authority import binding, denied
from shenban.product.recording_uploads.models import AssessmentRecordingRef, AssessmentUploadBinding, UploadBinding
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.models import RecordingRecord
from shenban.product.recordings.repository import load_recording, published_upload, require_ready


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有当前评估题目可用的录音资料")


def question_scope(
    connection: sqlite3.Connection,
    authority: AssessmentAuthority,
    therapist: TherapistScope,
    reference: AssessmentRecordingRef,
    expected_child: UUID | None,
) -> tuple[StoredAssessment, GrantPermit]:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT a.*,c.data_origin FROM product_assessments a JOIN product_children c USING(child_id) "
        "WHERE a.org_id=? AND a.assessment_id=?",
        (str(reference.org_id), str(reference.assessment_id)),
    ).fetchone()
    if (
        row is None
        or (expected_child is not None and row["child_id"] != str(expected_child))
        or row["data_origin"] not in ("synthetic", "real")
    ):
        raise missing()
    resource = ChildResource(row["assessment_id"], row["child_id"], row["data_origin"], True)
    grant = authority.grants.for_identity(
        connection,
        therapist.identity,
        resource,
        "assessment.write",
        "service",
        str(reference.org_id),
        organization_only=True,
    )
    require_open(connection, resource.child_id)
    task = stored(row)
    if not any(question.question_id == reference.question_id for question in task.snapshot.questions):
        raise missing()
    return task, grant


def require_current_question(task: Assessment, reference: AssessmentRecordingRef) -> None:
    if task.status != "in_progress" or task.cursor != reference.question_id:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "只有进行中的当前题目可以采集或选用录音")


def require_capture(
    connection: sqlite3.Connection,
    authority: AssessmentAuthority,
    therapist: TherapistScope,
    task: StoredAssessment,
    reference: AssessmentRecordingRef,
    scales: AssessmentScales,
    reserved_revision: int | None = None,
) -> None:
    assessment = task.assessment
    require_current_question(assessment, reference)
    if reserved_revision is not None and assessment.revision != reserved_revision:
        interrupted = connection.execute(
            "SELECT 1 FROM product_audit_events WHERE org_id=? AND child_id=? AND resource_type='assessment' "
            "AND resource_id=? AND action='assessment.paused' AND result='success' "
            "AND json_extract(diff,'$.revision')>? LIMIT 1",
            (str(reference.org_id), str(assessment.child_id), str(reference.assessment_id), reserved_revision),
        ).fetchone()
        if interrupted is not None:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "该录音采集已因评估暂停而失效，请重新录制")
    child = authority.child(connection, therapist, assessment.child_id, reference.assessment_id)
    current = scales.require(
        connection,
        assessment.scale_version_id,
        assessment_type=assessment.type,
        origin=child.origin,
        age_years=child.age_years,
        now=therapist.now,
    )
    if current != task.snapshot:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "评估题目与当前可用量表版本无法核对")


def reserve_binding(
    connection: sqlite3.Connection,
    access: ProductAccess,
    session: ActiveSession,
    reference: AssessmentRecordingRef,
    scales: AssessmentScales,
    child_id: UUID | None = None,
) -> UploadBinding:
    authority = AssessmentAuthority(access)
    therapist = authority.therapist(connection, session, reference.org_id)
    task, grant = question_scope(connection, authority, therapist, reference, child_id)
    require_capture(connection, authority, therapist, task, reference, scales)
    owner = connection.execute(
        "SELECT f.primary_guardian_id FROM product_children c JOIN product_families f "
        "ON f.family_id=c.owner_family_id WHERE c.child_id=?",
        (grant.child_id,),
    ).fetchone()
    guardian = access.identities.identity(connection, owner[0], now=therapist.now)
    activity = guardian_authority(connection, access.settings, guardian, grant.child_id, grant.actor_id, therapist.now)
    scope = binding(connection, therapist.identity, session.session_id, activity, "service", therapist.now)
    check_consents(scope, grant)
    return scope.model_copy(
        update={
            "assessment": AssessmentUploadBinding(
                reference=reference, grant=grant, assessment_revision=task.assessment.revision
            )
        }
    )


def check_consents(original: UploadBinding, grant: GrantPermit) -> None:
    if (
        original.data_origin != grant.data_origin
        or original.relationship_id != grant.relationship_id
        or original.relationship_revision != grant.relationship_revision
        or original.consent_bindings != grant.consent_bindings
    ):
        raise denied()


def require_upload(
    connection: sqlite3.Connection,
    access: ProductAccess,
    session: ActiveSession,
    original: UploadBinding,
    selected_org: str | None = None,
    *,
    scales: AssessmentScales | None = None,
    require_session: bool = True,
) -> None:
    capture = original.assessment
    if capture is None or (selected_org is not None and selected_org != str(capture.reference.org_id)):
        raise denied()
    authority = AssessmentAuthority(access)
    therapist = authority.therapist(connection, session, capture.reference.org_id)
    if (therapist.identity.user_id, therapist.identity.identity_provider, therapist.identity.identity_subject) != (
        original.actor_id,
        original.provider,
        original.subject,
    ) or (require_session and session.session_id != original.session_id):
        raise denied()
    check_upload(connection, authority, therapist, original, capture, scales)


def check_upload(
    connection: sqlite3.Connection,
    authority: AssessmentAuthority,
    therapist: TherapistScope,
    original: UploadBinding,
    capture: AssessmentUploadBinding,
    scales: AssessmentScales | None,
) -> None:
    task, grant = question_scope(connection, authority, therapist, capture.reference, UUID(original.child_id))
    check_consents(original, grant)
    if scales is not None:
        if grant != capture.grant:
            raise denied()
        require_capture(connection, authority, therapist, task, capture.reference, scales, capture.assessment_revision)


def verify_worker(
    connection: sqlite3.Connection,
    access: ProductAccess,
    identity: IdentityView,
    original: UploadBinding,
    scales: AssessmentScales | None,
) -> None:
    capture = original.assessment
    if capture is None or scales is None or Role.CHILD in identity.roles:
        raise denied()
    therapist = TherapistScope(identity, capture.reference.org_id, access.clock())
    check_upload(connection, AssessmentAuthority(access), therapist, original, capture, scales)


def recording_binding(
    record: RecordingRecord, source: sqlite3.Row | None
) -> tuple[UploadBinding, AssessmentUploadBinding]:
    if source is None or record.view.purpose != "service":
        raise missing()
    if record.view.data_origin == "synthetic":
        if source["permit_id"] is None:
            raise missing()
    else:
        approval_ref = source["formal_approval_ref"] if "formal_approval_ref" in source.keys() else None
        if not isinstance(approval_ref, str) or not approval_ref.strip():
            raise missing()
    original = UploadBinding.model_validate_json(source["binding_json"])
    capture = original.assessment
    if (
        capture is None
        or str(capture.reference.assessment_id) != record.assessment_id
        or original.purpose != record.view.purpose
        or original.child_id != record.view.child_id
        or original.actor_id != record.view.created_by
        or original.data_origin != record.view.data_origin
        or {item.consent_id for item in original.consent_bindings} != set(record.view.consent_ids)
    ):
        raise missing()
    return original, capture


def require_recording_scope(
    connection: sqlite3.Connection,
    authority: AssessmentAuthority,
    therapist: TherapistScope,
    record: RecordingRecord,
    original: UploadBinding,
    reference: AssessmentRecordingRef,
) -> StoredAssessment:
    task, grant = question_scope(connection, authority, therapist, reference, UUID(record.view.child_id))
    check_consents(original, grant)
    require_ready(record, therapist.now)
    return task


def require_assessment_recording(
    connection: sqlite3.Connection,
    access: ProductAccess,
    session: ActiveSession,
    *,
    child_id: UUID,
    org_id: UUID,
    assessment_id: UUID,
    question_id: UUID,
    recording_id: UUID,
    require_uploader: bool = True,
) -> None:
    record = load_recording(connection, str(recording_id))
    if record.assessment_id != str(assessment_id) or record.view.child_id != str(child_id):
        raise missing()
    original, capture = recording_binding(record, published_upload(connection, record))
    if (capture.reference.org_id, capture.reference.question_id) != (org_id, question_id):
        raise missing()
    authority = AssessmentAuthority(access)
    therapist = authority.therapist(connection, session, org_id)
    task = require_recording_scope(connection, authority, therapist, record, original, capture.reference)
    if require_uploader:
        if (therapist.identity.user_id, therapist.identity.identity_provider, therapist.identity.identity_subject) != (
            original.actor_id,
            original.provider,
            original.subject,
        ):
            raise denied()
        require_current_question(task.assessment, capture.reference)
    open_recording(access.settings, record).close()


def audio_permit(
    connection: sqlite3.Connection,
    authority: AssessmentAuthority,
    session: ActiveSession,
    record: RecordingRecord,
    source: sqlite3.Row | None,
    selected_org: str | None,
) -> GrantPermit:
    original, capture = recording_binding(record, source)
    org_id = capture.reference.org_id
    if selected_org is not None and selected_org != str(org_id):
        raise denied()
    therapist = authority.therapist(connection, session, org_id)
    require_recording_scope(connection, authority, therapist, record, original, capture.reference)
    return authority.grants.for_identity(
        connection,
        therapist.identity,
        record.resource(therapist.now),
        "audio.read",
        "service",
        str(org_id),
        organization_only=True,
    )
