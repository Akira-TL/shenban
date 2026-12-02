from datetime import datetime, timedelta

from .support import EXPORTS, ExportCase


class DownloadTests(ExportCase):
    def test_download_uses_saved_records_and_whitelisted_fields_for_current_child(self) -> None:
        parent = self.registered_child()
        daily = self.save_expression(parent, "我想休息一下。")
        self.now += timedelta(minutes=1)
        training = self.save_expression(parent, "我想训练。")
        changed = parent.client.patch(
            f"/api/v1/expression-records/{training}",
            json={"confirmedText": "今天想做练习。", "category": "training", "expectedRevision": 1},
            headers=parent.headers(),
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        self.save_expression(self.another_child(parent), "另一个孩子的记录。")

        client = parent.client
        identifier = self.submit(client, parent)
        reply = self.terminal(client, identifier).json()["data"]
        self.assertEqual(reply["status"], "completed")
        self.assertIsNotNone(reply["fileRef"])
        self.assertEqual(reply["requesterId"], parent.actor_id)
        self.assertEqual(reply["filterSnapshot"], {})
        self.assertEqual(reply["purpose"], "家庭记录核对")

        response = client.get(f"{EXPORTS}/{identifier}/download")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "application/json")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertTrue(response.headers["content-disposition"].startswith('attachment; filename="'))
        artifact = response.json()
        self.assertEqual(artifact["version"], 1)
        self.assertEqual(datetime.fromisoformat(artifact["generatedAt"]), self.now)
        self.assertEqual(artifact["scope"]["childId"], parent.child.child_id)
        self.assertEqual(artifact["scope"]["resourceType"], "expression_records")
        self.assertEqual(artifact["scope"]["filterSnapshot"], {})
        rows = artifact["records"]
        self.assertEqual([row["recordId"] for row in rows], [training, daily])
        for row in rows:
            self.assertEqual(
                set(row),
                {"recordId", "childId", "occurredAt", "rawText", "confirmedText", "category", "durationMs", "revision"},
            )
        self.assertEqual(rows[0]["confirmedText"], "今天想做练习。")
        self.assertEqual(rows[0]["category"], "training")
        self.assertEqual(rows[0]["revision"], 2)
        self.assertEqual(rows[1]["confirmedText"], "我想休息一下。")
        self.assertEqual(rows[1]["category"], "daily")

    def test_selects_requested_category_text_and_family_date(self) -> None:
        self.now = self.now.replace(hour=15, minute=58)
        owner = self.registered_child()
        match = self.save_expression(owner, "我想喝温水。")
        self.save_expression(owner, "今天还有温水。")
        self.now += timedelta(minutes=4)
        next_day = self.save_expression(owner, "请给我一些温水。")
        for record in (match, next_day):
            changed = owner.client.patch(
                f"/api/v1/expression-records/{record}",
                json={"expectedRevision": 1, "category": "training"},
                headers=owner.headers(),
            )
            self.assertEqual(changed.status_code, 200, changed.text)
        client = owner.client
        body = self.body(owner)
        body["filters"] = {"category": "training", "q": " 温水 ", "start": "2026-12-01", "end": "2026-12-01"}
        identifier = self.submit(client, owner, body)
        self.assertEqual(self.terminal(client, identifier).json()["data"]["status"], "completed")
        response = client.get(f"{EXPORTS}/{identifier}/download")
        self.assertEqual(response.status_code, 200, response.text)
        artifact = response.json()
        self.assertEqual([row["recordId"] for row in artifact["records"]], [match])
        self.assertEqual(artifact["scope"]["timezone"], "Asia/Shanghai")
        self.assertEqual(
            artifact["scope"]["filterSnapshot"],
            {"category": "training", "q": "温水", "start": "2026-12-01", "end": "2026-12-01"},
        )
