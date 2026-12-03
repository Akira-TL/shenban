import os
import pwd
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from stat import S_ISSOCK
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from shenban.product.access import ProductAccess
from shenban.product.assessment_scales.catalog import AssessmentScales
from shenban.product.assessments.authority import AssessmentAuthority, TherapistScope
from shenban.product.assessments.models import CreateAssessment, TransitionAssessment
from shenban.product.assessments.service import Assessments
from shenban.product.child_workspace.access import guardian_authority, principal_child, principal_provider
from shenban.product.child_workspace.schema import initialize as initialize_child_workspace
from shenban.product.child_workspace.service import child_identity
from shenban.product.consents.current import effective_consents
from shenban.product.database import ProductSettings, connect, utc_now
from shenban.product.deletion_requests.schema import SCHEMA as DELETION_SCHEMA
from shenban.product.errors import ProductError
from shenban.product.grants.consents import bind_consents, current_consents
from shenban.product.grants.store import load_record
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.organizations.mutations.store import read_member
from shenban.product.recording_uploads.assessment import question_scope, require_capture
from shenban.product.recording_uploads.authority import denied
from shenban.product.recording_uploads.models import AssessmentRecordingRef
from shenban.product.recording_uploads.policy import approve_test_capture

CapturePurpose = Literal["service", "recognition_adaptation", "voice_synthesis"]
CAPTURE_PURPOSES: tuple[CapturePurpose, ...] = ("service", "recognition_adaptation", "voice_synthesis")
MAX_HOURS = 24
SCANNER_VARIABLE = "SHENBAN_RECORDING_CLAMD_SOCKET"
DEMO_OBSERVATION_SCALE = UUID("cbe53b01-4681-5a3a-9912-7065fb18305f")


def checked_scanner_socket(path: Path | None) -> Path | None:
    if path is None:
        return None
    if not path.is_absolute():
        raise ValueError("ClamAV 套接字须使用绝对路径")
    actual = path.parent.resolve(strict=True) / path.name
    info = actual.lstat()
    owners = {0, os.geteuid()}
    try:
        owners.add(pwd.getpwnam("clamav").pw_uid)
    except KeyError:
        pass
    if not S_ISSOCK(info.st_mode) or info.st_uid not in owners or not os.access(actual, os.W_OK, effective_ids=True):
        raise ValueError("ClamAV 套接字类型、归属或访问权限不符合录音扫描要求")
    return actual


def issue_capture_approval(
    settings: ProductSettings,
    guardian_id: UUID,
    child_id: UUID,
    purpose: CapturePurpose,
    hours: int,
) -> tuple[str, datetime]:
    if not settings.allow_synthetic_data or purpose not in CAPTURE_PURPOSES or not 1 <= hours <= MAX_HOURS:
        raise ValueError("请选择 1 至 24 小时有效期及单一合成录音用途")
    access = ProductAccess(settings, utc_now)
    initialize_child_workspace(settings)
    with connect(settings) as connection:
        connection.execute("BEGIN IMMEDIATE")
        now = access.clock()
        guardian = access.identities.identity(connection, str(guardian_id), now=now)
        scope = guardian_authority(connection, settings, guardian, str(child_id), guardian.user_id, now)
        if scope.activity.data_origin != "synthetic":
            raise ProductError(403, "GRANT_DENIED", "录音许可仅供本实例的合成儿童")
        approvals = effective_consents(connection, guardian.user_id, purpose, now, child_id=str(child_id))
        if len(approvals) != 1:
            raise ProductError(403, "GRANT_DENIED", "所选录音用途需要当前有效的独立同意")
        consent_id = approvals[0].consent_id
        consent = connection.execute(
            "SELECT revision,expires_at FROM product_consents WHERE consent_id=? AND data_origin='synthetic'",
            (consent_id,),
        ).fetchone()
        if consent is None:
            raise ProductError(403, "GRANT_DENIED", "无法核对本实例的合成录音用途同意")
        until = now + timedelta(hours=hours)
        for cutoff in (scope.expires_at, datetime.fromtimestamp(consent[1], UTC) if consent[1] is not None else None):
            if cutoff is not None:
                until = min(until, cutoff)

        actor = child_identity(connection, access.identities, scope, now)
        if (
            actor.roles != (Role.CHILD,)
            or actor.memberships
            or actor.identity_provider != principal_provider("synthetic")
            or actor.identity_subject != actor.user_id
            or principal_child(connection, actor.user_id) != str(child_id)
        ):
            raise ProductError(403, "GRANT_DENIED", "当前账号与演示儿童受限主体不匹配")

    permit_id = approve_test_capture(
        settings,
        UUID(actor.user_id),
        child_id,
        purpose,
        f"synthetic-demo-consent:{consent_id}:r{consent[0]}",
        until,
        until,
        clock=access.clock,
    )
    return permit_id, until


