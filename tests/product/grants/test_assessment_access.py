from datetime import timedelta
from uuid import UUID, uuid4

from shenban.product.children.models import ConsentView
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource, GrantAccess, GrantPermit
from shenban.product.grants.models import GrantScope, GrantView, SaveGrant
from shenban.product.responses import ApiReply

from .test_person_organization_change import PersonOrganizationChangeCase


class AssessmentGrantTests(PersonOrganizationChangeCase):
    def test_access_requires_current_member_action_object_grant_and_service_consent(self) -> None:
        owner = self.registered_child()
        org_b = self.prepare_organizations(self.now + timedelta(days=1))
        child_id = owner.child.child_id
        child_path = f"/api/v1/children/{child_id}"
        response = owner.client.get(f"{child_path}/consents")
        self.assertEqual(response.status_code, 200, response.text)
        consents = ApiReply[tuple[ConsentView, ...]].model_validate_json(response.content).data
        service = next(consent for consent in consents if consent.purpose == "service")
        plan = SaveGrant(
            subject_type="organization",
            scopes=("report.read", "plan.write"),
            purposes=("service",),
            consent_id=UUID(service.consent_id),
            expires_at=self.now + timedelta(minutes=30),
            status="configured",
            expected_revision=0,
            org_id=UUID(self.org_id),
        )

        def save(subject_id: str, body: SaveGrant) -> GrantView:
            response = owner.client.put(
                f"{child_path}/grants/{subject_id}",
                json=body.model_dump(mode="json", by_alias=True),
                headers=owner.headers(),
            )
            self.assertEqual(response.status_code, 200, response.text)
            return ApiReply[GrantView].model_validate_json(response.content).data

        save(self.org_id, plan)
        save(
            self.org_id,
            plan.model_copy(update={"status": "active", "expected_revision": 1, "confirm_plan_write": True}),
        )
        actions: tuple[GrantScope, ...] = ("report.read", "plan.write", "assessment.write")
        membership_id = self.join(self.org_id, actions)
        self.join(org_b, ("assessment.write",))

        access = GrantAccess(self.settings, lambda: self.now)
        resource = ChildResource(child_id, child_id, "synthetic", True)
        session = access.identities.authenticate(self.receiver.cookies.get(self.settings.cookie_name), self.now)

        def permit(org_id: str, scope: GrantScope = "assessment.write") -> GrantPermit:
            with connect(self.settings) as connection:
                connection.execute("BEGIN")
                identity = access.identities.current_identity(connection, session, self.now)
                return access.for_identity(
                    connection, identity, resource, scope, "service", org_id, organization_only=True
                )

        def denied(org_id: str) -> None:
            with self.assertRaises(ProductError) as rejected:
                permit(org_id)
            self.assertEqual(rejected.exception.status, 403)

        self.assertEqual(permit(self.org_id, "plan.write").scope, "plan.write")
        denied(self.org_id)
        assessment = plan.model_copy(update={"subject_type": "person", "scopes": ("assessment.write",)})
        save(self.recipient.user_id, assessment)
        denied(self.org_id)
        enabled = save(
            self.recipient.user_id,
            assessment.model_copy(
                update={"status": "active", "expected_revision": 1, "confirm_assessment_write": True}
            ),
        )
        self.assertEqual(permit(self.org_id).grant_id, enabled.grant_id)
        denied(org_b)

        for revision, member_actions in ((2, ("report.read", "plan.write")), (3, actions)):
            change = self.sender.patch(
                f"/api/v1/ops/members/{membership_id}",
                json={"expectedRevision": revision, "actions": list(member_actions)},
                headers={"X-Organization-ID": self.org_id, "X-CSRF-Token": self.csrf, "Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(change.status_code, 200, change.text)
            if revision == 2:
                denied(self.org_id)
        self.assertEqual(permit(self.org_id).grant_id, enabled.grant_id)
        revoked = owner.client.post(
            f"/api/v1/consents/{service.consent_id}/revoke",
            json={"expectedRevision": service.revision, "reason": "撤回必要服务"},
            headers=owner.headers(),
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        denied(self.org_id)
