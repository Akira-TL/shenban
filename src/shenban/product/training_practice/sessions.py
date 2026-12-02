import sqlite3
from datetime import datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import ChildActivity
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.training_practice.access import approved_material, require_practice_child
from shenban.product.training_practice.models import StartSession, TrainingSession
from shenban.product.training_practice.store import stored_session, transaction, view


def assigned_task(
    conn: sqlite3.Connection, child: ChildActivity, body: StartSession, now: datetime
) -> sqlite3.Row | None:
    if body.task_instance_id is None:
        return None
    task: sqlite3.Row | None = conn.execute(
        "SELECT task_instance_id,content_version_id,completion_policy_id,scheduled_date,effective_on,status "
        "FROM product_training_task_instances WHERE task_instance_id=? AND child_id=?",
        (str(body.task_instance_id), child.child_id),
    ).fetchone()
    if task is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "此任务不属于当前儿童")
    if task["content_version_id"] != str(body.content_version_id):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "任务与选择的内容版本不一致")
    today = now.astimezone(ZoneInfo(child.timezone)).date().isoformat()
    if task["status"] not in ("scheduled", "in_progress"):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "当前任务不能开始或继续练习")
    if task["effective_on"] > today or task["scheduled_date"] > today:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "这个任务尚未到练习日期")
    return task


class TrainingSessions:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.catalog = ContentCatalog(access.settings, access.clock)

    def start(self, session: ActiveSession, body: StartSession, key: UUID) -> TrainingSession:
        with transaction(self.access.settings, write=True) as conn:
            now = self.access.clock()
            authority = require_practice_child(conn, self.access, session, str(body.child_id), now)
            child, actor = authority.activity, authority.activity.actor_id
            digest = secret_digest(body.model_dump_json(by_alias=True))
            replay = conn.execute(
                "SELECT training_session_id,request_digest FROM product_training_session_starts "
                "WHERE actor_id=? AND operation_id=?",
                (actor, str(key)),
            ).fetchone()
            if replay is not None:
                if replay["request_digest"] != digest:
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原开始请求已用于另一训练范围")
                return view(stored_session(conn, UUID(replay["training_session_id"])))

            task = assigned_task(conn, child, body, now)
            content = approved_material(self.catalog, conn, session, child, body.content_version_id, now)
            if task is not None and (
                content.completion_policy is None
                or str(content.completion_policy.completion_policy_id) != task["completion_policy_id"]
            ):
                raise ProductError(409, "STATE_TRANSITION_INVALID", "任务的获准内容或完成规则已无法核对")
            task_id = task["task_instance_id"] if task is not None else None
            scope = (child.child_id, task_id, str(body.content_version_id))
            active = conn.execute(
                "SELECT training_session_id FROM product_training_sessions WHERE child_id=? "
                "AND task_instance_id IS ? AND content_version_id=? AND status='active'",
                scope,
            ).fetchone()
            if active is None:
                training_id = uuid4()
                conn.execute(
                    "INSERT INTO product_training_sessions "
                    "(training_session_id,child_id,task_instance_id,content_version_id,actor_id,started_at) "
                    "VALUES (?,?,?,?,?,?)",
                    (str(training_id), *scope, actor, now.timestamp()),
                )
            else:
                training_id = UUID(active["training_session_id"])
            if task_id is not None:
                conn.execute(
                    "UPDATE product_training_task_instances SET status='in_progress',revision=revision+1,updated_at=? "
                    "WHERE task_instance_id=? AND child_id=? AND status='scheduled'",
                    (now.timestamp(), task_id, child.child_id),
                )
            conn.execute(
                "INSERT INTO product_training_session_starts "
                "(actor_id,operation_id,training_session_id,request_digest) VALUES (?,?,?,?)",
                (actor, str(key), str(training_id), digest),
            )
            return view(stored_session(conn, training_id))

    def read(self, session: ActiveSession, training_id: UUID) -> TrainingSession:
        with transaction(self.access.settings) as conn:
            row = stored_session(conn, training_id)
            require_practice_child(conn, self.access, session, row["child_id"], self.access.clock())
            return view(row)
