import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from shenban.product.assessment_scales.models import (
    ScaleApproval,
    ScaleManifest,
    ScaleSnapshot,
    ScaleWithdrawal,
    ScaleWithdrawalReceipt,
)
from shenban.product.assessment_scales.store import StoredScale, initialize, read_versions
from shenban.product.contents.importer import EVIDENCE_LIMIT, MANIFEST_LIMIT
from shenban.product.contents.storage import read_file
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin


def _conflict(message: str) -> ProductError:
    return ProductError(409, "STATE_TRANSITION_INVALID", message)


class LocalAssessmentScalePublisher:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings = settings
        self.clock = clock
        initialize(settings)

    def _check_origin(self, origin: DataOrigin) -> None:
        if origin == "synthetic" and not self.settings.allow_synthetic_data:
            raise ProductError(403, "GRANT_DENIED", "当前资料库未开启合成评估量表")

    def _stored(self, conn: sqlite3.Connection, version_id: UUID) -> StoredScale:
        versions = read_versions(conn, "WHERE v.version_id=?", (str(version_id),))
        if not versions:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有对应的已批准量表版本")
        stored = versions[0]
        self._check_origin(stored.origin)
        return stored

    def publish(self, scale_path: Path, approval_path: Path) -> ScaleSnapshot:
        scale = ScaleManifest.model_validate_json(read_file(scale_path, MANIFEST_LIMIT))
        self._check_origin(scale.data_origin)
        document = read_file(approval_path, EVIDENCE_LIMIT)
        approval = ScaleApproval.model_validate_json(document)
        if approval.scale != scale:
            raise _conflict("量表清单须与独立审核文书中的完整版本一致")

        snapshot = scale.snapshot
        version_id = str(snapshot.scale_version_id)
        scale_id = str(snapshot.scale_id)
        with connect(self.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            now = self.clock()
            if now.utcoffset() is None or approval.reviewed_at > now:
                raise ValueError("导入时间须带时区且量表须已完成审核")
            if now >= approval.expires_at:
                raise ProductError(410, "RESOURCE_EXPIRED", "量表版本的审核已到期")

            existing = read_versions(
                conn,
                "WHERE v.version_id=? OR (v.scale_id=? AND v.version=?)",
                (version_id, scale_id, snapshot.version),
            )
            if existing:
                if len(existing) != 1 or existing[0].approval() != approval:
                    raise _conflict("已批准版本的量表快照与审核文书不可替换")
                if existing[0].withdrawn_at is not None:
                    raise _conflict("量表版本已撤下，再次发布须使用新版本")
                return snapshot

            conn.execute(
                "INSERT INTO assessment_scale_versions "
                "(version_id,scale_id,version,origin,published_at,approval_document) VALUES (?,?,?,?,?,?)",
                (version_id, scale_id, snapshot.version, scale.data_origin, now.timestamp(), document),
            )
        return snapshot

    def withdraw(self, request: ScaleWithdrawal) -> ScaleWithdrawalReceipt:
        version_id = str(request.scale_version_id)
        actor_id = str(request.withdrawn_by)
        with connect(self.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            stored = self._stored(conn, request.scale_version_id)
            previous = conn.execute(
                "SELECT actor_id,reason,withdrawn_at FROM assessment_scale_withdrawals WHERE version_id=?",
                (version_id,),
            ).fetchone()
            if previous is None:
                withdrawn_at = self.clock()
                if withdrawn_at.utcoffset() is None or withdrawn_at.timestamp() < stored.published_at:
                    raise ValueError("撤下时间须带时区且不得早于版本导入时间")
                conn.execute(
                    "INSERT INTO assessment_scale_withdrawals (version_id,actor_id,reason,withdrawn_at) "
                    "VALUES (?,?,?,?)",
                    (version_id, actor_id, request.reason, withdrawn_at.timestamp()),
                )
            else:
                if (previous[0], previous[1]) != (actor_id, request.reason):
                    raise _conflict("已保存的撤下记录不可替换")
                withdrawn_at = datetime.fromtimestamp(previous[2], UTC)
        return ScaleWithdrawalReceipt(
            scale_version_id=request.scale_version_id,
            withdrawn_by=request.withdrawn_by,
            reason=request.reason,
            withdrawn_at=withdrawn_at,
        )

    def approval_document(self, scale_version_id: UUID) -> bytes:
        with connect(self.settings) as conn:
            stored = self._stored(conn, scale_version_id)
            stored.approval()
            return stored.document
