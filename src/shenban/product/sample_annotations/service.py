from dataclasses import dataclass
from datetime import datetime
from json import dumps
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.collections.samples.links import active_samples
from shenban.product.collections.samples.repository import sample_row, view
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.sample_annotations.authority import SampleAuthority
from shenban.product.sample_annotations.evidence import Evidence, recognition_evidence
from shenban.product.sample_annotations.models import (
    AnnotationRevision,
    ReviewAnnotation,
    Sample,
    SampleDetail,
    SampleSummary,
    SaveAnnotation,
    invalid,
)
from shenban.product.sample_annotations.sources import SampleRecord, catalog, missing
from shenban.product.sample_annotations.store import history, initialize, previous_operation, record_action, transaction


@dataclass(frozen=True)
class SamplePage:
    samples: tuple[SampleSummary, ...]
    next_cursor: str | None


def stale(revision: int | None) -> ProductError:
    return ProductError(409, "REVISION_CONFLICT", "标注版本已变化，请查看最新稿件", current_revision=revision)


def can_edit(current: AnnotationRevision | None, actor: str) -> bool:
    return (
        current is None
        or current.status == "approved"
        or (current.status in ("draft", "returned") and str(current.author_id) == actor)
    )


def can_review(current: AnnotationRevision | None, actor: str) -> bool:
    return current is not None and current.status == "submitted" and str(current.author_id) != actor


