import sqlite3
from datetime import datetime

from shenban.product.avatars.models import ChildAuthority, DataOrigin, PreparedAvatar, UploadTarget
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError


def origin_allowed(settings: ProductSettings, origin: DataOrigin) -> None:
    if origin == "synthetic" and not settings.allow_synthetic_data:
        raise ProductError(403, "GRANT_DENIED", "当前配置不允许访问虚构测试资料")


def actor_allowed(connection: sqlite3.Connection, actor_id: str) -> None:
    row = connection.execute(
        "SELECT 1 FROM identity_users u JOIN identity_roles r ON r.user_id = u.user_id "
        "WHERE u.user_id = ? AND u.status = 'active' AND r.role = 'guardian'",
        (actor_id,),
    ).fetchone()
    if row is None:
        raise ProductError(403, "GRANT_DENIED", "当前身份没有可用的监护管理权限")


def prepared(
    connection: sqlite3.Connection, settings: ProductSettings, actor_id: str, consent_id: str, now: datetime
) -> PreparedAvatar:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT consent_id, reserved_child_id, actor_id, profile_digest, verification_ref, policy_version, "
        "policy_digest, data_origin, expires_at, child_id FROM onboarding_preparations "
        "WHERE actor_id = ? AND consent_id = ?",
        (actor_id, consent_id),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可用的头像提交准备")
    value = PreparedAvatar.model_validate(dict(row))
    origin_allowed(settings, value.data_origin)
    if value.child_id is not None:
        raise ProductError(409, "CONFLICT", "儿童已建档，请从该儿童档案重新选择头像")
    if value.expires_at <= now:
        raise ProductError(410, "RESOURCE_EXPIRED", "本次头像提交准备已过期，请重新核验")
    return value


def child_authority(
    connection: sqlite3.Connection, settings: ProductSettings, actor_id: str, child_id: str, now: datetime
) -> ChildAuthority:
    actor_allowed(connection, actor_id)
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT c.child_id, c.avatar_asset_id, c.data_origin FROM product_children c "
        "JOIN guardian_children g ON g.child_id = c.child_id "
        "WHERE c.child_id = ? AND c.status = 'active' AND g.guardian_id = ? "
        "AND g.status = 'verified' AND g.verified_at IS NOT NULL "
        "AND g.archived_at IS NULL "
        "AND g.verified_at <= ? AND (? OR c.data_origin = 'real')",
        (child_id, actor_id, now.timestamp(), settings.allow_synthetic_data),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的儿童头像资源")
    value = ChildAuthority.model_validate(dict(row))
    consent = connection.execute(
        "SELECT 1 FROM product_consents WHERE child_id = ? AND guardian_id = ? AND purpose = 'service' "
        "AND revoked_at IS NULL AND granted_at <= ? AND (expires_at IS NULL OR expires_at > ?) "
        "AND data_origin = ? LIMIT 1",
        (child_id, actor_id, now.timestamp(), now.timestamp(), value.data_origin),
    ).fetchone()
    if consent is None:
        raise ProductError(403, "GRANT_DENIED", "必要服务用途已失效，不能处理儿童头像")
    return value


def revalidate_target(
    connection: sqlite3.Connection, settings: ProductSettings, actor_id: str, target: UploadTarget, now: datetime
) -> None:
    origin_allowed(settings, target.data_origin)
    if target.expires_at <= now:
        raise ProductError(410, "RESOURCE_EXPIRED", "头像提交许可已过期，请重新核验")
    if target.scope_child_id is not None:
        current = child_authority(connection, settings, actor_id, target.scope_child_id, now)
        if target.onboarding_consent_id is not None or current.data_origin != target.data_origin:
            raise ProductError(403, "GRANT_DENIED", "头像与儿童资料来源不符")
        return
    if target.onboarding_consent_id is None or target.preparation is None:
        raise ProductError(403, "GRANT_DENIED", "首次建档需要有效的头像提交准备")
    current_preparation = prepared(connection, settings, actor_id, target.onboarding_consent_id, now)
    if current_preparation != target.preparation or current_preparation.data_origin != target.data_origin:
        raise ProductError(409, "CONFLICT", "头像提交准备已变化，请重新核验")
