from uuid import uuid4

from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource, GrantAccess
from shenban.product.identity.models import ActiveSession, IdentityResponse
from shenban.product.identity.store import IdentityStore

from .support import GrantCase


class GrantResourceAccessTests(GrantCase):
    def owner_session(self) -> ActiveSession:
        token = self.owner.client.cookies.get(self.settings.cookie_name)
        return IdentityStore(self.settings).authenticate(token, self.now)

    def test_primary_guardian_and_saved_task_need_the_same_current_independent_consent(self) -> None:
        gate = GrantAccess(self.settings, lambda: self.now)
        resource = ChildResource(str(uuid4()), self.owner.child.child_id, "synthetic", True)
        session = self.owner_session()
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            permit = gate.require(connection, session, resource, "audio.read", "service")
        self.assertEqual(
            (permit.actor_id, permit.child_id, permit.scope, permit.grant_id),
            (self.owner.actor_id, self.owner.child.child_id, "audio.read", None),
        )
        self.assertEqual(tuple(item.consent_id for item in permit.consent_bindings), (self.consent_id,))
        revoked = self.owner.client.post(
            f"/api/v1/consents/{self.consent_id}/revoke",
            json={"expectedRevision": 1, "reason": "停止授权处理"},
            headers=self.owner.headers(),
        )
        self.assertEqual(revoked.status_code, 200)
        for task in (False, True):
            with self.subTest(task=task), connect(self.settings) as connection:
                connection.execute("BEGIN")
                with self.assertRaises(ProductError) as rejected:
                    if task:
                        gate.require_task(connection, permit, resource)
                    else:
                        gate.require(connection, session, resource, "audio.read", "service")
                self.assertEqual(rejected.exception.status, 403)

    def test_organization_grant_does_not_give_an_administrator_implicit_audio_actions(self) -> None:
        body = self.body().model_copy(update={"scopes": ("audio.read",)})
        self.save(body)
        self.save(body.model_copy(update={"expected_revision": 1, "status": "active"}))
        identities = IdentityStore(self.settings)
        issued = identities.issue(self.organizations[0].created_by, self.now)
        with self.client() as administrator:
            login = administrator.post("/api/v1/session/login", json={"credential": issued.credential})
            self.assertEqual(login.status_code, 200)
            identity = IdentityResponse.model_validate_json(login.content).data
            self.assertTrue(any(item.org_id == self.organizations[0].org_id for item in identity.memberships))
            session = identities.authenticate(administrator.cookies.get(self.settings.cookie_name), self.now)
            gate = GrantAccess(self.settings, lambda: self.now)
            resource = ChildResource(str(uuid4()), self.owner.child.child_id, "synthetic", True)
            with connect(self.settings) as connection:
                connection.execute("BEGIN")
                with self.assertRaises(ProductError) as rejected:
                    gate.require(connection, session, resource, "audio.read", "service", self.organizations[0].org_id)
            self.assertEqual(rejected.exception.status, 403)
