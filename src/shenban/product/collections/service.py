import hashlib
import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.audit_schema import AuditDiff
from shenban.product.collections import repository
from shenban.product.collections.authority import CollectionScope, denied, purpose_for, scope_for
from shenban.product.collections.models import CollectionDirectory, CollectionView, CreateCollection, DiscardCollection
from shenban.product.collections.plans.catalog import CollectionPlanCatalog
from shenban.product.collections.plans.models import PlanKind
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.repository import transaction
from shenban.product.identity.models import ActiveSession


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号能够读取的采集批次。")


def audit(connection: sqlite3.Connection, actor: str, view: CollectionView, action: str, request_id: str) -> None:
    fields = ("kind", "collectionPlanVersionId", "status") if action == "created" else ("status",)
    difference = AuditDiff(fields=fields, revision=view.revision)
    connection.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,child_id,resource_type,resource_id,action,diff,"
        "purpose,request_id,server_time,result) VALUES (?,?,?,'collection',?,?,?,?,?,?, 'success')",
        (
            str(uuid4()),
            actor,
            str(view.child_id),
            str(view.collection_id),
            f"collection.{action}",
            difference.model_dump_json(by_alias=True),
            purpose_for(view.kind),
            request_id,
            view.updated_at.timestamp(),
        ),
    )


def original(
    connection: sqlite3.Connection, scope: CollectionScope, key: UUID, action: str, digest: str, now: datetime
) -> CollectionView | None:
    operation = connection.execute(
        "SELECT action,request_digest,collection_id FROM product_collection_operations "
        "WHERE actor_id=? AND operation_id=?",
        (scope.workspace.activity.actor_id, str(key)),
    ).fetchone()
    if operation is None:
        return None
    if operation[:2] != (action, digest):
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作编号已用于另一项采集批次更新。")
    view = repository.find(connection, scope, now, identifier=UUID(operation[2]))
    if view is None:
        raise missing()
    return view


def remember(
    connection: sqlite3.Connection, scope: CollectionScope, key: UUID, action: str, digest: str, view: CollectionView
) -> None:
    connection.execute(
        "INSERT INTO product_collection_operations(actor_id,operation_id,action,request_digest,collection_id) "
        "VALUES (?,?,?,?,?)",
        (scope.workspace.activity.actor_id, str(key), action, digest, str(view.collection_id)),
    )


