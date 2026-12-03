from datetime import UTC, datetime
from sqlite3 import Connection, Row
from uuid import UUID, uuid5

from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.plan_batches import store
from shenban.product.plan_batches.authority import BatchPermissions
from shenban.product.plan_batches.models import Attempt, AttemptState, BatchDetail, BatchState, Operation
from shenban.product.plan_withdrawals.models import WithdrawalResult
from shenban.product.plan_withdrawals.store import result, withdrawal
from shenban.product.plans.models import PlanVersion, PublicationReceipt


def withdrawal_receipt(conn: Connection, row: Row) -> WithdrawalResult | None:
    if row["withdrawal_id"] is None:
        return None
    try:
        found = withdrawal(conn, UUID(row["withdrawal_id"]))
    except ProductError as error:
        if error.status == 404:
            return None
        raise
    child_id = row["child_id"]
    operation_key = uuid5(UUID(row["operation_id"]), child_id)
    if (found["child_id"], found["operation_id"]) != (child_id, str(operation_key)):
        return None
    published = conn.execute(
        "SELECT a.publication_json FROM product_plan_batch_attempts a "
        "JOIN product_plan_batch_operations o USING(operation_id) "
        "WHERE o.batch_id=? AND o.actor_id=? AND a.child_id=? AND a.item_id=? "
        "AND o.sequence<? AND o.kind IN ('publish','retry') AND a.state='published' "
        "ORDER BY o.sequence DESC LIMIT 1",
        (row["batch_id"], found["actor_id"], child_id, row["item_id"], row["sequence"]),
    ).fetchone()
    if published is None or published[0] is None:
        return None
    try:
        version = PublicationReceipt.model_validate_json(published[0]).plan_version_id
        receipt = result(found)
    except ValueError:
        return None
    return receipt if receipt.plan_version_id == version else None


def attempt(conn: Connection, row: Row, nickname: str | None) -> Attempt:
    state: AttemptState
    removal = None
    publication = None
    error = row["error_code"]
    if row["state"] == "withdrawal_requested":
        removal = withdrawal_receipt(conn, row)
        if removal is None:
            state = "withdrawal_unknown"
        elif removal.status == "succeeded":
            state = "withdrawn"
        elif removal.status == "failed":
            state = "withdrawal_failed"
            error = removal.failure_code
        else:
            state = "withdrawing"
    else:
        state = row["state"]
        if row["kind"] == "withdraw" and state == "failed":
            state = "withdrawal_failed"
    if row["publication_json"] is not None:
        publication = PublicationReceipt.model_validate_json(row["publication_json"])
    failure_event_id = None
    if nickname is not None and state in ("failed", "withdrawal_failed"):
        failure_event_id = store.recorded_failure_event(conn, row, error)
    receipt = removal or publication
    return Attempt(
        item_id=row["item_id"],
        child_id=row["child_id"] if nickname is not None else None,
        nickname=nickname,
        status=state,
        error_code=error,
        failure_event_id=failure_event_id,
        plan_version_id=receipt.plan_version_id if nickname is not None and receipt else None,
        publication=publication if nickname is not None else None,
        withdrawal=removal if nickname is not None else None,
    )


def batch_state(entries: tuple[Attempt, ...]) -> BatchState:
    states = {item.status for item in entries}
    if states & {"pending", "withdrawing"}:
        return "processing"
    if "withdrawal_unknown" in states:
        return "unknown"
    return "completed_with_errors" if states & {"failed", "withdrawal_failed"} else "completed"


def detail(
    conn: Connection, session: ActiveSession, row: Row, permissions: BatchPermissions, now: datetime
) -> BatchDetail:
    org = row["org_id"]
    group = UUID(row["group_id"]) if row["group_id"] else None
    source = PlanVersion.model_validate_json(row["template_json"])
    template: PlanVersion | None = source
    try:
        permissions.target(conn, session, org, group, source.child_id)
    except ProductError as error:
        if error.status not in (403, 404):
            raise
        template = None

    nicknames: dict[str, str | None] = {}
    by_operation: dict[str, list[Attempt]] = {}
    latest: dict[str, Attempt] = {}
    newest_publication: dict[str, PublicationReceipt] = {}
    for item in conn.execute(store.ATTEMPTS + store.LATEST, (row["batch_id"],)):
        child = item["child_id"]
        if child not in nicknames:
            try:
                nicknames[child] = permissions.target(conn, session, org, group, UUID(child)).nickname
            except ProductError as error:
                if error.status not in (403, 404):
                    raise
                nicknames[child] = None
        record = attempt(conn, item, nicknames[child])
        by_operation.setdefault(item["operation_id"], []).append(record)
        latest.setdefault(child, record)
        if record.publication is not None:
            newest_publication.setdefault(child, record.publication)
    operations: list[Operation] = []
    for item in conn.execute(
        "SELECT * FROM product_plan_batch_operations WHERE batch_id=? ORDER BY sequence DESC",
        (row["batch_id"],),
    ):
        identifier = item["operation_id"]
        entries = tuple(by_operation.get(identifier, []))
        pending = any(entry.status == "pending" for entry in entries)
        scheduled = pending and store.dispatch_scheduled(conn, identifier, now.timestamp())
        operations.append(
            Operation(
                batch_operation_id=identifier,
                kind=item["kind"],
                created_at=datetime.fromtimestamp(item["created_at"], UTC),
                pending=pending,
                dispatch_state="scheduled" if scheduled else "requires_resume" if pending else "settled",
                results=entries,
            )
        )
    items: list[Attempt] = []
    for child, value in latest.items():
        publication = newest_publication.get(child)
        items.append(
            value.model_copy(
                update={
                    "publication": publication,
                    "plan_version_id": value.plan_version_id or (publication.plan_version_id if publication else None),
                }
            )
        )
    visible = tuple(items)
    return BatchDetail(
        **store.summary(row).model_dump(),
        template_snapshot=template,
        target_child_ids=tuple(item.child_id for item in visible if item.child_id is not None),
        status=batch_state(visible),
        results=visible,
        operations=tuple(operations),
    )
