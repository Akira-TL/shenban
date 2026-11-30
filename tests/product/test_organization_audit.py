from dataclasses import replace
from datetime import timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from shenban.product.database import connect
from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization
from shenban.product.organizations.models import BootstrapResult

from .support import ProductTestCase


class OrganizationAuditTests(ProductTestCase):
    def organization(self, name: str = "机构审计测试") -> tuple[TestClient, BootstrapResult]:
        identity = provision_identity(self.settings, name, (Role.ADMIN,), clock=lambda: self.now)
        seeded = bootstrap_synthetic_organization(
            self.settings, name, identity.user_id, self.now + timedelta(hours=1), uuid4(), clock=lambda: self.now
        )
        client = self.client()
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        login = client.post("/api/v1/session/login", json={"credential": identity.credential})
        self.assertEqual(login.status_code, 200)
        return client, seeded

    def test_filters_and_timezone_bounds_do_not_change_the_audit_scope(self) -> None:
        client, seeded = self.organization()
        headers = {"X-Organization-ID": seeded.organization.org_id}
        path = "/api/v1/audit-events"
        member = client.get(path, params={"resourceId": seeded.membership.membership_id}, headers=headers)
        self.assertEqual(member.status_code, 200)
        self.assertEqual([item["action"] for item in member.json()["data"]], ["membership.initialized"])
        own = client.get(path, params={"actorId": seeded.membership.user_id}, headers=headers)
        self.assertEqual(own.status_code, 200)
        self.assertEqual(len(own.json()["data"]), 2)
        for params in ({"resourceId": str(uuid4())}, {"actorId": str(uuid4())}):
            empty = client.get(path, params=params, headers=headers)
            self.assertEqual(empty.status_code, 200)
            self.assertEqual(empty.json()["data"], [])
        start, end = self.now, self.now + timedelta(hours=1)
        period = {"start": start.isoformat(), "end": end.isoformat()}
        first = client.get(path, params={**period, "limit": 1}, headers=headers)
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.json()["meta"]["hasMore"])
        local = timezone(timedelta(hours=8))
        second = client.get(
            path,
            params={
                "start": start.astimezone(local).isoformat(),
                "end": end.astimezone(local).isoformat(),
                "cursor": first.json()["meta"]["nextCursor"],
            },
            headers=headers,
        )
        self.assertEqual(second.status_code, 200)
        self.assertEqual(len(second.json()["data"]), 1)
        self.assertNotEqual(first.json()["data"][0]["auditId"], second.json()["data"][0]["auditId"])
        ended = client.get(
            path, params={"start": (start - timedelta(hours=1)).isoformat(), "end": start.isoformat()}, headers=headers
        )
        self.assertEqual(ended.status_code, 200)
        self.assertEqual(ended.json()["data"], [])

    def test_cursor_rejects_other_actors_organizations_filters_and_expired_membership(self) -> None:
        client, seeded = self.organization()
        headers = {"X-Organization-ID": seeded.organization.org_id}
        path = "/api/v1/audit-events"
        cursor = client.get(path, params={"limit": 1}, headers=headers).json()["meta"]["nextCursor"]
        other, other_seed = self.organization("其他审计管理员")
        response = other.get(
            path, params={"cursor": cursor}, headers={"X-Organization-ID": other_seed.organization.org_id}
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(other.get(path, headers=headers).status_code, 404)
        second_org = bootstrap_synthetic_organization(
            self.settings,
            "另一审计范围",
            seeded.membership.user_id,
            self.now + timedelta(hours=1),
            uuid4(),
            clock=lambda: self.now,
        )
        wrong_org = client.get(
            path, params={"cursor": cursor}, headers={"X-Organization-ID": second_org.organization.org_id}
        )
        self.assertEqual(wrong_org.status_code, 422)
        changed = client.get(path, params={"cursor": cursor, "actorId": seeded.membership.user_id}, headers=headers)
        self.assertEqual(changed.status_code, 422)
        self.assertEqual(client.get(path).status_code, 422)
        self.now += timedelta(hours=1)
        self.assertEqual(client.get(path, params={"cursor": cursor}, headers=headers).status_code, 404)

    def test_bad_input_missing_membership_and_default_mode_never_return_events(self) -> None:
        client, seeded = self.organization()
        headers = {"X-Organization-ID": seeded.organization.org_id}
        path = "/api/v1/audit-events"
        with self.client() as anonymous:
            self.assertEqual(anonymous.get(path).status_code, 401)
        role_only = provision_identity(self.settings, "只有管理角色", (Role.ADMIN,), clock=lambda: self.now)
        with self.client() as unrelated:
            self.assertEqual(
                unrelated.post("/api/v1/session/login", json={"credential": role_only.credential}).status_code, 200
            )
            self.assertEqual(unrelated.get(path).status_code, 403)
        for params in (
            {"start": self.now.isoformat()},
            {"end": self.now.isoformat()},
            {"start": self.now.isoformat(), "end": self.now.isoformat()},
            {"start": "2026-12-01T08:00:00", "end": "2026-12-01T09:00:00"},
            {"actorId": "invalid"},
            {"resourceId": "invalid"},
            {"limit": "0"},
            {"limit": "101"},
            {"cursor": ""},
            {"cursor": "broken%"},
            {"cursor": "x" * 2049},
        ):
            with self.subTest(query=params):
                result = client.get(path, params=params, headers=headers)
                self.assertEqual(result.status_code, 422)
                self.assertNotIn("data", result.json())
        duplicate = client.get(
            path,
            headers=[
                ("X-Organization-ID", seeded.organization.org_id),
                ("X-Organization-ID", seeded.organization.org_id),
            ],
        )
        self.assertEqual(duplicate.status_code, 422)
        guardian = self.registered_child()
        self.assertEqual(guardian.client.get(path, headers=headers).status_code, 403)
        self.settings = replace(self.settings, allow_synthetic_data=False)
        with self.client() as production:
            production.cookies.update(client.cookies)
            self.assertEqual(production.get(path, headers=headers).status_code, 404)

    def test_current_organization_audit_is_real_paginated_and_minimal(self) -> None:
        client, seeded = self.organization()
        headers = {"X-Organization-ID": seeded.organization.org_id}
        first = client.get("/api/v1/audit-events", params={"limit": 1}, headers=headers)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers["Cache-Control"], "no-store")
        page = first.json()
        self.assertEqual(len(page["data"]), 1)
        self.assertTrue(page["meta"]["hasMore"])
        self.assertIsInstance(page["meta"]["nextCursor"], str)
        second = client.get("/api/v1/audit-events", params={"cursor": page["meta"]["nextCursor"]}, headers=headers)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(len(second.json()["data"]), 1)
        self.assertFalse(second.json()["meta"]["hasMore"])
        self.assertIsNone(second.json()["meta"]["nextCursor"])
        events = page["data"] + second.json()["data"]
        self.assertEqual({event["action"] for event in events}, {"organization.created", "membership.initialized"})
        identifiers = [event["auditId"] for event in events]
        self.assertEqual(len(set(identifiers)), 2)
        self.assertEqual(identifiers, sorted(identifiers, reverse=True))
        for event in events:
            self.assertEqual(event["orgId"], seeded.organization.org_id)
            self.assertEqual(event["actorId"], seeded.membership.user_id)
            self.assertEqual(event["requestId"], str(seeded.operation_id))
            self.assertEqual(event["result"], "success")
            self.assertEqual(set(event["diff"]), {"fields", "revision"})
            self.assertEqual(event["diff"]["revision"], 1)
            self.assertIsNone(event["childId"])
            self.assertNotIn("credential", event)

    def test_unsupported_historical_diff_does_not_expose_its_original_text(self) -> None:
        client, seeded = self.organization()
        historical = '{"fields":["role"],"revision":1,"oldText":"不得在通用审计中出现的旧正文"}'
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_audit_events SET diff = ? WHERE org_id = ? AND resource_id = ?",
                (historical, seeded.organization.org_id, seeded.membership.membership_id),
            )
        response = client.get("/api/v1/audit-events", headers={"X-Organization-ID": seeded.organization.org_id})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "SERVICE_UNAVAILABLE")
        self.assertNotIn("data", response.json())
        self.assertNotIn("oldText", response.text)
        self.assertNotIn("不得在通用审计中出现的旧正文", response.text)
