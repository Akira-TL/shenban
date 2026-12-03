from datetime import UTC, datetime

from tests.product.child_workspace.support import WorkspaceCase


class ObservationRoutesTests(WorkspaceCase):
    def test_family_week_follows_local_midnight_and_saved_data_can_be_read(self) -> None:
        self.now = datetime(2026, 12, 6, 16, 0, tzinfo=UTC)
        owner = self.registered_child()
        route = f"/api/v1/children/{owner.child.child_id}/observations"

        saved = owner.client.post(
            route,
            json={"date": "2026-12-06", "text": "  今天愿意主动问好。\n多练习了一次。  "},
            headers=owner.headers(),
        )
        self.assertEqual(saved.status_code, 201, saved.text)
        note = saved.json()["data"]
        self.assertEqual(note["authorId"], owner.actor_id)
        self.assertEqual(note["childId"], owner.child.child_id)
        self.assertEqual(note["revision"], 1)
        self.assertEqual(note["date"], "2026-12-06")
        self.assertEqual(note["text"], "今天愿意主动问好。\n多练习了一次。")
        self.assertEqual(saved.headers["Cache-Control"], "no-store")

        previous = owner.client.get(route, params={"week": "previous"})
        self.assertEqual(previous.status_code, 200, previous.text)
        self.assertEqual(previous.json()["data"], [note])
        self.assertEqual(previous.json()["meta"]["today"], "2026-12-07")
        self.assertEqual(
            previous.json()["meta"]["period"],
            {"start": "2026-11-30", "end": "2026-12-06", "timezone": "Asia/Shanghai"},
        )
        current = owner.client.get(route, params={"week": "current"})
        self.assertEqual(current.status_code, 200, current.text)
        self.assertEqual(current.json()["data"], [])
        self.assertEqual(
            current.json()["meta"]["period"],
            {"start": "2026-12-07", "end": "2026-12-13", "timezone": "Asia/Shanghai"},
        )

    def test_revision_checks_preserve_server_data_and_retry_returns_the_original_receipt(self) -> None:
        owner = self.registered_child()
        route = f"/api/v1/children/{owner.child.child_id}/observations"
        original = {"date": "2026-12-01", "text": "练习先打招呼"}
        first_key = owner.headers()
        saved = owner.client.post(route, json=original, headers=first_key)
        self.assertEqual(saved.status_code, 201, saved.text)
        first = saved.json()["data"]
        detail = f"{route}/{first['observationId']}"
        change = {"date": "2026-11-30", "text": "先问好，之后主动道别", "expectedRevision": 1}
        edit_key = owner.headers()

        edited = owner.client.patch(detail, json=change, headers=edit_key)
        self.assertEqual(edited.status_code, 200, edited.text)
        second = edited.json()["data"]
        self.assertEqual(second["revision"], 2)
        self.assertEqual(second["date"], "2026-11-30")
        self.assertEqual(second["text"], "先问好，之后主动道别")
        self.assertEqual(second["observationId"], first["observationId"])
        self.assertEqual(second["authorId"], first["authorId"])
        self.assertEqual(edited.json()["meta"]["revision"], 2)

        stale = owner.client.patch(detail, json=change, headers=owner.headers())
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["error"]["code"], "REVISION_CONFLICT")
        self.assertEqual(stale.json()["error"]["currentRevision"], 2)
        mismatch = owner.client.post(route, json={**original, "text": "其他内容"}, headers=first_key)
        self.assertEqual(mismatch.status_code, 409, mismatch.text)
        self.assertEqual(mismatch.json()["error"]["code"], "IDEMPOTENCY_MISMATCH")
        recovered = owner.client.post(route, json=original, headers=first_key)
        self.assertEqual(recovered.status_code, 201, recovered.text)
        self.assertEqual(recovered.json()["data"], first)
        repeated = owner.client.patch(detail, json=change, headers=edit_key)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(repeated.json()["data"], second)
        found = owner.client.get(detail)
        self.assertEqual(found.status_code, 200, found.text)
        self.assertEqual(found.json()["data"], second)
        self.assertEqual(found.json()["meta"]["revision"], 2)
        old_date = owner.client.get(route, params={"start": "2026-12-01"})
        self.assertEqual(old_date.status_code, 200, old_date.text)
        self.assertEqual(old_date.json()["data"], [])

    def test_rejects_future_and_blank_input_and_binds_the_cursor_to_the_child_and_dates(self) -> None:
        owner = self.registered_child()
        sibling = self.sibling(owner)
        route = f"/api/v1/children/{owner.child.child_id}/observations"
        sibling_route = f"/api/v1/children/{sibling.child_id}/observations"
        for observed_date, text, expected in (
            ("2026-12-02", "日期比家庭今天晚", "date"),
            ("20261201", "缺少日期分隔符", "date"),
            ("2026-12-01", " \n  ", "text"),
            ("2026-12-01", "好" * 2001, "text"),
        ):
            invalid = owner.client.post(route, json={"date": observed_date, "text": text}, headers=owner.headers())
            self.assertEqual(invalid.status_code, 422, invalid.text)
            field = invalid.json()["error"]["fieldErrors"][0]["field"]
            self.assertEqual(field, expected)
        self.assertEqual(owner.client.get(route).json()["data"], [])

        for observed_date, text in (("2026-11-30", "上一次练习"), ("2026-12-01", "好" * 2000)):
            saved = owner.client.post(route, json={"date": observed_date, "text": text}, headers=owner.headers())
            self.assertEqual(saved.status_code, 201, saved.text)
        result = owner.client.get(route, params={"week": "current", "limit": 1})
        self.assertEqual(result.status_code, 200, result.text)
        first = result.json()
        self.assertTrue(first["meta"]["hasMore"])
        self.assertEqual(first["data"][0]["date"], "2026-12-01")
        cursor = first["meta"]["nextCursor"]
        last = owner.client.get(route, params={"week": "current", "cursor": cursor, "limit": 1})
        self.assertEqual(last.status_code, 200, last.text)
        self.assertEqual([item["text"] for item in last.json()["data"]], ["上一次练习"])
        self.assertFalse(last.json()["meta"]["hasMore"])
        mixed = owner.client.get(route, params={"week": "current", "start": "2026-12-01"})
        self.assertEqual(mixed.status_code, 422, mixed.text)
        for address, week in ((sibling_route, "current"), (route, "previous")):
            refused = owner.client.get(address, params={"week": week, "cursor": cursor})
            self.assertEqual(refused.status_code, 422, refused.text)
            self.assertNotIn("data", refused.json())

    def test_each_observation_request_rechecks_the_child_and_current_service_consent(self) -> None:
        owner = self.registered_child()
        stranger = self.registered_child()
        route = f"/api/v1/children/{owner.child.child_id}/observations"
        wrong_scope = f"/api/v1/children/{stranger.child.child_id}/observations"
        body = {"date": "2026-12-01", "text": "今天先指图再表达"}
        saved = owner.client.post(route, json=body, headers=owner.headers())
        self.assertEqual(saved.status_code, 201, saved.text)
        observation_id = saved.json()["data"]["observationId"]
        detail = f"{route}/{observation_id}"
        for response in (
            stranger.client.get(route),
            stranger.client.get(detail),
            stranger.client.get(f"{wrong_scope}/{observation_id}"),
            stranger.client.patch(detail, json={**body, "expectedRevision": 1}, headers=stranger.headers()),
        ):
            self.assertEqual(response.status_code, 404, response.text)
            self.assertNotIn("data", response.json())
        self.assertEqual(stranger.client.get(wrong_scope).json()["data"], [])

        consents = owner.client.get(f"/api/v1/children/{owner.child.child_id}/consents").json()["data"]
        service = next(item for item in consents if item["purpose"] == "service")
        revoked = owner.client.post(
            f"/api/v1/consents/{service['consentId']}/revoke",
            json={"reason": "本机验证必要授权状态", "expectedRevision": service["revision"]},
            headers=owner.headers(),
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        for response in (
            owner.client.get(route),
            owner.client.get(detail),
            owner.client.post(route, json=body, headers=owner.headers()),
            owner.client.patch(detail, json={**body, "expectedRevision": 1}, headers=owner.headers()),
        ):
            self.assertEqual(response.status_code, 403, response.text)
            self.assertNotIn("data", response.json())
