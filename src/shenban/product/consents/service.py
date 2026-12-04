import hashlib
import sqlite3
from datetime import datetime
from uuid import uuid4

from shenban.product.children.models import ConsentView
from shenban.product.children.onboarding.service import AuditDiff, require_key
from shenban.product.consents.issuance.models import ConsentPolicy, ConsentPolicySnapshot
from shenban.product.consents.models import (
    ConsentImpactInput,
    ConsentImpactJob,
    ConsentRevokedEvent,
    DevicePlaybackStopCounts,
    DeviceStopCounts,
    RevokeConsent,
    RevokedConsent,
)
from shenban.product.consents.recovery import capture_withdrawal, seal_service_withdrawal
from shenban.product.consents.schema import SCHEMA
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.grants.ownership import require_owner
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.identity.store import IdentityStore
from shenban.product.personal_voice.consent_recovery import seal_withdrawn_consent
from shenban.product.recovery.ledger import deletion_transaction, remember_consent_withdrawal


def device_playback_stop_counts(
    connection: sqlite3.Connection, job: ConsentImpactJob
) -> DevicePlaybackStopCounts | None:
    if (
        job.input_snapshot.purpose != "service"
        or connection.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_device_playbacks'"
        ).fetchone()
        is None
    ):
        return None
    confirmed, pending = connection.execute(
        "SELECT COUNT(*) FILTER (WHERE d.active=0 AND d.delivery='confirmed' AND EXISTS ("
        "SELECT 1 FROM product_device_playback_commands cmd JOIN product_device_playback_receipts receipt "
        "ON receipt.playback_id=cmd.playback_id AND receipt.binding_id=d.binding_id "
        "AND receipt.observed_at>=cmd.dispatched_at WHERE cmd.playback_id=d.playback_id "
        "AND cmd.command_id=d.command_id AND cmd.request_id=? AND cmd.action='stop' AND cmd.state='confirmed' "
        "AND cmd.dispatched_at>=?)), COUNT(*) FILTER (WHERE d.active=1) "
        "FROM product_device_playbacks d JOIN product_playback_attempts p USING(playback_id) "
        "JOIN product_expression_sessions s ON s.session_id=p.session_id AND s.actor_id=p.actor_id "
        "WHERE d.start_dispatched=1 AND s.service_consent_id=? AND s.child_id=? AND s.guardian_id=?",
        (
            job.job_id,
            job.input_snapshot.revoked_at.timestamp(),
            job.input_snapshot.consent_id,
            job.child_id,
            job.created_by,
        ),
    ).fetchone()
    return DevicePlaybackStopCounts(confirmed_count=confirmed, pending_count=pending) if confirmed or pending else None


def device_recording_stop_counts(connection: sqlite3.Connection, job: ConsentImpactJob) -> DeviceStopCounts | None:
    if (
        job.input_snapshot.purpose != "service"
        or connection.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_device_capture_consents'"
        ).fetchone()
        is None
    ):
        return None
    confirmed, pending = connection.execute(
        "SELECT COUNT(*) FILTER (WHERE r.state='stopped' AND EXISTS ("
        "SELECT 1 FROM product_audit_events event WHERE event.resource_type='device' "
        "AND event.resource_id=r.capture_id AND event.child_id=r.child_id AND event.actor_id=a.guardian_id "
        "AND event.request_id=? AND event.action='device.capture_stopped_after_withdrawal' "
        "AND event.result='success') AND EXISTS ("
        "SELECT 1 FROM product_device_capture_receipts receipt WHERE receipt.capture_id=r.capture_id "
        "AND receipt.binding_id=r.binding_id AND receipt.receipt_id=json_extract(r.receipt_json,'$.receiptId') "
        "AND json_extract(receipt.receipt_json,'$.physicalReceipt')=1 "
        "AND json_extract(receipt.receipt_json,'$.state')='stopped')), "
        "COUNT(*) FILTER (WHERE r.state IN ('starting','recording','stopping','unknown')) "
        "FROM product_device_captures r JOIN product_device_capture_consents a USING(capture_id) "
        "WHERE r.start_at IS NOT NULL AND r.discarded=1 AND r.child_id=? AND a.guardian_id=? AND a.consent_id=?",
        (job.job_id, job.child_id, job.created_by, job.input_snapshot.consent_id),
    ).fetchone()
    return DeviceStopCounts(confirmed_count=confirmed, pending_count=pending) if confirmed or pending else None


