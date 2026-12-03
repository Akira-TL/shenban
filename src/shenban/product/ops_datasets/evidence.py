import hashlib
import sqlite3
from datetime import datetime
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource, GrantAccess
from shenban.product.grants.store import load_record
from shenban.product.ops_datasets.models import SampleCandidate, SampleEvidence
from shenban.product.ops_datasets.policy import ProjectScope, SpeakerAuthority, SpeakerRegistry
from shenban.product.recordings.repository import load_recording, require_ready
from shenban.product.sample_annotations.facts import approved_annotation_fact, sample_data_use_fact


def invalid_evidence() -> ProductError:
    return ProductError(409, "DATASET_EVIDENCE_INVALID", "有样本的审批、来源、质量、用途许可或保留期限未能核对")


def material_hash(evidence: tuple[SampleEvidence, ...]) -> str:
    return hashlib.sha256("\n".join(item.model_dump_json(by_alias=True) for item in evidence).encode()).hexdigest()


class DatasetEvidence:
    def __init__(self, access: ProductAccess, speakers: SpeakerAuthority) -> None:
        self.access = access
        self.speakers = speakers
        self.grants = GrantAccess(access.settings, access.clock)

    def load(
        self,
        conn: sqlite3.Connection,
        scope: ProjectScope,
        registry: SpeakerRegistry,
        sample_id: UUID,
        now: datetime,
        *,
        annotation_revision: int | None = None,
    ) -> SampleEvidence:
        org_id = scope.approval.org_id
        annotation = approved_annotation_fact(conn, sample_id, org_id=org_id, revision=annotation_revision)
        source = sample_data_use_fact(conn, self.access, sample_id, now=now) if annotation is not None else None
        if annotation is None or source is None or annotation.reviewed_at > now or source.valid_until <= now:
            raise invalid_evidence()
        binding = next(
            (item for item in registry.speakers if item.child_id == source.child_id and item.valid_at(now)), None
        )
        if binding is None:
            raise invalid_evidence()
        org = str(org_id)
        child = str(source.child_id)
        record = load_record(conn, child, "organization", org)
        if record is None or record.authorization is None:
            raise invalid_evidence()
        grant = self.grants.for_identity(
            conn,
            scope.identity,
            ChildResource(str(source.recording_id), child, "real", True),
            "audio.read",
            "model_improvement",
            org,
            record.grant_id,
            organization_only=True,
        )
        recording = load_recording(conn, str(source.recording_id))
        require_ready(recording, now)
        view = recording.view
        model_cs = next((binding for binding in grant.consent_bindings if binding.purpose == "model_improvement"), None)
        service_cs = next((binding for binding in grant.consent_bindings if binding.purpose == "service"), None)
        if (
            view.child_id != child
            or view.revision != source.recording_revision
            or view.data_origin != "real"
            or model_cs is None
            or model_cs.consent_id != str(source.model_improvement_consent_id)
            or model_cs.policy_version != source.model_improvement_policy_version
            or service_cs is None
            or service_cs.consent_id not in view.consent_ids
            or grant.grant_id != record.grant_id
            or grant.grant_version != record.grant_version
        ):
            raise invalid_evidence()
        return SampleEvidence(
            sample_id=sample_id,
            child_id=source.child_id,
            speaker_key=self.speakers.key_for(binding),
            speaker_approval_ref=binding.approval_ref,
            recording_id=source.recording_id,
            recording_revision=source.recording_revision,
            recording_sha256=view.sha256,
            annotation_id=annotation.annotation_id,
            annotation_revision=annotation.revision,
            approved_at=annotation.reviewed_at,
            quality_algorithm_version=source.quality_algorithm_version,
            consent_ids=tuple(sorted({UUID(value) for value in (*view.consent_ids, model_cs.consent_id)})),
            model_consent_id=source.model_improvement_consent_id,
            model_policy_version=source.model_improvement_policy_version,
            grant_id=UUID(record.grant_id),
            grant_version=record.grant_version,
            valid_until=min(
                source.valid_until, binding.expires_at, record.authorization.expires_at, scope.approval.expires_at
            ),
        )

    def candidates(
        self,
        conn: sqlite3.Connection,
        scope: ProjectScope,
        after: UUID | None,
        limit: int,
    ) -> tuple[tuple[SampleCandidate, ...], str | None]:
        registry = self.speakers.registry(conn)
        rows = conn.execute(
            "SELECT DISTINCT a.sample_id FROM product_sample_annotations a "
            "JOIN product_sample_annotation_reviews r USING(annotation_id) "
            "WHERE a.org_id=? AND r.decision='approve' AND a.sample_id>? ORDER BY a.sample_id LIMIT ?",
            (str(scope.approval.org_id), str(after) if after else "", limit + 1),
        ).fetchall()
        result: list[SampleCandidate] = []
        for row in rows[:limit]:
            try:
                source = self.load(conn, scope, registry, UUID(row[0]), self.access.clock())
            except ProductError as error:
                if error.status in (401, 403, 404, 409, 410):
                    continue
                raise
            result.append(
                SampleCandidate(
                    sample_id=source.sample_id,
                    annotation_revision=source.annotation_revision,
                    approved_at=source.approved_at,
                    valid_until=source.valid_until,
                )
            )
        return tuple(result), rows[limit - 1][0] if len(rows) > limit else None
