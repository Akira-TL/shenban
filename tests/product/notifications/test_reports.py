from datetime import date, timedelta
from sqlite3 import Connection
from time import monotonic, sleep
from uuid import UUID, uuid4

from shenban.product.database import connect
from shenban.product.notifications.models import MarkRead, MarkReadResult, Notification, NotificationPage
from shenban.product.notifications.report_events import enqueue_report_event, report_event_id
from shenban.product.responses import ApiReply
from tests.product.notifications.support import NOTIFICATIONS, NotificationCase, wait_for_state
from tests.product.support import ChildFixture


class ReportNotificationTests(NotificationCase):
    def report_source(self) -> None:
        self.org_id = uuid4()
        with connect(self.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DROP TABLE IF EXISTS product_report_versions")
            conn.execute(
                "CREATE TABLE product_report_versions (report_version_id TEXT PRIMARY KEY,report_id TEXT NOT NULL,"
                "child_id TEXT NOT NULL,org_id TEXT NOT NULL,version INTEGER NOT NULL,status TEXT NOT NULL)"
            )

    def record_report(
        self, conn: Connection, owner: ChildFixture, report_id: UUID, version: int, status: str = "signed"
    ) -> UUID:
        identifier = uuid4()
        conn.execute(
            "INSERT INTO product_report_versions VALUES (?,?,?,?,?,?)",
            (str(identifier), str(report_id), owner.child.child_id, str(self.org_id), version, status),
        )
        return identifier

    def enqueue(self, conn: Connection, owner: ChildFixture, identifier: UUID, version: int) -> UUID:
        return enqueue_report_event(
            conn,
            child_id=UUID(owner.child.child_id),
            report_version_id=identifier,
            version=version,
            request_id="report-notification-test",
            now=self.now,
        )

    def stage(self, owner: ChildFixture, report_id: UUID, version: int) -> tuple[UUID, UUID]:
        with connect(self.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            identifier = self.record_report(conn, owner, report_id, version)
            event = self.enqueue(conn, owner, identifier, version)
        return identifier, event

    def inbox(self, owner: ChildFixture) -> tuple[Notification, ...]:
        reply = owner.client.get(NOTIFICATIONS)
        self.assertEqual(reply.status_code, 200, reply.text)
        return NotificationPage.model_validate_json(reply.content).data

    def wait_for_notice(self, owner: ChildFixture, event_id: UUID) -> Notification:
        deadline = monotonic() + 5
        while True:
            messages = self.inbox(owner)
            for message in messages:
                if message.event_id == event_id:
                    return message
            self.assertLess(monotonic(), deadline, messages)
            sleep(0.05)

    def wait_for_attempts(self, event_id: UUID, attempts: int) -> None:
        deadline = monotonic() + 5
        while True:
            with connect(self.settings) as conn:
                pending = conn.execute(
                    "SELECT attempts FROM product_report_notification_retries WHERE event_id=?", (str(event_id),)
                ).fetchone()
            if pending == (attempts,):
                return
            self.assertLess(monotonic(), deadline, pending)
            sleep(0.05)

    def mark(self, owner: ChildFixture, command: MarkRead) -> int:
        reply = owner.client.patch(
            NOTIFICATIONS,
            json=command.model_dump(mode="json", by_alias=True, exclude_none=True),
            headers=owner.headers(),
        )
        self.assertEqual(reply.status_code, 200, reply.text)
        return ApiReply[MarkReadResult].model_validate_json(reply.content).data.updated_count

    def block_delivery(self) -> None:
        with connect(self.settings) as conn:
            conn.execute(
                "CREATE TRIGGER fail_report_delivery BEFORE UPDATE OF delivered_at ON product_outbox "
                "WHEN OLD.event_type='report.signed' BEGIN SELECT RAISE(ABORT, 'unavailable'); END"
            )

    def unblock_delivery(self) -> None:
        with connect(self.settings) as conn:
            conn.execute("DROP TRIGGER fail_report_delivery")
        self.now += timedelta(seconds=1)

    def test_signed_version_is_delivered_once_after_commit(self) -> None:
        owner = self.registered_child()
        self.report_source()
        report_id = uuid4()
        with connect(self.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            version_id = self.record_report(conn, owner, report_id, 3)
            expected_event = report_event_id(version_id)
            event_id = self.enqueue(conn, owner, version_id, 3)
            self.assertEqual(event_id, expected_event)
            self.assertEqual(self.inbox(owner), ())

        message = self.wait_for_notice(owner, event_id)
        self.assertEqual(message.event_type, "report.signed")
        self.assertEqual(message.recipient_id, UUID(owner.actor_id))
        self.assertEqual(
            (message.child_id, message.resource_id, message.resource_version),
            (UUID(owner.child.child_id), version_id, 3),
        )
        self.assertIsNone(message.read_at)

        with connect(self.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            duplicate = enqueue_report_event(
                conn,
                child_id=UUID(owner.child.child_id),
                report_version_id=version_id,
                version=3,
                request_id="report-signing-retry",
                now=self.now,
            )
            self.assertEqual(duplicate, event_id)
        self.assertEqual(self.inbox(owner), (message,))
        with connect(self.settings) as conn:
            (stored,) = conn.execute(
                "SELECT json_extract(payload_json,'$.requestId') FROM product_outbox WHERE event_id=?",
                (str(event_id),),
            ).fetchall()
        self.assertEqual(stored, ("report-notification-test",))

    def test_enqueue_requires_exact_signed_source_in_the_caller_transaction(self) -> None:
        owner, other = self.registered_child(), self.registered_child()
        self.report_source()
        report_id = uuid4()
        with connect(self.settings) as conn:
            signed = self.record_report(conn, owner, report_id, 1)
            approved = self.record_report(conn, owner, report_id, 2, "approved")

        with connect(self.settings) as conn:
            with self.assertRaises(ValueError):
                self.enqueue(conn, owner, signed, 1)
            conn.execute("BEGIN IMMEDIATE")
            for child, identifier, version in (
                (owner, report_id, 1),
                (owner, signed, 2),
                (other, signed, 1),
                (owner, approved, 2),
                (owner, signed, 0),
                (owner, signed, True),
            ):
                with self.subTest(identifier=identifier, version=version, child_id=child.child.child_id):
                    with self.assertRaises(ValueError):
                        self.enqueue(conn, child, identifier, version)
            self.enqueue(conn, owner, signed, 1)
            conn.rollback()

        self.assertEqual(self.inbox(owner), ())
        self.assertEqual(self.inbox(other), ())
        with connect(self.settings) as conn:
            events = conn.execute("SELECT 1 FROM product_outbox WHERE event_type='report.signed'").fetchall()
        self.assertEqual(events, [])

    def test_mixed_inbox_uses_one_snapshot_even_when_an_older_version_arrives_later(self) -> None:
        owner, other = self.registered_child(), self.registered_child()
        self.report_source()
        plan_delivery, plan = self.published_plan(owner, effective_on=date(2026, 12, 2))
        wait_for_state(self, owner.client, plan_delivery, "delivered")
        report = uuid4()
        newer, event = self.stage(owner, report, 2)
        newer_notice = self.wait_for_notice(owner, event)

        reply = owner.client.get(NOTIFICATIONS, params={"limit": 1})
        self.assertEqual(reply.status_code, 200, reply.text)
        first = NotificationPage.model_validate_json(reply.content)
        self.assertEqual(first.data, (newer_notice,))
        self.assertEqual((newer_notice.resource_id, newer_notice.resource_version), (newer, 2))
        self.assertIsNotNone(first.meta.next_cursor)

        older, later_event = self.stage(owner, report, 1)
        later = self.wait_for_notice(owner, later_event)
        self.assertEqual((later.resource_id, later.resource_version), (older, 1))
        self.assertGreater(later.created_at, first.meta.as_of)

        reply = owner.client.get(NOTIFICATIONS, params={"limit": 1, "cursor": first.meta.next_cursor})
        self.assertEqual(reply.status_code, 200, reply.text)
        following = NotificationPage.model_validate_json(reply.content)
        (plan_notice,) = following.data
        self.assertEqual(plan_notice.event_type, "plan.published")
        self.assertEqual(plan_notice.resource_id, plan.plan_version_id)
        self.assertEqual(following.meta.as_of, first.meta.as_of)

        self.assertEqual(self.mark(owner, MarkRead(all_before=first.meta.as_of, read=True)), 2)
        reply = owner.client.get(NOTIFICATIONS, params={"unreadOnly": True})
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(NotificationPage.model_validate_json(reply.content).data, (later,))
        mark_later = MarkRead(ids=(later.notification_id,), read=True)
        self.assertEqual(self.mark(other, mark_later), 0)
        self.assertEqual(self.mark(owner, mark_later), 1)
        self.assertEqual(self.mark(owner, mark_later), 0)

    def test_delivery_failure_retries_same_event_without_leaving_partial_notification(self) -> None:
        owner = self.registered_child()
        self.report_source()
        self.block_delivery()
        version_id, event = self.stage(owner, uuid4(), 1)
        self.wait_for_attempts(event, 1)
        self.assertEqual(self.inbox(owner), ())
        with connect(self.settings) as conn:
            event_row = conn.execute(
                "SELECT delivered_at FROM product_outbox WHERE event_id=?", (str(event),)
            ).fetchone()
            notices = conn.execute("SELECT 1 FROM product_notifications WHERE event_id=?", (str(event),)).fetchall()
            self.assertEqual(event_row, (None,))
            self.assertEqual(notices, [])

        self.unblock_delivery()
        message = self.wait_for_notice(owner, event)
        self.assertEqual(message.resource_id, version_id)
        self.assertEqual(self.inbox(owner), (message,))

    def test_revoked_service_hides_delivered_report_and_blocks_queued_retry(self) -> None:
        owner = self.registered_child()
        self.report_source()
        report = uuid4()
        _, event = self.stage(owner, report, 1)
        delivered = self.wait_for_notice(owner, event)

        self.block_delivery()
        _, queued = self.stage(owner, report, 2)
        self.wait_for_attempts(queued, 1)
        response = owner.client.get(f"/api/v1/children/{owner.child.child_id}/consents")
        self.assertEqual(response.status_code, 200, response.text)
        (consent,) = [consent for consent in response.json()["data"] if consent["purpose"] == "service"]
        response = owner.client.post(
            f"/api/v1/consents/{consent['consentId']}/revoke",
            json={"reason": "撤销必要服务同意", "expectedRevision": consent["revision"]},
            headers=owner.headers(),
        )
        self.assertEqual(response.status_code, 200, response.text)

        self.unblock_delivery()
        self.wait_for_attempts(queued, 2)
        self.assertEqual(self.inbox(owner), ())
        self.assertEqual(self.mark(owner, MarkRead(ids=(delivered.notification_id,), read=True)), 0)
        with connect(self.settings) as conn:
            queued_message = conn.execute(
                "SELECT 1 FROM product_notifications WHERE event_id=?", (str(queued),)
            ).fetchone()
        self.assertIsNone(queued_message)

    def test_inbox_and_read_marks_require_live_report_source_without_blocking_plans(self) -> None:
        owner, other = self.registered_child(), self.registered_child()
        self.report_source()
        report_id = uuid4()
        with connect(self.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            pending = self.record_report(conn, owner, report_id, 6)
            misbound = self.enqueue(conn, owner, pending, 6)
            conn.execute("UPDATE product_outbox SET child_id=? WHERE event_id=?", (other.child.child_id, str(misbound)))
        self.now += timedelta(seconds=1)
        version_id, event = self.stage(owner, report_id, 7)
        report = self.wait_for_notice(owner, event)
        with connect(self.settings) as conn:
            mismatched_delivery = conn.execute(
                "SELECT delivered_at FROM product_outbox WHERE event_id=?", (str(misbound),)
            ).fetchone()
        self.assertEqual(mismatched_delivery, (None,))
        mark = MarkRead(ids=(report.notification_id,), read=True)
        for child_id, version, status in (
            (other.child.child_id, 7, "signed"),
            (owner.child.child_id, 8, "signed"),
            (owner.child.child_id, 7, "approved"),
        ):
            with self.subTest(child_id=child_id, version=version, status=status):
                with connect(self.settings) as conn:
                    conn.execute(
                        "UPDATE product_report_versions SET child_id=?,version=?,status=? WHERE report_version_id=?",
                        (child_id, version, status, str(version_id)),
                    )
                self.assertEqual(self.inbox(owner), ())
                self.assertEqual(self.inbox(other), ())
                self.assertEqual(self.mark(owner, mark), 0)

        with connect(self.settings) as conn:
            conn.execute("DROP TABLE product_report_versions")
        delivery, plan = self.published_plan(owner, effective_on=date(2026, 12, 2))
        wait_for_state(self, owner.client, delivery, "delivered")
        (remaining,) = self.inbox(owner)
        self.assertEqual((remaining.event_type, remaining.resource_id), ("plan.published", plan.plan_version_id))
        self.assertEqual(self.mark(owner, mark), 0)
        self.assertEqual(self.mark(owner, MarkRead(ids=(remaining.notification_id,), read=True)), 1)
