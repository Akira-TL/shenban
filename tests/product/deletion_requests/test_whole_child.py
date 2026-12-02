from uuid import UUID, uuid4

from shenban.product.database import connect
from shenban.product.identity import issue_credential
from tests.product.deletion_requests.support import REQUESTS, wait_for_deletion
from tests.product.expression_sessions.support import ExpressionCase
from tests.product.families.acceptance.support import AcceptanceCase


class WholeChildDeletionTests(ExpressionCase):
    def test_archived_child_without_recordings_can_be_erased_and_keeps_a_scoped_receipt(self) -> None:
        owner = self.registered_child()
        other = self.another_child(owner)
        identifier = owner.child.child_id
        path = f"/api/v1/children/{identifier}"
        archive = owner.client.post(
            path + "/archive",
            json={"reason": "测试归档后的最小儿童档案", "expectedRevision": owner.child.revision},
            headers=owner.headers(),
        )
        self.assertEqual(archive.status_code, 200, archive.text)
        request = {"childId": identifier, "resourceTypes": ["child_profile"]}
        fresh = issue_credential(self.settings, owner.actor_id, clock=lambda: self.now).credential
        confirmed = owner.client.post(
            REQUESTS + "/verification", json={**request, "credential": fresh}, headers=owner.headers()
        )
        self.assertEqual(confirmed.status_code, 201, confirmed.text)
        payload = {
            **request,
            "reason": "测试完整档案处置",
            "guardianProofRef": confirmed.json()["data"]["guardianProofRef"],
        }
        key = str(uuid4())
        accepted = owner.client.post(REQUESTS, json=payload, headers=owner.headers(key))
        self.assertEqual(accepted.status_code, 202, accepted.text)
        job_id = UUID(accepted.json()["data"]["job"]["jobId"])
        result = wait_for_deletion(self, owner, job_id)
        self.assertEqual(result.status, "succeeded", result.error_code)
        self.assertEqual(owner.client.get(path).status_code, 404)
        self.assertEqual(owner.client.get(f"/api/v1/children/{other.child.child_id}").status_code, 200)
        self.assertEqual(owner.client.post(REQUESTS, json=payload, headers=owner.headers(key)).status_code, 202)
        recent = owner.client.get(REQUESTS + "/latest", params={"childId": identifier})
        self.assertEqual(recent.json()["data"]["job"]["jobId"], str(job_id))
        list_result = owner.client.get(REQUESTS + "/subjects").json()["data"]
        deleted = next(entry for entry in list_result if entry["childId"] == identifier)
        self.assertEqual((deleted["state"], deleted["nickname"]), ("erased", "已删除儿童档案"))
        with connect(self.settings) as connection:
            row = connection.execute(
                "SELECT nickname,birth_date,age_years,avatar_asset_id FROM product_children WHERE child_id=?",
                (identifier,),
            ).fetchone()
            self.assertEqual(row, ("已删除儿童档案", None, None, None))
            self.assertFalse(connection.execute("PRAGMA foreign_key_check").fetchall())


class WholeChildFamilyTests(AcceptanceCase):
    def test_whole_erasure_removes_accepted_invitation_and_co_guardian_access(self) -> None:
        invitation = self.invited()
        proof = self.acceptance_body(invitation)
        accepted = self.accepted(invitation.invitation_id, proof).data
        child = self.owner.child.child_id
        history = self.history_path(invitation.invitation_id, accepted.operation_id)
        self.assertEqual(self.recipient.get(f"/api/v1/children/{child}").status_code, 200)
        self.assertEqual(self.recipient.get(history).status_code, 200)
        scope = {"childId": child, "resourceTypes": ["child_profile"]}
        fresh = issue_credential(self.settings, self.owner.actor_id, clock=self.clock).credential
        verify = self.owner.client.post(
            REQUESTS + "/verification", json={**scope, "credential": fresh}, headers=self.owner.headers()
        )
        self.assertEqual(verify.status_code, 201, verify.text)
        reply = self.owner.client.post(
            REQUESTS,
            json={**scope, "reason": "合成家庭关系处置", "guardianProofRef": verify.json()["data"]["guardianProofRef"]},
            headers=self.owner.headers(),
        )
        self.assertEqual(reply.status_code, 202, reply.text)
        receipt = wait_for_deletion(self, self.owner, UUID(reply.json()["data"]["job"]["jobId"]))
        self.assertEqual(receipt.status, "succeeded", receipt.error_code)
        self.assertIn(self.recipient.get(f"/api/v1/children/{child}").status_code, (403, 404))
        self.assertEqual(self.recipient.get(history).status_code, 404)
        found = self.recipient.get(REQUESTS + "/subjects").json()["data"]
        self.assertNotIn(child, [row["childId"] for row in found])
        counts = self.acceptance_counts()
        self.assertEqual((counts.acceptances, counts.permissions, counts.operations), (0, 0, 0))
        with connect(self.settings) as connection:
            self.assertFalse(connection.execute("PRAGMA foreign_key_check").fetchall())
