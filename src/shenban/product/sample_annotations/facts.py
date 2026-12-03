import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.collections.samples.links import active_samples
from shenban.product.collections.samples.repository import sample_row, view
from shenban.product.errors import ProductError
from shenban.product.grants.consents import current_consents
from shenban.product.grants.ownership import owner_scope
from shenban.product.recording_uploads.models import UploadBinding
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.repository import load_recording
from shenban.product.sample_annotations.sources import sample_record


@dataclass(frozen=True)
class ApprovedAnnotationFact:
    sample_id: UUID
    annotation_id: UUID
    revision: int
    org_id: UUID
    reviewed_at: datetime


def approved_annotation_fact(
    conn: sqlite3.Connection, sample_id: UUID, *, org_id: UUID, revision: int | None = None
) -> ApprovedAnnotationFact | None:
    sample = sample_record(conn, sample_id)
    if sample is None or (sample.source_org is not None and sample.source_org != org_id):
        return None
    row = conn.execute(
        "SELECT a.annotation_id,v.revision,v.reviewed_at FROM product_sample_annotations a "
        "JOIN product_sample_annotation_reviews v USING(annotation_id) "
        "WHERE a.sample_id=? AND a.recording_id=? AND a.child_id=? AND a.org_id=? AND v.decision='approve' "
        "AND (? IS NULL OR v.revision=?) ORDER BY v.revision DESC LIMIT 1",
        (str(sample_id), str(sample.recording_id), str(sample.summary.child_id), str(org_id), revision, revision),
    ).fetchone()
    if row is None:
        return None
    return ApprovedAnnotationFact(sample_id, UUID(row[0]), row[1], org_id, datetime.fromtimestamp(row[2], UTC))


@dataclass(frozen=True)
class SampleDataUseFact:
    sample_id: UUID
    child_id: UUID
    recording_id: UUID
    recording_revision: int
    quality_algorithm_version: str
    model_improvement_consent_id: UUID
    model_improvement_policy_version: str
    valid_until: datetime


def sample_data_use_fact(
    conn: sqlite3.Connection, access: ProductAccess, sample_id: UUID, *, now: datetime
) -> SampleDataUseFact | None:
    sample = sample_record(conn, sample_id)
    if sample is None or sample.summary.data_origin != "real" or sample.retention_until <= now:
        return None
    collection, item = sample.summary.collection_id, sample.summary.item_id
    if collection is None or item is None or active_samples(conn, collection, now).get(item) != sample_id:
        return None
    row = sample_row(conn, sample_id)
    if row is None:
        return None
    quality = view(row, confirmed=True).quality
    if quality is None or quality.status != "accepted":
        return None
    original = UploadBinding.model_validate_json(row["authority_json"])
    child = str(sample.summary.child_id)
    if (
        original.child_id != child
        or original.data_origin != sample.summary.data_origin
        or original.purpose != "recognition_adaptation"
        or len(sample.consent_ids) != 2
        or {item.consent_id for item in original.consent_bindings} != set(sample.consent_ids)
        or {item.purpose for item in original.consent_bindings} != {"service", "recognition_adaptation"}
    ):
        return None
    try:
        guardian = access.identities.identity(conn, original.guardian_id, now=now)
        owner = owner_scope(conn, access.settings, guardian, child, now)
        if (owner.relationship_id, owner.relationship_revision) != (
            original.relationship_id,
            original.relationship_revision,
        ):
            return None
        available = current_consents(conn, owner.identity.user_id, child, owner.data_origin, now)
        if not set((item.purpose, item.consent_id, item.policy_version) for item in original.consent_bindings).issubset(
            (item.purpose, item.consent_id, item.policy_version) for item in available
        ):
            return None
        consent = next((item for item in available if item.purpose == "model_improvement"), None)
        if consent is None:
            return None
        recording = load_recording(conn, str(sample.recording_id))
        open_recording(access.settings, recording).close()
    except ProductError as error:
        if error.status not in (401, 403, 404, 410):
            raise
        return None
    expires = conn.execute(
        "SELECT MIN(expires_at) FROM product_consents WHERE consent_id IN (?,?,?)",
        (*sample.consent_ids, consent.consent_id),
    ).fetchone()[0]
    valid_until = (
        min(sample.retention_until, datetime.fromtimestamp(expires, UTC))
        if expires is not None
        else sample.retention_until
    )
    return SampleDataUseFact(
        sample_id,
        sample.summary.child_id,
        sample.recording_id,
        sample.recording_revision,
        quality.algorithm_version,
        UUID(consent.consent_id),
        consent.policy_version,
        valid_until,
    )
