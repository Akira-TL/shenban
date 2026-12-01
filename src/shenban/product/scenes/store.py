from datetime import UTC, datetime
from uuid import UUID

from fastapi import Request

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import require_child_activity
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.scenes.catalog import system_views
from shenban.product.scenes.models import SceneView
from shenban.product.scenes.schema import SCHEMA
from shenban.product.scenes.storage import read_scene, scene_transaction


class SceneStore:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        with connect(access.settings) as connection:
            connection.executescript(SCHEMA)
            connection.execute(
                "INSERT INTO product_scene_catalog VALUES ('v1', ?) ON CONFLICT(version) DO NOTHING",
                (access.clock().timestamp(),),
            )
            row = connection.execute("SELECT created_at FROM product_scene_catalog WHERE version = 'v1'").fetchone()
            if row is None:
                raise RuntimeError("系统场景初始化未完成")
            self.system = system_views(datetime.fromtimestamp(float(row[0]), UTC))

    def list(self, request: Request, child_id: UUID) -> tuple[SceneView, ...]:
        session = self.access.session(request)
        with scene_transaction(self.access.settings) as connection:
            activity = require_child_activity(
                connection, self.access.settings, self.access.identities, session, str(child_id), self.access.clock()
            )
            rows = connection.execute(
                "SELECT scene_id FROM product_expression_scenes WHERE child_id = ? AND deleted_at IS NULL "
                "ORDER BY scene_id",
                (str(child_id),),
            ).fetchall()
            custom = tuple(read_scene(connection, UUID(str(row[0]))).view for row in rows)
            if any(item.child_id != child_id or item.data_origin != activity.data_origin for item in custom):
                raise ProductError(503, "SERVICE_UNAVAILABLE", "儿童场景归属事实暂时无法核对")
            return self.system + custom
