from shenban.product.grants.models import GrantScope
from tests.product.children.test_staff_directory import STAFF_ACTIONS, StaffDirectoryCase


class OrganizationOverviewTests(StaffDirectoryCase):
    staff_actions: tuple[GrantScope, ...] = (*STAFF_ACTIONS, "progress.read")

    def test_overview_requires_the_selected_organization_progress_scope(self) -> None:
        child = self.family.child.child_id
        route = f"/api/v1/children/{child}/overview"
        trends = f"/api/v1/children/{child}/trends"
        self.assertEqual(self.staff.client.get(route).status_code, 403)
        self.assertEqual(self.staff.client.get(route, headers=self.org_headers).status_code, 403)
        self.assertEqual(self.family.client.get(route, headers=self.org_headers).status_code, 403)

        grant = self.share(self.family, ("progress.read",))
        summary = self.staff.client.get(route, headers=self.org_headers)
        self.assertEqual(summary.status_code, 200, summary.text)
        data = summary.json()["data"]
        self.assertEqual(data["childId"], child)
        self.assertEqual(data["todayTasks"], [])
        self.assertIsNone(data["activePlan"])
        plans = self.staff.client.get(f"/api/v1/children/{child}/plans", headers=self.org_headers)
        self.assertEqual(plans.status_code, 403, plans.text)
        measured = self.staff.client.get(trends, headers=self.org_headers)
        self.assertEqual(measured.status_code, 200, measured.text)
        self.assertEqual(measured.json()["data"]["childId"], child)
        revoked = grant.model_copy(update={"status": "revoked", "expected_revision": 2})
        self.save_grant(self.family, self.org_id, revoked)
        changed = self.staff.client.get(route, headers=self.org_headers)
        self.assertEqual(changed.status_code, 403)
        self.assertNotIn("data", changed.json())
        self.assertEqual(self.staff.client.get(trends, headers=self.org_headers).status_code, 403)
