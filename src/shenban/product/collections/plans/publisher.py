import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from shenban.product.collections.plans.models import (
    CollectionPlanApproval,
    CollectionPlanManifest,
    CollectionPlanVersion,
    PlanWithdrawal,
    PlanWithdrawalReceipt,
)
from shenban.product.collections.plans.schema import initialize
from shenban.product.collections.plans.sources import resolve_items
from shenban.product.contents.importer import EVIDENCE_LIMIT, MANIFEST_LIMIT
from shenban.product.contents.storage import object_root, read_file
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin


def _conflict(message: str) -> ProductError:
    return ProductError(409, "STATE_TRANSITION_INVALID", message)


def _missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有对应的采集计划发布记录")


class LocalCollectionPlanPublisher:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings = settings
        self.clock = clock
        self.root = object_root(settings)
        initialize(settings)

    def _check_origin(self, origin: DataOrigin) -> None:
        if origin == "synthetic" and not self.settings.allow_synthetic_data:
            raise ProductError(403, "GRANT_DENIED", "当前资料库未开启合成采集计划")

    def publish(self, plan_path: Path, approval_path: Path) -> CollectionPlanVersion:
        plan = CollectionPlanManifest.model_validate_json(read_file(plan_path, MANIFEST_LIMIT))
        self._check_origin(plan.data_origin)
        document = read_file(approval_path, EVIDENCE_LIMIT)
        approval = CollectionPlanApproval.model_validate_json(document)
        if approval.plan != plan:
            raise _conflict("审核文书中的计划快照须与本次发布清单一致")

        with connect(self.settings) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN IMMEDIATE")
            now = self.clock()
            if approval.reviewed_at > now:
                raise ValueError("采集计划必须已经完成审核")
            if approval.expires_at is not None and approval.expires_at <= now:
                raise ProductError(410, "RESOURCE_EXPIRED", "采集计划审核已到期")
            existing = connection.execute(
                "SELECT p.manifest,p.approval_document,p.published_at,w.version_id AS withdrawn "
                "FROM collection_plan_versions p LEFT JOIN collection_plan_withdrawals w USING(version_id) "
                "WHERE p.version_id=?",
                (str(plan.collection_plan_version_id),),
            ).fetchone()
            if existing is not None:
                if existing["withdrawn"] is not None:
                    raise _conflict("已下架版本的历史记录保留，重新发布须使用新版本")
                if (
                    CollectionPlanManifest.model_validate_json(existing["manifest"]) != plan
                    or CollectionPlanApproval.model_validate_json(existing["approval_document"]) != approval
                ):
                    raise _conflict("已发布版本的清单与审核文书不可替换")
                published_at = datetime.fromtimestamp(existing["published_at"], UTC)
                if not approval.reviewed_at <= published_at <= now:
                    raise _conflict("无法核对已有版本的发布时间")
            else:
                self._check_new_version(connection, plan)
                published_at = now
            items = resolve_items(connection, self.root, plan, now)
            result = approval.published_version(items, published_at)
            if existing is None:
                connection.execute(
                    "INSERT INTO collection_plan_versions "
                    "(version_id,plan_id,version,kind,origin,published_at,manifest,approval_document) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (
                        str(plan.collection_plan_version_id),
                        str(plan.collection_plan_id),
                        plan.version,
                        plan.kind,
                        plan.data_origin,
                        published_at.timestamp(),
                        plan.model_dump_json(by_alias=True),
                        document,
                    ),
                )
            return result

    def _check_new_version(self, connection: sqlite3.Connection, plan: CollectionPlanManifest) -> None:
        head = connection.execute(
            "SELECT kind,origin,version FROM collection_plan_versions WHERE plan_id=? ORDER BY version DESC LIMIT 1",
            (str(plan.collection_plan_id),),
        ).fetchone()
        if head is None:
            return
        if (head["kind"], head["origin"]) != (plan.kind, plan.data_origin):
            raise _conflict("同一计划的各版本需保持采集用途与资料来源一致")
        if plan.version <= head["version"]:
            raise _conflict("新计划版本号须高于该计划已发布的版本号")

    def withdraw(self, request: PlanWithdrawal) -> PlanWithdrawalReceipt:
        identifier, actor = str(request.collection_plan_version_id), str(request.withdrawn_by)
        with connect(self.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT p.origin,w.actor_id,w.reason,w.occurred_at FROM collection_plan_versions p "
                "LEFT JOIN collection_plan_withdrawals w USING(version_id) WHERE p.version_id=?",
                (identifier,),
            ).fetchone()
            if row is None:
                raise _missing()
            origin, previous_actor, previous_reason, previous_time = row
            self._check_origin(origin)
            if previous_time is None:
                withdrawn_at = self.clock()
                connection.execute(
                    "INSERT INTO collection_plan_withdrawals (version_id,actor_id,reason,occurred_at) VALUES (?,?,?,?)",
                    (identifier, actor, request.reason, withdrawn_at.timestamp()),
                )
            else:
                if (previous_actor, previous_reason) != (actor, request.reason):
                    raise _conflict("已保存的下架记录不可替换")
                withdrawn_at = datetime.fromtimestamp(previous_time, UTC)
            return PlanWithdrawalReceipt(**request.model_dump(), withdrawn_at=withdrawn_at)

    def approval_document(self, plan_version_id: UUID) -> bytes:
        with connect(self.settings) as connection:
            row = connection.execute(
                "SELECT origin,approval_document FROM collection_plan_versions WHERE version_id=?",
                (str(plan_version_id),),
            ).fetchone()
        if row is None:
            raise _missing()
        origin, document = row
        self._check_origin(origin)
        return bytes(document)
