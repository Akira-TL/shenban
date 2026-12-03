import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from shenban.product.expression_sessions.models import ExpressionSession
from shenban.product.recognition_profiles.repository import profile
from shenban.product.sample_annotations.models import Inference
from shenban.product.sample_annotations.sources import EXPRESSION_LINKS, LIVE_EXPRESSION, SampleRecord
from shenban.product.sample_annotations.store import unavailable


@dataclass(frozen=True)
class Evidence:
    inferences: tuple[Inference, ...] = ()
    status: Literal["ready", "pending", "unavailable"] = "unavailable"


JOBS = (
    """
WITH sessions AS (
    SELECT x.session_id,x.actor_id FROM
"""
    + EXPRESSION_LINKS
    + """
    JOIN product_recordings r ON r.recording_id=link.recording_id WHERE
"""
    + LIVE_EXPRESSION
    + """
    AND r.recording_id=:recording AND x.service_consent_id=:service
)
SELECT j.job_id,j.session_id,j.status,j.model_version,j.result_revision,s.actor_id,
       v.snapshot_json
FROM sessions s JOIN expression_recognition_jobs j ON j.session_id=s.session_id AND j.actor_id=s.actor_id
LEFT JOIN product_expression_session_versions v ON v.session_id=s.session_id AND v.revision=j.result_revision
WHERE j.status IN ('queued','running','succeeded')
ORDER BY j.updated_at DESC,j.job_id DESC
"""
)


def model_kind(conn: sqlite3.Connection, child: UUID, version: str) -> Literal["general", "personal", "unknown"]:
    _, marker, profile_id = version.rpartition("/personal/")
    if marker:
        try:
            identifier = UUID(profile_id)
        except ValueError:
            return "unknown"
        source = profile(conn, child, identifier)
        return "personal" if source and source.model_version == version else "unknown"
    root = version.rsplit(";base=", 1)[-1]
    return "general" if root.startswith("openai/whisper-") and "@" in root else "unknown"


def recognition_evidence(conn: sqlite3.Connection, sample: SampleRecord, service_consent: str) -> Evidence:
    if sample.summary.source != "expression":
        return Evidence()
    rows = conn.execute(JOBS, {"recording": str(sample.recording_id), "service": service_consent})
    inferences: list[Inference] = []
    pending = False
    for row in rows:
        if row["status"] != "succeeded":
            pending = True
            continue
        result = ExpressionSession.model_validate_json(row["snapshot_json"])
        recording = result.recording_snapshot
        if (
            str(result.session_id) != row["session_id"]
            or result.child_id != sample.summary.child_id
            or str(result.created_by) != row["actor_id"]
            or result.data_origin != sample.summary.data_origin
            or result.status != "awaiting_confirmation"
            or str(result.inference_job_id) != row["job_id"]
            or result.revision != row["result_revision"]
            or recording is None
            or recording.recording_id != sample.recording_id
            or recording.revision != sample.recording_revision
            or result.model_version != row["model_version"]
            or not result.model_version
            or not result.raw_text
        ):
            raise unavailable()
        inferences.append(
            Inference(
                inference_id=row["job_id"],
                session_id=result.session_id,
                model_version_id=result.model_version,
                model_kind=model_kind(conn, result.child_id, result.model_version),
                raw_text=result.raw_text,
                confidence=result.confidence,
                segments=(),
                created_at=result.updated_at.astimezone(UTC),
            )
        )
    return Evidence(tuple(inferences), "ready" if inferences else "pending" if pending else "unavailable")
