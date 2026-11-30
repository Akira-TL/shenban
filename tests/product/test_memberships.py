from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization

from .support import ProductTestCase


class MembershipTests(ProductTestCase):
    def test_exact_expiry_and_receipt_retry_never_reactivate_the_member(self) -> None:
        admin = provision_identity(self.settings, "到期管理员", (Role.ADMIN,), clock=lambda: self.now)
        expiry = self.now + timedelta(minutes=1)
        operation_id = uuid4()
        seeded = bootstrap_synthetic_organization(
            self.settings, "限时机构", admin.user_id, expiry, operation_id, clock=lambda: self.now
        )
        with self.client() as client:
            login = client.post("/api/v1/session/login", json={"credential": admin.credential})
            self.assertEqual(login.status_code, 200)
            self.assertEqual(login.json()["data"]["memberships"][0]["status"], "active")
            self.now = expiry
            expired = client.get("/api/v1/me")
            self.assertEqual(expired.status_code, 200)
            self.assertEqual(expired.json()["data"]["memberships"][0]["status"], "expired")
            retried = bootstrap_synthetic_organization(
                self.settings, "限时机构", admin.user_id, expiry, operation_id, clock=lambda: self.now
            )
            self.assertEqual(retried.membership.membership_id, seeded.membership.membership_id)
            actual = client.get("/api/v1/me").json()["data"]["memberships"]
            self.assertEqual(len(actual), 1)
            self.assertEqual(actual[0]["status"], "expired")

    def test_other_accounts_and_default_configuration_do_not_inherit_test_memberships(self) -> None:
        admin = provision_identity(self.settings, "隔离管理员", (Role.ADMIN,), clock=lambda: self.now)
        bootstrap_synthetic_organization(
            self.settings, "隔离机构", admin.user_id, self.now + timedelta(hours=1), uuid4(), clock=lambda: self.now
        )
        other = provision_identity(self.settings, "另一管理员", (Role.ADMIN,), clock=lambda: self.now)
        with self.client() as client:
            login = client.post("/api/v1/session/login", json={"credential": other.credential})
            self.assertEqual(login.status_code, 200)
            self.assertEqual(client.get("/api/v1/me").json()["data"]["memberships"], [])
        with self.client() as client:
            login = client.post("/api/v1/session/login", json={"credential": admin.credential})
            self.assertEqual(login.status_code, 200)
            self.assertEqual(len(login.json()["data"]["memberships"]), 1)
            self.settings = replace(self.settings, allow_synthetic_data=False)
            with self.client() as production:
                production.cookies.update(client.cookies)
                actual = production.get("/api/v1/me")
                self.assertEqual(actual.status_code, 200)
                self.assertEqual(actual.json()["data"]["memberships"], [])

    def test_controlled_initial_administrator_is_returned_by_the_real_identity_endpoint(self) -> None:
        admin = provision_identity(self.settings, "机构管理测试", (Role.ADMIN,), clock=lambda: self.now)
        with self.client() as client:
            login = client.post("/api/v1/session/login", json={"credential": admin.credential})
            self.assertEqual(login.status_code, 200)
            self.assertEqual(login.json()["data"]["memberships"], [])
            result = bootstrap_synthetic_organization(
                self.settings,
                "机构权限测试",
                admin.user_id,
                self.now + timedelta(hours=1),
                uuid4(),
                clock=lambda: self.now,
            )
            actual = client.get("/api/v1/me")
            self.assertEqual(actual.status_code, 200)
            memberships = actual.json()["data"]["memberships"]
            self.assertEqual(len(memberships), 1)
            member = memberships[0]
            self.assertEqual(member["membershipId"], result.membership.membership_id)
            self.assertEqual(member["orgId"], result.organization.org_id)
            self.assertEqual(member["userId"], admin.user_id)
            self.assertEqual(member["role"], "admin")
            self.assertEqual(member["resources"], [result.organization.org_id])
            self.assertEqual(member["actions"], ["members.read", "members.invite", "members.update", "audit.read"])
            self.assertEqual(member["status"], "active")
            self.assertEqual(member["revision"], 1)
            self.assertEqual(actual.json()["data"]["guardianChildIds"], [])
            self.assertNotIn("audio.read", member["actions"])