def impact_view(connection: sqlite3.Connection, consent: ConsentView, job_id: str, state_json: str) -> ConsentImpactJob:
    job = ConsentImpactJob.model_validate_json(state_json)
    if (job.job_id, job.child_id, job.created_by) != (job_id, consent.child_id, consent.guardian_id) or (
        job.input_snapshot.consent_id,
        job.input_snapshot.purpose,
        job.input_snapshot.revoked_at,
    ) != (consent.consent_id, consent.purpose, consent.revoked_at):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "暂时无法核对撤回任务范围")
    return job.model_copy(
        update={
            "device_playback_stops": device_playback_stop_counts(connection, job),
            "device_recording_stops": device_recording_stop_counts(connection, job),
        }
    )


class ConsentService:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings = settings
        self.clock = clock
        self.identities = IdentityStore(settings)
        with connect(settings) as connection:
            connection.executescript(SCHEMA)

    def consent(self, connection: sqlite3.Connection, actor_id: str, consent_id: str, now: datetime) -> ConsentView:
        cursor = connection.cursor()
        cursor.row_factory = sqlite3.Row
        row = cursor.execute(
            "SELECT p.* FROM product_consents p JOIN guardian_children g ON g.child_id = p.child_id "
            "AND g.guardian_id = p.guardian_id JOIN product_children c ON c.child_id = p.child_id "
            "WHERE p.consent_id = ? AND p.guardian_id = ? AND g.status = 'verified' "
            "AND c.status = 'active' "
            "AND g.verified_at IS NOT NULL AND g.verified_at <= ? "
            "AND p.data_origin = c.data_origin AND (? OR p.data_origin = 'real')",
            (consent_id, actor_id, now.timestamp(), self.settings.allow_synthetic_data),
        ).fetchone()
        if row is None:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可管理的用途同意")
        return ConsentView.model_validate(dict(row))

    def impact_job(self, session: ActiveSession, job_id: str) -> ConsentImpactJob:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            now = self.clock()
            self.identities.assert_current(connection, session, now, Role.GUARDIAN)
            row = connection.execute(
                "SELECT consent_id, state_json FROM product_consent_jobs WHERE actor_id = ? AND job_id = ?",
                (session.identity.user_id, job_id),
            ).fetchone()
            if row is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的处置任务")
            consent = self.consent(connection, session.identity.user_id, row[0], now)
            return impact_view(connection, consent, job_id, row[1])

    def service_withdrawal(
        self, session: ActiveSession, child_id: str, consent_id: str | None
    ) -> ConsentImpactJob | None:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            now = self.clock()
            owner = require_owner(connection, self.settings, self.identities, session, child_id, now)
            row = connection.execute(
                "SELECT j.job_id,p.consent_id,j.state_json FROM product_consent_jobs j JOIN product_consents p "
                "ON p.consent_id=j.consent_id AND p.child_id=j.child_id AND p.guardian_id=j.actor_id "
                "WHERE j.actor_id=? AND j.child_id=? AND p.data_origin=? AND p.purpose='service' "
                "AND p.revoked_at IS NOT NULL AND (? IS NULL OR p.consent_id=?) "
                "ORDER BY p.revoked_at DESC,j.rowid DESC LIMIT 1",
                (owner.identity.user_id, child_id, owner.data_origin, consent_id, consent_id),
            ).fetchone()
            if row is None:
                return None
            job_id, identifier, state_json = row
            consent = self.consent(connection, owner.identity.user_id, identifier, now)
            return impact_view(connection, consent, job_id, state_json)

    def policy(self, session: ActiveSession, consent_id: str) -> ConsentPolicySnapshot:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            self.identities.assert_current(connection, session, self.clock(), Role.GUARDIAN)
            consent = self.consent(connection, session.identity.user_id, consent_id, self.clock())
            row = connection.execute(
                "SELECT policy_json FROM product_consent_policy_snapshots WHERE consent_id = ?", (consent_id,)
            ).fetchone()
            if row is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "这份历史同意没有可核验的文档快照")
            policy = ConsentPolicy.model_validate_json(row[0])
            if (policy.purpose, policy.policy_version, policy.data_origin) != (
                consent.purpose,
                consent.policy_version,
                consent.data_origin,
            ):
                raise ProductError(503, "SERVICE_UNAVAILABLE", "历史用途文档暂时无法核对")
            return ConsentPolicySnapshot(**policy.model_dump(), consent_id=consent_id, child_id=consent.child_id)

    def revoke(
        self, session: ActiveSession, consent_id: str, body: RevokeConsent, key: str | None, request_id: str
    ) -> RevokedConsent:
        key = require_key(key)
        key_digest = hashlib.sha256(key.encode()).hexdigest()
        request_digest = hashlib.sha256((consent_id + "/" + body.model_dump_json(by_alias=True)).encode()).hexdigest()
        with deletion_transaction(self.settings, unavailable_message="暂时无法保存用途撤回，请稍后重试") as connection:
            now = self.clock()
            actor_id = session.identity.user_id
            self.identities.assert_current(connection, session, now, Role.GUARDIAN)
            previous = self.consent(connection, actor_id, consent_id, now)
            cached = connection.execute(
                "SELECT request_digest, result_json FROM product_consent_revocations "
                "WHERE actor_id = ? AND consent_id = ? AND key_digest = ?",
                (actor_id, consent_id, key_digest),
            ).fetchone()
            if cached is not None:
                if cached[0] != request_digest:
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识不能用于不同的撤回内容")
                return RevokedConsent.model_validate_json(cached[1])
            if previous.revision != body.expected_revision:
                raise ProductError(
                    409, "REVISION_CONFLICT", "用途同意已有变化，请核对后再撤回", current_revision=previous.revision
                )
            if previous.revoked_at is not None:
                raise ProductError(409, "STATE_TRANSITION_INVALID", "这份同意已经撤回，请查询原处置任务")
            selected = connection.execute(
                "SELECT revision FROM product_consent_current "
                "WHERE guardian_id=? AND child_id=? AND purpose=? AND consent_id=?",
                (actor_id, previous.child_id, previous.purpose, consent_id),
            ).fetchone()
            if previous.purpose == "service" and selected is not None:
                from shenban.product.devices.media.recording_store import bind_legacy_guardian_captures

                identity = self.identities.current_identity(connection, session, now)
                bind_legacy_guardian_captures(connection, self.settings, identity, previous.child_id, consent_id, now)
            connection.execute(
                "UPDATE product_consents SET revoked_at = ?, revision = revision + 1, updated_at = ? "
                "WHERE consent_id = ? AND revision = ? AND revoked_at IS NULL",
                (now.timestamp(), now.timestamp(), consent_id, body.expected_revision),
            )
            connection.execute(
                "UPDATE product_consent_current SET revision = revision + 1, updated_at = ? "
                "WHERE guardian_id = ? AND child_id = ? AND purpose = ? AND consent_id = ?",
                (now.timestamp(), actor_id, previous.child_id, previous.purpose, consent_id),
            )
            if previous.purpose == "service":
                seal_service_withdrawal(connection, previous.child_id, actor_id, consent_id)
            job = ConsentImpactJob(
                job_id=str(uuid4()),
                child_id=previous.child_id,
                input_snapshot=ConsentImpactInput(consent_id=consent_id, purpose=previous.purpose, revoked_at=now),
                status="queued",
                created_at=now,
                updated_at=now,
                created_by=actor_id,
            )
            connection.execute(
                "INSERT INTO product_consent_jobs "
                "(job_id, consent_id, actor_id, child_id, state_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    job.job_id,
                    consent_id,
                    actor_id,
                    previous.child_id,
                    job.model_dump_json(by_alias=True),
                    now.timestamp(),
                ),
            )
            current = self.consent(connection, actor_id, consent_id, now)
            result = RevokedConsent(**current.model_dump(), impact_job_id=job.job_id)
            connection.execute(
                "INSERT INTO product_consent_revocations "
                "(actor_id, consent_id, key_digest, request_digest, result_json, reason, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    actor_id,
                    consent_id,
                    key_digest,
                    request_digest,
                    result.model_dump_json(by_alias=True),
                    body.reason,
                    now.timestamp(),
                ),
            )
            change = AuditDiff(fields=("consent.revokedAt", "consent.impactJobId"), revision=current.revision)
            connection.execute(
                "INSERT INTO product_audit_events "
                "(audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, diff, purpose, "
                "request_id, server_time, result) "
                "VALUES (?, ?, NULL, ?, 'consent', ?, 'consent.revoked', ?, ?, ?, ?, 'success')",
                (
                    str(uuid4()),
                    actor_id,
                    previous.child_id,
                    consent_id,
                    change.model_dump_json(by_alias=True),
                    current.purpose,
                    request_id,
                    now.timestamp(),
                ),
            )
            event = ConsentRevokedEvent(consent_id=consent_id, impact_job_id=job.job_id, purpose=current.purpose)
            connection.execute(
                "INSERT INTO product_outbox "
                "(event_id, event_type, resource_id, child_id, resource_version, occurred_at, payload_json) "
                "VALUES (?, 'consent.revoked', ?, ?, ?, ?, ?)",
                (
                    str(uuid4()),
                    consent_id,
                    current.child_id,
                    current.revision,
                    now.timestamp(),
                    event.model_dump_json(by_alias=True),
                ),
            )
            withdrawal = capture_withdrawal(connection, job.job_id, selected[0] if selected is not None else None)
            seal_withdrawn_consent(connection, withdrawal)
            remember_consent_withdrawal(connection, withdrawal)
            return result
