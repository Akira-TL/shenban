from datetime import datetime
from sqlite3 import Connection, Row
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.organization_groups.store import require_group
from shenban.product.plan_batches import results, store, withdrawal_scope
from shenban.product.plan_batches.authority import BatchPermissions
from shenban.product.plan_batches.execution import Execution
from shenban.product.plan_batches.models import (
    Accepted,
    BatchDetail,
    BatchPreview,
    BatchSummary,
    FrozenTarget,
    PublishBatch,
    RetryBatch,
    RetryPreview,
    Selection,
    WithdrawBatch,
)
from shenban.product.plan_batches.previews import Previews
from shenban.product.plan_batches.schema import SCHEMA
from shenban.product.plans.models import PlanVersion, PublicationReceipt
from shenban.product.plans.service import Plans


class Batches:
    def __init__(self, access: ProductAccess) -> None:
        self.plans = Plans(access)
        self.permissions = BatchPermissions(access)
        self.previews = Previews(self.plans, self.permissions)
        self.execution = Execution(access, self.plans)
        with self.plans.transaction(write=True) as conn:
            conn.executescript(SCHEMA)
            withdrawal_scope.remember_queued(conn)

    def preview(self, session: ActiveSession, org: str, body: Selection, key: UUID) -> BatchPreview:
        with self.plans.transaction(write=True) as conn:
            self.permissions.membership(conn, session, org, write=True)
            return self.previews.create(conn, session, org, body, key)

    def publish(self, session: ActiveSession, org: str, body: PublishBatch, key: UUID, request_id: str) -> Accepted:
        actor = session.identity.user_id
        digest = store.fingerprint(body)
        with self.plans.transaction(write=True) as conn:
            self.permissions.membership(conn, session, org, write=True)
            if (original := store.repeated(conn, actor, org, "publish", key, digest)) is not None:
                return original
            preview = store.preview(conn, body.preview_hash, actor, org, session.session_id)
            source = PlanVersion.model_validate_json(preview["template_json"])
            group_id = UUID(preview["group_id"]) if preview["group_id"] else None
            self.permissions.target(conn, session, org, group_id, source.child_id)
            entries = store.targets(conn, body.preview_hash)
            expected = {item.child_id: item.expected_revision for item in entries}
            if (
                preview["retry_batch_id"] is not None
                or tuple(expected) != body.target_child_ids
                or expected != body.expected_revisions
                or group_id != body.group_id
                or datetime.fromisoformat(preview["effective_at"]) != body.effective_at
                or source.plan_version_id != body.template_plan_version_id
                or store.template(conn, body.template_plan_version_id) != source
                or conn.execute(
                    "SELECT 1 FROM product_plan_batches WHERE preview_hash=?", (body.preview_hash,)
                ).fetchone()
            ):
                raise store.changed()
            now = self.plans.clock()
            batch_id = uuid4()
            conn.execute(
                "INSERT INTO product_plan_batches(batch_id,preview_hash,created_at,revision) VALUES(?,?,?,1)",
                (str(batch_id), body.preview_hash, now.timestamp()),
            )
            return store.save_operation(
                conn,
                batch_id,
                actor,
                "publish",
                key,
                request_id,
                digest,
                body.effective_at,
                None,
                entries,
                now,
                session_id=session.session_id,
            )

    @staticmethod
    def failed(conn: Connection, row: Row, children: tuple[UUID, ...]) -> tuple[FrozenTarget, ...]:
        items: list[FrozenTarget] = []
        for child in children:
            previous = store.last_publication(conn, row["batch_id"], str(child))
            if previous is None or previous["state"] != "failed":
                raise store.invalid_state("只能重试此批次发布失败的儿童")
            items.append(FrozenTarget.model_validate_json(previous["frozen_json"]))
        return tuple(items)

    def retry_preview(
        self, session: ActiveSession, org: str, batch_id: UUID, body: RetryPreview, key: UUID
    ) -> BatchPreview:
        with self.plans.transaction(write=True) as conn:
            self.permissions.membership(conn, session, org, write=True)
            row = store.batch(conn, batch_id, session.identity.user_id, org)
            store.ensure_idle(conn, row, body.expected_revision)
            self.failed(conn, row, body.child_ids)
            selection = Selection(
                template_plan_version_id=row["template_version_id"],
                group_id=row["group_id"],
                target_child_ids=body.child_ids,
                effective_at=body.effective_at,
            )
            return self.previews.create(conn, session, org, selection, key, row)

    def retry(
        self, session: ActiveSession, org: str, batch_id: UUID, body: RetryBatch, key: UUID, request_id: str
    ) -> Accepted:
        actor = session.identity.user_id
        digest = secret_digest(f"{batch_id}:{store.fingerprint(body)}")
        with self.plans.transaction(write=True) as conn:
            self.permissions.membership(conn, session, org, write=True)
            if (original := store.repeated(conn, actor, org, "retry", key, digest)) is not None:
                return original
            row = store.batch(conn, batch_id, actor, org)
            store.ensure_idle(conn, row, body.expected_revision)
            items = self.failed(conn, row, body.child_ids)
            if body.preview_hash is not None:
                preview = store.preview(conn, body.preview_hash, actor, org, session.session_id)
                items = store.targets(conn, body.preview_hash)
                if (
                    preview["retry_batch_id"] != str(batch_id)
                    or preview["batch_revision"] != row["revision"]
                    or tuple(item.child_id for item in items) != body.child_ids
                ):
                    raise store.changed()
            instants = {item.requested_at for item in items}
            if len(instants) != 1:
                raise store.changed()
            store.revision(conn, batch_id)
            return store.save_operation(
                conn,
                batch_id,
                actor,
                "retry",
                key,
                request_id,
                digest,
                instants.pop(),
                None,
                items,
                self.plans.clock(),
                session_id=session.session_id,
            )

    def withdraw(
        self, session: ActiveSession, org: str, batch_id: UUID, body: WithdrawBatch, key: UUID, request_id: str
    ) -> Accepted:
        actor = session.identity.user_id
        digest = secret_digest(f"{batch_id}:{store.fingerprint(body)}")
        with self.plans.transaction(write=True) as conn:
            self.permissions.membership(conn, session, org, write=True)
            if (original := store.repeated(conn, actor, org, "withdraw", key, digest)) is not None:
                return original
            row = store.batch(conn, batch_id, actor, org)
            store.ensure_idle(conn, row, body.expected_revision)
            items: list[FrozenTarget] = []
            for child in body.child_ids:
                published = store.last_publication(conn, str(batch_id), str(child))
                if published is None or published["publication_json"] is None:
                    raise store.invalid_state("只能撤回此批次实际发布的儿童计划版本")
                prior = store.last_withdrawal(conn, str(batch_id), str(child))
                if prior is not None and prior["withdrawal_id"] is not None:
                    receipt = results.withdrawal_receipt(conn, prior)
                    if receipt is None or receipt.status != "failed":
                        raise store.invalid_state("选定版本正在撤回或已经撤回")
                publication = PublicationReceipt.model_validate_json(published["publication_json"])
                plan = store.template(conn, publication.plan_version_id)
                item = FrozenTarget.model_validate_json(published["frozen_json"])
                items.append(item.model_copy(update={"expected_revision": plan.revision}))
            now = self.plans.clock()
            store.revision(conn, batch_id)
            return store.save_operation(
                conn,
                batch_id,
                actor,
                "withdraw",
                key,
                request_id,
                digest,
                body.effective_at or now,
                body.reason,
                tuple(items),
                now,
                session_id=session.session_id,
            )

    def resume(self, session: ActiveSession, org: str, batch_id: UUID, operation_id: UUID) -> Accepted:
        with self.plans.transaction(write=True) as conn:
            member = self.permissions.membership(conn, session, org, write=True)
            actor = session.identity.user_id
            batch = store.batch(conn, batch_id, actor, org)
            if batch["group_id"] is not None:
                require_group(conn, member, UUID(batch["group_id"]))
            store.operation(conn, operation_id, batch_id, actor)
            store.resume_dispatch(conn, operation_id, session.session_id, self.plans.clock().timestamp())
            return Accepted(batch_id=batch_id, batch_operation_id=operation_id)

    def read(self, session: ActiveSession, org: str, batch_id: UUID) -> BatchDetail:
        with self.plans.transaction() as conn:
            self.permissions.membership(conn, session, org)
            return results.detail(
                conn,
                session,
                store.batch(conn, batch_id, session.identity.user_id, org),
                self.permissions,
                self.plans.clock(),
            )

    def history(
        self, session: ActiveSession, org: str, group_id: UUID | None, cursor: UUID | None, limit: int
    ) -> tuple[tuple[BatchSummary, ...], str | None]:
        with self.plans.transaction() as conn:
            member = self.permissions.membership(conn, session, org)
            if group_id is not None:
                require_group(conn, member, group_id)
            actor = session.identity.user_id
            group = str(group_id) if group_id else None
            condition = " WHERE p.actor_id=? AND p.org_id=? AND (? IS NULL OR p.group_id=?)"
            scope = (actor, org, group, group)
            position = None
            if cursor is not None:
                marker = conn.execute(
                    "SELECT b.rowid FROM product_plan_batches b JOIN product_plan_batch_previews p USING(preview_hash)"
                    + condition
                    + " AND b.batch_id=?",
                    (*scope, str(cursor)),
                ).fetchone()
                if marker is None:
                    raise ProductError(422, "VALIDATION_FAILED", "分页位置与当前选定范围不一致")
                position = marker[0]
            rows = conn.execute(
                store.BATCHES + condition + " AND (? IS NULL OR b.rowid<?) ORDER BY b.rowid DESC LIMIT ?",
                (*scope, position, position, limit + 1),
            ).fetchall()
            return tuple(store.summary(row) for row in rows[:limit]), rows[limit - 1]["batch_id"] if len(
                rows
            ) > limit else None
