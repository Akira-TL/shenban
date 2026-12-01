import hashlib
import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from fastapi import Request

from shenban.product.child_workspace.access import require_child_activity
from shenban.product.errors import ProductError
from shenban.product.scenes.models import CreateScene, DeleteScene, PatchScene, SceneCommand, SceneReceipt, SceneView
from shenban.product.scenes.receipts import persist_receipt, previous_receipt
from shenban.product.scenes.storage import read_scene, scene_transaction
from shenban.product.scenes.store import SceneStore


def operation_key(key: UUID | None) -> UUID:
    if key is None:
        raise ProductError(422, "VALIDATION_FAILED", "请提供UUID格式的Idempotency-Key以避免重复保存")
    return key


def command_digest(command: SceneCommand) -> str:
    return hashlib.sha256(command.model_dump_json(by_alias=True).encode()).hexdigest()


def replacement(previous: SceneView, body: PatchScene | DeleteScene, now: datetime) -> SceneView:
    return SceneView(
        scene_id=previous.scene_id,
        child_id=previous.child_id,
        name=body.name if isinstance(body, PatchScene) and body.name is not None else previous.name,
        phrases=body.phrases if isinstance(body, PatchScene) and body.phrases is not None else previous.phrases,
        source="custom",
        revision=previous.revision + 1,
        created_at=previous.created_at,
        updated_at=now,
        created_by=previous.created_by,
        data_origin=previous.data_origin,
    )


class SceneMutations:
    def __init__(self, store: SceneStore) -> None:
        self.store = store
        self.access = store.access

    def require_name(self, connection: sqlite3.Connection, child_id: UUID, name: str, scene_id: UUID | None) -> None:
        if any(item.name == name for item in self.store.system):
            raise ProductError(409, "SCENE_NAME_EXISTS", "该名称属于系统场景，请使用其他名称")
        row = connection.execute(
            "SELECT 1 FROM product_expression_scenes WHERE child_id = ? AND normalized_name = ? "
            "AND deleted_at IS NULL AND scene_id != ?",
            (str(child_id), name, str(scene_id) if scene_id else ""),
        ).fetchone()
        if row is not None:
            raise ProductError(409, "SCENE_NAME_EXISTS", "当前儿童已有同名场景，请使用其他名称")

    def create(
        self, request: Request, child_id: UUID, body: CreateScene, key: UUID | None, request_id: str
    ) -> SceneReceipt:
        identifier = operation_key(key)
        command = SceneCommand(action="create", child_id=child_id, name=body.name, phrases=body.phrases)
        digest = command_digest(command)
        session = self.access.write(request)
        with scene_transaction(self.access.settings, write=True) as connection:
            activity = require_child_activity(
                connection, self.access.settings, self.access.identities, session, str(child_id), self.access.clock()
            )
            actor_id = UUID(str(activity.actor_id))
            cached = previous_receipt(connection, actor_id, identifier, digest)
            if cached is not None:
                return cached
            self.require_name(connection, child_id, body.name, None)
            now = self.access.clock()
            result = SceneView(
                scene_id=uuid4(),
                child_id=child_id,
                name=body.name,
                phrases=body.phrases,
                source="custom",
                revision=1,
                created_at=now,
                updated_at=now,
                created_by=actor_id,
                data_origin=activity.data_origin,
            )
            connection.execute(
                "INSERT INTO product_expression_scenes VALUES (?, ?, ?, ?, NULL, ?)",
                (
                    str(result.scene_id),
                    str(child_id),
                    result.name,
                    result.revision,
                    result.model_dump_json(by_alias=True),
                ),
            )
            receipt = SceneReceipt(operation_id=identifier, actor_id=actor_id, action="create", result=result)
            persist_receipt(connection, receipt, digest, request_id, now)
            return receipt

    def change(
        self, request: Request, scene_id: UUID, body: PatchScene | DeleteScene, key: UUID | None, request_id: str
    ) -> SceneReceipt:
        identifier = operation_key(key)
        session = self.access.write(request)
        with scene_transaction(self.access.settings, write=True) as connection:
            self.access.identities.current_identity(connection, session, self.access.clock())
            if any(item.scene_id == scene_id for item in self.store.system):
                raise ProductError(403, "GRANT_DENIED", "系统场景只读，不能编辑或删除")
            stored = read_scene(connection, scene_id)
            previous = stored.view
            if previous.child_id is None:
                raise ProductError(503, "SERVICE_UNAVAILABLE", "自定义场景缺少儿童归属")
            activity = require_child_activity(
                connection,
                self.access.settings,
                self.access.identities,
                session,
                str(previous.child_id),
                self.access.clock(),
            )
            if activity.data_origin != previous.data_origin:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前可管理的场景")
            command = SceneCommand(
                action="update" if isinstance(body, PatchScene) else "delete",
                child_id=previous.child_id,
                scene_id=scene_id,
                name=body.name if isinstance(body, PatchScene) else None,
                phrases=body.phrases if isinstance(body, PatchScene) else None,
                expected_revision=body.expected_revision,
            )
            digest = command_digest(command)
            actor_id = UUID(str(activity.actor_id))
            cached = previous_receipt(connection, actor_id, identifier, digest)
            if cached is not None:
                return cached
            if stored.deleted:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "该自定义场景已经删除")
            if previous.revision != body.expected_revision:
                raise ProductError(
                    409, "REVISION_CONFLICT", "场景已有更新，请保留草稿并重新核对", current_revision=previous.revision
                )
            now = self.access.clock()
            result = replacement(previous, body, now)
            if isinstance(body, PatchScene):
                self.require_name(connection, previous.child_id, result.name, scene_id)
            updated = connection.execute(
                "UPDATE product_expression_scenes SET normalized_name = ?, revision = ?, deleted_at = ?, view_json = ? "
                "WHERE scene_id = ? AND revision = ? AND deleted_at IS NULL",
                (
                    result.name,
                    result.revision,
                    now.timestamp() if isinstance(body, DeleteScene) else None,
                    result.model_dump_json(by_alias=True),
                    str(scene_id),
                    body.expected_revision,
                ),
            )
            if updated.rowcount != 1:
                raise ProductError(409, "REVISION_CONFLICT", "场景状态已变化，请重新读取")
            receipt = SceneReceipt(operation_id=identifier, actor_id=actor_id, action=command.action, result=result)
            persist_receipt(connection, receipt, digest, request_id, now)
            return receipt
