import os
from datetime import timedelta
from typing import Literal
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from shenban.product.contents.models import AgeRange, CompletionPolicy, PracticeItem
from shenban.product.contents.package import ContentPackage
from shenban.product.identity import issue_credential
from shenban.product.identity.models import IdentityResponse
from tests.product.plans.support import PlanCase
from tests.product.support import ChildFixture

SESSIONS = "/api/v1/training-sessions"


class PracticeCase(PlanCase):
    def setUp(self) -> None:
        self.enterContext(patch.dict(os.environ, {"SHENBAN_SYNTHETIC_PLAN_PUBLISH": "1"}))
        super().setUp()
        self.day = self.now.astimezone(ZoneInfo("Asia/Shanghai")).date()

    def course(
        self,
        number: int = 51,
        *,
        evidence: Literal["processed_recording", "validated_attempt"] | None = None,
        optional_second: bool = False,
    ) -> tuple[ContentPackage, tuple[PracticeItem, PracticeItem]]:
        package = self.material("phoneme", number=number, category="initials")
        image = self.media(number + 1, "image")
        audio = self.media(number + 1, "audio")
        second_audio = self.media(number + 2, "audio")
        first = PracticeItem(
            kind="phoneme",
            item_id=uuid4(),
            text="b",
            pinyin="b",
            phonemes=("b",),
            mouth_hint="本机合成测试的口型文字",
            audio_asset_id=audio.asset_id,
            image_asset_id=image.asset_id,
        )
        second = first.model_copy(
            update={
                "item_id": uuid4(),
                "text": "p",
                "pinyin": "p",
                "phonemes": ("p",),
                "audio_asset_id": second_audio.asset_id,
            }
        )
        content = package.model_copy(
            update={
                "age_range": AgeRange(min_years=5, max_years=12),
                "items": (first, second),
                "files": (*package.files, image, audio, second_audio),
                "completion_policy": CompletionPolicy(
                    completion_policy_id=uuid4(),
                    required_item_ids=(first.item_id,) if optional_second else (first.item_id, second.item_id),
                    skippable_item_ids=(second.item_id,) if optional_second else (),
                    condition="每题提交有效练习",
                    evidence=evidence,
                ),
            }
        )
        self.publish(content)
        return content, (first, second)

    def assigned(self, content: ContentPackage) -> str:
        scheduled = self.task(content)
        scheduled["weekdayMask"], scheduled["days"] = 127, 7
        body = self.plan_body(scheduled)
        body["startDate"], body["endDate"] = self.day.isoformat(), (self.day + timedelta(days=3)).isoformat()
        created = self.owner.client.post(self.child_plans, json=body, headers=self.owner.headers())
        self.assertEqual(created.status_code, 201, created.text)
        path = f"/api/v1/plans/{created.json()['data']['planId']}"
        preview = self.owner.client.get(path + "/publish-preview", params={"effectiveDate": self.day.isoformat()})
        self.assertEqual(preview.status_code, 200, preview.text)
        view = preview.json()["data"]
        published = self.owner.client.post(
            path + "/publish",
            json={
                "expectedRevision": view["revision"],
                "effectiveAt": view["effectiveAt"],
                "previewHash": view["previewHash"],
            },
            headers=self.owner.headers(),
        )
        self.assertEqual(published.status_code, 201, published.text)
        task = self.owner.client.get(f"/api/v1/children/{self.owner.child.child_id}/task-instances")
        self.assertEqual(task.status_code, 200, task.text)
        return str(task.json()["data"][0]["taskInstanceId"])

    def child_actor(self, owner: ChildFixture) -> ChildFixture:
        client = self.enterContext(self.client())
        temporary = issue_credential(self.settings, owner.actor_id, clock=lambda: self.now)
        login = client.post("/api/v1/session/login", json={"credential": temporary.credential})
        self.assertEqual(login.status_code, 200, login.text)
        parent = IdentityResponse.model_validate_json(login.content)
        opened = client.post(
            "/api/v1/session/child",
            json={"childId": owner.child.child_id, "confirmed": True},
            headers={"X-CSRF-Token": parent.meta.csrf_token},
        )
        self.assertEqual(opened.status_code, 200, opened.text)
        identity = IdentityResponse.model_validate_json(client.get("/api/v1/me").content)
        return ChildFixture(client, identity.data.user_id, identity.meta.csrf_token, owner.child)
