import logging
import os
import sqlite3
from datetime import datetime
from threading import Event
from uuid import UUID, uuid4

from shenban.product.errors import ProductError
from shenban.product.expression_sessions.repository import transaction
from shenban.product.personal_voice import store
from shenban.product.personal_voice.build import VoiceBuilds, inputs_changed
from shenban.product.personal_voice.gateway import JobReceipt, RevokeModel, RevocationReceipt, SubmitJob, VoiceGateway
from shenban.product.personal_voice.models import TERMINAL, JobInput, JobStatus, Progress, SafetyReceipt
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.repository import load_recording

LOG = logging.getLogger(__name__)
LEASE = 45
POLL = 3
BACKOFF = 15
UNKNOWN = "VOICE_SERVICE_STATUS_UNKNOWN"
ORDER = {"queued": 0, "running": 1, "validating": 2}


def claim(builds: VoiceBuilds) -> sqlite3.Row | None:
    with transaction(builds.access.settings, write=True) as connection:
        now = builds.access.clock().timestamp()
        return (
            store.query(connection)
            .execute(
                "UPDATE product_voice_jobs SET lease_id=?,lease_until=? WHERE job_id=("
                "SELECT job_id FROM product_voice_jobs "
                "WHERE status IN ('queued','running','validating','cancel_requested') "
                "AND available_at<=? AND (lease_until IS NULL OR lease_until<=?) "
                "ORDER BY available_at,created_at LIMIT 1) RETURNING *",
                (str(uuid4()), now + LEASE, now, now),
            )
            .fetchone()
        )


def owned(connection: sqlite3.Connection, previous: sqlite3.Row) -> sqlite3.Row | None:
    current = store.job_row(connection, UUID(previous["job_id"]))
    return current if current is not None and current["lease_id"] == previous["lease_id"] else None


def finish_step(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    now: datetime,
    *,
    status: JobStatus,
    progress: Progress | None = None,
    error: str | None = None,
    delay: int = POLL,
    staged: int | None = None,
    submitted: bool | None = None,
    result: UUID | None = None,
) -> None:
    changed = (status, progress, error, str(result) if result is not None else None) != (
        row["status"],
        row["progress"],
        row["error_code"],
        row["result_ref"],
    )
    connection.execute(
        "UPDATE product_voice_jobs SET status=?,progress=?,error_code=?,available_at=?,lease_id=NULL,lease_until=NULL,"
        "staged=?,submitted=?,result_ref=?,revision=revision+?,updated_at=? WHERE job_id=? AND lease_id=?",
        (
            status,
            progress,
            error,
            now.timestamp() + delay,
            row["staged"] if staged is None else staged,
            row["submitted"] if submitted is None else int(submitted),
            str(result) if result is not None else None,
            int(changed),
            now.timestamp() if changed else row["updated_at"],
            row["job_id"],
            row["lease_id"],
        ),
    )


def valid_safety(value: SafetyReceipt, inputs: JobInput, created: float, now: datetime) -> bool:
    approval = inputs.approval
    return (
        str(value.child_id) == inputs.authority.child_id
        and value.consent_id == inputs.consent_id
        and value.source_sample_ids == tuple(item.sample_id for item in inputs.samples)
        and value.safety_policy_ref == approval.safety_policy_ref
        and value.synthesis_policy_ref == approval.synthesis_policy_ref
        and value.speaker_verification_policy_ref == approval.speaker_verification_policy_ref
        and created <= value.assessed_at.timestamp() <= now.timestamp() < value.expires_at.timestamp()
    )


def prepare(
    builds: VoiceBuilds,
    row: sqlite3.Row,
    inputs: JobInput,
    gateway: VoiceGateway,
) -> tuple[str | None, bytes | None, bool] | None:
    with transaction(builds.access.settings, write=True) as connection:
        current = owned(connection, row)
        if current is None:
            return None
        now = builds.access.clock()
        cancelling = current["status"] == "cancel_requested"
        if cancelling and not current["contacted"]:
            finish_step(connection, current, now, status="cancelled")
            return None
        evidence: str | None = None
        wav: bytes | None = None
        if not cancelling:
            try:
                evidence = builds.revalidate(connection, UUID(current["collection_id"]), inputs, gateway, now)
                if current["staged"] < len(inputs.samples):
                    sample = inputs.samples[current["staged"]]
                    source = load_recording(connection, str(sample.recording_id))
                    opened = open_recording(builds.access.settings, source)
                    try:
                        wav = os.pread(opened.descriptor, source.view.byte_size, 0)
                        if len(wav) != source.view.byte_size:
                            raise inputs_changed()
                        opened.validate(source)
                    finally:
                        opened.close()
            except (ProductError, OSError) as error:
                if isinstance(error, ProductError) and error.status >= 500 and error.retryable:
                    finish_step(connection, current, now, status=current["status"], error=UNKNOWN, delay=BACKOFF)
                else:
                    status = "cancel_requested" if current["contacted"] else "cancelled"
                    finish_step(connection, current, now, status=status, error="VOICE_INPUT_UNAVAILABLE", delay=0)
                return None
        connection.execute(
            "UPDATE product_voice_jobs SET contacted=1 WHERE job_id=? AND lease_id=?",
            (current["job_id"], current["lease_id"]),
        )
        return evidence, wav, cancelling


