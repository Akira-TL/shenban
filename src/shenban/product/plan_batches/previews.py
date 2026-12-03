from datetime import datetime
from sqlite3 import Connection, Row
from uuid import UUID, uuid4

from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.plan_batches import store
from shenban.product.plan_batches.authority import BatchPermissions
from shenban.product.plan_batches.models import BatchPreview, FrozenTarget, PreviewTarget, Selection
from shenban.product.plan_batches.publication import batch_draft, calculate, current_conditions, schedule
from shenban.product.plans.models import PlanVersion
from shenban.product.plans.publication import Publications
from shenban.product.plans.service import Plans


class Previews:
    def __init__(self, plans: Plans, permissions: BatchPermissions) -> None:
        self.plans = plans
        self.permissions = permissions
        self.publications = Publications(plans)

    def freeze(
        self,
        conn: Connection,
        session: ActiveSession,
        org: str,
        group: UUID | None,
        plan: PlanVersion,
        effective: datetime,
        child: UUID,
        item: UUID,
    ) -> FrozenTarget:
        readable = self.permissions.target(conn, session, org, group, child)
        revision, guard = current_conditions(conn, child, effective, readable.timezone)
        try:
            allowed = self.permissions.target(conn, session, org, group, child, write=True)
            draft = batch_draft(plan, child, item, allowed)
            preview = calculate(self.publications, conn, session, draft, allowed, effective, self.plans.clock())
        except ProductError as error:
            return FrozenTarget(
                child_id=child,
                item_id=item,
                expected_revision=revision,
                requested_at=effective,
                guard=guard,
                error_code=error.code,
            )
        return FrozenTarget(
            child_id=child,
            item_id=item,
            expected_revision=revision,
            requested_at=effective,
            guard=guard,
            publication_policy_binding=preview.policy_binding,
            schedule=schedule(preview),
        )

    def read(self, conn: Connection, session: ActiveSession, row: Row) -> BatchPreview:
        org = row["org_id"]
        group = UUID(row["group_id"]) if row["group_id"] else None
        template = PlanVersion.model_validate_json(row["template_json"])
        self.permissions.target(conn, session, org, group, template.child_id)
        entries = store.targets(conn, row["preview_hash"])
        return BatchPreview(
            preview_hash=row["preview_hash"],
            template=template,
            group_id=group,
            effective_at=row["effective_at"],
            expected_revisions={item.child_id: item.expected_revision for item in entries},
            targets=tuple(
                PreviewTarget(
                    child_id=item.child_id,
                    nickname=self.permissions.target(conn, session, org, group, item.child_id).nickname,
                    expected_revision=item.expected_revision,
                    schedule=item.schedule,
                    error_code=item.error_code,
                )
                for item in entries
            ),
        )

    def create(
        self,
        conn: Connection,
        session: ActiveSession,
        org: str,
        command: Selection,
        key: UUID,
        parent: Row | None = None,
    ) -> BatchPreview:
        actor = session.identity.user_id
        batch_id = parent["batch_id"] if parent else None
        batch_revision = parent["revision"] if parent else None
        digest = secret_digest(f"{batch_id}:{batch_revision}:{store.fingerprint(command)}")
        previous = conn.execute(
            "SELECT * FROM product_plan_batch_previews WHERE actor_id=? AND operation_key=?", (actor, str(key))
        ).fetchone()
        if previous is not None:
            if (previous["org_id"], previous["session_id"], previous["request_digest"]) != (
                org,
                session.session_id,
                digest,
            ):
                raise store.reused()
            return self.read(conn, session, previous)

        plan = (
            PlanVersion.model_validate_json(parent["template_json"])
            if parent
            else store.template(conn, command.template_plan_version_id)
        )
        group_id = command.group_id
        self.permissions.target(conn, session, org, group_id, plan.child_id)
        if not plan.tasks:
            raise ProductError(422, "VALIDATION_FAILED", "请选择包含训练任务的计划版本")
        prior = {item.child_id: item.item_id for item in store.targets(conn, parent["preview_hash"])} if parent else {}
        entries = tuple(
            self.freeze(conn, session, org, group_id, plan, command.effective_at, child, prior.get(child) or uuid4())
            for child in command.target_child_ids
        )
        preview_hash = secret_digest(f"{uuid4()}:{digest}:{session.session_id}")
        conn.execute(
            "INSERT INTO product_plan_batch_previews "
            "(preview_hash,actor_id,session_id,org_id,group_id,operation_key,request_digest,template_version_id,"
            "template_json,effective_at,retry_batch_id,batch_revision) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                preview_hash,
                actor,
                session.session_id,
                org,
                str(group_id) if group_id else None,
                str(key),
                digest,
                str(plan.plan_version_id),
                plan.model_dump_json(),
                command.effective_at.isoformat(),
                batch_id,
                batch_revision,
            ),
        )
        conn.executemany(
            "INSERT INTO product_plan_batch_targets(preview_hash,child_id,item_id,frozen_json) VALUES(?,?,?,?)",
            ((preview_hash, str(item.child_id), str(item.item_id), item.model_dump_json()) for item in entries),
        )
        return self.read(conn, session, store.preview(conn, preview_hash, actor, org, session.session_id))
