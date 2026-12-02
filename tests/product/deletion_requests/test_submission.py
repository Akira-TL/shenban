from time import monotonic, sleep
from uuid import uuid4

from shenban.product.database import connect
from shenban.product.identity import issue_credential
from tests.product.expression_exports.support import EXPORTS, ExportCase
from tests.product.support import ChildFixture

REQUESTS = "/api/v1/deletion-requests"


class DeletionSubmissionTests(ExportCase):
    def proof(self, owner: ChildFixture) -> str:
        fresh = issue_credential(self.settings, owner.actor_id, clock=lambda: self.now)
        response = owner.client.post(
            f"{REQUESTS}/verification",
            json={
                "childId": owner.child.child_id,
                "resourceTypes": ["expression_records"],
                "credential": fresh.credential,
            },
            headers=owner.headers(),
        )
        self.assertEqual(response.status_code, 201, response.text)
        return str(response.json()["data"]["guardianProofRef"])

    def wait_for_receipt(self, owner: ChildFixture, job_id: str) -> str:
        deadline = monotonic() + 8
        while monotonic() < deadline:
            latest = owner.client.get(f"{REQUESTS}/{job_id}")
            self.assertEqual(latest.status_code, 200, latest.text)
            if latest.json()["data"]["job"]["status"] in ("succeeded", "failed"):
                return latest.text
            sleep(0.04)
        self.fail("未读到资料处置终态回执")

    def test_verified_request_replays_but_only_erases_its_actual_expression_data_once(self) -> None:
        owner = self.registered_child()
        sibling = self.another_child(owner)
        record = self.save_expression(owner, "请关闭这条合成表达。")
        untouched = self.save_expression(sibling, "另一位儿童的表达。")
        records = f"/api/v1/expression-records/{record}"
        original = owner.client.get(records).json()["data"]
        expression = f"/api/v1/children/{owner.child.child_id}/expression-sessions/{original['sessionId']}"
        requested_export = self.body(owner)
        requested_export["filters"] = {"q": "合成表达"}
        requested_export["purpose"] = "检查合成表达"
        export = self.submit(owner.client, owner, requested_export)
        self.assertEqual(self.terminal(owner.client, export).json()["data"]["status"], "completed")

        scope = {"childId": owner.child.child_id, "resourceTypes": ["expression_records"]}
        fresh = issue_credential(self.settings, owner.actor_id, clock=lambda: self.now)
        credential_check = {**scope, "credential": fresh.credential}
        verification = owner.client.post(f"{REQUESTS}/verification", json=credential_check, headers=owner.headers())
        self.assertEqual(verification.status_code, 201, verification.text)
        proof = verification.json()["data"]["guardianProofRef"]
        used = owner.client.post(f"{REQUESTS}/verification", json=credential_check, headers=owner.headers())
        self.assertEqual(used.status_code, 403)
        self.assertEqual(owner.client.get(records).status_code, 200)

        submission = {**scope, "reason": "测试删除", "guardianProofRef": proof}
        cross_child = owner.client.post(
            REQUESTS, json={**submission, "childId": sibling.child.child_id}, headers=owner.headers()
        )
        self.assertEqual(cross_child.status_code, 403, cross_child.text)
        key = str(uuid4())
        accepted = owner.client.post(REQUESTS, json=submission, headers=owner.headers(key))
        self.assertEqual(accepted.status_code, 202, accepted.text)
        result = accepted.json()["data"]
        job = result["job"]
        self.assertEqual(job["status"], "queued")
        self.assertNotIn(proof, accepted.text)
        self.assertEqual(owner.client.get(records).status_code, 404)
        self.assertEqual(owner.client.get(expression).status_code, 404)
        self.assertEqual(owner.client.get(f"{EXPORTS}/{export}/download").status_code, 410)

        self.wait_for_receipt(owner, job["jobId"])
        restored = owner.client.get(f"{REQUESTS}/operations/{key}", params={"childId": owner.child.child_id})
        self.assertEqual(restored.status_code, 200, restored.text)
        current = restored.json()["data"]["job"]
        self.assertEqual(current["status"], "succeeded", restored.text)
        self.assertEqual(current["jobId"], job["jobId"])
        latest = owner.client.get(f"{REQUESTS}/latest", params={"childId": owner.child.child_id})
        self.assertEqual(latest.json()["data"]["job"], current)
        self.assertEqual(current["result"]["expressionRecords"], 1)
        self.assertEqual(current["result"]["expressionSessions"], 1)
        self.assertEqual(current["result"]["expressionExports"], 1)
        self.assertEqual(owner.client.get(f"/api/v1/expression-records/{untouched}").status_code, 200)
        expired = owner.client.get(f"{EXPORTS}/{export}")
        self.assertEqual(expired.status_code, 200, expired.text)
        self.assertNotIn("合成表达", expired.text)
        with connect(self.settings) as connection:
            record_count = connection.execute(
                "SELECT count(*) FROM product_expression_records WHERE record_id=?", (record,)
            ).fetchone()[0]
            version_count = connection.execute(
                "SELECT count(*) FROM product_expression_session_versions WHERE session_id=?", (original["sessionId"],)
            ).fetchone()[0]
        self.assertEqual((record_count, version_count), (0, 0))

        replay = owner.client.post(REQUESTS, json=submission, headers=owner.headers(key))
        self.assertEqual(replay.status_code, 202, replay.text)
        self.assertEqual(replay.json()["data"]["job"]["jobId"], job["jobId"])
        changed = owner.client.post(REQUESTS, json={**submission, "reason": "另一原因"}, headers=owner.headers(key))
        self.assertEqual(changed.status_code, 409)
        self.assertEqual(owner.client.post(REQUESTS, json=submission, headers=owner.headers()).status_code, 403)

    def test_verification_requires_a_fresh_copy_of_the_target_versions(self) -> None:
        owner = self.registered_child()
        identifier = self.save_expression(owner, "准备核对旧版本。")
        proof = self.proof(owner)
        path = f"/api/v1/expression-records/{identifier}"
        updated = owner.client.patch(
            path, json={"expectedRevision": 1, "confirmedText": "已更新这条表达。"}, headers=owner.headers()
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        submission = owner.client.post(
            REQUESTS,
            json={
                "childId": owner.child.child_id,
                "resourceTypes": ["expression_records"],
                "reason": "测试资料修改后拒绝旧核验",
                "guardianProofRef": proof,
            },
            headers=owner.headers(),
        )
        self.assertEqual(submission.status_code, 403, submission.text)
        self.assertEqual(owner.client.get(path).json()["data"]["confirmedText"], "已更新这条表达。")

    def test_database_disposal_failure_leaves_a_receipt_and_access_block(self) -> None:
        owner = self.registered_child()
        identifier = self.save_expression(owner, "让后台遇到真实写入失败。")
        proof = self.proof(owner)
        with connect(self.settings) as connection:
            connection.execute(
                "CREATE TRIGGER reject_deletion_for_test BEFORE DELETE ON product_expression_record_versions "
                "BEGIN SELECT RAISE(ABORT, 'test failure'); END"
            )
        response = owner.client.post(
            REQUESTS,
            json={
                "childId": owner.child.child_id,
                "resourceTypes": ["expression_records"],
                "reason": "隔离库处置失败测试",
                "guardianProofRef": proof,
            },
            headers=owner.headers(),
        )
        self.assertEqual(response.status_code, 202, response.text)
        job = response.json()["data"]["job"]
        self.wait_for_receipt(owner, job["jobId"])
        current = owner.client.get(f"{REQUESTS}/{job['jobId']}").json()["data"]["job"]
        self.assertEqual(
            (current["status"], current["errorCode"], current["result"]), ("failed", "DELETION_STORAGE_CONFLICT", None)
        )
        self.assertEqual(owner.client.get(f"/api/v1/expression-records/{identifier}").status_code, 404)
        with connect(self.settings) as connection:
            count = connection.execute(
                "SELECT count(*) FROM product_expression_records WHERE record_id=?", (identifier,)
            ).fetchone()[0]
        self.assertEqual(count, 1)