def accepted_result(
    builds: VoiceBuilds,
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    inputs: JobInput,
    gateway: VoiceGateway,
    receipt: JobReceipt,
    now: datetime,
) -> None:
    safety = receipt.safety
    if safety is None or not valid_safety(safety, inputs, row["created_at"], now):
        finish_step(connection, row, now, status="cancel_requested", error="VOICE_SAFETY_UNVERIFIED", delay=0)
        return
    reused_report = connection.execute(
        "SELECT 1 FROM product_voice_profiles WHERE json_extract(result_json,'$.safety_report_id')=?",
        (str(safety.safety_report_id),),
    ).fetchone()
    if reused_report is not None:
        finish_step(connection, row, now, status="cancel_requested", error="VOICE_SAFETY_UNVERIFIED", delay=0)
        return
    try:
        builds.revalidate(connection, UUID(row["collection_id"]), inputs, gateway, now)
    except ProductError:
        finish_step(connection, row, now, status="cancel_requested", error="VOICE_INPUT_UNAVAILABLE", delay=0)
        return
    profile = store.publish(connection, row, safety, now)
    finish_step(connection, row, now, status="succeeded", progress=receipt.progress, result=profile, submitted=True)


def apply_receipt(
    builds: VoiceBuilds,
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    inputs: JobInput,
    gateway: VoiceGateway,
    receipt: JobReceipt,
    now: datetime,
) -> None:
    status = receipt.status
    if row["status"] == "cancel_requested":
        if status == "cancelled":
            finish_step(
                connection,
                row,
                now,
                status="cancelled",
                error=row["error_code"] if row["error_code"] != UNKNOWN else None,
            )
        else:
            error = row["error_code"] if status == "cancel_requested" else UNKNOWN
            finish_step(connection, row, now, status="cancel_requested", error=error)
        return
    if status == "succeeded":
        accepted_result(builds, connection, row, inputs, gateway, receipt, now)
        return
    if status in ("failed", "cancelled", "cancel_requested"):
        error = "VOICE_EXECUTION_FAILED" if status == "failed" else None
        finish_step(connection, row, now, status=status, error=error, submitted=True)
        return
    if ORDER[status] < ORDER[row["status"]]:
        finish_step(connection, row, now, status=row["status"], error=UNKNOWN, delay=BACKOFF)
        return
    finish_step(connection, row, now, status=status, progress=receipt.progress, submitted=True)


def unknown(builds: VoiceBuilds, row: sqlite3.Row) -> None:
    with transaction(builds.access.settings, write=True) as connection:
        current = owned(connection, row)
        if current is not None:
            finish_step(
                connection, current, builds.access.clock(), status=current["status"], error=UNKNOWN, delay=BACKOFF
            )


