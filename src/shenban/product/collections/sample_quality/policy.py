import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from uuid import UUID

from shenban.product.collections.plans.models import CollectionPlanVersion
from shenban.product.collections.sample_quality.models import (
    QualityPolicy,
    QualityPolicyApproval,
    QualityPolicyWithdrawal,
    QualityPolicyWithdrawalReceipt,
)
from shenban.product.collections.sample_quality.schema import begin_publication
from shenban.product.contents.importer import EVIDENCE_LIMIT, MANIFEST_LIMIT
from shenban.product.contents.storage import read_file
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin

UPLOAD_SAMPLE_RATE = 16000


def _unavailable(message: str) -> ProductError:
    return ProductError(503, "QUALITY_POLICY_UNAVAILABLE", message)


def _invalid_review() -> ProductError:
    return _unavailable("录音质量政策与原审核证据无法核验")


def _check_review_dates(approval: QualityPolicyApproval, now: datetime) -> None:
    if now.utcoffset() is None or approval.reviewed_at > now:
        raise _invalid_review()
    if approval.expires_at <= now:
        raise ProductError(410, "QUALITY_POLICY_EXPIRED", "录音质量政策的审核已到期")


def _publication(connection: sqlite3.Connection, policy_ref: UUID, version: str) -> sqlite3.Row | None:
    try:
        with closing(connection.cursor()) as cursor:
            cursor.row_factory = sqlite3.Row
            row: sqlite3.Row | None = cursor.execute(
                "SELECT p.manifest,p.approval_document,p.published_at,w.actor_id,w.reason,w.withdrawn_at "
                "FROM collection_quality_policy_versions p "
                "LEFT JOIN collection_quality_policy_withdrawals w USING(policy_ref,version) "
                "WHERE p.policy_ref=? AND p.version=?",
                (str(policy_ref), version),
            ).fetchone()
            return row
    except sqlite3.Error:
        raise _unavailable("无法读取已登记的录音质量政策") from None


def _verified_review(row: sqlite3.Row, policy_ref: UUID, version: str) -> tuple[QualityPolicyApproval, datetime]:
    try:
        policy = QualityPolicy.model_validate_json(row["manifest"])
        approval = QualityPolicyApproval.model_validate_json(row["approval_document"])
        published_at = datetime.fromisoformat(row["published_at"])
        if (
            (policy.policy_ref, policy.version) != (policy_ref, version)
            or approval.policy != policy
            or not approval.reviewed_at <= published_at < approval.expires_at
        ):
            raise _invalid_review()
    except (TypeError, ValueError):
        raise _invalid_review() from None
    return approval, published_at


class QualityPolicyStore:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings = settings
        self.clock = clock

    def _allow_origin(self, data_origin: DataOrigin) -> None:
        if data_origin == "synthetic" and not self.settings.allow_synthetic_data:
            raise ProductError(403, "GRANT_DENIED", "当前资料库未开启合成录音质量政策")

    def require(self, connection: sqlite3.Connection, plan: CollectionPlanVersion, now: datetime) -> QualityPolicy:
        self._allow_origin(plan.data_origin)
        row = _publication(connection, plan.quality_policy_ref, plan.quality_policy_version)
        if row is None:
            raise _unavailable("采集计划引用的录音质量政策尚未登记")
        approval, published_at = _verified_review(row, plan.quality_policy_ref, plan.quality_policy_version)
        policy = approval.policy
        if (policy.kind, policy.data_origin, policy.locale.casefold()) != (
            plan.kind,
            plan.data_origin,
            plan.locale.casefold(),
        ):
            raise _unavailable("录音质量政策与采集计划的用途、资料来源或语言不一致")
        if policy.sample_rate != UPLOAD_SAMPLE_RATE:
            raise _unavailable("录音质量政策要求的采样率与当前采集链路不一致")
        if row["withdrawn_at"] is not None:
            raise ProductError(410, "QUALITY_POLICY_WITHDRAWN", "录音质量政策已撤回")
        _check_review_dates(approval, now)
        if published_at > now:
            raise _invalid_review()
        return policy

    def publish(self, policy_path: Path, approval_path: Path) -> QualityPolicy:
        policy = QualityPolicy.model_validate_json(read_file(policy_path, MANIFEST_LIMIT))
        self._allow_origin(policy.data_origin)
        document = read_file(approval_path, EVIDENCE_LIMIT)
        approval = QualityPolicyApproval.model_validate_json(document)
        if approval.policy != policy:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "审核文书中的质量政策须与发布清单一致")
        if policy.sample_rate != UPLOAD_SAMPLE_RATE:
            raise ProductError(422, "VALIDATION_FAILED", "录音质量政策的采样率须与当前采集链路的 16 kHz 一致")
        with connect(self.settings) as connection:
            begin_publication(connection)
            now = self.clock()
            _check_review_dates(approval, now)
            existing = _publication(connection, policy.policy_ref, policy.version)
            if existing is not None:
                if existing["withdrawn_at"] is not None:
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "已撤回的录音质量政策版本不能重新发布")
                saved, published_at = _verified_review(existing, policy.policy_ref, policy.version)
                if saved != approval or published_at > now:
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "已发布的质量政策与审核文书不可替换")
            else:
                connection.execute(
                    "INSERT INTO collection_quality_policy_versions "
                    "(policy_ref,version,manifest,approval_document,published_at) VALUES (?,?,?,?,?)",
                    (
                        str(policy.policy_ref),
                        policy.version,
                        policy.model_dump_json(by_alias=True),
                        document,
                        now.isoformat(),
                    ),
                )
        return policy

    def withdraw(self, request: QualityPolicyWithdrawal) -> QualityPolicyWithdrawalReceipt:
        with connect(self.settings) as connection:
            begin_publication(connection)
            row = _publication(connection, request.policy_ref, request.version)
            if row is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有对应的录音质量政策发布记录")
            approval, published_at = _verified_review(row, request.policy_ref, request.version)
            self._allow_origin(approval.policy.data_origin)
            actor_id = str(request.withdrawn_by)
            if row["withdrawn_at"] is None:
                withdrawn_at = self.clock()
                if withdrawn_at.utcoffset() is None or withdrawn_at < published_at:
                    raise _invalid_review()
                connection.execute(
                    "INSERT INTO collection_quality_policy_withdrawals "
                    "(policy_ref,version,actor_id,reason,withdrawn_at) VALUES (?,?,?,?,?)",
                    (str(request.policy_ref), request.version, actor_id, request.reason, withdrawn_at.isoformat()),
                )
            elif (row["actor_id"], row["reason"]) == (actor_id, request.reason):
                withdrawn_at = datetime.fromisoformat(row["withdrawn_at"])
            else:
                raise ProductError(409, "STATE_TRANSITION_INVALID", "录音质量政策已撤回并保留原撤回记录")
        return QualityPolicyWithdrawalReceipt(**request.model_dump(), withdrawn_at=withdrawn_at)

    def approval_document(self, policy_ref: UUID, version: str) -> bytes:
        with connect(self.settings) as connection:
            row = _publication(connection, policy_ref, version)
            if row is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有对应的录音质量政策发布记录")
            approval, _ = _verified_review(row, policy_ref, version)
            self._allow_origin(approval.policy.data_origin)
            return bytes(row["approval_document"])
