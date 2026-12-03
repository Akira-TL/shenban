import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from threading import Event
from uuid import UUID, uuid4, uuid5

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.ops_datasets.store import transaction
from shenban.product.ops_training import store
from shenban.product.ops_training.gateway import Scheduler, unavailable
from shenban.product.ops_training.models import Cancel, CancellationReason, SchedulerReceipt

LOG = logging.getLogger(__name__)
POLL_SECONDS = 3
LEASE_SECONDS = 45
MAX_BACKOFF_SECONDS = 120


def request_stop(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    now: datetime,
    reason: CancellationReason,
    operation: UUID,
) -> bool:
    changed = row["status"] != "cancel_requested"
    if changed or row["cancel_operation_id"] is None:
        conn.execute(
            "UPDATE ops_training_runs SET status='cancel_requested',cancel_operation_id=?,"
            "revision=revision+1,updated_at=? WHERE run_id=?",
            (row["cancel_operation_id"] or str(operation), now.timestamp(), row["run_id"]),
        )
    conn.execute(
        "INSERT OR IGNORE INTO ops_training_cancellations(run_id,reason,requested_at,next_attempt_at) VALUES (?,?,?,?)",
        (row["run_id"], reason, now.timestamp(), now.timestamp()),
    )
    return changed


def register_stops(conn: sqlite3.Connection, now: datetime) -> None:
    blocked = conn.execute(
        "SELECT r.* FROM ops_training_runs r WHERE r.status IN ('pending_dispatch','queued','running') AND ("
        + store.BLOCKED_INPUTS
        + ") ORDER BY r.updated_at,r.run_id LIMIT 24",
        (now.timestamp(),),
    ).fetchall()
    for row in blocked:
        request_stop(conn, row, now, "inputs_blocked", uuid5(UUID(row["run_id"]), "training-inputs-blocked"))
    previous = conn.execute(
        "SELECT r.* FROM ops_training_runs r WHERE r.status='cancel_requested' AND NOT EXISTS ("
        "SELECT 1 FROM ops_training_cancellations c WHERE c.run_id=r.run_id) ORDER BY r.updated_at,r.run_id LIMIT 24"
    ).fetchall()
    for row in previous:
        request_stop(conn, row, now, "requested", uuid5(UUID(row["run_id"]), "training-stop-requested"))


@dataclass(frozen=True)
class Claim:
    command: Cancel
    lease_id: str
    revision: int
    failures: int
    awaiting_receipt: bool


class Cancellations:
    def __init__(self, access: ProductAccess, scheduler: Scheduler) -> None:
        self.access, self.scheduler = access, scheduler
        self.wake = Event()

    def claim(self) -> Claim | None:
        with transaction(self.access.settings, write=True) as conn:
            now = self.access.clock()
            register_stops(conn, now)
            if not self.scheduler.configured():
                return None
            row = conn.execute(
                "SELECT r.*,c.failures FROM ops_training_cancellations c JOIN ops_training_runs r USING(run_id) "
                "WHERE r.status='cancel_requested' AND c.next_attempt_at<=? "
                "ORDER BY c.next_attempt_at,c.run_id LIMIT 1",
                (now.timestamp(),),
            ).fetchone()
            if row is None:
                return None
            lease_id = str(uuid4())
            conn.execute(
                "UPDATE ops_training_cancellations SET lease_id=?,next_attempt_at=? WHERE run_id=?",
                (lease_id, now.timestamp() + LEASE_SECONDS, row["run_id"]),
            )
            previous = store.latest(row)
            return Claim(
                Cancel(binding=store.binding(row), operation_id=UUID(row["cancel_operation_id"])),
                lease_id,
                row["revision"],
                row["failures"],
                previous is not None and previous.status == "cancel_requested",
            )

    def receipt(self, claim: Claim) -> SchedulerReceipt:
        command = claim.command
        if claim.awaiting_receipt or claim.failures:
            try:
                observed = self.scheduler.status(command.binding)
            except ProductError:
                observed = None
            if observed is not None:
                if observed.binding != command.binding:
                    raise unavailable()
                if observed.status == "cancel_requested" or observed.status in store.TERMINAL:
                    return observed
        return self.scheduler.cancel(command.binding, command)

    def finish(self, claim: Claim, receipt: SchedulerReceipt | None) -> None:
        run = claim.command.binding.run_id
        with transaction(self.access.settings, write=True) as conn:
            active = conn.execute(
                "SELECT 1 FROM ops_training_cancellations WHERE run_id=? AND lease_id=?",
                (str(run), claim.lease_id),
            ).fetchone()
            if active is None:
                return
            row = store.run_row(conn, run)
            if store.binding(row) != claim.command.binding or row["cancel_operation_id"] != str(
                claim.command.operation_id
            ):
                raise unavailable()
            now = self.access.clock()
            failures = 0
            if row["status"] == "cancel_requested":
                if receipt is None:
                    store.remember_unknown(conn, row, claim.revision)
                    failures = min(claim.failures + 1, 7)
                else:
                    store.apply_receipt(conn, row, receipt, now)
                    row = store.run_row(conn, run)
            delay = min(MAX_BACKOFF_SECONDS, POLL_SECONDS * 2**failures)
            following = now.timestamp() + delay if row["status"] == "cancel_requested" else None
            conn.execute(
                "UPDATE ops_training_cancellations SET lease_id=NULL,next_attempt_at=?,failures=? "
                "WHERE run_id=? AND lease_id=?",
                (following, failures, str(run), claim.lease_id),
            )

    def maintain(self, stop: Event) -> None:
        failing = False
        while not stop.is_set():
            self.wake.clear()
            try:
                claim = self.claim()
                if stop.is_set():
                    return
                if claim is not None:
                    try:
                        self.finish(claim, self.receipt(claim))
                    except ProductError:
                        self.finish(claim, None)
                    failing = False
                    continue
                failing = False
            except (OSError, ProductError, ValueError):
                if not failing:
                    LOG.warning("训练任务的停止队列暂不可用，将继续核对")
                failing = True
            self.wake.wait(POLL_SECONDS)
