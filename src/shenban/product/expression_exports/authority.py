import sqlite3
from datetime import datetime

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import ActivityAuthority, guardian_authority
from shenban.product.errors import ProductError
from shenban.product.expression_exports.models import ExportBinding
from shenban.product.expression_exports.policy import retention_deadline
from shenban.product.expression_exports.repository import ExportJob
from shenban.product.identity.models import IdentityView


def binding(scope: ActivityAuthority, identity: IdentityView) -> ExportBinding:
    return ExportBinding(
        identity_provider=identity.identity_provider,
        identity_subject=identity.identity_subject,
        family_id=scope.activity.family_id,
        relationship_id=scope.relationship_id,
        relationship_revision=scope.relationship_revision,
        consent_id=scope.consent_id,
        consent_revision=scope.consent_revision,
        data_origin=scope.activity.data_origin,
    )


def require_binding(job: ExportJob, scope: ActivityAuthority, identity: IdentityView) -> None:
    if binding(scope, identity) != job.binding:
        raise ProductError(403, "GRANT_DENIED", "原导出申请的有效授权已变更，请按当前授权另行申请。")


def expired() -> ProductError:
    return ProductError(410, "RESOURCE_EXPIRED", "本次导出已到期，请重新申请。")


def worker_scope(
    connection: sqlite3.Connection, access: ProductAccess, job: ExportJob, now: datetime
) -> ActivityAuthority:
    deadline = retention_deadline(job.binding.data_origin, job.created_at)
    if now >= min(job.view.expires_at, deadline):
        raise expired()
    requester = str(job.view.requester_id)
    current = connection.execute(
        "SELECT 1 FROM identity_sessions WHERE session_id=? AND user_id=? AND revoked_at IS NULL AND expires_at>?",
        (job.session_id, requester, now.timestamp()),
    ).fetchone()
    if current is None:
        raise ProductError(401, "SESSION_EXPIRED", "提交本次导出的登录会话已失效。")
    identity = access.identities.identity(connection, requester, now=now)
    scope = guardian_authority(connection, access.settings, identity, str(job.view.child_id), requester, now)
    require_binding(job, scope, identity)
    return scope
