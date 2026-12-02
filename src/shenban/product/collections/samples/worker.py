import logging
import os
import sqlite3
from datetime import timedelta
from threading import Event
from uuid import UUID, uuid4

from shenban.product.collections import repository as collections
from shenban.product.collections.authority import CollectionScope, age_for
from shenban.product.collections.sample_quality.models import QualityPolicy, QualityReport
from shenban.product.collections.sample_quality.signal import assess_recording
from shenban.product.collections.samples import repository
from shenban.product.collections.samples.authority import attached_source, inactive
from shenban.product.collections.samples.service import Samples, item_must_be_in_plan
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.repository import transaction
from shenban.product.recording_uploads.authority import verify_worker
from shenban.product.recording_uploads.models import UploadBinding
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.models import RecordingRecord

LOG = logging.getLogger(__name__)
LEASE = timedelta(seconds=30)


def claim(service: Samples) -> repository.SampleWork | None:
    access = service.access
    with transaction(access.settings) as connection:
        found = connection.execute(
            "SELECT quality_job_id FROM product_collection_samples "
            "WHERE status='queued' OR (status='running' AND lease_until<=?) ORDER BY sequence LIMIT 1",
            (access.clock().timestamp(),),
        ).fetchone()
    if found is None:
        return None
    identifier = UUID(found[0])
    with transaction(access.settings, write=True) as connection:
        now = access.clock()
        claimed = connection.execute(
            "UPDATE product_collection_samples SET status='running',revision=revision+1,updated_at=?,"
            "lease_id=?,lease_until=? WHERE quality_job_id=? "
            "AND (status='queued' OR (status='running' AND lease_until<=?))",
            (now.timestamp(), str(uuid4()), (now + LEASE).timestamp(), str(identifier), now.timestamp()),
        )
        if claimed.rowcount != 1:
            return None
        row = repository.sample_row(connection, identifier, job=True)
        if row is None:
            return None
        return repository.SampleWork(
            repository.job_view(row),
            UploadBinding.model_validate_json(row["authority_json"]),
            row["recording_revision"],
            row["lease_id"],
            row["deadline"],
            row["request_id"],
        )


def active(connection: sqlite3.Connection, work: repository.SampleWork) -> bool:
    row = connection.execute(
        "SELECT status,lease_id FROM product_collection_samples WHERE sample_id=?", (str(work.job.sample.sample_id),)
    ).fetchone()
    return work.lease_id is not None and row == ("running", work.lease_id)


def resolve_input(
    connection: sqlite3.Connection, service: Samples, work: repository.SampleWork
) -> tuple[RecordingRecord, QualityPolicy]:
    access, authority, sample = service.access, work.authority, work.job.sample
    now = access.clock()
    workspace = verify_worker(connection, access, authority)
    scope = CollectionScope(workspace, age_for(connection, workspace.activity, now), authority.consent_bindings)
    batch = collections.find(connection, scope, now, identifier=sample.collection_id)
    if batch is None or batch.status != "draft":
        raise inactive()
    identity = access.identities.identity(connection, authority.actor_id, now=now)
    plan = service.plans.require_for_identity(
        identity,
        batch.collection_plan_version_id,
        batch.kind,
        workspace.activity.data_origin,
        scope.age_years,
        connection=connection,
    )
    item_must_be_in_plan(plan, sample.item_id)
    policy = service.policies.require(connection, plan, now)
    audio = attached_source(connection, authority, sample.recording_id, now, revision=work.recording_revision)
    return audio, policy


def failure_for(error: ProductError) -> str:
    return "QUALITY_ACCESS_LOST" if error.status in (401, 403) else error.code


def finish(
    service: Samples, work: repository.SampleWork, result: QualityReport | str, policy: QualityPolicy | None
) -> None:
    access, sample = service.access, work.job.sample
    with transaction(access.settings, write=True) as connection:
        if not active(connection, work):
            return
        now = access.clock()
        if now.timestamp() >= work.deadline:
            result = "QUALITY_TIMEOUT"
        elif isinstance(result, QualityReport):
            try:
                source, current = resolve_input(connection, service, work)
                open_recording(access.settings, source).close()
                if policy != current:
                    result = "QUALITY_POLICY_UNAVAILABLE"
            except ProductError as error:
                result = failure_for(error)
        report = isinstance(result, QualityReport)
        connection.execute(
            "UPDATE product_collection_samples SET status=?,report_json=?,error_code=?,revision=revision+1,"
            "updated_at=?,lease_id=NULL,lease_until=NULL WHERE sample_id=?",
            (
                "succeeded" if report else "failed",
                result.model_dump_json() if isinstance(result, QualityReport) else None,
                result if isinstance(result, str) else None,
                now.timestamp(),
                str(sample.sample_id),
            ),
        )
        row = repository.sample_row(connection, sample.sample_id)
        if row is not None:
            repository.audit(
                connection,
                repository.view(row),
                str(sample.created_by),
                "checked" if report else "failed",
                work.request_id,
                result="success" if report else "failure",
            )


def run(service: Samples, work: repository.SampleWork, stop: Event) -> None:
    access = service.access
    policy: QualityPolicy | None = None
    result: QualityReport | str
    try:
        if access.clock().timestamp() >= work.deadline:
            finish(service, work, "QUALITY_TIMEOUT", None)
            return
        with transaction(access.settings) as connection:
            if not active(connection, work):
                return
            recording, policy = resolve_input(connection, service, work)
            audio = open_recording(access.settings, recording)
            try:
                payload = os.pread(audio.descriptor, recording.view.byte_size, 0)
                audio.validate(recording)
            finally:
                audio.close()
        if stop.is_set():
            return
        result = (
            assess_recording(payload, policy)
            if len(payload) == recording.view.byte_size
            else "QUALITY_INPUT_UNAVAILABLE"
        )
    except ProductError as error:
        result = failure_for(error)
    except (OSError, ValueError):
        result = "QUALITY_INPUT_UNAVAILABLE"
    if not stop.is_set():
        finish(service, work, result, policy)


def maintain(service: Samples, stop: Event, wake: Event) -> None:
    while not stop.is_set():
        wake.clear()
        try:
            while not stop.is_set() and (work := claim(service)) is not None:
                run(service, work, stop)
        except ProductError as error:
            LOG.warning("采集录音质量队列暂不可读取，状态 %s", error.code)
        wake.wait(0.5)