def process(builds: VoiceBuilds, row: sqlite3.Row, gateway: VoiceGateway | None) -> None:
    inputs = JobInput.model_validate_json(row["input_json"])
    if gateway is None or gateway.approval != inputs.approval:
        if row["status"] == "cancel_requested" and not row["contacted"]:
            with transaction(builds.access.settings, write=True) as connection:
                current = owned(connection, row)
                if current is not None:
                    finish_step(connection, current, builds.access.clock(), status="cancelled")
            return
        unknown(builds, row)
        return
    prepared = prepare(builds, row, inputs, gateway)
    if prepared is None:
        return
    evidence, wav, cancelling = prepared
    identifier = UUID(row["job_id"])
    ref = gateway.ref(identifier)
    try:
        receipt: JobReceipt | None = None
        if cancelling:
            receipt = gateway.call("jobs/cancel", ref, JobReceipt)
        elif wav is not None:
            gateway.stage(identifier, inputs.samples[row["staged"]].sample_id, wav)
        elif row["submitted"]:
            receipt = gateway.call("jobs/status", ref, JobReceipt)
        elif evidence is not None:
            request = SubmitJob(
                job_id=identifier,
                approval_ref=ref.approval_ref,
                child_id=UUID(row["child_id"]),
                consent_id=inputs.consent_id,
                speaker_evidence_ref=evidence,
                sample_rate=gateway.approval.sample_rate,
                samples=inputs.samples,
            )
            receipt = gateway.call("jobs/submit", request, JobReceipt)
    except (ProductError, ValueError):
        unknown(builds, row)
        return
    with transaction(builds.access.settings, write=True) as connection:
        current = owned(connection, row)
        if current is None or current["status"] in TERMINAL:
            return
        now = builds.access.clock()
        if current["status"] == "cancel_requested" and not cancelling:
            finish_step(connection, current, now, status="cancel_requested", error=current["error_code"], delay=0)
        elif receipt is not None:
            apply_receipt(builds, connection, current, inputs, gateway, receipt, now)
        elif wav is not None:
            finish_step(connection, current, now, status="queued", staged=current["staged"] + 1, delay=0)
        else:
            finish_step(connection, current, now, status=current["status"], error=UNKNOWN, delay=BACKOFF)


def profile_revocations(builds: VoiceBuilds, gateway: VoiceGateway | None) -> None:
    now = builds.access.clock()
    with transaction(builds.access.settings, write=True) as connection:
        connection.execute(
            "UPDATE product_voice_profiles AS v SET enabled=0,revocation_state='pending',revision=revision+1,"
            "updated_at=?,disposition_after=? WHERE revocation_state='active' AND ("
            "EXISTS (SELECT 1 FROM product_data_deletion_children d WHERE d.child_id=v.child_id) OR EXISTS ("
            "SELECT 1 FROM product_voice_jobs j,json_each(j.input_json,'$.samples') s "
            "JOIN product_data_deletion_recordings d ON d.recording_id=json_extract(s.value,'$.recording_id') "
            "WHERE j.job_id=v.job_id) OR NOT EXISTS ("
            "SELECT 1 FROM product_consent_current a JOIN product_consents p ON p.consent_id=a.consent_id "
            "WHERE p.child_id=v.child_id AND p.consent_id=v.consent_id AND p.purpose='voice_synthesis' "
            "AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at>?)))",
            (now.timestamp(), now.timestamp(), now.timestamp()),
        )
        if gateway is None:
            return
        row = connection.execute(
            "SELECT p.voice_id FROM product_voice_profiles p JOIN product_voice_jobs j USING(job_id) "
            "WHERE p.revocation_state='pending' AND p.disposition_after<=? "
            "AND json_extract(j.input_json,'$.approval.approval_ref')=? "
            "AND json_extract(j.input_json,'$.approval.gateway_url')=? ORDER BY p.disposition_after LIMIT 1",
            (now.timestamp(), gateway.approval.approval_ref, gateway.approval.gateway_url),
        ).fetchone()
        if row is None:
            return
        identifier = UUID(row[0])
        profile = store.profile(connection, identifier)
        if profile is None or profile.inputs.approval != gateway.approval:
            return
        connection.execute(
            "UPDATE product_voice_profiles SET disposition_after=? WHERE voice_id=?",
            (now.timestamp() + BACKOFF, str(identifier)),
        )
    request = RevokeModel(
        job_id=profile.job,
        approval_ref=gateway.approval.approval_ref,
        model_ref=profile.safety.model_ref,
        disposal_policy_ref=gateway.approval.disposal_policy_ref,
    )
    receipt = gateway.call("voices/revoke", request, RevocationReceipt)
    if receipt.status == "revoked" and receipt.model_ref == request.model_ref:
        with transaction(builds.access.settings, write=True) as connection:
            connection.execute(
                "UPDATE product_voice_profiles SET revocation_state='revoked',revision=revision+1,updated_at=? "
                "WHERE voice_id=? AND revocation_state='pending'",
                (builds.access.clock().timestamp(), str(identifier)),
            )


def maintain(builds: VoiceBuilds, stop: Event) -> None:
    while not stop.is_set():
        wait = POLL
        try:
            gateway = VoiceGateway.configured()
            row = claim(builds)
            if row is not None:
                process(builds, row, gateway)
                wait = 0
            profile_revocations(builds, gateway)
        except (ProductError, ValueError, sqlite3.Error):
            LOG.warning("个人声线任务暂时无法核对")
        if wait:
            builds.wake.wait(wait)
            builds.wake.clear()