def issue_assessment_capture_approval(
    settings: ProductSettings,
    *,
    therapist_id: UUID,
    guardian_id: UUID,
    child_id: UUID,
    group_id: UUID,
    reference: AssessmentRecordingRef,
    hours: int,
) -> tuple[str, datetime]:
    if not settings.allow_synthetic_data or not 1 <= hours <= MAX_HOURS:
        raise ValueError("合成评估录音许可的有效期须为 1 至 24 小时")
    access = ProductAccess(settings, utc_now)
    authority = AssessmentAuthority(access)
    scales = AssessmentScales(settings)
    org = str(reference.org_id)
    with connect(settings) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN")
        now = access.clock()
        identity = access.identities.identity(connection, str(therapist_id), now=now)
        member = next((item for item in identity.memberships if item.org_id == org), None)
        if (
            identity.identity_provider != "local_research"
            or identity.identity_subject != str(therapist_id)
            or identity.roles != (Role.THERAPIST,)
            or member is None
            or member.role != Role.THERAPIST
            or member.resources != (str(group_id),)
            or read_member(connection, org, member.membership_id, now).activation_kind != "accepted_invitation"
        ):
            raise denied()

        therapist = TherapistScope(identity, reference.org_id, now)
        task, grant = question_scope(connection, authority, therapist, reference, child_id)
        require_capture(connection, authority, therapist, task, reference, scales)

        guardian = access.identities.identity(connection, str(guardian_id), now=now)
        scope = guardian_authority(connection, settings, guardian, grant.child_id, grant.actor_id, now)
        consents = current_consents(connection, guardian.user_id, grant.child_id, scope.activity.data_origin, now)
        if (grant.relationship_id, grant.relationship_revision, grant.consent_bindings) != (
            scope.relationship_id,
            scope.relationship_revision,
            bind_consents(consents, ("service",), scope.consent_id),
        ):
            raise denied()

        records = (
            load_record(connection, grant.child_id, "person", grant.actor_id),
            load_record(connection, grant.child_id, "organization", org),
        )
        record = next((item for item in records if item is not None and item.grant_id == grant.grant_id), None)
        if record is None or record.authorization is None:
            raise denied()
        cutoffs = (
            now + timedelta(hours=hours),
            member.expires_at,
            record.authorization.expires_at,
            scope.expires_at,
        )
        until = min(cutoff for cutoff in cutoffs if cutoff is not None)

    evidence = (
        f"synthetic-demo-t04:{reference.org_id}:{reference.assessment_id}:{reference.question_id}:"
        f"consent:{scope.consent_id}:r{scope.consent_revision}"
    )
    permit_id = approve_test_capture(
        settings, therapist_id, child_id, "service", evidence, until, until, clock=access.clock
    )
    return permit_id, until


def open_demo_assessment(
    access: ProductAccess, session: ActiveSession, org: UUID, child: UUID
) -> AssessmentRecordingRef:
    with connect(access.settings) as connection:
        connection.executescript(DELETION_SCHEMA)
    service = Assessments(access)
    scale = next(
        (
            scale
            for scale in service.scales(session, org, child)
            if scale.scale_version_id == DEMO_OBSERVATION_SCALE
            and scale.kind == "demonstration"
            and scale.type == "articulation"
        ),
        None,
    )
    if scale is None:
        raise ProductError(409, "ASSESSMENT_SCALE_UNAVAILABLE", "当前儿童未取得已发布的合成联测观察题")

    operation = uuid5(
        NAMESPACE_URL, f"urn:shenban:synthetic:dec04:assessment:v1:{org}:{child}:{scale.scale_version_id}"
    )
    body = CreateAssessment(
        child_id=child,
        type=scale.type,
        scale_version_id=scale.scale_version_id,
        reason="12 月 4 日音频联测的合成日常构音观察",
    )
    created = service.create(session, org, body, operation, str(uuid4()))
    task = service.read(session, org, created.assessment_id).assessment
    if task.status == "pending":
        task = service.transition(
            session,
            org,
            task.assessment_id,
            TransitionAssessment(action="start", expected_revision=task.revision),
            uuid5(operation, "open"),
            str(uuid4()),
        )
    if task.status != "in_progress" or task.cursor is None:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "该联测评估已暂停或结束，请在康复师页核对")
    return AssessmentRecordingRef(org_id=org, assessment_id=task.assessment_id, question_id=task.cursor)
