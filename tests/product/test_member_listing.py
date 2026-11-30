from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization

from .support import ProductTestCase


@dataclass(frozen=True)
class Administrator:
    client: TestClient
    user_id: str
    org_id: str
    membership_id: str


class MemberListingTests(ProductTestCase):
    def administrator(self, name: str = "机构清单测试") -> Administrator:
        identity = provision_identity(self.settings, name, (Role.ADMIN,), clock=lambda: self.now)
        seeded = bootstrap_synthetic_organization(
            self.settings, name, identity.user_id, self.now + timedelta(hours=1), uuid4(), clock=lambda: self.now
        )
        client = self.client()
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        login = client.post("/api/v1/session/login", json={"credential": identity.credential})
        self.assertEqual(login.status_code, 200)
        return Administrator(client, identity.user_id, seeded.organization.org_id, seeded.membership.membership_id)

    def test_each_organization_is_isolated_and_ambiguous_context_requires_selection(self) -> None:
        admin = self.administrator()
        other = self.administrator("另一机构管理员")
        headers = {"X-Organization-ID": other.org_id}
        denied = admin.client.get("/api/v1/ops/members", headers=headers)
        self.assertEqual(denied.status_code, 404)
        self.assertEqual(denied.json()["error"]["code"], "RESOURCE_NOT_FOUND")
        self.assertNotIn("另一机构管理员", denied.text)
        second_org = bootstrap_synthetic_organization(
            self.settings,
            "本人的第二机构",
            admin.user_id,
            self.now + timedelta(hours=1),
            uuid4(),
            clock=lambda: self.now,
        )
        missing = admin.client.get("/api/v1/ops/members")
        self.assertEqual(missing.status_code, 422)
        self.assertEqual(missing.json()["error"]["fieldErrors"][0]["field"], "X-Organization-ID")
        for org_id, membership_id in (
            (admin.org_id, admin.membership_id),
            (second_org.organization.org_id, second_org.membership.membership_id),
        ):
            result = admin.client.get("/api/v1/ops/members", headers={"X-Organization-ID": org_id})
            self.assertEqual(result.status_code, 200)
            self.assertEqual([member["membershipId"] for member in result.json()["data"]], [membership_id])

    def test_search_filters_empty_results_and_invalid_parameters_follow_the_real_contract(self) -> None:
        admin = self.administrator()
        headers = {"X-Organization-ID": admin.org_id}
        path = "/api/v1/ops/members"
        for params in ({"q": "  清单  "}, {"q": "管理员"}, {"q": "ADMIN"}, {"role": "admin", "status": "active"}):
            with self.subTest(query=params):
                result = admin.client.get(path, params=params, headers=headers)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(len(result.json()["data"]), 1)
        for params in ({"q": "无匹配机构人员"}, {"role": "therapist"}, {"status": "invited"}, {"status": "expired"}):
            with self.subTest(empty_query=params):
                result = admin.client.get(path, params=params, headers=headers)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()["data"], [])
                self.assertFalse(result.json()["meta"]["hasMore"])
                self.assertIsNone(result.json()["meta"]["nextCursor"])
        for params in (
            {"q": "名" * 101},
            {"role": "guardian"},
            {"status": "unknown"},
            {"limit": "0"},
            {"limit": "101"},
            {"limit": "1.5"},
            {"cursor": ""},
            {"cursor": "malformed%"},
            {"cursor": "x" * 2049},
        ):
            with self.subTest(invalid_query=params):
                result = admin.client.get(path, params=params, headers=headers)
                self.assertEqual(result.status_code, 422)
                self.assertEqual(result.json()["error"]["code"], "VALIDATION_FAILED")
        self.assertEqual(admin.client.get(path, params={"limit": 100}, headers=headers).status_code, 200)
        self.assertEqual(admin.client.get(path, headers={"X-Organization-ID": "invalid"}).status_code, 422)

    def test_role_card_without_membership_and_exact_expiry_cannot_read_a_roster(self) -> None:
        admin = self.administrator()
        with self.client() as anonymous:
            self.assertEqual(anonymous.get("/api/v1/ops/members").status_code, 401)
        identity = provision_identity(self.settings, "仅有管理员角色", (Role.ADMIN,), clock=lambda: self.now)
        with self.client() as unrelated:
            login = unrelated.post("/api/v1/session/login", json={"credential": identity.credential})
            self.assertEqual(login.status_code, 200)
            self.assertEqual(unrelated.get("/api/v1/ops/members").status_code, 403)
        self.now += timedelta(hours=1)
        expired = admin.client.get("/api/v1/ops/members", headers={"X-Organization-ID": admin.org_id})
        self.assertEqual(expired.status_code, 404)
        self.assertEqual(admin.client.get("/api/v1/ops/members").status_code, 403)
        self.assertEqual(admin.client.get("/api/v1/me").json()["data"]["memberships"][0]["status"], "expired")

    def test_default_mode_does_not_expose_an_existing_virtual_organization(self) -> None:
        admin = self.administrator()
        self.settings = replace(self.settings, allow_synthetic_data=False)
        with self.client() as production:
            production.cookies.update(admin.client.cookies)
            response = production.get("/api/v1/ops/members", headers={"X-Organization-ID": admin.org_id})
            self.assertEqual(response.status_code, 404)
            self.assertEqual(production.get("/api/v1/ops/members").status_code, 403)

    def test_ambiguous_organization_headers_cannot_silently_choose_one_scope(self) -> None:
        admin = self.administrator()
        second = bootstrap_synthetic_organization(
            self.settings, "另一管理机构", admin.user_id, self.now + timedelta(hours=1), uuid4(), clock=lambda: self.now
        )
        response = admin.client.get(
            "/api/v1/ops/members",
            headers=[("X-Organization-ID", admin.org_id), ("X-Organization-ID", second.organization.org_id)],
        )
        self.assertEqual(response.status_code, 422)

    def test_active_administrator_can_read_only_the_selected_organization_members(self) -> None:
        admin = self.administrator()
        response = admin.client.get("/api/v1/ops/members", headers={"X-Organization-ID": admin.org_id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        body = response.json()
        self.assertEqual(len(body["data"]), 1)
        member = body["data"][0]
        self.assertEqual(member["membershipId"], admin.membership_id)
        self.assertEqual(member["userId"], admin.user_id)
        self.assertEqual(member["orgId"], admin.org_id)
        self.assertEqual(member["displayName"], "机构清单测试")
        self.assertEqual(member["role"], "admin")
        self.assertEqual(member["resources"], [admin.org_id])
        self.assertEqual(member["actions"], ["members.read", "members.invite", "members.update", "audit.read"])
        self.assertEqual(member["status"], "active")
        self.assertEqual(member["revision"], 1)
        self.assertNotIn("activationRef", member)
        self.assertNotIn("credential", member)
        self.assertFalse(body["meta"]["hasMore"])
        self.assertIsNone(body["meta"]["nextCursor"])
