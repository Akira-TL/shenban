import sqlite3
from dataclasses import dataclass
from uuid import UUID

from shenban.product.assessments.models import Revision
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.store import secret_digest
from shenban.product.reports.access import ReportScope
from shenban.product.reports.models import Digest, ReportContent, ReportVersion


class AuthorityEvidence(ApiModel):
    policy_ref: UUID
    policy_revision: Revision
    qualification_ref: UUID


class ReviewEvidence(AuthorityEvidence):
    approved_revision: Revision
    snapshot_hash: Digest
    assessment_evidence_hash: Digest


class SignatureEvidence(AuthorityEvidence):
    signed_hash: Digest


@dataclass(frozen=True)
class VersionRecord:
    view: ReportVersion
    approval: ReviewEvidence | None = None
    signature: SignatureEvidence | None = None


def content_hash(view: ReportVersion) -> str:
    return secret_digest(view.model_dump_json(by_alias=True, include=set(ReportContent.model_fields)))


def seal_hash(view: ReportVersion) -> str:
    return secret_digest(view.model_dump_json(by_alias=True, exclude={"actions"}))


def read_row(row: sqlite3.Row) -> VersionRecord:
    view = ReportVersion.model_validate_json(row["snapshot_json"])
    values = (
        str(view.report_version_id),
        str(view.report_id),
        str(view.child_id),
        str(view.org_id),
        view.version,
        view.revision,
        view.status,
        view.period.start.isoformat(),
        view.period.end.isoformat(),
    )
    stored = tuple(
        row[name]
        for name in (
            "report_version_id",
            "report_id",
            "child_id",
            "org_id",
            "version",
            "revision",
            "status",
            "period_start",
            "period_end",
        )
    )
    if values != stored or view.actions or view.updated_at.timestamp() != row["updated_at"]:
        raise sqlite3.IntegrityError("报告版本快照与保存范围不一致")
    approval = ReviewEvidence.model_validate_json(row["approval_json"]) if row["approval_json"] else None
    signature = SignatureEvidence.model_validate_json(row["signature_json"]) if row["signature_json"] else None
    if approval is not None and (
        view.snapshot_hash != approval.snapshot_hash or content_hash(view) != approval.snapshot_hash
    ):
        raise sqlite3.IntegrityError("报告版本与复核确认内容不一致")
    if signature is not None and (
        approval is None
        or view.revision != approval.approved_revision + 1
        or view.signed_by is None
        or view.signed_at is None
        or view.notification_event_id is None
        or signature.signed_hash != seal_hash(view)
    ):
        raise sqlite3.IntegrityError("报告版本与签发快照不一致")
    return VersionRecord(view, approval, signature)


def latest(conn: sqlite3.Connection, report_id: UUID) -> VersionRecord | None:
    row = conn.execute(
        "SELECT * FROM product_report_versions WHERE report_id=? ORDER BY version DESC LIMIT 1", (str(report_id),)
    ).fetchone()
    return read_row(row) if row is not None else None


def find(conn: sqlite3.Connection, version_id: UUID) -> VersionRecord | None:
    row = conn.execute("SELECT * FROM product_report_versions WHERE report_version_id=?", (str(version_id),)).fetchone()
    return read_row(row) if row is not None else None


def insert(conn: sqlite3.Connection, view: ReportVersion) -> None:
    conn.execute(
        "INSERT INTO product_report_versions (report_version_id,report_id,child_id,org_id,version,revision,status,"
        "period_start,period_end,updated_at,snapshot_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            str(view.report_version_id),
            str(view.report_id),
            str(view.child_id),
            str(view.org_id),
            view.version,
            view.revision,
            view.status,
            view.period.start.isoformat(),
            view.period.end.isoformat(),
            view.updated_at.timestamp(),
            view.model_dump_json(by_alias=True),
        ),
    )


def replace(conn: sqlite3.Connection, record: VersionRecord, expected: int) -> None:
    view = record.view
    changed = conn.execute(
        "UPDATE product_report_versions SET revision=?,status=?,updated_at=?,snapshot_json=?,"
        "approval_json=?,signature_json=? WHERE report_version_id=? AND revision=? AND status<>'signed'",
        (
            view.revision,
            view.status,
            view.updated_at.timestamp(),
            view.model_dump_json(by_alias=True),
            record.approval.model_dump_json(by_alias=True) if record.approval is not None else None,
            record.signature.model_dump_json(by_alias=True) if record.signature is not None else None,
            str(view.report_version_id),
            expected,
        ),
    )
    if changed.rowcount != 1:
        raise sqlite3.IntegrityError("报告版本未写入已核对的修订")


def previous(
    conn: sqlite3.Connection, scope: ReportScope, report_id: UUID, key: UUID, digest: str
) -> ReportVersion | None:
    identity = scope.identity
    row = conn.execute(
        "SELECT child_id,org_id,report_id,identity_provider,identity_subject,request_digest,response_json "
        "FROM product_report_operations WHERE actor_id=? AND operation_id=?",
        (identity.user_id, str(key)),
    ).fetchone()
    if row is None:
        return None
    if tuple(row)[:6] != (
        str(scope.child_id),
        str(scope.org_id),
        str(report_id),
        identity.identity_provider,
        identity.identity_subject,
        digest,
    ):
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "该操作编号已用于不同报告提交")
    result = ReportVersion.model_validate_json(row["response_json"])
    if (result.report_id, result.child_id, result.org_id) != (report_id, scope.child_id, scope.org_id):
        raise sqlite3.IntegrityError("报告回执与当前范围不一致")
    return result


def remember(conn: sqlite3.Connection, scope: ReportScope, report: ReportVersion, key: UUID, digest: str) -> None:
    identity = scope.identity
    conn.execute(
        "INSERT INTO product_report_operations (actor_id,operation_id,child_id,org_id,report_id,identity_provider,"
        "identity_subject,request_digest,response_json) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            identity.user_id,
            str(key),
            str(scope.child_id),
            str(scope.org_id),
            str(report.report_id),
            identity.identity_provider,
            identity.identity_subject,
            digest,
            report.model_dump_json(by_alias=True),
        ),
    )
