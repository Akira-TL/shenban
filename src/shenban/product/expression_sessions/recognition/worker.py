import logging
import os
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import timedelta
from threading import Event
from uuid import UUID, uuid4

from shenban.api.models import ServiceResult
from shenban.product.adaptation.process import run_lock
from shenban.product.child_workspace.access import ActivityAuthority
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import ExpressionSession, candidate_ids
from shenban.product.expression_sessions.recognition.models import Failure, InferenceEngine
from shenban.product.expression_sessions.recognition.repository import Work, audit, conflict, latest, lookup
from shenban.product.expression_sessions.recognition.service import ExpressionRecognition
from shenban.product.expression_sessions.repository import append_version, transaction
from shenban.product.recognition_profiles.service import SelectedProfile
from shenban.product.recording_uploads.authority import verify_worker
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.limits import STANDARD_DURATION_MS, pcm_size
from shenban.product.recordings.models import RecordingRecord
from shenban.product.recordings.repository import load_recording

LOG = logging.getLogger(__name__)
LEASE = timedelta(seconds=90)


@dataclass(frozen=True)
class Transcript:
    model_version: str
    candidates: tuple[str, ...]


def claim(service: ExpressionRecognition) -> Work | None:
    now = service.access.clock()
    with transaction(service.access.settings) as connection:
        row = connection.execute(
            "SELECT job_id,deadline FROM expression_recognition_jobs WHERE status='queued' "
            "OR (status='running' AND lease_until<=?) ORDER BY created_at,job_id LIMIT 1",
            (now.timestamp(),),
        ).fetchone()
    if row is None:
        return None
    with transaction(service.access.settings, write=True) as connection:
        claimed = connection.execute(
            "UPDATE expression_recognition_jobs SET status='running',revision=revision+1,"
            "updated_at=?,lease_id=?,lease_until=? WHERE job_id=? AND "
            "(status='queued' OR (status='running' AND lease_until<=?))",
            (now.timestamp(), str(uuid4()), min((now + LEASE).timestamp(), row[1]), row[0], now.timestamp()),
        )
        return lookup(connection, UUID(row[0])) if claimed.rowcount == 1 else None


def active(connection: sqlite3.Connection, work: Work) -> bool:
    row = connection.execute(
        "SELECT status,lease_id FROM expression_recognition_jobs WHERE job_id=?", (str(work.view.job_id),)
    ).fetchone()
    return work.lease_id is not None and row == ("running", work.lease_id)


def verify_source(
    connection: sqlite3.Connection, service: ExpressionRecognition, work: Work
) -> tuple[ExpressionSession, RecordingRecord, ActivityAuthority]:
    workspace = verify_worker(connection, service.access, work.authority)
    expression = latest(connection, work.view.session_id)
    snapshot = expression.recording_snapshot
    if (
        expression.inference_job_id != work.view.job_id
        or expression.revision != work.recognition_revision
        or expression.status != "recognizing"
        or expression.child_id != work.view.child_id
        or str(expression.created_by) != work.authority.actor_id
        or snapshot is None
    ):
        raise conflict()
    record = load_recording(connection, str(snapshot.recording_id))
    media = record.view
    service.expressions.media.upload_source(connection, record)
    if (
        media.revision != snapshot.revision
        or media.child_id != work.authority.child_id
        or media.data_origin != work.authority.data_origin
        or media.purpose != "service"
        or media.status != "ready"
        or media.retention_until <= service.access.clock()
        or set(media.consent_ids) != {item.consent_id for item in work.authority.consent_bindings}
        or not 0 < media.byte_size <= pcm_size(STANDARD_DURATION_MS)
    ):
        raise ProductError(409, "INFERENCE_INPUT_UNAVAILABLE", "原录音已不满足识别条件")
    return expression, record, workspace


def failure_for(error: ProductError) -> Failure:
    return "INFERENCE_ACCESS_LOST" if error.status in (401, 403) else "INFERENCE_INPUT_UNAVAILABLE"


def interpret(result: ServiceResult, *, expected_model: str | None = None) -> Transcript | Failure:
    response = result.response
    if result.status_code >= 500:
        return "INFERENCE_UNAVAILABLE"
    if result.status_code != 200:
        return "INFERENCE_INPUT_UNAVAILABLE"
    candidates = tuple(candidate.text for candidate in response.transcript_candidates if candidate.text.strip())
    if response.decision != "needs_confirmation" or not candidates:
        return "NO_TRANSCRIPT"
    if expected_model is not None and response.model_version != expected_model:
        return "INFERENCE_UNAVAILABLE"
    return Transcript(response.model_version, candidates)


