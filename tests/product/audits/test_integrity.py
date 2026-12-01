from datetime import timedelta
from typing import Literal
from uuid import uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.database import connect
from shenban.product.errors import ErrorResponse

from .support import AuditDetailCase

SqlValue = str | int | float | None


class MemberPermissionAuditIntegrityTests(AuditDetailCase):
    def setUp(self) -> None:
        super().setUp()
        self.member = self.accepted_member()
        self.changed = self.change_member(
            self.member, {"expectedRevision": 1, "actions": ["audit.read", "members.read"]}
        )
        self.event = self.member_event(self.changed.data)

    def assert_unavailable(self) -> None:
        response = self.sender.get(
            f"/api/v1/audit-events/{self.event.audit_id}", headers={"X-Organization-ID": self.org_id}
        )
        self.assertEqual(response.status_code, 503, response.text)
        error = ErrorResponse.model_validate_json(response.content).error
        self.assertEqual(error.code, "SERVICE_UNAVAILABLE")
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.assertNotIn("permissionChange", response.text)
        self.assertNotIn("受邀账号", response.text)

    def fault(
        self, sql: str, values: tuple[SqlValue, ...], restore_sql: str, restore_values: tuple[SqlValue, ...]
    ) -> None:
        with connect(self.settings) as connection:
            connection.execute(sql, values)
        try:
            self.assert_unavailable()
        finally:
            with connect(self.settings) as connection:
                connection.execute(restore_sql, restore_values)

    def test_missing_history_is_unavailable_instead_of_an_empty_success(self) -> None:
        self.read_detail(self.event.audit_id)
        with connect(self.settings) as connection:
            connection.execute(
                "DELETE FROM product_member_permission_history WHERE org_id = ? AND operation_id = ?",
                (self.org_id, self.changed.meta.operation_id),
            )
        self.assert_unavailable()

    def test_event_request_actor_resource_revision_and_free_body_must_match_history(self) -> None:
        fields: tuple[tuple[str, SqlValue, SqlValue], ...] = (
            ("request_id", str(uuid4()), self.event.request_id),
            ("actor_id", self.recipient.user_id, self.event.actor_id),
            ("resource_id", self.seeded.membership.membership_id, self.member.membership_id),
            ("resource_type", "member_invitation", "membership"),
            ("child_id", str(uuid4()), None),
            ("result", "failed", "success"),
            ("purpose", "不应返回的敏感自由正文", None),
            ("server_time", self.now.timestamp() + 1, self.now.timestamp()),
            (
                "diff",
                AuditDiff(fields=("actions",), revision=99).model_dump_json(by_alias=True),
                self.event.diff.model_dump_json(by_alias=True),
            ),
            (
                "diff",
                AuditDiff(fields=("actions", "role"), revision=2).model_dump_json(by_alias=True),
                self.event.diff.model_dump_json(by_alias=True),
            ),
        )
        for field, corrupt, original in fields:
            with self.subTest(field=field, corrupt=corrupt):
                sql = f"UPDATE product_audit_events SET {field} = ? WHERE audit_id = ?"
                self.fault(sql, (corrupt, self.event.audit_id), sql, (original, self.event.audit_id))
        self.read_detail(self.event.audit_id)

    def test_committed_operation_binding_permissions_time_and_origin_must_match(self) -> None:
        cases: tuple[tuple[str, SqlValue, SqlValue], ...] = (
            ("$.operationId", str(uuid4()), self.changed.meta.operation_id),
            ("$.orgId", str(uuid4()), self.org_id),
            ("$.result.orgId", str(uuid4()), self.org_id),
            ("$.result.membershipId", self.seeded.membership.membership_id, self.member.membership_id),
            ("$.result.revision", 99, 2),
            ("$.result.role", "teacher", "admin"),
            ("$.result.actions[0]", "other.read", "audit.read"),
            ("$.result.resources[0]", str(uuid4()), self.org_id),
            ("$.result.status", "suspended", "active"),
            ("$.result.expiresAt", (self.now + timedelta(minutes=5)).isoformat(), self.member.expires_at.isoformat()),
            ("$.result.updatedAt", (self.now + timedelta(seconds=1)).isoformat(), self.now.isoformat()),
            ("$.status", "pending", "completed"),
        )
        sql = (
            "UPDATE product_member_mutation_operations SET result_json = json_set(result_json, ?, ?) "
            "WHERE org_id = ? AND operation_id = ?"
        )
        for path, corrupt, original in cases:
            with self.subTest(path=path):
                self.fault(
                    sql,
                    (path, corrupt, self.org_id, self.changed.meta.operation_id),
                    sql,
                    (path, original, self.org_id, self.changed.meta.operation_id),
                )
        for field, corrupt, original in (
            ("data_origin", "real", "synthetic"),
            ("created_at", self.now.timestamp() + 1, self.now.timestamp()),
            ("membership_id", self.seeded.membership.membership_id, self.member.membership_id),
        ):
            with self.subTest(field=field):
                sql = f"UPDATE product_member_mutation_operations SET {field} = ? WHERE org_id = ? AND operation_id = ?"
                self.fault(
                    sql,
                    (corrupt, self.org_id, self.changed.meta.operation_id),
                    sql,
                    (original, self.org_id, self.changed.meta.operation_id),
                )
        self.read_detail(self.event.audit_id)

    def test_controlled_history_corruption_cannot_be_returned_as_a_valid_difference(self) -> None:
        with connect(self.settings) as connection:
            connection.execute("DROP TRIGGER product_member_permission_history_immutable")
        for column, path, corrupt, original in (
            ("before_json", "$.revision", 99, 1),
            ("after_json", "$.revision", 99, 2),
            ("after_json", "$.role", "teacher", "admin"),
            ("after_json", "$.actions[0]", "other.read", "audit.read"),
        ):
            with self.subTest(column=column, path=path):
                sql = (
                    f"UPDATE product_member_permission_history SET {column} = json_set({column}, ?, ?) "
                    "WHERE org_id = ? AND operation_id = ?"
                )
                self.fault(
                    sql,
                    (path, corrupt, self.org_id, self.changed.meta.operation_id),
                    sql,
                    (path, original, self.org_id, self.changed.meta.operation_id),
                )
        for field, field_corrupt, field_original in (
            ("request_id", str(uuid4()), self.event.request_id),
            ("membership_id", self.seeded.membership.membership_id, self.member.membership_id),
            ("created_at", self.now.timestamp() + 1, self.now.timestamp()),
            ("policy_version", "   ", None),
        ):
            with self.subTest(field=field):
                sql = f"UPDATE product_member_permission_history SET {field} = ? WHERE org_id = ? AND operation_id = ?"
                self.fault(
                    sql,
                    (field_corrupt, self.org_id, self.changed.meta.operation_id),
                    sql,
                    (field_original, self.org_id, self.changed.meta.operation_id),
                )
        self.read_detail(self.event.audit_id)

    def test_malformed_or_extra_history_fields_are_not_silently_dropped(self) -> None:
        with connect(self.settings) as connection:
            connection.execute("DROP TRIGGER product_member_permission_history_immutable")
            connection.execute(
                "UPDATE product_member_permission_history SET after_json = json_set(after_json, '$.displayName', ?) "
                "WHERE org_id = ? AND operation_id = ?",
                ("不应返回的成员姓名", self.org_id, self.changed.meta.operation_id),
            )
        self.assert_unavailable()
        for column in ("before_json", "after_json"):
            self.corrupt_json(column)

    def corrupt_json(self, column: Literal["before_json", "after_json"]) -> None:
        with connect(self.settings) as connection:
            connection.execute(
                f"UPDATE product_member_permission_history SET {column} = ? WHERE org_id = ? AND operation_id = ?",
                ("{", self.org_id, self.changed.meta.operation_id),
            )
        self.assert_unavailable()
