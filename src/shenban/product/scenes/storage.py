import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID

from pydantic import ValidationError

from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.scenes.models import SceneView


@contextmanager
def scene_transaction(settings: ProductSettings, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    try:
        with connect(settings) as connection:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
    except sqlite3.DatabaseError:
        raise ProductError(
            503, "SERVICE_UNAVAILABLE", "场景资料暂时无法读取或保存，请稍后重试", retryable=True
        ) from None


@dataclass(frozen=True)
class StoredScene:
    view: SceneView
    deleted: bool


def read_scene(connection: sqlite3.Connection, scene_id: UUID) -> StoredScene:
    row = connection.execute(
        "SELECT view_json, deleted_at, child_id, revision, normalized_name FROM product_expression_scenes "
        "WHERE scene_id = ?",
        (str(scene_id),),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前可管理的自定义场景")
    try:
        view = SceneView.model_validate_json(str(row[0]))
        if (
            view.scene_id != scene_id
            or str(view.child_id) != str(row[2])
            or view.revision != int(row[3])
            or view.name != str(row[4])
            or view.source != "custom"
        ):
            raise ValueError
        return StoredScene(view, row[1] is not None)
    except (ValueError, ValidationError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "场景资料暂时无法核对，请稍后重试") from None
