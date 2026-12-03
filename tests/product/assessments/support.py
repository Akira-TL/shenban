from datetime import datetime
from functools import cached_property

from fastapi import FastAPI
from fastapi.testclient import TestClient

from shenban.product.assessment_scales.models import AssessmentType, ScaleSnapshot
from shenban.product.assessment_scales.publisher import LocalAssessmentScalePublisher
from shenban.product.grants.models import GrantScope, SaveGrant
from tests.product.assessment_scales.support import engineering_approval, engineering_scale, write_material
from tests.product.children.test_staff_directory import StaffDirectoryCase
from tests.product.support import ChildFixture

ASSESSMENTS = "/api/v1/assessments"


class AssessmentCase(StaffDirectoryCase):
    staff_actions: tuple[GrantScope, ...] = ("plan.read", "plan.write", "report.read", "assessment.write")

    @cached_property
    def application(self) -> FastAPI:
        app = super().client().app
        assert isinstance(app, FastAPI)
        return app

    def client(self) -> TestClient:
        return TestClient(self.application, base_url="https://testserver")

    def demonstration(self, kind: AssessmentType = "articulation", expires_at: datetime | None = None) -> ScaleSnapshot:
        scale = engineering_scale(kind)
        approval = engineering_approval(scale, self.now)
        if expires_at is not None:
            approval = approval.model_copy(update={"expires_at": expires_at})
        publisher = LocalAssessmentScalePublisher(self.settings, lambda: self.now)
        return publisher.publish(*write_material(self.root, scale, approval))

    def grant_assessment(self, owner: ChildFixture | None = None) -> SaveGrant:
        guardian = owner or self.family
        configured = self.configure_grant(guardian, ("assessment.write",))
        self.save_grant(guardian, self.org_id, configured)
        enabled = configured.model_copy(
            update={"status": "active", "expected_revision": 1, "confirm_assessment_write": True}
        )
        self.save_grant(guardian, self.org_id, enabled)
        return enabled

    def create_task(self, scale: ScaleSnapshot, child_id: str | None = None) -> str:
        result = self.staff.client.post(
            ASSESSMENTS,
            json={
                "childId": child_id or self.family.child.child_id,
                "type": scale.type,
                "scaleVersionId": str(scale.scale_version_id),
                "reason": "工程联调",
            },
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(result.status_code, 201, result.text)
        return str(result.json()["data"]["assessmentId"])
