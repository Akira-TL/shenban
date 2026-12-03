import json
from datetime import timedelta
from uuid import uuid4

from httpx import Response

from tests.product.children.test_staff_directory import Account
from tests.product.reports.support import ReportCase


def install_qualifications(case: ReportCase, revision: int = 1) -> None:
    starts = (case.now - timedelta(hours=1)).isoformat()
    expires = (case.now + timedelta(hours=1)).isoformat()
    qualifications = []
    for account, action in ((case.reviewer, "review"), (case.signer, "sign")):
        who = account.client.get("/api/v1/me").json()["data"]
        qualifications.append(
            {
                "qualificationRef": str(uuid4()),
                "userId": who["userId"],
                "identityProvider": who["identityProvider"],
                "identitySubject": who["identitySubject"],
                "actions": [action],
                "validFrom": starts,
                "expiresAt": expires,
            }
        )
    policy = {
        "approvals": [
            {
                "orgId": case.org_id,
                "policyRef": str(uuid4()),
                "policyRevision": revision,
                "purpose": "rehabilitation_support_record",
                "validFrom": starts,
                "expiresAt": expires,
                "qualifications": qualifications,
            }
        ],
    }
    staging = case.approvals_path.with_suffix(".incoming")
    staging.write_text(json.dumps(policy), encoding="utf-8")
    staging.chmod(0o400)
    staging.replace(case.approvals_path)


class ReportReviewTests(ReportCase):
    @property
    def path(self) -> str:
        return f"/api/v1/reports/{self.report_id}"

    def test_working_version_is_independently_reviewed_and_editing_invalidates_approval(self) -> None:
        guardian_rows = self.family.client.get(f"/api/v1/children/{self.family.child.child_id}/reports")
        self.assertEqual(guardian_rows.status_code, 200, guardian_rows.text)
        self.assertEqual(guardian_rows.json()["data"], [])
        draft = self.staff.client.get(f"{self.path}/draft", headers=self.org_headers)
        self.assertEqual(draft.status_code, 200, draft.text)
        initial = draft.json()["data"]
        self.assertEqual(initial["scores"][0]["value"], 1.5)
        self.assertEqual(initial["scoreSource"]["scaleVersionId"], str(self.scale.scale_version_id))
        self.assertIsNone(initial["conclusion"])
        version_path = f"/api/v1/report-versions/{initial['reportVersionId']}"
        self.assertEqual(self.family.client.get(version_path).status_code, 404)
        forged = self.staff.client.patch(
            f"{self.path}/draft",
            json={"expectedRevision": 1, "conclusion": "实际录入的文字", "scoresRef": str(uuid4())},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(forged.status_code, 422, forged.text)
        saved = self.staff.client.patch(
            f"{self.path}/draft",
            json={"expectedRevision": 1, "conclusion": "实际录入的文字"},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        report = saved.json()["data"]
        self.assertEqual(
            (report["revision"], report["authorId"], report["scores"]), (2, self.staff.user_id, initial["scores"])
        )

        submitted = self.review(self.staff, "submit", 2)
        self.assertEqual(submitted.status_code, 200, submitted.text)
        self.assertEqual(submitted.json()["data"]["status"], "in_review")
        own_review = self.review(self.staff, "approve", 3)
        self.assertEqual(own_review.status_code, 403, own_review.text)
        absent_policy = self.review(self.reviewer, "approve", 3)
        self.assertEqual(absent_policy.status_code, 503, absent_policy.text)
        install_qualifications(self)
        stale = self.review(self.reviewer, "approve", 2)
        self.assertEqual((stale.status_code, stale.json()["error"]["currentRevision"]), (409, 3))

        missing_reason = self.review(self.reviewer, "return", 3)
        self.assertEqual(missing_reason.status_code, 422, missing_reason.text)
        returned = self.review(self.reviewer, "return", 3, "请写明观察条件")
        self.assertEqual(returned.status_code, 200, returned.text)
        self.assertEqual(returned.json()["data"]["returnReason"], "请写明观察条件")
        first_edit = "补充连续两次观察的环境"
        updated = self.staff.client.patch(
            f"{self.path}/draft",
            json={"expectedRevision": 4, "conclusion": first_edit},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(self.review(self.staff, "submit", 5).status_code, 200)
        reviewed = self.review(self.reviewer, "approve", 6)
        self.assertEqual(reviewed.status_code, 200, reviewed.text)
        approved = reviewed.json()["data"]
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["reviewedBy"], self.reviewer.user_id)
        self.assertEqual(approved["conclusion"], first_edit)
        self.assertRegex(approved["snapshotHash"], r"^[0-9a-f]{64}$")
        edited = self.staff.client.patch(
            f"{self.path}/draft",
            json={"expectedRevision": 7, "conclusion": "重新编辑后须再次复核"},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        reopened = edited.json()["data"]
        self.assertEqual((reopened["version"], reopened["revision"], reopened["status"]), (1, 8, "draft"))
        self.assertIsNone(reopened["reviewedBy"])
        self.assertIsNone(reopened["snapshotHash"])
        self.assertEqual(self.family.client.get(version_path).status_code, 404)

    def review(self, actor: Account, action: str, revision: int, reason: str | None = None) -> Response:
        payload: dict[str, str | int] = {"action": action, "version": 1, "expectedRevision": revision}
        if reason is not None:
            payload["reason"] = reason
        response: Response = actor.client.post(f"{self.path}/review", json=payload, headers=actor.headers(self.org_id))
        return response
