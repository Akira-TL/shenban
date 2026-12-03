from datetime import timedelta
from uuid import uuid4

from shenban.product.grants.models import GrantView
from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role
from shenban.product.identity.store import IdentityStore
from shenban.product.responses import ApiReply

from .support import GrantCase


class GrantLifecycleTests(GrantCase):
    def test_each_object_is_persisted_independently_and_configuration_is_not_activation(self) -> None:
        configured = self.save(self.body()).data
        second = self.save(self.body(), 1).data
        self.assertEqual(
            (configured.status, configured.effective_status, configured.authorization),
            ("configured", "configured", None),
        )
        self.assertTrue(configured.needs_confirmation)
        active = self.save(self.body(1, "active")).data
        self.assertEqual((active.status, active.effective_status, active.revision), ("active", "active", 2))
        self.assertEqual(active.authorization.scopes if active.authorization else (), ("report.read",))
        other = self.owner.client.get(self.path(1), params={"subjectType": "organization"})
        self.assertEqual(other.status_code, 200)
        self.assertEqual(ApiReply[GrantView].model_validate_json(other.content).data, second)
        with self.client() as restored:
            restored.cookies.update(self.owner.client.cookies)
            reply = restored.get(self.path(), params={"subjectType": "organization"})
            self.assertEqual(reply.status_code, 200)
            self.assertEqual(ApiReply[GrantView].model_validate_json(reply.content).data.grant_id, active.grant_id)

    def test_expansion_waits_for_confirmation_and_reduction_takes_effect_on_save(self) -> None:
        self.save(self.body())
        self.save(self.body(1, "active"))
        expanded = self.body(2).model_copy(update={"scopes": ("report.read", "progress.read")})
        draft = self.save(expanded).data
        self.assertEqual(set(draft.scopes), {"report.read", "progress.read"})
        self.assertEqual(draft.authorization.scopes if draft.authorization else (), ("report.read",))
        self.assertTrue(draft.needs_confirmation)
        confirmed = self.save(expanded.model_copy(update={"status": "active", "expected_revision": 3})).data
        self.assertEqual(
            set(confirmed.authorization.scopes if confirmed.authorization else ()), {"report.read", "progress.read"}
        )
        reduced = self.save(self.body(4)).data
        self.assertEqual(reduced.authorization.scopes if reduced.authorization else (), ("report.read",))
        self.assertFalse(reduced.needs_confirmation)

    def test_assessment_needs_its_own_confirmation_and_preserves_active_plan_access(self) -> None:
        plan = self.body().model_copy(update={"scopes": ("plan.write",)})
        self.save(plan)
        active = self.save(
            plan.model_copy(update={"status": "active", "expected_revision": 1, "confirm_plan_write": True})
        ).data
        self.assertEqual(active.policy_version, "synthetic-child-grant-policy-20261201-v1")

        expansion = plan.model_copy(update={"scopes": ("assessment.write", "plan.write"), "expected_revision": 2})
        saved = self.save(expansion).data
        self.assertEqual(saved.effective_scopes, ("plan.write",))
        self.assertTrue(saved.needs_confirmation)
        confirmation = expansion.model_copy(
            update={"status": "active", "expected_revision": 3, "confirm_plan_write": True}
        )
        rejected = self.owner.client.put(
            self.path(), json=confirmation.model_dump(mode="json", by_alias=True), headers=self.owner.headers()
        )
        self.assertEqual(rejected.status_code, 422)
        self.assertIn("评估任务", rejected.text)
        confirmed = self.save(confirmation.model_copy(update={"confirm_assessment_write": True})).data
        self.assertEqual(confirmed.effective_scopes, ("assessment.write", "plan.write"))
        self.assertFalse(confirmed.needs_confirmation)

    def test_replay_conflict_revocation_and_expiry_are_authoritative(self) -> None:
        key = str(uuid4())
        first = self.save(self.body(), key=key)
        repeat = self.save(self.body(), key=key)
        self.assertEqual((repeat.data, repeat.meta.operation_id), (first.data, first.meta.operation_id))
        changed = self.owner.client.put(
            self.path(),
            json=self.body(1, "active").model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(key),
        )
        self.assertEqual(changed.status_code, 409)
        self.save(self.body(1, "active"))
        stale = self.owner.client.put(
            self.path(),
            json=self.body(1, "revoked").model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(stale.status_code, 409)
        revoked = self.save(self.body(2, "revoked")).data
        self.assertEqual((revoked.status, revoked.authorization), ("revoked", None))
        direct = self.owner.client.put(
            self.path(),
            json=self.body(3, "active").model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(direct.status_code, 409)
        self.save(self.body(3))
        self.save(self.body(4, "active"))
        self.now += timedelta(days=1)
        issued = IdentityStore(self.settings).issue(self.owner.actor_id, self.now)
        self.owner.client.post("/api/v1/session/login", json={"credential": issued.credential})
        expired = self.owner.client.get(self.path(), params={"subjectType": "organization"})
        self.assertEqual(expired.status_code, 200)
        value = ApiReply[GrantView].model_validate_json(expired.content).data
        self.assertEqual(
            (value.status, value.effective_status, value.revision, value.authorization), ("expired", "expired", 6, None)
        )
        again = self.owner.client.get(self.path(), params={"subjectType": "organization"})
        self.assertEqual(ApiReply[GrantView].model_validate_json(again.content).data.revision, 6)
        credential = provision_identity(self.settings, "无关监护人", (Role.GUARDIAN,), clock=lambda: self.now)
        with self.client() as stranger:
            stranger.post("/api/v1/session/login", json={"credential": credential.credential})
            denied = stranger.get(self.path(), params={"subjectType": "organization"})
            self.assertEqual(denied.status_code, 404)

    def test_activation_cannot_create_unsaved_or_different_configuration(self) -> None:
        direct = self.owner.client.put(
            self.path(),
            json=self.body(0, "active").model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(direct.status_code, 409)
        self.save(self.body())
        changed = self.body(1, "active").model_copy(update={"scopes": ("audio.read",)})
        response = self.owner.client.put(
            self.path(), json=changed.model_dump(mode="json", by_alias=True), headers=self.owner.headers()
        )
        self.assertEqual(response.status_code, 409)
