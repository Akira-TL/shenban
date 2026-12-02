import sqlite3
from uuid import UUID, uuid5

from shenban.product.child_workspace.access import ChildActivity
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import PhraseChoice, PhraseInput, SceneSnapshot
from shenban.product.scenes.catalog import SYSTEM_SCENES
from shenban.product.scenes.storage import read_scene


def phrase_choices(scene: SceneSnapshot) -> tuple[PhraseChoice, ...]:
    return tuple(
        PhraseChoice(phrase_id=uuid5(scene.scene_id, text), text=text) for text in dict.fromkeys(scene.phrases)
    )


def select_phrase(scene: SceneSnapshot, body: PhraseInput) -> PhraseChoice:
    for choice in phrase_choices(scene):
        if body.phrase_id == choice.phrase_id or body.text == choice.text:
            return choice
    raise ProductError(409, "REVISION_CONFLICT", "该短语不在所选场景中，请重新选择", current_revision=scene.revision)


def selected_scene(connection: sqlite3.Connection, scope: ChildActivity, scene_id: UUID) -> SceneSnapshot:
    for entry in SYSTEM_SCENES:
        if entry.scene_id == scene_id:
            return SceneSnapshot(scene_id=scene_id, name=entry.name, source="system", revision=1, phrases=entry.phrases)
    found = connection.execute(
        "SELECT 1 FROM product_expression_scenes WHERE scene_id = ? AND child_id = ? AND deleted_at IS NULL",
        (str(scene_id), scope.child_id),
    ).fetchone()
    if found is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有此儿童可用的交流场景")
    scene = read_scene(connection, scene_id).view
    if str(scene.child_id) != scope.child_id or scene.data_origin != scope.data_origin:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有此儿童可用的交流场景")
    return SceneSnapshot(
        scene_id=scene_id, name=scene.name, source=scene.source, revision=scene.revision, phrases=scene.phrases
    )
