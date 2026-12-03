import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.ops_datasets import store
from shenban.product.ops_datasets.evidence import DatasetEvidence, invalid_evidence, material_hash
from shenban.product.ops_datasets.models import (
    Availability,
    ConsentSnapshot,
    Dataset,
    DatasetBlock,
    DatasetCreate,
    DatasetFreeze,
    DatasetReview,
    ExpectedRevision,
    FrozenDataset,
    IsolationReport,
    SampleEvidence,
    SampleSelection,
    Split,
)
from shenban.product.ops_datasets.policy import ProjectAuthority, ProjectScope, SpeakerAuthority, unavailable


def invalid_transition(message: str) -> ProductError:
    return ProductError(409, "STATE_TRANSITION_INVALID", message)


def blocked() -> ProductError:
    return ProductError(409, "DATASET_BLOCKED", "数据版本的既有用途已阻断，请准备并重新审核新版本")


def isolation_failed() -> ProductError:
    return ProductError(409, "DATASET_ISOLATION_FAILED", "检测到跨划分说话者或重复音频")


class Datasets:
    def __init__(self, access: ProductAccess, authority: ProjectAuthority, speakers: SpeakerAuthority) -> None:
        self.access, self.authority, self.speakers = access, authority, speakers
        self.evidence = DatasetEvidence(access, speakers)

    def scope_row(self, conn: sqlite3.Connection, scope: ProjectScope, dataset_version_id: UUID) -> sqlite3.Row:
        row = store.version(conn, scope.approval.project_id, dataset_version_id)
        if row["org_id"] != str(scope.approval.org_id):
            raise store.missing()
        return row

    def recheck(
        self,
        conn: sqlite3.Connection,
        project: ProjectScope,
        snapshot_id: str,
        snapshot_actor: str,
        policy_ref: str,
        sample_count: int,
        valid_until: float,
        now: datetime,
    ) -> tuple[SampleEvidence, ...]:
        if valid_until <= now.timestamp() or policy_ref != str(project.approval.approval_ref):
            raise invalid_evidence()
        evidence = store.members(conn, snapshot_id)
        if len(evidence) != sample_count:
            raise invalid_evidence()
        author = self.access.identities.identity(conn, snapshot_actor, now=now)
        authority = self.authority.require_identity(
            conn, author, project.approval.project_id, "ops.datasets.write", now
        )
        registry = self.speakers.registry(conn)
        for recorded in evidence:
            current = self.evidence.load(
                conn,
                authority,
                registry,
                recorded.sample_id,
                self.access.clock(),
                annotation_revision=recorded.annotation_revision,
            )
            if current != recorded:
                raise invalid_evidence()
        return evidence

    def live(
        self, conn: sqlite3.Connection, scope: ProjectScope, row: sqlite3.Row, now: datetime
    ) -> tuple[SampleEvidence, ...]:
        if row["blocked_at"] is not None:
            raise blocked()
        return self.recheck(
            conn,
            scope,
            row["snapshot_id"],
            row["snapshot_actor"],
            row["project_approval_ref"],
            row["sample_count"],
            row["valid_until"],
            now,
        )

    def describe(
        self, conn: sqlite3.Connection, scope: ProjectScope, row: sqlite3.Row, *, include_samples: bool = False
    ) -> Dataset:
        now = self.access.clock()
        state: Availability = "available"
        reason: str | None = None
        samples: tuple[SampleEvidence, ...] | None = None
        if row["blocked_at"] is not None:
            state, reason = "blocked", row["reason_code"]
        else:
            try:
                samples = self.live(conn, scope, row, now)
            except ProductError as error:
                if error.status in (401, 403, 404, 409, 410):
                    state, reason = "blocked", "EVIDENCE_CHANGED"
                elif error.status == 503:
                    state, reason = "unknown", "EVIDENCE_UNAVAILABLE"
                else:
                    raise
        report = None
        if row["status"] == "frozen":
            try:
                report = store.frozen_isolation(conn, row)
            except ValueError:
                report = None
            if report is None and state == "available":
                state, reason = "unknown", "ISOLATION_REPORT_UNVERIFIED"
        elif state == "available":
            report = store.approved_isolation(conn, row)
        changed = row["blocked_at"] if row["blocked_at"] is not None else row["updated_at"]
        return Dataset(
            dataset_id=row["dataset_id"],
            dataset_version_id=row["dataset_version_id"],
            project_id=row["project_id"],
            name=row["name"],
            split=row["split"],
            revision=row["revision"] + int(row["blocked_at"] is not None),
            status="blocked" if state == "blocked" else row["status"],
            availability=state,
            availability_reason=reason,
            sample_count=row["sample_count"],
            sample_ids=(tuple(item.sample_id for item in samples) if include_samples and samples is not None else None),
            manifest_hash=row["manifest_hash"],
            consent_snapshot_id=row["snapshot_id"],
            isolation_report=report,
            derived_from_version_id=row["derived_from_version_id"],
            approved_at=store.instant(row["approved_at"]) if row["approved_at"] is not None else None,
            frozen_at=store.instant(row["frozen_at"]) if row["frozen_at"] is not None else None,
            valid_until=store.instant(row["valid_until"]),
            created_at=store.instant(row["created_at"]),
            updated_at=store.instant(changed),
        )

    def list(
        self,
        session: ActiveSession,
        project_id: UUID,
        search: str,
        split: Split | None,
        cursor: UUID | None,
        limit: int,
    ) -> tuple[tuple[Dataset, ...], str | None]:
        with store.transaction(self.access.settings) as conn:
            scope = self.authority.require(conn, session, project_id, "ops.datasets.read")
            before = self.scope_row(conn, scope, cursor) if cursor else None
            rows = conn.execute(
                store.VERSION + " WHERE v.project_id=? AND v.org_id=? AND (? IS NULL OR v.split=?) "
                "AND instr(lower(v.name),lower(?))>0 AND (? IS NULL OR (v.created_at,v.dataset_version_id)<(?,?)) "
                "ORDER BY v.created_at DESC,v.dataset_version_id DESC LIMIT ?",
                (
                    str(project_id),
                    str(scope.approval.org_id),
                    split,
                    split,
                    search,
                    before["created_at"] if before else None,
                    before["created_at"] if before else None,
                    str(cursor) if cursor else None,
                    limit + 1,
                ),
            ).fetchall()
            values = tuple(self.describe(conn, scope, row) for row in rows[:limit])
            self.access.identities.current_identity(conn, session, self.access.clock())
            return values, str(values[-1].dataset_version_id) if len(rows) > limit else None

    def read(self, session: ActiveSession, project_id: UUID, identifier: UUID) -> Dataset:
        with store.transaction(self.access.settings) as conn:
            scope = self.authority.require(conn, session, project_id, "ops.datasets.read")
            item = self.describe(conn, scope, self.scope_row(conn, scope, identifier), include_samples=True)
            self.access.identities.current_identity(conn, session, self.access.clock())
            return item

    def prepare(self, session: ActiveSession, body: SampleSelection, key: UUID, request_id: str) -> ConsentSnapshot:
        with store.transaction(self.access.settings, write=True) as conn:
            scope = self.authority.require(conn, session, body.project_id, "ops.datasets.write")
            normalized = body.model_copy(update={"sample_ids": tuple(sorted(body.sample_ids))})
            digest = store.request_digest(body.project_id, normalized)
            previous = store.operation(conn, scope, "snapshot", key, digest)
            if previous:
                prepared = store.snapshot(conn, scope, previous)
                self.recheck(
                    conn,
                    scope,
                    prepared["snapshot_id"],
                    prepared["actor_id"],
                    prepared["project_approval_ref"],
                    prepared["sample_count"],
                    prepared["valid_until"],
                    self.access.clock(),
                )
                return store.snapshot_view(prepared)
            registry = self.speakers.registry(conn, bind=True)
            evidence = tuple(
                self.evidence.load(conn, scope, registry, identifier, self.access.clock())
                for identifier in normalized.sample_ids
            )
            if len({item.recording_sha256 for item in evidence}) != len(evidence):
                raise ProductError(409, "DUPLICATE_SAMPLE", "清单包含同一音频的重复样本")
            valid_until = min(item.valid_until for item in evidence)
            now = self.access.clock()
            self.authority.require(conn, session, body.project_id, "ops.datasets.write")
            if valid_until <= now:
                raise invalid_evidence()
            identifier = uuid4()
            conn.execute(
                "INSERT INTO ops_dataset_snapshots VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    str(identifier),
                    str(body.project_id),
                    str(scope.approval.org_id),
                    str(scope.approval.approval_ref),
                    scope.identity.user_id,
                    material_hash(evidence),
                    len(evidence),
                    valid_until.timestamp(),
                    now.timestamp(),
                ),
            )
            conn.executemany(
                "INSERT INTO ops_dataset_samples VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    (
                        str(identifier),
                        str(item.sample_id),
                        str(item.child_id),
                        str(item.recording_id),
                        str(item.annotation_id),
                        str(item.model_consent_id),
                        str(item.grant_id),
                        item.speaker_key,
                        item.recording_sha256,
                        item.model_dump_json(by_alias=True),
                    )
                    for item in evidence
                ),
            )
            store.remember(conn, scope, "snapshot", key, digest, identifier)
            store.audit(conn, scope, identifier, "dataset.consent_snapshot_created", request_id, now, 1, ("sampleIds",))
            return store.snapshot_view(store.snapshot(conn, scope, identifier))

    def create(self, session: ActiveSession, body: DatasetCreate, key: UUID, request_id: str) -> Dataset:
        with store.transaction(self.access.settings, write=True) as conn:
            scope = self.authority.require(conn, session, body.project_id, "ops.datasets.write")
            normalized = body.model_copy(update={"sample_ids": tuple(sorted(body.sample_ids))})
            digest = store.request_digest(body.project_id, normalized)
            previous = store.operation(conn, scope, "create", key, digest)
            if previous:
                return self.describe(conn, scope, self.scope_row(conn, scope, previous), include_samples=True)
            now = self.access.clock()
            snapshot = store.snapshot(conn, scope, body.consent_snapshot_id)
            sources = self.recheck(
                conn,
                scope,
                snapshot["snapshot_id"],
                snapshot["actor_id"],
                snapshot["project_approval_ref"],
                snapshot["sample_count"],
                snapshot["valid_until"],
                now,
            )
            if (
                tuple(item.sample_id for item in sources) != normalized.sample_ids
                or material_hash(sources) != snapshot["manifest_hash"]
            ):
                raise invalid_evidence()
            if conn.execute(
                "SELECT 1 FROM ops_dataset_versions WHERE snapshot_id=?", (snapshot["snapshot_id"],)
            ).fetchone():
                raise invalid_transition("授权快照已绑定数据版本，请为新版本重新准备授权快照")
            base = self.scope_row(conn, scope, body.derived_from_version_id) if body.derived_from_version_id else None
            identifier = uuid4()
            self.authority.require(conn, session, body.project_id, "ops.datasets.write")
            conn.execute(
                "INSERT INTO ops_dataset_versions "
                "(dataset_version_id,dataset_id,project_id,org_id,name,split,snapshot_id,derived_from_version_id,"
                "creator_id,created_at,updated_at,status,revision) VALUES (?,?,?,?,?,?,?,?,?,?,?,'draft',1)",
                (
                    str(identifier),
                    base["dataset_id"] if base else str(uuid4()),
                    str(body.project_id),
                    str(scope.approval.org_id),
                    body.name,
                    body.split,
                    str(body.consent_snapshot_id),
                    str(body.derived_from_version_id) if body.derived_from_version_id else None,
                    scope.identity.user_id,
                    now.timestamp(),
                    now.timestamp(),
                ),
            )
            store.remember(conn, scope, "create", key, digest, identifier)
            store.audit(conn, scope, identifier, "dataset.created", request_id, now, 1, ("manifestHash", "split"))
            return self.describe(conn, scope, self.scope_row(conn, scope, identifier), include_samples=True)

    def review(
        self, session: ActiveSession, project: UUID, identifier: UUID, body: DatasetReview, key: UUID, request_id: str
    ) -> Dataset:
        with store.transaction(self.access.settings, write=True) as conn:
            action = "ops.datasets.write" if body.decision == "submit" else "ops.datasets.review"
            scope = self.authority.require(conn, session, project, action)
            row = self.scope_row(conn, scope, identifier)
            digest = store.request_digest(identifier, body)
            if store.operation(conn, scope, "review", key, digest):
                return self.describe(conn, scope, row, include_samples=True)
            store.check_revision(body.expected_revision, row)
            actor = scope.identity.user_id
            if body.decision == "submit":
                if row["status"] != "draft" or row["creator_id"] != actor:
                    raise invalid_transition("只有创建人可提交待审核的草稿")
                status, reviewer = "in_review", None
            else:
                if row["status"] != "in_review" or row["creator_id"] == actor:
                    raise invalid_transition("该数据版本须由独立审核人审核")
                status, reviewer = ("approved", actor) if body.decision == "approve" else ("draft", None)
            now = self.access.clock()
            self.live(conn, scope, row, now)
            self.authority.require(conn, session, project, action)
            revision = row["revision"] + 1
            conn.execute(
                "UPDATE ops_dataset_versions SET status=?,reviewer_id=?,approved_at=?,revision=?,updated_at=? "
                "WHERE dataset_version_id=?",
                (status, reviewer, now.timestamp() if reviewer else None, revision, now.timestamp(), str(identifier)),
            )
            conn.execute(
                "INSERT INTO ops_dataset_review_history VALUES (?,?,?,?,?,?)",
                (str(identifier), revision, actor, body.decision, body.reason, now.timestamp()),
            )
            store.remember(conn, scope, "review", key, digest, identifier)
            store.audit(conn, scope, identifier, f"dataset.{body.decision}", request_id, now, revision, ("status",))
            return self.describe(conn, scope, self.scope_row(conn, scope, identifier), include_samples=True)

    def check_isolation(
        self,
        session: ActiveSession,
        project: UUID,
        identifier: UUID,
        body: ExpectedRevision,
        key: UUID,
        request_id: str,
    ) -> IsolationReport:
        with store.transaction(self.access.settings, write=True) as conn:
            scope = self.authority.require(conn, session, project, "ops.datasets.freeze")
            row = self.scope_row(conn, scope, identifier)
            digest = store.request_digest(identifier, body)
            stored = store.operation(conn, scope, "isolation", key, digest)
            if stored:
                report = store.isolation_report(conn, stored)
                if (
                    report is None
                    or not store.matches_isolation(report, row)
                    or report.approved_revision not in (None, body.expected_revision)
                ):
                    raise store.missing()
                return report.model_copy(update={"approved_revision": body.expected_revision})
            store.check_revision(body.expected_revision, row)
            if row["status"] != "approved" or row["approved_at"] is None or row["reviewer_id"] is None:
                raise invalid_transition("须在审核通过后检查划分")
            now = self.access.clock()
            if material_hash(self.live(conn, scope, row, now)) != row["manifest_hash"]:
                raise invalid_evidence()
            report = store.isolate(conn, row, now)
            store.remember(conn, scope, "isolation", key, digest, report.isolation_report_id)
            store.audit(
                conn, scope, identifier, "dataset.isolation_checked", request_id, now, row["revision"], ("split",)
            )
            return report

    def freeze(
        self, session: ActiveSession, project: UUID, identifier: UUID, body: DatasetFreeze, key: UUID, request_id: str
    ) -> Dataset:
        with store.transaction(self.access.settings, write=True) as conn:
            scope = self.authority.require(conn, session, project, "ops.datasets.freeze")
            row = self.scope_row(conn, scope, identifier)
            digest = store.request_digest(identifier, body)
            if store.operation(conn, scope, "freeze", key, digest):
                return self.describe(conn, scope, row, include_samples=True)
            failed = store.operation(conn, scope, "freeze_isolation_failed", key, digest)
            if failed:
                report = store.isolation_report(conn, failed)
                if (
                    report is None
                    or report.passed
                    or not store.matches_isolation(report, row)
                    or report.approved_revision != body.expected_revision
                ):
                    raise invalid_evidence()
                raise isolation_failed()
            store.check_revision(body.expected_revision, row)
            if (
                row["status"] != "approved"
                or row["approved_at"] is None
                or not row["reviewer_id"]
                or row["creator_id"] == scope.identity.user_id
            ):
                raise invalid_transition("只有经过独立审核的数据版本可由非创建人冻结")
            now = self.access.clock()
            evidence = self.live(conn, scope, row, now)
            if material_hash(evidence) != row["manifest_hash"]:
                raise invalid_evidence()
            if body.isolation_report_id is not None:
                report = store.approved_isolation(conn, row, body.isolation_report_id)
                if report is None or not report.passed:
                    raise invalid_transition("隔离报告须通过并对应当前批准修订的清单与划分")
            report = store.isolate(conn, row, now)
            scope = self.authority.require(conn, session, project, "ops.datasets.freeze")
            if (
                str(scope.approval.org_id) != row["org_id"]
                or str(scope.approval.approval_ref) != row["project_approval_ref"]
            ):
                raise invalid_evidence()
            if report.passed:
                revision = row["revision"] + 1
                conn.execute(
                    "UPDATE ops_dataset_versions SET status='frozen',frozen_at=?,isolation_report_id=?, "
                    "revision=?,updated_at=? "
                    "WHERE dataset_version_id=?",
                    (now.timestamp(), str(report.isolation_report_id), revision, now.timestamp(), str(identifier)),
                )
                store.remember(conn, scope, "freeze", key, digest, identifier)
                store.audit(
                    conn,
                    scope,
                    identifier,
                    "dataset.frozen",
                    request_id,
                    now,
                    revision,
                    ("status", "isolationReportId"),
                )
                frozen = self.describe(conn, scope, self.scope_row(conn, scope, identifier), include_samples=True)
                if frozen.availability == "unknown":
                    raise unavailable("冻结前暂无法复核数据用途")
                if frozen.availability != "available" or frozen.isolation_report is None:
                    raise invalid_evidence()
                return frozen
            store.remember(conn, scope, "freeze_isolation_failed", key, digest, report.isolation_report_id)
            store.audit(
                conn,
                scope,
                identifier,
                "dataset.freeze_isolation_failed",
                request_id,
                now,
                row["revision"],
                ("isolationReportId",),
                result="failure",
            )
        raise isolation_failed()

    def block(
        self, session: ActiveSession, project: UUID, identifier: UUID, body: DatasetBlock, key: UUID, request_id: str
    ) -> Dataset:
        with store.transaction(self.access.settings, write=True) as conn:
            scope = self.authority.require(conn, session, project, "ops.datasets.block")
            row = self.scope_row(conn, scope, identifier)
            digest = store.request_digest(identifier, body)
            if store.operation(conn, scope, "block", key, digest):
                return self.describe(conn, scope, row)
            store.check_revision(body.expected_revision, row)
            if row["blocked_at"] is not None:
                raise blocked()
            now = self.access.clock()
            conn.execute(
                "INSERT INTO ops_dataset_blocks VALUES (?,?,?,?,?)",
                (str(identifier), "PURPOSE_BLOCKED", body.reason, now.timestamp(), scope.identity.user_id),
            )
            conn.execute(
                "INSERT INTO product_outbox "
                "(event_id,event_type,resource_id,child_id,resource_version,occurred_at,payload_json) "
                "VALUES (?,'dataset.blocked',?,NULL,?,?,?)",
                (str(uuid4()), str(identifier), row["revision"] + 1, now.timestamp(), "{}"),
            )
            store.remember(conn, scope, "block", key, digest, identifier)
            store.audit(conn, scope, identifier, "dataset.blocked", request_id, now, row["revision"] + 1, ("status",))
            return self.describe(conn, scope, self.scope_row(conn, scope, identifier))

    def frozen(
        self, conn: sqlite3.Connection, scope: ProjectScope, identifier: UUID, split: Split
    ) -> tuple[FrozenDataset, tuple[SampleEvidence, ...]]:
        row = self.scope_row(conn, scope, identifier)
        if row["status"] != "frozen" or row["split"] != split:
            raise ProductError(409, "DATASET_SPLIT_INVALID", "须选择用途划分匹配的冻结数据版本")
        evidence = self.live(conn, scope, row, self.access.clock())
        report = store.frozen_isolation(conn, row)
        if report is None or material_hash(evidence) != row["manifest_hash"]:
            raise invalid_evidence()
        return FrozenDataset(
            dataset_id=row["dataset_id"],
            dataset_version_id=identifier,
            split=split,
            manifest_hash=row["manifest_hash"],
            consent_snapshot_id=row["snapshot_id"],
            isolation_report_id=report.isolation_report_id,
            sample_count=row["sample_count"],
            valid_until=store.instant(row["valid_until"]),
        ), evidence
