import hashlib
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.collaboration_tasks import store
from shenban.product.collaboration_tasks.authority import TASK_READ, TASK_WRITE, CollaborationAuthority, Scope, missing
from shenban.product.collaboration_tasks.models import (
    Assignee,
    Change,
    ChildChoice,
    Collaboration,
    CollaborationContext,
    CollaborationUpdate,
    CreateCollaboration,
    CursorKind,
    HistoryState,
    Listing,
    ListPosition,
    OwnerStatus,
    UpdateCollaboration,
)
from shenban.product.database import connect
from shenban.product.errors import FieldError, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.notifications.store import transaction as recovered_transaction
from shenban.product.recovery.ledger import RecoveryError


@dataclass(frozen=True)
class Page[T]:
    items: tuple[T, ...]
    next_cursor: str | None


def field_error(field: str, message: str) -> ProductError:
    return ProductError(
        422, "VALIDATION_FAILED", message, (FieldError(field=field, code="INVALID_FIELD", message=message),)
    )


def unavailable() -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", "协同事项暂时无法核对，请稍后重试。", retryable=True)


@contextmanager
def transaction(access: ProductAccess, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    try:
        with recovered_transaction(access.settings, write=write) as connection:
            yield connection
    except (sqlite3.Error, OSError, RecoveryError, ValueError):
        raise unavailable() from None


def project_page[T](
    rows: sqlite3.Cursor,
    scope: Scope,
    listing: Listing,
    kind: CursorKind,
    limit: int,
    column: str,
    project: Callable[[sqlite3.Row], T | None],
) -> Page[T]:
    data: list[T] = []
    continuation = None
    for row in rows:
        value = project(row)
        if value is None:
            continue
        if len(data) == limit:
            return Page(tuple(data), continuation)
        data.append(value)
        if len(data) == limit:
            continuation = store.encode_cursor(
                ListPosition(
                    actor_id=UUID(scope.identity.user_id),
                    org_id=UUID(scope.org_id),
                    listing=listing,
                    kind=kind,
                    created_at=row["created_at"],
                    identifier=UUID(row[column]),
                )
            )
    return Page(tuple(data), None)


class CollaborationTasks:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.authority = CollaborationAuthority(access)
        with connect(access.settings) as connection:
            connection.executescript(store.SCHEMA)

    def context(
        self,
        session: ActiveSession,
        organization: UUID | None,
        group: UUID | None,
        child_id: UUID | None,
    ) -> CollaborationContext:
        with transaction(self.access) as connection:
            scope = self.authority.scope(connection, session, organization, group)
            child = self.authority.require_child(connection, scope, child_id) if child_id is not None else None
            return CollaborationContext(
                org_id=UUID(scope.org_id),
                name=scope.organization_name,
                timezone=scope.timezone,
                today=scope.today,
                can_write=scope.can_write,
                child=child,
            )

    def children(
        self,
        session: ActiveSession,
        organization: UUID | None,
        listing: Listing,
        limit: int,
        cursor: str | None,
    ) -> Page[ChildChoice]:
        with transaction(self.access) as connection:
            scope = self.authority.scope(connection, session, organization, listing.group_id)
            position = store.decode_cursor(cursor, scope, listing, "children")
            rows = connection.execute(
                store.USABLE_CHILDREN + " AND (instr(lower(c.nickname),lower(?))>0 OR instr(c.child_id,lower(?))>0)"
                " AND (? IS NULL OR (c.created_at,c.child_id)<(?,?)) ORDER BY c.created_at DESC,c.child_id DESC",
                (
                    scope.origin,
                    scope.org_id,
                    scope.identity.user_id,
                    listing.query,
                    listing.query,
                    position.created_at if position else None,
                    position.created_at if position else None,
                    str(position.identifier) if position else None,
                ),
            )
            return project_page(
                rows,
                scope,
                listing,
                "children",
                limit,
                "child_id",
                lambda row: self.authority.child(connection, scope, UUID(row["child_id"])),
            )

    def assignees(
        self,
        session: ActiveSession,
        organization: UUID | None,
        listing: Listing,
        limit: int,
        cursor: str | None,
        *,
        owner_id: UUID | None = None,
    ) -> Page[Assignee]:
        child = listing.child_id
        if child is None:
            raise field_error("childId", "请先选择事项关联的儿童。")
        with transaction(self.access) as connection:
            scope = self.authority.scope(connection, session, organization, listing.group_id, write=True)
            self.authority.require_child(connection, scope, child)
            if owner_id is not None:
                if cursor is not None:
                    raise field_error("cursor", "核对指定负责人时请重新发起查询。")
                person = self.authority.assignee(connection, scope, child, owner_id)
                return Page((person,) if person is not None else (), None)
            position = store.decode_cursor(cursor, scope, listing, "assignees")
            rows = connection.execute(
                "SELECT m.user_id,m.created_at FROM product_memberships m JOIN identity_users u USING(user_id) "
                "WHERE m.org_id=? AND m.role IN ('collaborator','teacher','therapist') "
                "AND m.status='active' AND m.expires_at>? AND u.status='active' "
                "AND EXISTS (SELECT 1 FROM json_each(m.actions_json) WHERE value=?) "
                "AND EXISTS (SELECT 1 FROM json_each(m.actions_json) WHERE value=?) "
                "AND instr(lower(u.display_name),lower(?))>0 "
                "AND (? IS NULL OR (m.created_at,m.user_id)<(?,?)) ORDER BY m.created_at DESC,m.user_id DESC",
                (
                    scope.org_id,
                    self.access.clock().timestamp(),
                    TASK_READ,
                    TASK_WRITE,
                    listing.query,
                    position.created_at if position else None,
                    position.created_at if position else None,
                    str(position.identifier) if position else None,
                ),
            )
            return project_page(
                rows,
                scope,
                listing,
                "assignees",
                limit,
                "user_id",
                lambda row: self.authority.assignee(connection, scope, child, UUID(row["user_id"])),
            )

    def owner_status(self, connection: sqlite3.Connection, scope: Scope, child: UUID, owner: UUID) -> OwnerStatus:
        try:
            person = self.authority.assignee(connection, scope, child, owner)
        except ProductError as error:
            if error.status != 503:
                raise
            return "unknown"
        return "eligible" if person is not None else "unavailable"

    def view(
        self,
        connection: sqlite3.Connection,
        scope: Scope,
        record: sqlite3.Row,
        child: ChildChoice,
        owner_status: OwnerStatus | None = None,
    ) -> Collaboration:
        state = store.state(record)
        return Collaboration(
            collaboration_id=record["collaboration_id"],
            org_id=record["org_id"],
            child_id=child.child_id,
            child_name=child.nickname,
            title=record["title"],
            note=record["note"],
            owner_id=state.owner_id,
            owner_name=state.owner_name,
            owner_status=owner_status or self.owner_status(connection, scope, child.child_id, state.owner_id),
            deadline=state.deadline,
            status=state.status,
            result=state.result,
            overdue=state.status != "closed" and state.deadline < scope.today,
            revision=record["revision"],
            created_at=store.instant(record["created_at"]),
            updated_at=store.instant(record["updated_at"]),
            created_by=record["created_by"],
        )

    def list(
        self,
        session: ActiveSession,
        organization: UUID | None,
        listing: Listing,
        limit: int,
        cursor: str | None,
    ) -> Page[Collaboration]:
        with transaction(self.access) as connection:
            scope = self.authority.scope(connection, session, organization, listing.group_id)
            subjects: dict[UUID, ChildChoice | None] = {}
            owners: dict[tuple[UUID, UUID], OwnerStatus] = {}
            if listing.child_id is not None:
                subjects[listing.child_id] = self.authority.require_child(connection, scope, listing.child_id)
            position = store.decode_cursor(cursor, scope, listing, "tasks")
            child_filter = str(listing.child_id) if listing.child_id is not None else None
            rows = connection.execute(
                "SELECT * FROM product_collaborations WHERE org_id=? AND (? IS NULL OR child_id=?) "
                "AND (? IS NULL OR status=?) "
                "AND (instr(lower(title),lower(?))>0 OR instr(lower(owner_name),lower(?))>0) "
                "AND (? IS NULL OR (created_at,collaboration_id)<(?,?)) ORDER BY created_at DESC,collaboration_id DESC",
                (
                    scope.org_id,
                    child_filter,
                    child_filter,
                    listing.status,
                    listing.status,
                    listing.query,
                    listing.query,
                    position.created_at if position else None,
                    position.created_at if position else None,
                    str(position.identifier) if position else None,
                ),
            )

            def permitted(row: sqlite3.Row) -> Collaboration | None:
                child_id = UUID(row["child_id"])
                if child_id not in subjects:
                    subjects[child_id] = self.authority.child(connection, scope, child_id)
                child = subjects[child_id]
                if child is None:
                    return None
                owner_id = UUID(row["owner_id"])
                key = (child_id, owner_id)
                if key not in owners:
                    owners[key] = self.owner_status(connection, scope, child_id, owner_id)
                return self.view(connection, scope, row, child, owners[key])

            return project_page(rows, scope, listing, "tasks", limit, "collaboration_id", permitted)

    def owned(self, connection: sqlite3.Connection, scope: Scope, identifier: UUID) -> tuple[sqlite3.Row, ChildChoice]:
        record = store.row(connection, scope.org_id, identifier)
        if record is None:
            raise missing()
        child = self.authority.require_child(connection, scope, UUID(record["child_id"]))
        return record, child

    def detail(
        self,
        session: ActiveSession,
        organization: UUID | None,
        group: UUID | None,
        identifier: UUID,
    ) -> Collaboration:
        with transaction(self.access) as connection:
            scope = self.authority.scope(connection, session, organization, group)
            record, child = self.owned(connection, scope, identifier)
            return self.view(connection, scope, record, child)

    def history(
        self,
        session: ActiveSession,
        organization: UUID | None,
        group: UUID | None,
        identifier: UUID,
        limit: int,
        before: int | None,
    ) -> Page[Change]:
        with transaction(self.access) as connection:
            scope = self.authority.scope(connection, session, organization, group)
            self.owned(connection, scope, identifier)
            rows = connection.execute(
                "SELECT snapshot_json FROM product_collaboration_history WHERE collaboration_id=? "
                "AND (? IS NULL OR revision<?) ORDER BY revision DESC LIMIT ?",
                (str(identifier), before, before, limit + 1),
            ).fetchall()
            values = tuple(Change.model_validate_json(row[0]) for row in rows[:limit])
            return Page(values, str(values[-1].revision) if len(rows) > limit and values else None)

    def require_assignee(self, connection: sqlite3.Connection, scope: Scope, child: UUID, owner: UUID) -> Assignee:
        chosen = self.authority.assignee(connection, scope, child, owner)
        if chosen is None:
            raise ProductError(
                409,
                "COLLABORATION_OWNER_UNAVAILABLE",
                "该负责人当前无权处理这名儿童的事项，请重新选择。",
                (FieldError(field="ownerId", code="OWNER_UNAVAILABLE", message="请选择当前可分配的成员。"),),
            )
        return chosen

    def operation(
        self,
        session: ActiveSession,
        organization: UUID | None,
        group: UUID | None,
        key: UUID,
    ) -> CollaborationUpdate:
        with transaction(self.access) as connection:
            scope = self.authority.scope(connection, session, organization, group)
            receipt = store.operation_receipt(connection, scope, key)
            if receipt is None:
                raise missing()
            stored = receipt.collaboration
            _, child = self.owned(connection, scope, stored.collaboration_id)
            if child.child_id != stored.child_id:
                raise missing()
            owner_status = self.owner_status(connection, scope, child.child_id, stored.owner_id)
            return receipt.model_copy(
                update={"collaboration": stored.model_copy(update={"owner_status": owner_status})}
            )

    def previous_operation(
        self,
        connection: sqlite3.Connection,
        scope: Scope,
        key: UUID,
        digest: str,
    ) -> CollaborationUpdate | None:
        previous = store.replay(connection, scope, key, digest)
        if previous is None:
            return None
        stored = previous.collaboration
        _, child = self.owned(connection, scope, stored.collaboration_id)
        return previous.model_copy(
            update={
                "collaboration": stored.model_copy(
                    update={
                        "child_name": child.nickname,
                        "owner_status": self.owner_status(connection, scope, child.child_id, stored.owner_id),
                        "overdue": stored.status != "closed" and stored.deadline < scope.today,
                    }
                )
            }
        )

    def create(
        self,
        session: ActiveSession,
        body: CreateCollaboration,
        group: UUID | None,
        key: UUID,
        request_id: str,
    ) -> Collaboration:
        digest = hashlib.sha256(f"create/{body.model_dump_json()}".encode()).hexdigest()
        with transaction(self.access, write=True) as connection:
            scope = self.authority.scope(connection, session, body.org_id, group, write=True)
            child = self.authority.require_child(connection, scope, body.child_id)
            previous = self.previous_operation(connection, scope, key, digest)
            if previous is not None:
                return previous.collaboration
            if body.deadline < scope.today:
                raise field_error("deadline", "新事项截止日期不能早于机构当地今天。")
            person = self.require_assignee(connection, scope, body.child_id, body.owner_id)
            now, identifier = self.access.clock(), uuid4()
            record = connection.execute(
                "INSERT INTO product_collaborations (collaboration_id,org_id,child_id,title,note,owner_id,owner_name,"
                "deadline,status,result,revision,created_by,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,'open',NULL,1,?,?,?) RETURNING *",
                (
                    str(identifier),
                    scope.org_id,
                    str(body.child_id),
                    body.title,
                    body.note or None,
                    str(body.owner_id),
                    person.display_name,
                    body.deadline.isoformat(),
                    scope.identity.user_id,
                    now.timestamp(),
                    now.timestamp(),
                ),
            ).fetchone()
            if record is None:
                raise unavailable()
            entry = Change(
                revision=1,
                actor_id=UUID(scope.identity.user_id),
                actor_name=scope.identity.display_name,
                occurred_at=now,
                before=None,
                after=store.state(record),
                change_reason=None,
            )
            store.record_change(
                connection,
                scope,
                identifier,
                child.child_id,
                entry,
                ("childId", "title", "ownerId", "deadline", "note", "status"),
                "collaboration.created",
                request_id,
                assigned=True,
            )
            value = self.view(connection, scope, record, child, "eligible")
            store.remember(connection, scope, key, digest, CollaborationUpdate(collaboration=value, history=(entry,)))
            return value

    def update(
        self,
        session: ActiveSession,
        organization: UUID | None,
        group: UUID | None,
        identifier: UUID,
        body: UpdateCollaboration,
        key: UUID,
        request_id: str,
    ) -> CollaborationUpdate:
        digest = hashlib.sha256(f"update/{identifier}/{body.model_dump_json(exclude_unset=True)}".encode()).hexdigest()
        with transaction(self.access, write=True) as connection:
            scope = self.authority.scope(connection, session, organization, group, write=True)
            record, child = self.owned(connection, scope, identifier)
            previous = self.previous_operation(connection, scope, key, digest)
            if previous is not None:
                return previous
            revision: int = record["revision"]
            if body.expected_revision != revision:
                raise ProductError(
                    409, "REVISION_CONFLICT", "事项已被更新，请核对当前版本。", current_revision=revision
                )
            before = store.state(record)
            status, deadline = body.status or before.status, body.deadline or before.deadline
            result = next_result(before, body)
            if deadline != before.deadline and deadline < scope.today and not body.change_reason:
                raise field_error("changeReason", "改为过去的截止日期时，请填写变更原因。")
            owner = body.owner_id or before.owner_id
            person = self.require_assignee(connection, scope, child.child_id, owner)
            after = HistoryState(
                owner_id=owner,
                owner_name=person.display_name if owner != before.owner_id else before.owner_name,
                deadline=deadline,
                status=status,
                result=result,
            )
            changed = tuple(
                label
                for label, old, new in (
                    ("ownerId", before.owner_id, after.owner_id),
                    ("deadline", before.deadline, after.deadline),
                    ("status", before.status, after.status),
                    ("result", before.result, after.result),
                )
                if old != new
            )
            if not changed:
                outcome = CollaborationUpdate(
                    collaboration=self.view(connection, scope, record, child, "eligible"), history=()
                )
            else:
                outcome = self.save_change(
                    connection, scope, identifier, child, record, before, after, body, changed, request_id
                )
            store.remember(connection, scope, key, digest, outcome)
            return outcome

    def save_change(
        self,
        connection: sqlite3.Connection,
        scope: Scope,
        identifier: UUID,
        child: ChildChoice,
        record: sqlite3.Row,
        before: HistoryState,
        after: HistoryState,
        body: UpdateCollaboration,
        fields: tuple[str, ...],
        request_id: str,
    ) -> CollaborationUpdate:
        now = self.access.clock()
        updated = connection.execute(
            "UPDATE product_collaborations SET owner_id=?,owner_name=?,deadline=?,status=?,result=?,"
            "revision=revision+1,updated_at=? WHERE org_id=? AND collaboration_id=? AND revision=? RETURNING *",
            (
                str(after.owner_id),
                after.owner_name,
                after.deadline.isoformat(),
                after.status,
                after.result,
                now.timestamp(),
                scope.org_id,
                str(identifier),
                record["revision"],
            ),
        ).fetchone()
        if updated is None:
            raise ProductError(409, "REVISION_CONFLICT", "事项已被更新，请核对当前版本。")
        entry = Change(
            revision=updated["revision"],
            actor_id=UUID(scope.identity.user_id),
            actor_name=scope.identity.display_name,
            occurred_at=now,
            before=before,
            after=after,
            change_reason=body.change_reason or None,
        )
        reassigned = before.owner_id != after.owner_id
        action = "collaboration.assigned" if reassigned else "collaboration.updated"
        if before.status != after.status:
            action = {
                "open": "collaboration.reopened",
                "in_progress": "collaboration.started",
                "closed": "collaboration.closed",
            }[after.status]
        store.record_change(
            connection, scope, identifier, child.child_id, entry, fields, action, request_id, assigned=reassigned
        )
        return CollaborationUpdate(
            collaboration=self.view(connection, scope, updated, child, "eligible"), history=(entry,)
        )


def next_result(before: HistoryState, body: UpdateCollaboration) -> str | None:
    status = body.status or before.status
    if before.status == "closed":
        if status != "open":
            raise ProductError(409, "STATE_TRANSITION_INVALID", "已关闭事项须先重开才能修改。")
        if not body.change_reason:
            raise field_error("changeReason", "重开事项时请填写原因。")
        if body.result:
            raise field_error("result", "重开时请将原因填写在变更原因中。")
        return None
    if status == "closed" and not body.result:
        raise field_error("result", "关闭事项时请填写处理结果。")
    if status != before.status and (before.status, status) not in (("open", "in_progress"), ("in_progress", "closed")):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "事项需按待处理、处理中、已关闭的顺序更新。")
    return (body.result or None) if "result" in body.model_fields_set else before.result


def count_open_collaborations(
    connection: sqlite3.Connection,
    access: ProductAccess,
    session: ActiveSession,
    org_id: UUID,
    group_id: UUID | None = None,
) -> int | None:
    if (
        connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='product_collaborations'"
        ).fetchone()
        is None
    ):
        return None
    authority = CollaborationAuthority(access)
    try:
        scope = authority.scope(connection, session, org_id, group_id)
        counts = connection.execute(
            "SELECT child_id,count(*) FROM product_collaborations WHERE org_id=? "
            "AND status IN ('open','in_progress') GROUP BY child_id",
            (scope.org_id,),
        )
        return sum(count for child, count in counts if authority.child(connection, scope, UUID(child)) is not None)
    except ProductError as error:
        if error.status in (403, 404, 503):
            return None
        raise