class SampleAnnotations:
    def __init__(self, access: ProductAccess, media: RecordingMediaAccess) -> None:
        self.access, self.authority = access, SampleAuthority(access, media)
        initialize(access.settings)

    def list(
        self,
        session: ActiveSession,
        org: str | None,
        child_id: UUID,
        *,
        assessment_id: UUID | None,
        submitted: bool,
        before: tuple[float, UUID] | None,
        limit: int,
    ) -> SamplePage:
        with transaction(self.access.settings) as conn:
            scope = self.authority.scope(conn, session, org, child_id, child_id)
            selected = self.authority.catalog_scope(conn, scope, child_id)
            if (
                assessment_id is not None
                and conn.execute(
                    "SELECT 1 FROM product_assessments WHERE assessment_id=? AND child_id=? AND org_id=?",
                    (str(assessment_id), str(child_id), str(scope.org_id)),
                ).fetchone()
                is None
            ):
                raise missing()
            rows = catalog(
                conn,
                selected,
                self.access.clock(),
                assessment_id=assessment_id,
                submitted=submitted,
                before=before,
                limit=limit + 1,
            )
            self.access.identities.current_identity(conn, session, self.access.clock())
            last = rows[limit - 1] if len(rows) > limit else None
            return SamplePage(rows[:limit], f"{last.created_at.timestamp()}:{last.sample_id}" if last else None)

    def read(self, session: ActiveSession, org: str | None, sample_id: UUID) -> SampleDetail:
        with transaction(self.access.settings) as conn:
            source, scope = self.authority.for_record(conn, session, org, sample_id)
            actor = scope.identity.user_id
            media = self.authority.media_access(conn, session, scope, source)
            now = self.access.clock()
            live = source.retention_until > now
            evidence = recognition_evidence(conn, source, scope.service_consent) if live else Evidence()
            revisions = history(conn, source.summary, scope.org_id, recording_id=source.recording_id) if live else ()
            latest = revisions[0] if revisions else None
            visible = tuple(item for item in revisions if item.status != "draft" or str(item.author_id) == actor)
            current = latest if latest in visible else None
            quality_status = None
            confirmed = None
            if source.summary.collection_id is not None and live:
                row = sample_row(conn, sample_id)
                if row is None:
                    raise missing()
                active = active_samples(conn, source.summary.collection_id, now)
                captured = view(row, confirmed=sample_id in active.values())
                quality_status, confirmed = captured.status, captured.confirmed
            sample = Sample(
                **source.summary.model_dump(exclude={"annotation_status"}),
                annotation_status=current.status if current else None,
                recording_id=source.recording_id,
                purpose=source.purpose,
                confirmed=confirmed,
                quality_status=quality_status,
            )
            duration = media.duration_ms
            inferences = tuple(
                item.model_copy(
                    update={
                        "segments": tuple(
                            segment for segment in item.segments if duration is not None and segment.end_ms <= duration
                        )
                    }
                )
                for item in evidence.inferences
            )
            self.access.identities.current_identity(conn, session, self.access.clock())
            return SampleDetail(
                sample=sample,
                org_id=scope.org_id,
                inferences=inferences,
                inference_status=evidence.status,
                annotations=visible,
                media_access=media,
                current_revision=current.revision if current else None,
                can_edit=live and can_edit(latest, actor),
                can_review=live and can_review(latest, actor),
            )

    def save(
        self,
        session: ActiveSession,
        org: str | None,
        sample_id: UUID,
        body: SaveAnnotation,
        operation: UUID,
        request_id: str,
    ) -> AnnotationRevision:
        with transaction(self.access.settings, write=True) as conn:
            source, scope = self.authority.for_record(conn, session, org, sample_id)
            actor = scope.identity.user_id
            now = self.access.clock()
            self.require_live(source, now)
            digest = secret_digest(f"annotation.save:{scope.org_id}:{sample_id}:{body.model_dump_json()}")
            prior = previous_operation(conn, actor, operation, digest, review=False)
            if prior is not None:
                return prior

            records = history(conn, source.summary, scope.org_id, recording_id=source.recording_id)
            current = records[0] if records else None
            expected = current.revision if current else None
            if body.expected_revision != expected:
                raise stale(expected)
            if not can_edit(current, actor):
                raise ProductError(409, "STATE_TRANSITION_INVALID", "当前修订正在等待原标注者处理或独立复核")
            if body.inference_id is not None:
                evidence = recognition_evidence(conn, source, scope.service_consent)
                if not any(item.inference_id == body.inference_id for item in evidence.inferences):
                    raise invalid("inferenceId", "所选识别版本不属于当前样本")

            annotation_id = current.annotation_id if current else uuid4()
            if current is None:
                conn.execute(
                    "INSERT INTO product_sample_annotations(annotation_id,sample_id,recording_id,child_id,org_id) "
                    "VALUES (?,?,?,?,?)",
                    (
                        str(annotation_id),
                        str(sample_id),
                        str(source.recording_id),
                        str(source.summary.child_id),
                        str(scope.org_id),
                    ),
                )
            next_revision = (expected or 0) + 1
            status = "submitted" if body.action == "submit" else "draft"
            result = AnnotationRevision(
                annotation_id=annotation_id,
                revision=next_revision,
                child_id=source.summary.child_id,
                sample_id=sample_id,
                org_id=scope.org_id,
                inference_id=body.inference_id,
                confirmed_text=body.confirmed_text,
                types=body.types,
                note=body.note,
                status=status,
                author_id=UUID(actor),
                reviewer_id=None,
                review_reason=None,
                created_at=now,
                reviewed_at=None,
            )
            conn.execute(
                "INSERT INTO product_sample_annotation_revisions "
                "(annotation_id,revision,author_id,inference_id,confirmed_text,types_json,note,status,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    str(annotation_id),
                    next_revision,
                    actor,
                    str(body.inference_id) if body.inference_id else None,
                    body.confirmed_text,
                    dumps(body.types),
                    body.note,
                    status,
                    now.timestamp(),
                ),
            )
            self.access.identities.current_identity(conn, session, self.access.clock())
            record_action(
                conn,
                result,
                actor=actor,
                action="annotation.submitted" if body.action == "submit" else "annotation.saved",
                request_id=request_id,
                operation=operation,
                digest=digest,
                now=now,
            )
            return result

    def review(
        self,
        session: ActiveSession,
        org: str | None,
        annotation_id: UUID,
        body: ReviewAnnotation,
        operation: UUID,
        request_id: str,
    ) -> AnnotationRevision:
        with transaction(self.access.settings, write=True) as conn:
            binding = conn.execute(
                "SELECT sample_id,org_id,child_id,recording_id FROM product_sample_annotations WHERE annotation_id=?",
                (str(annotation_id),),
            ).fetchone()
            if binding is None:
                raise missing()
            sample_id = UUID(binding["sample_id"])
            source, scope = self.authority.for_record(conn, session, org, sample_id)
            if (
                str(scope.org_id) != binding["org_id"]
                or str(source.summary.child_id) != binding["child_id"]
                or str(source.recording_id) != binding["recording_id"]
            ):
                raise missing()
            actor = scope.identity.user_id
            now = self.access.clock()
            self.require_live(source, now)
            status = "approved" if body.decision == "approve" else "returned"
            digest = secret_digest(f"annotation.review:{scope.org_id}:{annotation_id}:{body.model_dump_json()}")
            prior = previous_operation(conn, actor, operation, digest, review=True)
            if prior is not None:
                if (prior.annotation_id, prior.revision, prior.status, prior.reviewer_id) != (
                    annotation_id,
                    body.revision,
                    status,
                    UUID(actor),
                ):
                    raise missing()
                return prior

            records = history(conn, source.summary, scope.org_id, recording_id=source.recording_id)
            current = records[0] if records else None
            if current is None or current.annotation_id != annotation_id:
                raise missing()
            if current.revision != body.revision:
                raise stale(current.revision)
            if str(current.author_id) == actor:
                raise ProductError(403, "GRANT_DENIED", "标注者不能复核自己提交的修订")
            if not can_review(current, actor):
                raise ProductError(409, "STATE_TRANSITION_INVALID", "只有待复核的当前修订可以处理")

            conn.execute(
                "INSERT INTO product_sample_annotation_reviews "
                "(annotation_id,revision,reviewer_id,decision,reason,reviewed_at) VALUES (?,?,?,?,?,?)",
                (str(annotation_id), body.revision, actor, body.decision, body.reason, now.timestamp()),
            )
            result = current.model_copy(
                update={
                    "status": status,
                    "reviewer_id": UUID(actor),
                    "review_reason": body.reason,
                    "reviewed_at": now,
                }
            )
            self.access.identities.current_identity(conn, session, self.access.clock())
            event_id = record_action(
                conn,
                result,
                actor=actor,
                action=f"annotation.{status}",
                request_id=request_id,
                operation=operation,
                digest=digest,
                now=now,
            )
            return result.model_copy(update={"approval_event_id": event_id})

    @staticmethod
    def require_live(source: SampleRecord, now: datetime) -> None:
        if source.retention_until <= now:
            raise ProductError(410, "RESOURCE_EXPIRED", "样本保留期限已结束")
