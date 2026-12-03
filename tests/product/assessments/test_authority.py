from uuid import uuid4

from tests.product.assessments.support import ASSESSMENTS, AssessmentCase
from tests.product.support import ProductTestCase


class AssessmentAuthorityTests(ProductTestCase):
    def test_guardian_cannot_use_an_organization_header_to_open_professional_tasks(self) -> None:
        owner = self.registered_child()
        child_id = owner.child.child_id
        headers = {"X-Organization-ID": str(uuid4())}
        listed = owner.client.get(ASSESSMENTS, params={"childId": child_id}, headers=headers)
        self.assertEqual(listed.status_code, 403, listed.text)
        self.assertEqual(listed.json()["error"]["code"], "GRANT_DENIED")
        self.assertNotIn("data", listed.json())
        scales = owner.client.get(f"{ASSESSMENTS}/scales", params={"childId": child_id}, headers=headers)
        self.assertEqual(scales.status_code, 403, scales.text)
        self.assertNotIn("data", scales.json())


class AssessmentScopeTests(AssessmentCase):
    def test_current_organization_and_assessment_grant_are_rechecked_for_existing_tasks(self) -> None:
        self.share(self.family, ("plan.write", "report.read"))
        denied = self.staff.client.get(
            ASSESSMENTS, params={"childId": self.family.child.child_id}, headers=self.org_headers
        )
        self.assertEqual(denied.status_code, 403, denied.text)

        authorized = self.registered_child()
        original_grant = self.grant_assessment(authorized)
        task_id = self.create_task(self.demonstration(), authorized.child.child_id)
        detail = f"{ASSESSMENTS}/{task_id}"
        allowed = self.staff.client.get(detail, headers=self.org_headers)
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual(allowed.json()["data"]["assessment"]["childId"], authorized.child.child_id)
        other_org = self.organization("对照机构")
        self.prepare_therapist(other_org)
        other = self.staff.client.get(detail, headers={"X-Organization-ID": other_org})
        self.assertEqual(other.status_code, 404, other.text)
        self.assertNotIn("data", other.json())

        revoked = original_grant.model_copy(update={"status": "revoked", "expected_revision": 2})
        self.save_grant(authorized, self.org_id, revoked)
        for response in (
            self.staff.client.get(detail, headers=self.org_headers),
            self.staff.client.post(
                f"{detail}/transition",
                json={"action": "start", "expectedRevision": 1},
                headers=self.staff.headers(self.org_id),
            ),
        ):
            self.assertEqual(response.status_code, 403, response.text)
            self.assertNotIn("data", response.json())