def finish(
    service: ExpressionRecognition, work: Work, result: Transcript | Failure, selected: SelectedProfile | None
) -> None:
    access = service.access
    with transaction(access.settings, write=True) as connection:
        if not active(connection, work):
            return
        current = latest(connection, work.view.session_id)
        if current.revision != work.recognition_revision or current.status != "recognizing":
            return
        now = access.clock()
        if now >= work.deadline:
            result = "INFERENCE_TIMEOUT"
        else:
            try:
                _, record, workspace = verify_source(connection, service, work)
                open_recording(access.settings, record).close()
                if selected is not None and (
                    service.profiles is None or service.profiles.for_expression(connection, workspace, now) != selected
                ):
                    result = "INFERENCE_ACCESS_LOST"
            except ProductError as error:
                result = failure_for(error)
        transcript = result if isinstance(result, Transcript) else None
        raw = transcript.candidates[0] if transcript else None
        changed = ExpressionSession.model_validate(
            {
                **current.model_dump(),
                "status": "awaiting_confirmation" if transcript else "failed",
                "raw_text": raw,
                "edit_draft": unicodedata.normalize("NFC", raw.strip()) if raw else None,
                "candidates": transcript.candidates if transcript else (),
                "candidate_ids": candidate_ids(current.session_id, transcript.candidates) if transcript else (),
                "model_version": transcript.model_version if transcript else None,
                "revision": current.revision + 1,
                "updated_at": now,
            }
        )
        connection.execute(
            "UPDATE expression_recognition_jobs SET status=?,result_revision=?,error_code=?,model_version=?,"
            "revision=revision+1,updated_at=?,lease_id=NULL,lease_until=NULL WHERE job_id=?",
            (
                "succeeded" if transcript else "failed",
                changed.revision if transcript else None,
                None if transcript else result,
                changed.model_version,
                now.timestamp(),
                str(work.view.job_id),
            ),
        )
        append_version(connection, changed)
        action = "expression_session.recognition_ready" if transcript else "expression_session.recognition_failed"
        audit(connection, changed, action, work.request_id, failed=transcript is None)


def execute(service: ExpressionRecognition, work: Work, engine: InferenceEngine, stop: Event) -> None:
    access = service.access
    result: Transcript | Failure
    selected = None
    if access.clock() >= work.deadline:
        result = "INFERENCE_TIMEOUT"
    else:
        try:
            with transaction(access.settings) as connection:
                if not active(connection, work):
                    return
                _, recording, workspace = verify_source(connection, service, work)
                if service.profiles is not None and service.personal_engine is not None:
                    selected = service.profiles.for_expression(connection, workspace, access.clock())
                audio = open_recording(access.settings, recording)
                try:
                    payload = os.pread(audio.descriptor, recording.view.byte_size, 0)
                    audio.validate(recording)
                finally:
                    audio.close()
            if len(payload) != recording.view.byte_size:
                result = "INFERENCE_INPUT_UNAVAILABLE"
            elif stop.is_set():
                return
            elif selected is not None and service.personal_engine is not None:
                target = selected.inference
                with run_lock(target.adapter_directory.parent, shared=True) as held:
                    if held is None:
                        result = "INFERENCE_ACCESS_LOST"
                    else:
                        with transaction(access.settings) as connection:
                            if not active(connection, work):
                                return
                            _, _, workspace = verify_source(connection, service, work)
                            eligible = service.profiles and service.profiles.for_expression(
                                connection, workspace, access.clock()
                            )
                        result = (
                            interpret(service.personal_engine(payload, target), expected_model=target.model_version)
                            if eligible == selected
                            else "INFERENCE_ACCESS_LOST"
                        )
            else:
                result = interpret(engine(payload))
        except ProductError as error:
            result = failure_for(error)
        except OSError:
            result = "INFERENCE_INPUT_UNAVAILABLE"
        except Exception as error:
            LOG.warning("表达识别执行异常，类型 %s", type(error).__name__)
            result = "INFERENCE_UNAVAILABLE"
    if not stop.is_set():
        finish(service, work, result, selected)


def maintain(service: ExpressionRecognition, engine: InferenceEngine, stop: Event) -> None:
    while not stop.is_set():
        try:
            work = claim(service)
            if work is not None:
                execute(service, work, engine, stop)
                continue
        except ProductError as error:
            LOG.warning("表达识别队列暂不可读，状态 %s", error.code)
        stop.wait(0.15)
