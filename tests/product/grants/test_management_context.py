from dataclasses import replace
from datetime import datetime, timedelta
from typing import Literal

from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.consents.models import RevokeConsent
from shenban.product.database import connect
from shenban.product.errors import ErrorResponse
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, LoginRequest, LogoutRequest, Role
from shenban.product.responses import ApiReply

from ..support import NoSpeech
from .support import GrantCase


class ManagementPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    childId: str
    guardianId: str
    relationshipId: str
    relationshipRevision: int
    relationshipRole: Literal["primary"]
    relationshipVerified: Literal[True]
    timezone: str
    dataOrigin: Literal["synthetic", "real"]


class GrantManagementContextTests(GrantCase):
    def management_path(self) -> str:
        return f"/api/v1/children/{self.owner.child.child_id}/grant-management-context"

    def test_context_matches_verified_relationship_and_current_identity_without_extra_fields(self) -> None:
        with connect(self.settings) as connection:
            relationship = connection.execute(
                "SELECT relationship_id FROM guardian_children WHERE child_id = ? AND guardian_id = ?",
                (self.owner.child.child_id, self.owner.actor_id),
            ).fetchone()
            self.assertIsNotNone(relationship)
            relationship_id = str(relationship[0])
            connection.execute(
                "UPDATE guardian_children SET revision = 7 WHERE relationship_id = ?", (relationship_id,)
            )
            connection.execute(
                "UPDATE product_families SET timezone = ? WHERE family_id = ?",
                ("Europe/Paris", self.owner.child.owner_family_id),
            )
        identity = IdentityResponse.model_validate_json(self.owner.client.get("/api/v1/me").content)
        response = self.owner.client.get(self.management_path())
        self.assertEqual(response.status_code, 200, response.text)
        reply = ApiReply[ManagementPayload].model_validate_json(response.content)
        self.assertEqual(
            reply.data,
            ManagementPayload(
                childId=self.owner.child.child_id,
                guardianId=identity.data.user_id,
                relationshipId=relationship_id,
                relationshipRevision=7,
                relationshipRole="primary",
                relationshipVerified=True,
                timezone="Europe/Paris",
                dataOrigin="synthetic",
            ),
        )
        self.assertEqual(
            (reply.meta.revision, reply.meta.operation_id, reply.meta.next_cursor, reply.meta.has_more),
            (None, None, None, False),
        )
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_missing_or_invalid_family_timezone_is_unavailable(self) -> None:
        for timezone in ("", "No/Such_Zone", "/hidden/timezone/path"):
            with self.subTest(timezone=timezone):
                with connect(self.settings) as connection:
                    connection.execute(
                        "UPDATE product_families SET timezone = ? WHERE family_id = ?",
                        (timezone, self.owner.child.owner_family_id),
                    )
                response = self.owner.client.get(self.management_path())
                self.assertEqual(response.status_code, 503, response.text)
                error = ErrorResponse.model_validate_json(response.content)
                self.assertEqual(error.error.code, "SERVICE_UNAVAILABLE")
                self.assertNotIn("/hidden/timezone/path", response.text)

    def test_guardian_or_admin_role_without_the_primary_relationship_is_not_access(self) -> None:
        for role, expected_status in ((Role.GUARDIAN, 404), (Role.ADMIN, 403)):
            with self.subTest(role=role):
                issued = provision_identity(self.settings, "无关角色测试", (role,), clock=lambda: self.now)
                with self.client() as other:
                    login = other.post(
                        "/api/v1/session/login",
                        json=LoginRequest(credential=issued.credential).model_dump(mode="json", by_alias=True),
                    )
                    self.assertEqual(login.status_code, 200, login.text)
                    response = other.get(self.management_path())
                    self.assertEqual(response.status_code, expected_status, response.text)
                    ErrorResponse.model_validate_json(response.content)
                    self.assertNotIn("relationshipId", response.text)

    def test_only_current_verified_primary_relationship_can_read(self) -> None:
        conditions = (
            "role = 'co_guardian'",
            "status = 'pending'",
            "status = 'revoked'",
            "verified_at = NULL",
            "verified_at = verified_at + 60",
            "archived_at = 0",
        )
        for condition in conditions:
            with self.subTest(condition=condition):
                with connect(self.settings) as connection:
                    connection.execute(
                        "UPDATE guardian_children SET role = 'primary', status = 'verified', "
                        "verified_at = ?, archived_at = NULL WHERE child_id = ? AND guardian_id = ?",
                        (self.now.timestamp(), self.owner.child.child_id, self.owner.actor_id),
                    )
                    connection.execute(
                        f"UPDATE guardian_children SET {condition} WHERE child_id = ? AND guardian_id = ?",
                        (self.owner.child.child_id, self.owner.actor_id),
                    )
                if condition == "role = 'co_guardian'":
                    identity = IdentityResponse.model_validate_json(self.owner.client.get("/api/v1/me").content)
                    self.assertIn(self.owner.child.child_id, identity.data.guardian_child_ids)
                response = self.owner.client.get(self.management_path())
                self.assertEqual(response.status_code, 404, response.text)
                self.assertNotIn("relationshipId", response.text)

    def test_archived_child_and_changed_family_owner_cannot_use_creator_identity(self) -> None:
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_children SET status = 'archived' WHERE child_id = ?", (self.owner.child.child_id,)
            )
        self.assertEqual(self.owner.client.get(self.management_path()).status_code, 404)
        other = provision_identity(self.settings, "其他家庭主监护人", (Role.GUARDIAN,), clock=lambda: self.now)
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_children SET status = 'active' WHERE child_id = ?", (self.owner.child.child_id,)
            )
            connection.execute(
                "UPDATE product_families SET primary_guardian_id = ? WHERE family_id = ?",
                (other.user_id, self.owner.child.owner_family_id),
            )
        identity = IdentityResponse.model_validate_json(self.owner.client.get("/api/v1/me").content)
        self.assertIn(self.owner.child.child_id, identity.data.guardian_child_ids)
        self.assertEqual(self.owner.child.created_by, self.owner.actor_id)
        self.assertEqual(self.owner.client.get(self.management_path()).status_code, 404)

    def test_suspended_identity_is_rechecked_for_the_existing_session(self) -> None:
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE identity_users SET status = 'suspended' WHERE user_id = ?", (self.owner.actor_id,)
            )
        response = self.owner.client.get(self.management_path())
        self.assertEqual(response.status_code, 401, response.text)
        self.assertNotIn("relationshipId", response.text)

    def test_logged_out_session_cannot_read_management_context(self) -> None:
        identity = IdentityResponse.model_validate_json(self.owner.client.get("/api/v1/me").content)
        logout = self.owner.client.post(
            "/api/v1/session/logout",
            json=LogoutRequest(session_id=identity.meta.session_id).model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(logout.status_code, 204, logout.text)
        self.assertEqual(self.owner.client.get(self.management_path()).status_code, 401)

    def test_disabled_synthetic_source_hides_management_context(self) -> None:
        app = create_app(
            SpeechService(NoSpeech(), self.root / "audio"),
            product_settings=replace(self.settings, allow_synthetic_data=False),
            product_clock=lambda: self.now,
        )
        with TestClient(app, base_url="https://testserver") as client:
            client.cookies.update(self.owner.client.cookies)
            response = client.get(self.management_path())
            self.assertEqual(response.status_code, 404, response.text)
            self.assertNotIn("relationshipId", response.text)

    def test_server_time_is_produced_after_context_read(self) -> None:
        started = self.now

        def advancing_clock() -> datetime:
            self.now += timedelta(milliseconds=1)
            return self.now

        app = create_app(
            SpeechService(NoSpeech(), self.root / "audio"),
            product_settings=self.settings,
            product_clock=advancing_clock,
        )
        with TestClient(app, base_url="https://testserver") as client:
            client.cookies.update(self.owner.client.cookies)
            response = client.get(self.management_path())
            completed = self.now
            self.assertEqual(response.status_code, 200, response.text)
            reply = ApiReply[ManagementPayload].model_validate_json(response.content)
            self.assertGreater(reply.meta.server_time, started)
            self.assertEqual(reply.meta.server_time, completed)

    def test_service_withdrawal_keeps_management_and_revocation_but_not_activation(self) -> None:
        self.save(self.body())
        self.save(self.body(1, "active"))
        before = self.owner.client.get(self.management_path())
        self.assertEqual(before.status_code, 200, before.text)
        original = ApiReply[ManagementPayload].model_validate_json(before.content).data
        withdrawn = self.owner.client.post(
            f"/api/v1/consents/{self.consent_id}/revoke",
            json=RevokeConsent(reason="停止当前用途处理", expected_revision=1).model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(withdrawn.status_code, 200, withdrawn.text)
        response = self.owner.client.get(self.management_path())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(ApiReply[ManagementPayload].model_validate_json(response.content).data, original)
        activation = self.owner.client.put(
            self.path(),
            json=self.body(2, "active").model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(activation.status_code, 403, activation.text)
        revoked = self.save(self.body(2, "revoked")).data
        self.assertEqual((revoked.status, revoked.authorization), ("revoked", None))
