from dataclasses import dataclass, replace
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from shenban.product.children.models import ConsentView
from shenban.product.grants.models import GrantScope, SaveGrant
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, IssuedCredential, Role
from shenban.product.organizations.bootstrap import ADMIN_ACTIONS, bootstrap_synthetic_organization
from shenban.product.organizations.fixtures.models import SyntheticMemberPolicyRequest
from shenban.product.organizations.fixtures.service import install_synthetic_member_policy
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence
from shenban.product.organizations.invitations.models import (
    AcceptInvitation,
    CreatedMemberInvitation,
    CreateMemberInvitation,
    InvitationAccepted,
)
from shenban.product.organizations.members.models import MemberRole
from shenban.product.organizations.mutations.models import PatchMember
from shenban.product.responses import ApiReply
from tests.product.child_workspace.support import WorkspaceCase
from tests.product.support import ChildFixture

CHILDREN = "/api/v1/children"
STAFF_ACTIONS: tuple[GrantScope, ...] = ("plan.read", "plan.write", "report.read")


@dataclass(frozen=True)
class Account:
    client: TestClient
    user_id: str
    csrf: str

    def headers(self, org_id: str) -> dict[str, str]:
        return {"X-Organization-ID": org_id, "X-CSRF-Token": self.csrf, "Idempotency-Key": str(uuid4())}


class StaffDirectoryCase(WorkspaceCase):
    staff_actions: tuple[GrantScope, ...] = STAFF_ACTIONS

    def setUp(self) -> None:
        super().setUp()
        self.family = self.registered_child()
        self.admin = self.login(provision_identity(self.settings, "机构管理员", (Role.ADMIN,), clock=lambda: self.now))
        staff = provision_identity(self.settings, "康复师账号", (Role.SUPPORT,), clock=lambda: self.now)
        self.staff = self.login(staff)
        self.org_id = self.organization("康复机构")
        self.membership_id = self.prepare_therapist(self.org_id)
        self.org_headers = {"X-Organization-ID": self.org_id}

    def login(self, credential: IssuedCredential) -> Account:
        client = self.enterContext(self.client())
        response = client.post("/api/v1/session/login", json={"credential": credential.credential})
        self.assertEqual(response.status_code, 200, response.text)
        login = IdentityResponse.model_validate_json(response.content)
        return Account(client, credential.user_id, login.meta.csrf_token)

    def organization(self, name: str) -> str:
        return bootstrap_synthetic_organization(
            self.settings, name, self.admin.user_id, self.now + timedelta(days=2), uuid4(), clock=lambda: self.now
        ).organization.org_id

    def invite(self, account: Account, org_id: str, role: MemberRole, actions: tuple[str, ...]) -> str:
        body = CreateMemberInvitation(
            invitee_contact=f"local_research:{account.user_id}",
            name="机构成员",
            role=role,
            resource_ids=(UUID(org_id),),
            actions=actions,
            expires_at=self.now + timedelta(days=1),
        )
        created = self.admin.client.post(
            "/api/v1/ops/members", json=body.model_dump(mode="json", by_alias=True), headers=self.admin.headers(org_id)
        )
        self.assertEqual(created.status_code, 201, created.text)
        invitation = ApiReply[CreatedMemberInvitation].model_validate_json(created.content).data
        token = parse_qs(urlsplit(invitation.acceptance_path or "").fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, account.user_id, invitation.invitation_id, clock=lambda: self.now
        )
        acceptance = AcceptInvitation(token=token, identity_proof_ref=proof.identity_proof_ref)
        accepted = account.client.post(
            f"/api/v1/invitations/{invitation.invitation_id}/accept",
            json=acceptance.model_dump(mode="json", by_alias=True),
            headers=account.headers(org_id),
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        return ApiReply[InvitationAccepted].model_validate_json(accepted.content).data.membership_id

    def change_member(self, org_id: str, membership_id: str, body: PatchMember) -> None:
        response = self.admin.client.patch(
            f"/api/v1/ops/members/{membership_id}",
            json=body.model_dump(mode="json", by_alias=True, exclude_none=True),
            headers=self.admin.headers(org_id),
        )
        self.assertEqual(response.status_code, 200, response.text)

    def prepare_therapist(self, org_id: str) -> str:
        membership_id = self.invite(self.staff, org_id, "admin", ADMIN_ACTIONS)
        install_synthetic_member_policy(
            self.settings,
            SyntheticMemberPolicyRequest(
                actor_id=UUID(self.staff.user_id),
                org_id=UUID(org_id),
                operation_id=uuid4(),
                expected_revision=0,
                enabled=True,
                therapist_actions=self.staff_actions,
            ),
            clock=lambda: self.now,
        )
        patch = PatchMember.model_validate({"expectedRevision": 1, "role": "therapist", "actions": self.staff_actions})
        self.change_member(org_id, membership_id, patch)
        return membership_id

    def save_grant(self, owner: ChildFixture, subject_id: str, body: SaveGrant) -> None:
        response = owner.client.put(
            f"{CHILDREN}/{owner.child.child_id}/grants/{subject_id}",
            json=body.model_dump(mode="json", by_alias=True),
            headers=owner.headers(),
        )
        self.assertEqual(response.status_code, 200, response.text)

    def configure_grant(self, owner: ChildFixture, scopes: tuple[GrantScope, ...]) -> SaveGrant:
        response = owner.client.get(f"{CHILDREN}/{owner.child.child_id}/consents")
        self.assertEqual(response.status_code, 200, response.text)
        consents = ApiReply[tuple[ConsentView, ...]].model_validate_json(response.content).data
        service = next(value for value in consents if value.purpose == "service")
        return SaveGrant(
            subject_type="organization",
            scopes=scopes,
            purposes=("service",),
            consent_id=UUID(service.consent_id),
            expires_at=self.now + timedelta(hours=1),
            status="configured",
            expected_revision=0,
            confirm_plan_write="plan.write" in scopes,
        )

    def share(
        self, owner: ChildFixture, scopes: tuple[GrantScope, ...] = ("report.read",), *, person_id: str | None = None
    ) -> SaveGrant:
        body = self.configure_grant(owner, scopes)
        if person_id is not None:
            body = body.model_copy(update={"subject_type": "person", "org_id": UUID(self.org_id)})
        subject_id = person_id or self.org_id
        self.save_grant(owner, subject_id, body)
        active = body.model_copy(update={"status": "active", "expected_revision": 1})
        self.save_grant(owner, subject_id, active)
        return active

    def assert_child_hidden(self, account: Account, org_id: str, child_id: str) -> None:
        headers = {"X-Organization-ID": org_id}
        listed = account.client.get(CHILDREN, headers=headers, params={"q": child_id})
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["data"], [])
        detail = account.client.get(f"{CHILDREN}/{child_id}", headers=headers)
        self.assertEqual(detail.status_code, 404, detail.text)
        self.assertEqual(detail.json()["error"]["code"], "RESOURCE_NOT_FOUND")


