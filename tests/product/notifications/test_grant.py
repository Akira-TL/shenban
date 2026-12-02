from datetime import date, timedelta
from typing import Literal
from uuid import UUID

from shenban.product.children.models import ConsentView
from shenban.product.grants.models import GrantView, SaveGrant
from shenban.product.responses import ApiReply
from tests.product.grants.test_person_organization_change import PersonOrganizationChangeCase
from tests.product.notifications.support import NOTIFICATIONS, NotificationCase, delivery_url, wait_for_state
from tests.product.support import ChildFixture


class ReceiptGrantTests(NotificationCase, PersonOrganizationChangeCase):
    def change_grant(
        self,
        owner: ChildFixture,
        consent: ConsentView,
        revision: int,
        status: Literal["configured", "active", "revoked"],
    ) -> GrantView:
        grant = SaveGrant(
            subject_type="organization",
            scopes=("plan.read",),
            purposes=("service",),
            consent_id=UUID(consent.consent_id),
            expires_at=self.now + timedelta(hours=2),
            status=status,
            expected_revision=revision,
            confirm_plan_write=False,
        )
        reply = owner.client.put(
            f"/api/v1/children/{owner.child.child_id}/grants/{self.org_id}",
            json=grant.model_dump(mode="json", by_alias=True),
            headers=owner.headers(),
        )
        self.assertEqual(reply.status_code, 200, reply.text)
        return ApiReply[GrantView].model_validate_json(reply.content).data

    def test_receipt_rechecks_therapists_selected_organization_and_current_grant(self) -> None:
        other_org = self.prepare_organizations(self.now + timedelta(days=1))
        self.join(self.org_id, ("plan.read",))
        self.join(other_org, ("plan.read",))
        owner = self.registered_child()
        delivery, _ = self.published_plan(owner, effective_on=date(2026, 12, 2))
        wait_for_state(self, owner.client, delivery, "delivered")
        listed = owner.client.get(f"/api/v1/children/{owner.child.child_id}/consents")
        self.assertEqual(listed.status_code, 200, listed.text)
        consent = next(
            item
            for item in ApiReply[tuple[ConsentView, ...]].model_validate_json(listed.content).data
            if item.purpose == "service"
        )
        configured = self.change_grant(owner, consent, 0, "configured")
        grant = self.change_grant(owner, consent, configured.revision, "active")

        url = delivery_url(delivery)
        selected = {"X-Organization-ID": self.org_id}
        self.assertEqual(self.receiver.get(url).status_code, 403)
        self.assertEqual(self.receiver.get(url, headers={"X-Organization-ID": other_org}).status_code, 403)
        allowed = self.receiver.get(url, headers=selected)
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual(allowed.json()["data"]["deliveryId"], str(delivery))
        self.assertEqual(self.receiver.get(NOTIFICATIONS).json()["data"], [])

        self.change_grant(owner, consent, grant.revision, "revoked")
        denied = self.receiver.get(url, headers=selected)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertNotIn("data", denied.json())
        self.assertEqual(owner.client.get(url).status_code, 200)
