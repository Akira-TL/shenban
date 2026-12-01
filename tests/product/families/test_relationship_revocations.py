import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

from httpx import Response

from shenban.product.audit_schema import AuditDiff
from shenban.product.children.models import ChildView, ConsentView
from shenban.product.database import connect
from shenban.product.errors import ErrorResponse
from shenban.product.families.members.models import FamilyMember
from shenban.product.families.relationships.models import FamilyRelationshipOperation, FamilyRelationshipRevokedEvent
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, LoginRequest, Role
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization
from shenban.product.responses import ApiReply
from tests.product.families.relationship_support import RelationshipCase


class FamilyRelationshipRevocationsTests(RelationshipCase):
    def revoke(
        self,
        relationship_id: str,
        key: str | None = None,
        *,
        reason: str = "结束当前合成共同监护关系",
        revision: int = 1,
    ) -> Response:
        response: object = self.owner.client.post(
            self.revoke_path(relationship_id),
            json={"reason": reason, "expectedRevision": revision},
            headers=self.owner.headers(key),
        )
        if not isinstance(response, Response):
            raise AssertionError("真实TestClient未返回预期HTTP响应")
        return response

    def code(self, response: Response, status: int, code: str) -> None:
        self.assertEqual(response.status_code, status)
        self.assertEqual(ErrorResponse.model_validate_json(response.content).error.code, code)

    def test_current_primary_revokes_only_the_selected_co_guardian(self) -> None:
        co = self.co_guardian()
        before = self.validation(co.relationship_id)
        child_path = f"/api/v1/children/{self.owner.child.child_id}"
        self.assertEqual(co.client.get(child_path).status_code, 200)
        key = str(uuid4())
        response = self.owner.client.post(
            self.revoke_path(co.relationship_id),
            json={"reason": "结束当前合成共同监护关系", "expectedRevision": 1},
            headers=self.owner.headers(key),
        )
        self.assertEqual(response.status_code, 200)
        revoked = ApiReply[FamilyMember].model_validate_json(response.content)
        self.assertEqual(revoked.data.relationship_id, co.relationship_id)
        self.assertEqual(revoked.data.child_id, self.owner.child.child_id)
        self.assertEqual(revoked.data.guardian_id, co.user_id)
        self.assertEqual(revoked.data.role, "co_guardian")
        self.assertEqual(revoked.data.relationship_status, "revoked")
        self.assertEqual(revoked.data.data_origin, "synthetic")
        self.assertEqual(revoked.data.revision, 2)
        self.assertEqual(revoked.meta.revision, 2)
        self.assertEqual(revoked.meta.operation_id, key)
        self.assertEqual(response.headers.get("X-Request-ID"), revoked.meta.request_id)
        self.assertGreaterEqual(revoked.meta.server_time, revoked.data.updated_at)
        self.assertEqual(co.client.get(child_path).status_code, 404)
        self.assertEqual(co.client.get("/api/v1/me").status_code, 200)
        self.assertTrue(self.validation(co.relationship_id) == before, "验证与原关联元数据必须保留")
        self.assertNotIn(co.relationship_id, {item.relationship_id for item in self.members()})
        self.assertIn(co.relationship_id, {item.relationship_id for item in self.members(history=True)})
        child = ApiReply[ChildView].model_validate_json(self.owner.client.get(child_path).content).data
        self.assertEqual(child.owner_family_id, self.owner.child.owner_family_id)
        self.assertEqual(self.side_effect_counts(), (1, 1, 1, 1))
        with connect(self.settings) as connection:
            history = connection.execute(
                "SELECT reason, before_json, after_json FROM product_family_relationship_revocations"
            ).fetchone()
            event = connection.execute(
                "SELECT payload_json, delivered_at FROM product_outbox "
                "WHERE event_type = 'guardian_relationship.revoked'"
            ).fetchone()
            audit = connection.execute(
                "SELECT actor_id, resource_id, diff, request_id FROM product_audit_events "
                "WHERE action = 'guardian_relationship.revoked'"
            ).fetchone()
        assert history is not None and event is not None and audit is not None
        self.assertEqual(history[0], "结束当前合成共同监护关系")
        self.assertEqual(FamilyMember.model_validate_json(history[1]).relationship_status, "verified")
        self.assertEqual(FamilyMember.model_validate_json(history[2]), revoked.data)
        payload = FamilyRelationshipRevokedEvent.model_validate_json(event[0])
        self.assertEqual(
            (payload.relationship_id, payload.guardian_id, payload.child_id),
            (co.relationship_id, co.user_id, child.child_id),
        )
        self.assertIsNone(event[1])
        self.assertEqual(
            (audit[0], audit[1], audit[3]), (self.owner.actor_id, co.relationship_id, revoked.meta.request_id)
        )
        self.assertEqual(AuditDiff.model_validate_json(audit[2]).revision, 2)

    def test_retry_and_private_operation_preserve_original_fact_after_account_display_changes(self) -> None:
        co = self.co_guardian()
        key = str(uuid4())
        first_response = self.revoke(co.relationship_id, key)
        self.assertEqual(first_response.status_code, 200)
        first = ApiReply[FamilyMember].model_validate_json(first_response.content)
        self.clock.now += timedelta(seconds=5)
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE identity_users SET display_name = '变更后的合成账号' WHERE user_id = ?", (co.user_id,)
            )
        retry_response = self.revoke(co.relationship_id, key)
        self.assertEqual(retry_response.status_code, 200)
        retry = ApiReply[FamilyMember].model_validate_json(retry_response.content)
        self.assertEqual(retry.data, first.data)
        self.assertEqual(retry.meta.operation_id, key)
        self.assertNotEqual(retry.meta.request_id, first.meta.request_id)
        self.assertGreaterEqual(retry.meta.server_time, retry.data.updated_at)
        self.assertGreater(retry.meta.server_time, first.meta.server_time)
        response = self.owner.client.get(self.operation_path(key))
        self.assertEqual(response.status_code, 200)
        original = ApiReply[FamilyRelationshipOperation].model_validate_json(response.content)
        self.assertEqual(original.data.operation_id, key)
        self.assertEqual(original.data.result, first.data)
        self.assertEqual(original.meta.operation_id, key)
        self.assertEqual(original.meta.revision, 2)
        self.assertGreaterEqual(original.meta.server_time, original.data.result.updated_at)
        current = next(item for item in self.members(history=True) if item.relationship_id == co.relationship_id)
        self.assertEqual(current.relationship_status, "revoked")
        self.assertEqual(current.revision, 2)
        self.assertNotEqual(current.display_name, original.data.result.display_name)
        self.assertEqual(self.side_effect_counts(), (1, 1, 1, 1))
        self.code(co.client.get(self.operation_path(key)), 404, "RESOURCE_NOT_FOUND")
        other = self.registered_child()
        self.code(other.client.get(self.operation_path(key)), 404, "RESOURCE_NOT_FOUND")
        self.code(other.client.get(self.operation_path(key, other)), 404, "RESOURCE_NOT_FOUND")
        self.assertEqual(co.client.get("/api/v1/me").status_code, 200)

    def test_idempotency_rejects_changed_body_or_object_and_does_not_repeat_terminal_transition(self) -> None:
        first = self.co_guardian()
        second = self.co_guardian()
        key = str(uuid4())
        self.assertEqual(self.revoke(first.relationship_id, key).status_code, 200)
        self.code(self.revoke(first.relationship_id, key, reason="不同内容"), 409, "IDEMPOTENCY_MISMATCH")
        self.code(self.revoke(second.relationship_id, key), 409, "IDEMPOTENCY_MISMATCH")
        sibling = self.new_child(self.owner.client, self.owner.actor_id, self.owner.csrf)
        sibling_relationship = str(uuid4())
        self.seed_co(second.user_id, sibling.child_id, sibling_relationship)
        cross = self.owner.client.post(
            self.revoke_path(sibling_relationship, sibling),
            json={"reason": "结束当前合成共同监护关系", "expectedRevision": 1},
            headers=self.owner.headers(key),
        )
        self.code(cross, 409, "IDEMPOTENCY_MISMATCH")
        self.code(self.revoke(first.relationship_id, revision=2), 409, "STATE_TRANSITION_INVALID")
        self.code(self.revoke(second.relationship_id, revision=2), 409, "REVISION_CONFLICT")
        self.assertEqual(self.side_effect_counts(), (1, 1, 1, 1))
        self.assertEqual(
            next(item.revision for item in self.members() if item.relationship_id == second.relationship_id), 1
        )

    def test_actual_primary_is_required_instead_of_creator_role_or_other_family(self) -> None:
        co = self.co_guardian()
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_children SET created_by = ? WHERE child_id = ?", (co.user_id, self.owner.child.child_id)
            )
        denied = co.client.post(
            self.revoke_path(co.relationship_id),
            json={"reason": "创建人不是主监护", "expectedRevision": 1},
            headers={"X-CSRF-Token": co.csrf, "Idempotency-Key": str(uuid4())},
        )
        self.code(denied, 404, "RESOURCE_NOT_FOUND")
        other = self.registered_child()
        self.code(
            other.client.post(
                self.revoke_path(co.relationship_id),
                json={"reason": "别家拒绝", "expectedRevision": 1},
                headers=other.headers(),
            ),
            404,
            "RESOURCE_NOT_FOUND",
        )
        self.code(
            self.owner.client.post(
                self.revoke_path(co.relationship_id, other.child),
                json={"reason": "孩子不匹配", "expectedRevision": 1},
                headers=self.owner.headers(),
            ),
            404,
            "RESOURCE_NOT_FOUND",
        )
        admin = provision_identity(self.settings, "只有管理员标签", (Role.ADMIN,), clock=self.clock)
        with self.client() as client:
            response = client.post(
                "/api/v1/session/login", json=LoginRequest(credential=admin.credential).model_dump(by_alias=True)
            )
            self.assertEqual(response.status_code, 200)
            session = IdentityResponse.model_validate_json(response.content)
            self.code(
                client.post(
                    self.revoke_path(co.relationship_id),
                    json={"reason": "角色不替代关系", "expectedRevision": 1},
                    headers={"X-CSRF-Token": session.meta.csrf_token, "Idempotency-Key": str(uuid4())},
                ),
                403,
                "GRANT_DENIED",
            )
        primary = next(item for item in self.members() if item.role == "primary")
        self.code(self.revoke(primary.relationship_id), 409, "STATE_TRANSITION_INVALID")
        self.assertEqual(self.side_effect_counts(), (0, 0, 0, 0))

    def test_current_primary_is_rechecked_for_replay_and_operation_lookup(self) -> None:
        co = self.co_guardian()
        key = str(uuid4())
        self.assertEqual(self.revoke(co.relationship_id, key).status_code, 200)
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE guardian_children SET status = 'revoked', revision = revision + 1 "
                "WHERE child_id = ? AND guardian_id = ?",
                (self.owner.child.child_id, self.owner.actor_id),
            )
        self.assertEqual(self.owner.client.get("/api/v1/me").status_code, 200)
        self.code(self.revoke(co.relationship_id, key), 404, "RESOURCE_NOT_FOUND")
        self.code(self.owner.client.get(self.operation_path(key)), 404, "RESOURCE_NOT_FOUND")
        self.assertEqual(self.side_effect_counts(), (1, 1, 1, 1))

    def test_service_consent_withdrawal_does_not_prevent_relationship_revocation(self) -> None:
        co = self.co_guardian()
        response = self.owner.client.get(f"/api/v1/children/{self.owner.child.child_id}/consents")
        service = next(
            item
            for item in ApiReply[tuple[ConsentView, ...]].model_validate_json(response.content).data
            if item.purpose == "service"
        )
        revoked = self.owner.client.post(
            f"/api/v1/consents/{service.consent_id}/revoke",
            json={"reason": "合成必要服务撤回", "expectedRevision": service.revision},
            headers=self.owner.headers(),
        )
        self.assertEqual(revoked.status_code, 200)
        key = str(uuid4())
        self.assertEqual(self.revoke(co.relationship_id, key).status_code, 200)
        self.assertEqual(self.owner.client.get(self.operation_path(key)).status_code, 200)
        self.assertEqual(self.side_effect_counts(), (1, 1, 1, 1))

    def test_old_co_session_loses_only_this_child_and_keeps_other_family_and_organization(self) -> None:
        co = self.co_guardian()
        own_child = self.new_child(co.client, co.user_id, co.csrf)
        sibling = self.new_child(self.owner.client, self.owner.actor_id, self.owner.csrf)
        sibling_relationship = str(uuid4())
        self.seed_co(co.user_id, sibling.child_id, sibling_relationship)
        organization = bootstrap_synthetic_organization(
            self.settings,
            "共同监护人的独立合成机构",
            co.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=self.clock,
        )
        org_headers = {"X-Organization-ID": organization.organization.org_id}
        self.assertEqual(co.client.get("/api/v1/ops/members", headers=org_headers).status_code, 200)
        path = f"/api/v1/children/{self.owner.child.child_id}"
        self.assertEqual(co.client.get(path).status_code, 200)
        before_write = co.client.patch(
            path,
            json={"nickname": "不增加共同监护权限", "expectedRevision": 1},
            headers={"X-CSRF-Token": co.csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(before_write.status_code, 403)
        self.assertEqual(self.revoke(co.relationship_id).status_code, 200)
        self.assertEqual(co.client.get(path).status_code, 404)
        after_write = co.client.patch(
            path,
            json={"nickname": "撤销后仍须重验", "expectedRevision": 1},
            headers={"X-CSRF-Token": co.csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(after_write.status_code, 404)
        self.assertEqual(co.client.get(f"/api/v1/children/{sibling.child_id}").status_code, 200)
        self.assertEqual(co.client.get(f"/api/v1/children/{own_child.child_id}").status_code, 200)
        updated = co.client.patch(
            f"/api/v1/children/{own_child.child_id}",
            json={"nickname": "独立家庭仍可管理", "expectedRevision": own_child.revision},
            headers={"X-CSRF-Token": co.csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(co.client.get("/api/v1/ops/members", headers=org_headers).status_code, 200)
        me = co.client.get("/api/v1/me")
        self.assertEqual(me.status_code, 200)
        identity = IdentityResponse.model_validate_json(me.content)
        self.assertNotIn(self.owner.child.child_id, identity.data.guardian_child_ids)
        self.assertIn(own_child.child_id, identity.data.guardian_child_ids)
        self.assertIn(sibling.child_id, identity.data.guardian_child_ids)
        self.assertTrue(any(member.org_id == organization.organization.org_id for member in identity.data.memberships))

    def test_state_version_csrf_and_input_failures_leave_no_partial_side_effects(self) -> None:
        co = self.co_guardian()
        path = self.revoke_path(co.relationship_id)
        self.assertEqual(
            self.owner.client.post(
                path, json={"reason": "缺少会话验证", "expectedRevision": 1}, headers={"Idempotency-Key": str(uuid4())}
            ).status_code,
            403,
        )
        with self.client() as anonymous:
            self.assertEqual(anonymous.post(path, json={"reason": "匿名", "expectedRevision": 1}).status_code, 401)
        for body in (
            {"reason": " ", "expectedRevision": 1},
            {"reason": "原因", "expectedRevision": True},
            {"reason": "原因", "expectedRevision": 0},
            {"reason": "长" * 2001, "expectedRevision": 1},
            {"reason": "原因", "expectedRevision": 1, "restore": True},
        ):
            with self.subTest(body_fields=tuple(body)):
                self.assertEqual(self.owner.client.post(path, json=body, headers=self.owner.headers()).status_code, 422)
        self.assertEqual(self.revoke(co.relationship_id, "not-a-uuid").status_code, 422)
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE guardian_children SET status = 'pending', verified_at = NULL WHERE relationship_id = ?",
                (co.relationship_id,),
            )
        self.code(self.revoke(co.relationship_id), 409, "STATE_TRANSITION_INVALID")
        self.assertEqual(self.side_effect_counts(), (0, 0, 0, 0))

    def test_outbox_failure_rolls_back_relationship_history_operation_and_audit(self) -> None:
        co = self.co_guardian()
        key = str(uuid4())
        with connect(self.settings) as connection:
            connection.execute(
                "CREATE TRIGGER synthetic_relationship_outbox_failure BEFORE INSERT ON product_outbox "
                "WHEN NEW.event_type = 'guardian_relationship.revoked' "
                "BEGIN SELECT RAISE(ABORT, 'synthetic fault'); END"
            )
        self.code(self.revoke(co.relationship_id, key), 503, "SERVICE_UNAVAILABLE")
        target = next(item for item in self.members() if item.relationship_id == co.relationship_id)
        self.assertEqual((target.relationship_status, target.revision), ("verified", 1))
        self.assertEqual(self.side_effect_counts(), (0, 0, 0, 0))
        with connect(self.settings) as connection:
            connection.execute("DROP TRIGGER synthetic_relationship_outbox_failure")
        self.assertEqual(self.revoke(co.relationship_id, key).status_code, 200)
        self.assertEqual(self.side_effect_counts(), (1, 1, 1, 1))
        with self.assertRaises(sqlite3.IntegrityError):
            with connect(self.settings) as connection:
                connection.execute("UPDATE product_family_relationship_revocations SET reason = '不能覆盖历史'")

    def test_parallel_same_key_commits_one_transition_and_one_event(self) -> None:
        co = self.co_guardian()
        key = str(uuid4())
        with ThreadPoolExecutor(max_workers=2) as executor:
            responses = list(executor.map(lambda _: self.revoke(co.relationship_id, key), range(2)))
        self.assertEqual([response.status_code for response in responses], [200, 200])
        results = [ApiReply[FamilyMember].model_validate_json(response.content) for response in responses]
        self.assertEqual(results[0].data, results[1].data)
        self.assertTrue(all(result.data.revision == 2 and result.meta.operation_id == key for result in results))
        self.assertEqual(self.side_effect_counts(), (1, 1, 1, 1))

    def test_disabling_synthetic_mode_denies_cached_write_and_private_history(self) -> None:
        co = self.co_guardian()
        key = str(uuid4())
        self.assertEqual(self.revoke(co.relationship_id, key).status_code, 200)
        cookie = self.owner.client.cookies.get(self.settings.cookie_name)
        assert cookie is not None
        with self.closed_synthetic_client() as client:
            client.cookies.set(self.settings.cookie_name, cookie)
            response = client.post(
                self.revoke_path(co.relationship_id),
                json={"reason": "结束当前合成共同监护关系", "expectedRevision": 1},
                headers=self.owner.headers(key),
            )
            self.code(response, 404, "RESOURCE_NOT_FOUND")
            self.code(client.get(self.operation_path(key)), 404, "RESOURCE_NOT_FOUND")
        self.assertEqual(self.side_effect_counts(), (1, 1, 1, 1))

    def test_co_cannot_replay_a_previously_successful_write_after_revocation(self) -> None:
        co = self.co_guardian()
        other_child = self.new_child(co.client, co.user_id, co.csrf)
        child_path = f"/api/v1/children/{self.owner.child.child_id}"
        archive_path = f"{child_path}/archive"
        key = str(uuid4())
        headers = {"X-CSRF-Token": co.csrf, "Idempotency-Key": key}
        body = {"reason": "仅归档自己的合成关联", "expectedRevision": 1}
        archived_response = co.client.post(archive_path, json=body, headers=headers)
        self.assertEqual(archived_response.status_code, 200)
        archived = ApiReply[ChildView].model_validate_json(archived_response.content)
        self.assertEqual(archived.data.status, "archived")
        before = self.validation(co.relationship_id)
        self.assertIsNotNone(before.archived_at)
        revoked_response = self.revoke(co.relationship_id, revision=2)
        self.assertEqual(revoked_response.status_code, 200)
        revoked = ApiReply[FamilyMember].model_validate_json(revoked_response.content)
        self.assertEqual((revoked.data.relationship_status, revoked.data.revision), ("revoked", 3))
        self.assertTrue(self.validation(co.relationship_id) == before, "撤销应保留已有验证和归档事实")
        self.code(co.client.post(archive_path, json=body, headers=headers), 404, "RESOURCE_NOT_FOUND")
        self.code(co.client.get(f"/api/v1/child-operations/{key}"), 404, "RESOURCE_NOT_FOUND")
        self.assertEqual(co.client.get(f"/api/v1/children/{other_child.child_id}").status_code, 200)
        self.assertEqual(self.owner.client.get(child_path).status_code, 200)
        self.assertEqual(co.client.get("/api/v1/me").status_code, 200)
        self.assertEqual(self.side_effect_counts(), (1, 1, 1, 1))