class StaffDirectoryTests(StaffDirectoryCase):
    def test_therapist_reads_only_the_minimal_profile_and_effective_scopes(self) -> None:
        child_id = self.family.child.child_id
        changed = self.family.client.patch(
            f"{CHILDREN}/{child_id}",
            json={"birthDate": "2020-12-02", "gender": "girl", "expectedRevision": 1},
            headers=self.family.headers(),
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        self.share(self.family, ("report.read", "audio.read", "plan.write"))
        expected = {
            "childId": child_id,
            "nickname": "档案小星",
            "ageYears": 5,
            "gender": "girl",
            "status": "active",
            "revision": 2,
            "dataOrigin": "synthetic",
            "scopes": ["plan.write", "report.read"],
        }
        listed = self.staff.client.get(CHILDREN, headers=self.org_headers)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["data"], [expected])
        self.assertEqual(listed.headers["Cache-Control"], "no-store")
        self.assertEqual(listed.headers["X-Request-ID"], listed.json()["meta"]["requestId"])
        self.assertFalse(listed.json()["meta"]["hasMore"])
        self.assertIsNone(listed.json()["meta"]["nextCursor"])
        detail = self.staff.client.get(f"{CHILDREN}/{child_id}", headers=self.org_headers)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["data"], expected)
        self.assertEqual(detail.json()["meta"]["revision"], 2)

        for term in ("  小星　", f" {child_id[:12].upper()} "):
            with self.subTest(term=term):
                result = self.staff.client.get(CHILDREN, headers=self.org_headers, params={"q": term})
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.json()["data"], [expected])
        unmatched = self.staff.client.get(CHILDREN, headers=self.org_headers, params={"q": "没有这个孩子"})
        self.assertEqual(unmatched.status_code, 200, unmatched.text)
        self.assertEqual(unmatched.json()["data"], [])

    def test_pagination_fills_pages_with_authorized_children_and_rechecks_each_page(self) -> None:
        siblings = tuple(replace(self.family, child=self.sibling(self.family)) for _ in range(3))
        first, hidden, second, last = sorted(
            (self.family, *siblings), key=lambda fixture: fixture.child.child_id, reverse=True
        )
        self.share(first)
        self.share(hidden, ("audio.read",))
        second_grant = self.share(second)
        self.share(last)

        page = self.staff.client.get(CHILDREN, headers=self.org_headers, params={"limit": 1})
        self.assertEqual(page.status_code, 200, page.text)
        self.assertEqual([value["childId"] for value in page.json()["data"]], [first.child.child_id])
        self.assertTrue(page.json()["meta"]["hasMore"])
        cursor = page.json()["meta"]["nextCursor"]
        self.assertIsInstance(cursor, str)
        next_page = self.staff.client.get(CHILDREN, headers=self.org_headers, params={"limit": 1, "cursor": cursor})
        self.assertEqual(next_page.status_code, 200, next_page.text)
        self.assertEqual([value["childId"] for value in next_page.json()["data"]], [second.child.child_id])
        self.assertTrue(next_page.json()["meta"]["hasMore"])
        final = self.staff.client.get(
            CHILDREN, headers=self.org_headers, params={"limit": 1, "cursor": next_page.json()["meta"]["nextCursor"]}
        )
        self.assertEqual(final.status_code, 200, final.text)
        self.assertEqual([value["childId"] for value in final.json()["data"]], [last.child.child_id])
        self.assertFalse(final.json()["meta"]["hasMore"])
        self.assertIsNone(final.json()["meta"]["nextCursor"])

        revoked = second_grant.model_copy(update={"status": "revoked", "expected_revision": 2})
        self.save_grant(second, self.org_id, revoked)
        resumed = self.staff.client.get(CHILDREN, headers=self.org_headers, params={"limit": 1, "cursor": cursor})
        self.assertEqual(resumed.status_code, 200, resumed.text)
        self.assertEqual(resumed.json()["data"], final.json()["data"])
        self.assertFalse(resumed.json()["meta"]["hasMore"])

    def test_configured_and_revoked_grants_do_not_expose_child_data(self) -> None:
        child_id = self.family.child.child_id
        configured = self.configure_grant(self.family, ("report.read",))
        self.save_grant(self.family, self.org_id, configured)
        self.assert_child_hidden(self.staff, self.org_id, child_id)

        active = configured.model_copy(update={"status": "active", "expected_revision": 1})
        self.save_grant(self.family, self.org_id, active)
        readable = self.staff.client.get(f"{CHILDREN}/{child_id}", headers=self.org_headers)
        self.assertEqual(readable.status_code, 200, readable.text)

        revoked = active.model_copy(update={"status": "revoked", "expected_revision": 2})
        self.save_grant(self.family, self.org_id, revoked)
        self.assert_child_hidden(self.staff, self.org_id, child_id)

    def test_personal_grant_and_cursor_are_bound_to_the_selected_organization(self) -> None:
        child_id = self.family.child.child_id
        named = self.share(self.family, ("plan.read",), person_id=self.staff.user_id)
        self.share(self.family)
        self.share(replace(self.family, child=self.sibling(self.family)))
        detail = self.staff.client.get(f"{CHILDREN}/{child_id}", headers=self.org_headers)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["data"]["scopes"], ["plan.read", "report.read"])
        first = self.staff.client.get(CHILDREN, headers=self.org_headers, params={"q": " 档案 ", "limit": 1})
        self.assertEqual(first.status_code, 200, first.text)
        cursor = first.json()["meta"]["nextCursor"]
        self.assertIsInstance(cursor, str)
        normalized = self.staff.client.get(CHILDREN, headers=self.org_headers, params={"q": "档案", "cursor": cursor})
        self.assertEqual(normalized.status_code, 200, normalized.text)
        self.assertEqual(len(normalized.json()["data"]), 1)

        other_org = self.organization("另一康复机构")
        self.prepare_therapist(other_org)
        self.assert_child_hidden(self.staff, other_org, child_id)
        second_staff = provision_identity(self.settings, "另一位康复师", (Role.SUPPORT,), clock=lambda: self.now)
        other_account = self.login(second_staff)
        self.invite(other_account, self.org_id, "therapist", ("report.read",))
        for account, org_id, query in (
            (self.staff, other_org, "档案"),
            (other_account, self.org_id, "档案"),
            (self.staff, self.org_id, "小星"),
        ):
            with self.subTest(org_id=org_id, user_id=account.user_id, query=query):
                rejected = account.client.get(
                    CHILDREN, headers={"X-Organization-ID": org_id}, params={"q": query, "cursor": cursor}
                )
                self.assertEqual(rejected.status_code, 422, rejected.text)
                self.assertEqual(rejected.json()["error"]["fieldErrors"][0]["field"], "cursor")
        self.now = named.expires_at
        self.assert_child_hidden(self.staff, self.org_id, child_id)

    def test_guardian_membership_does_not_bypass_grants_and_guardian_contract_is_preserved(self) -> None:
        child_id = self.family.child.child_id
        detail_path = f"{CHILDREN}/{child_id}"
        guardian = Account(self.family.client, self.family.actor_id, self.family.csrf)
        for path in (CHILDREN, detail_path):
            denied = guardian.client.get(path, headers=self.org_headers)
            self.assertEqual(denied.status_code, 403, denied.text)
        membership_id = self.invite(guardian, self.org_id, "therapist", ("report.read",))
        self.assert_child_hidden(guardian, self.org_id, child_id)

        self.share(self.family)
        staff_view = guardian.client.get(detail_path, headers=self.org_headers)
        self.assertEqual(staff_view.status_code, 200, staff_view.text)
        self.assertEqual(staff_view.json()["data"]["scopes"], ["report.read"])
        expected = self.family.child.model_dump(mode="json", by_alias=True)
        listing = guardian.client.get(CHILDREN)
        guardian_view = guardian.client.get(detail_path)
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(guardian_view.status_code, 200, guardian_view.text)
        self.assertEqual(listing.json()["data"], [expected])
        self.assertEqual(guardian_view.json()["data"], expected)
        self.assertEqual(guardian_view.json()["meta"]["revision"], self.family.child.revision)

        child_device, identity = self.other_device(guardian.user_id)
        activated = self.activate(child_device, child_id, identity.meta.csrf_token)
        self.assertEqual(activated.status_code, 200, activated.text)
        for account in (child_device, self.admin.client):
            for path in (CHILDREN, detail_path):
                denied = account.get(path, headers=self.org_headers)
                self.assertEqual(denied.status_code, 403, denied.text)

        patch = PatchMember.model_validate({"expectedRevision": 1, "status": "suspended"})
        self.change_member(self.org_id, membership_id, patch)
        suspended = guardian.client.get(detail_path, headers=self.org_headers)
        self.assertEqual(suspended.status_code, 401, suspended.text)
        refreshed, _ = self.other_device(guardian.user_id)
        for path in (CHILDREN, detail_path):
            denied = refreshed.get(path, headers=self.org_headers)
            self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(refreshed.get(detail_path).json()["data"], expected)

        duplicate = [("X-Organization-ID", self.org_id), ("X-Organization-ID", self.org_id)]
        for headers in (duplicate, {"X-Organization-ID": ""}):
            rejected = refreshed.get(detail_path, headers=headers)
            self.assertEqual(rejected.status_code, 422, rejected.text)

    def test_service_consent_revocation_blocks_existing_active_grants(self) -> None:
        child_id = self.family.child.child_id
        active = self.share(self.family)
        readable = self.staff.client.get(f"{CHILDREN}/{child_id}", headers=self.org_headers)
        self.assertEqual(readable.status_code, 200, readable.text)
        revoked = self.family.client.post(
            f"/api/v1/consents/{active.consent_id}/revoke",
            json={"expectedRevision": 1, "reason": "撤回基础服务同意"},
            headers=self.family.headers(),
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assert_child_hidden(self.staff, self.org_id, child_id)
