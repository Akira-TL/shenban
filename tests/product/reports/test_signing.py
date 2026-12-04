from shenban.product.access import ProductAccess
from tests.product.reports.support import ReportCase
from tests.product.reports.test_review import install_qualifications


class ReportSigningTests(ReportCase):
    def test_sign_requires_current_independent_approval_and_keeps_exact_history(self) -> None:
        from shenban.product.notifications.worker import deliver_next_report

        root = f"/api/v1/reports/{self.report_id}"
        family_path = f"/api/v1/children/{self.family.child.child_id}"
        conclusion = "首次观察见到两次回答"
        save = self.staff.client.patch(
            f"{root}/draft",
            json={"conclusion": conclusion, "expectedRevision": 1},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(save.status_code, 200, save.text)
        attempted = self.signer.client.post(
            f"{root}/sign",
            json={"version": 1, "expectedRevision": 2, "snapshotHash": "0" * 64},
            headers=self.signer.headers(self.org_id),
        )
        self.assertEqual(attempted.status_code, 409, attempted.text)
        self.assertEqual(self.family.client.get(f"{family_path}/reports").json()["data"], [])

        install_qualifications(self)
        approval = self.approve(root, 2)
        rejected = self.signer.client.post(
            f"{root}/sign",
            json={"version": 1, "expectedRevision": 4, "snapshotHash": "0" * 64},
            headers=self.signer.headers(self.org_id),
        )
        self.assertEqual(rejected.status_code, 409, rejected.text)
        install_qualifications(self, revision=2)
        old_policy = self.signer.client.post(
            f"{root}/sign",
            json={"version": 1, "expectedRevision": 4, "snapshotHash": approval},
            headers=self.signer.headers(self.org_id),
        )
        self.assertEqual(old_policy.status_code, 409, old_policy.text)
        approval = self.approve(root, 4)
        body = {"version": 1, "expectedRevision": 6, "snapshotHash": approval}
        key = self.signer.headers(self.org_id)
        response = self.signer.client.post(f"{root}/sign", json=body, headers=key)
        self.assertEqual(response.status_code, 200, response.text)
        signed = response.json()["data"]
        self.assertEqual((signed["status"], signed["revision"], signed["signedBy"]), ("signed", 7, self.signer.user_id))
        self.assertEqual(signed["reviewedBy"], self.reviewer.user_id)
        self.assertEqual(signed["snapshotHash"], approval)
        self.assertIsNotNone(signed["signedAt"])
        returned = self.signer.client.post(f"{root}/sign", json=body, headers=key)
        self.assertEqual(returned.status_code, 200, returned.text)
        self.assertEqual(returned.json()["data"], signed)

        version_path = f"/api/v1/report-versions/{signed['reportVersionId']}"
        original = self.family.client.get(version_path)
        self.assertEqual(original.status_code, 200, original.text)
        snapshot = original.json()["data"]
        self.assertEqual(snapshot, {**signed, "actions": []})
        self.assertEqual(snapshot["conclusion"], conclusion)
        blocked = self.family.client.patch(
            f"{root}/draft",
            json={"conclusion": "家长改写签发结论", "expectedRevision": 7},
            headers=self.family.headers(),
        )
        self.assertEqual(blocked.status_code, 403, blocked.text)

        observation_path = f"{family_path}/observations"
        period = signed["period"]
        dates = {"start": period["start"], "end": period["end"]}

        def assert_report_unchanged() -> None:
            exact = self.family.client.get(version_path)
            self.assertEqual(exact.status_code, 200, exact.text)
            self.assertEqual(exact.json()["data"], snapshot)
            reports = self.family.client.get(f"{family_path}/reports", params=dates)
            self.assertEqual(reports.status_code, 200, reports.text)
            self.assertEqual(reports.json()["data"], [snapshot])

        observation_date = dates["start"]
        observation_text = "独立家庭观察"
        note = self.family.client.post(
            observation_path,
            json={"date": observation_date, "text": observation_text},
            headers=self.family.headers(),
        )
        self.assertEqual(note.status_code, 201, note.text)
        created = note.json()["data"]
        self.assertEqual(created["childId"], self.family.child.child_id)
        self.assertEqual(created["authorId"], self.family.actor_id)
        self.assertEqual(
            (created["date"], created["text"], created["revision"]), (observation_date, observation_text, 1)
        )
        assert_report_unchanged()

        revised_text = "修订后的独立家庭观察"
        edit = self.family.client.patch(
            f"{observation_path}/{created['observationId']}",
            json={"date": observation_date, "text": revised_text, "expectedRevision": 1},
            headers=self.family.headers(),
        )
        self.assertEqual(edit.status_code, 200, edit.text)
        revised = {**created, "text": revised_text, "revision": 2}
        self.assertEqual(edit.json()["data"], revised)
        observations = self.family.client.get(observation_path, params=dates)
        self.assertEqual(observations.status_code, 200, observations.text)
        self.assertEqual(observations.json()["data"], [revised])
        assert_report_unchanged()

        deliver_next_report(ProductAccess(self.settings, lambda: self.now))
        inbox = self.family.client.get("/api/v1/notifications")
        self.assertEqual(inbox.status_code, 200, inbox.text)
        (notice,) = [item for item in inbox.json()["data"] if item["eventType"] == "report.signed"]
        self.assertEqual(notice["eventId"], signed["notificationEventId"])
        self.assertEqual((notice["resourceId"], notice["resourceVersion"]), (signed["reportVersionId"], 1))

        correction = self.staff.client.patch(
            f"{root}/draft",
            json={"conclusion": "更正观察说明", "expectedRevision": 7},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(correction.status_code, 200, correction.text)
        newer = correction.json()["data"]
        self.assertEqual((newer["version"], newer["status"]), (2, "draft"))
        self.assertNotEqual(newer["reportVersionId"], signed["reportVersionId"])
        self.assertEqual(self.family.client.get(version_path).json()["data"], snapshot)

    def approve(self, root: str, revision: int) -> str:
        posted = self.staff.client.post(
            f"{root}/review",
            json={"version": 1, "expectedRevision": revision, "action": "submit"},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(posted.status_code, 200, posted.text)
        reviewed = self.reviewer.client.post(
            f"{root}/review",
            json={"version": 1, "expectedRevision": revision + 1, "action": "approve"},
            headers=self.reviewer.headers(self.org_id),
        )
        self.assertEqual(reviewed.status_code, 200, reviewed.text)
        return str(reviewed.json()["data"]["snapshotHash"])