class Collections:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.plans = CollectionPlanCatalog(access.settings, access.clock)
        with connect(access.settings) as connection:
            connection.executescript(repository.SCHEMA)

    def directory(self, session: ActiveSession, child: UUID, kind: PlanKind) -> CollectionDirectory:
        with transaction(self.access.settings) as connection:
            now = self.access.clock()
            scope = scope_for(connection, self.access, session, child, now)
            origin = scope.workspace.activity.data_origin
            plans = self.plans.available(session, kind, origin, scope.age_years, connection=connection)
            draft = repository.find(connection, scope, now, draft_kind=kind)
            if draft is not None and all(
                plan.collection_plan_version_id != draft.collection_plan_version_id for plan in plans
            ):
                try:
                    current = self.plans.require(
                        session,
                        draft.collection_plan_version_id,
                        kind,
                        origin,
                        scope.age_years,
                        connection=connection,
                    )
                except ProductError as error:
                    if error.status not in (404, 410):
                        raise
                else:
                    plans += (current,)
            return CollectionDirectory(child_id=child, kind=kind, consent_id=scope.consent(kind), plans=plans)

    def page(
        self, session: ActiveSession, child: UUID, kind: PlanKind | None, token: str | None, limit: int
    ) -> tuple[tuple[CollectionView, ...], str | None]:
        with transaction(self.access.settings) as connection:
            now = self.access.clock()
            scope = scope_for(connection, self.access, session, child, now)
            if kind is not None and scope.consent(kind) is None:
                raise denied()
            boundary = repository.decode_cursor(token, scope, kind)
            loaded = repository.page(connection, scope, kind, boundary, limit + 1, now)
            visible = loaded[:limit]
            continuation = repository.encode_cursor(visible[-1], scope, kind) if len(loaded) > limit else None
            return visible, continuation

    def create(
        self, actor: ActiveSession, child: UUID, body: CreateCollection, key: UUID, request_id: str
    ) -> CollectionView:
        digest = hashlib.sha256(f"{child}/{body.model_dump_json()}".encode()).hexdigest()
        with transaction(self.access.settings, write=True) as connection:
            now = self.access.clock()
            scope = scope_for(connection, self.access, actor, child, now)
            if body.consent_id != scope.consent(body.kind):
                raise denied()
            activity = scope.workspace.activity
            self.plans.require(
                actor,
                body.collection_plan_version_id,
                body.kind,
                activity.data_origin,
                scope.age_years,
                connection=connection,
            )
            replay = original(connection, scope, key, "create", digest, now)
            if replay is not None:
                return replay
            draft = repository.find(connection, scope, now, draft_kind=body.kind)
            if draft is not None:
                if draft.collection_plan_version_id != body.collection_plan_version_id:
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "已有未完成的采集草稿，请继续或确认清除。")
            else:
                identifier = uuid4()
                connection.execute(
                    "INSERT INTO product_collections(collection_id,child_id,family_id,relationship_id,"
                    "relationship_revision,service_consent_id,service_revision,data_origin,kind,"
                    "collection_plan_version_id,consent_id,status,revision,created_at,updated_at,created_by) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,'draft',1,?,?,?)",
                    (
                        str(identifier),
                        *repository.workspace_keys(scope),
                        body.kind,
                        str(body.collection_plan_version_id),
                        str(body.consent_id),
                        now.timestamp(),
                        now.timestamp(),
                        activity.actor_id,
                    ),
                )
                draft = repository.find(connection, scope, now, identifier=identifier)
                if draft is None:
                    raise ProductError(503, "SERVICE_UNAVAILABLE", "采集草稿未能保存。")
                audit(connection, activity.actor_id, draft, "created", request_id)
            remember(connection, scope, key, "create", digest, draft)
            return draft

    def discard(
        self, session: ActiveSession, identifier: UUID, body: DiscardCollection, key: UUID, request_id: str
    ) -> CollectionView:
        digest = hashlib.sha256(f"{identifier}/{body.model_dump_json()}".encode()).hexdigest()
        with transaction(self.access.settings, write=True) as connection:
            now = self.access.clock()
            found = connection.execute(
                "SELECT child_id FROM product_collections WHERE collection_id=?", (str(identifier),)
            ).fetchone()
            if found is None:
                raise missing()
            try:
                scope = scope_for(connection, self.access, session, UUID(found[0]), now)
            except ProductError as error:
                if error.status in (403, 404):
                    raise missing() from None
                raise
            replay = original(connection, scope, key, "discard", digest, now)
            if replay is not None:
                return replay
            current = repository.find(connection, scope, now, identifier=identifier)
            if current is None:
                raise missing()
            if current.status != "draft" or current.revision != body.expected_revision:
                raise ProductError(
                    409, "REVISION_CONFLICT", "采集草稿已变更，请读取当前版本。", current_revision=current.revision
                )
            connection.execute(
                "UPDATE product_collections SET status='discarded',updated_at=?,revision=revision+1 "
                "WHERE collection_id=? AND revision=?",
                (now.timestamp(), str(identifier), current.revision),
            )
            view = current.model_copy(
                update={
                    "status": "discarded",
                    "updated_at": now,
                    "revision": current.revision + 1,
                }
            )
            actor = scope.workspace.activity.actor_id
            remember(connection, scope, key, "discard", digest, view)
            audit(connection, actor, view, "discarded", request_id)
            return view
