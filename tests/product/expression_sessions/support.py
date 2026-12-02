from typing import Literal, NotRequired, TypedDict
from uuid import UUID

from httpx import Response

from shenban.product.expression_sessions.models import ExpressionSession, SceneChoices
from shenban.product.responses import ApiReply
from shenban.product.scenes.models import SceneView
from tests.product.scenes.support import SceneTestCase
from tests.product.support import ChildFixture


class ExpressionBody(TypedDict):
    source: Literal["text", "phrase", "audio"]
    sceneId: str
    text: NotRequired[str]
    phraseId: NotRequired[str]
    recordingId: NotRequired[str]


def path(child_id: str) -> str:
    return f"/api/v1/children/{child_id}/expression-sessions"


def operation(child_id: str, key: str) -> str:
    return f"/api/v1/children/{child_id}/expression-session-operations/{key}"


class ExpressionCase(SceneTestCase):
    def daily(self, owner: ChildFixture) -> SceneView:
        response = owner.client.get(self.scene_path(owner))
        self.assertEqual(response.status_code, 200)
        scenes = ApiReply[tuple[SceneView, ...]].model_validate_json(response.content).data
        return next(item for item in scenes if item.name == "日常交流" and item.source == "system")

    def choices(self, owner: ChildFixture, scene_id: UUID) -> SceneChoices:
        response = owner.client.get(f"{self.scene_path(owner)}/{scene_id}/phrases")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return ApiReply[SceneChoices].model_validate_json(response.content).data

    def post(self, owner: ChildFixture, body: ExpressionBody, key: str | None = None) -> Response:
        response: Response = owner.client.post(path(owner.child.child_id), json=body, headers=owner.headers(key))
        return response

    def created(self, owner: ChildFixture, body: ExpressionBody, key: str | None = None) -> ExpressionSession:
        response = self.post(owner, body, key)
        self.assertEqual(response.status_code, 201, response.text)
        return ApiReply[ExpressionSession].model_validate_json(response.content).data
