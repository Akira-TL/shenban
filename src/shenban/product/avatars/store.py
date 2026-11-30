import hashlib
import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.avatars.catalog import is_builtin
from shenban.product.avatars.codec import ProcessedAvatar
from shenban.product.avatars.models import AvatarRecord, AvatarView, UploadTarget
from shenban.product.avatars.storage.cleanup import TEMPORARY_TTL, cleanup
from shenban.product.avatars.storage.files import PrivateFiles
from shenban.product.avatars.storage.permissions import (
    actor_allowed,
    child_authority,
    origin_allowed,
    prepared,
    revalidate_target,
)
from shenban.product.avatars.storage.records import find_asset, find_receipt, insert_asset, require_asset
from shenban.product.avatars.storage.schema import SCHEMA
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.identity.store import IdentityStore


def require_key(key: str | None) -> str:
    if key is None or not key.strip() or len(key) > 128 or any(ord(char) < 32 or ord(char) == 127 for char in key):
        raise ProductError(422, "VALIDATION_FAILED", "请提供有效且稳定的头像提交标识")
    return key


def request_digest(payload: bytes, content_type: str, target: UploadTarget) -> str:
    values = (
        hashlib.sha256(payload).hexdigest(),
        content_type.strip().lower(),
        target.scope_child_id or "",
        target.onboarding_consent_id or "",
        target.data_origin,
    )
    return hashlib.sha256("\x00".join(values).encode()).hexdigest()


class AvatarStore:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings = settings
        self.clock = clock
        self.identities = IdentityStore(settings)
        with connect(settings) as connection:
            connection.executescript(SCHEMA)
        self.files = PrivateFiles(settings)
        self.cleaned_on_startup = self.cleanup()

    def cleanup(self) -> int:
        try:
            with connect(self.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                return cleanup(connection, self.files, self.clock())
        except (OSError, sqlite3.Error) as error:
            raise ProductError(503, "SERVICE_UNAVAILABLE", "头像资源暂时不可用，请稍后重试", retryable=True) from error

    def replay(
        self,
        session: ActiveSession,
        key: str,
        payload: bytes,
        content_type: str,
        child_id: str | None,
        consent_id: str | None,
    ) -> AvatarView | None:
        key_digest = hashlib.sha256(require_key(key).encode()).hexdigest()
        self.cleanup()
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            now = self.clock()
            actor_id = session.identity.user_id
            self.identities.assert_current(connection, session, now, Role.GUARDIAN)
            receipt = find_receipt(connection, actor_id, key_digest)
            if receipt is None:
                return None
            record = find_asset(connection, receipt.asset_id)
            if record is None:
                raise ProductError(410, "RESOURCE_EXPIRED", "该次头像资源已清理，请重新选择并提交")
            target = UploadTarget(
                scope_child_id=child_id,
                onboarding_consent_id=consent_id,
                data_origin=record.data_origin,
                expires_at=record.expires_at,
            )
            if receipt.request_digest != request_digest(payload, content_type, target):
                raise ProductError(409, "CONFLICT", "同一头像提交标识不能更改图片或目标")
            if record.owner_id != actor_id:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的头像资源")
            self._readable(connection, actor_id, record, now)
            self.files.read(record.asset_id, record.byte_size)
            return record.view()

    def put(
        self,
        session: ActiveSession,
        target: UploadTarget,
        key: str,
        digest: str,
        image: ProcessedAvatar,
    ) -> AvatarView:
        key_digest = hashlib.sha256(require_key(key).encode()).hexdigest()
        self.cleanup()
        created_asset: str | None = None
        try:
            with connect(self.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                now = self.clock()
                self.identities.assert_current(connection, session, now, Role.GUARDIAN)
                receipt = find_receipt(connection, session.identity.user_id, key_digest)
                if receipt is not None:
                    if receipt.request_digest != digest:
                        raise ProductError(409, "CONFLICT", "同一头像提交标识不能更改图片或目标")
                    previous = find_asset(connection, receipt.asset_id)
                    if previous is None:
                        raise ProductError(410, "RESOURCE_EXPIRED", "该次头像资源已清理，请重新选择并提交")
                    if previous.owner_id != session.identity.user_id:
                        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的头像资源")
                    self._readable(connection, session.identity.user_id, previous, now)
                    self.files.read(previous.asset_id, previous.byte_size)
                    return previous.view()
                revalidate_target(connection, self.settings, session.identity.user_id, target, now)
                record = AvatarRecord(
                    asset_id=str(uuid4()),
                    owner_id=session.identity.user_id,
                    scope_child_id=target.scope_child_id,
                    onboarding_consent_id=target.onboarding_consent_id,
                    committed_child_id=None,
                    width=image.width,
                    height=image.height,
                    byte_size=len(image.payload),
                    mime_type="image/webp",
                    created_at=now,
                    expires_at=min(now + TEMPORARY_TTL, target.expires_at),
                    data_origin=target.data_origin,
                )
                insert_asset(connection, record)
                self.files.write(record.asset_id, image.payload)
                created_asset = record.asset_id
                connection.execute(
                    "INSERT INTO product_avatar_uploads VALUES (?, ?, ?, ?)",
                    (session.identity.user_id, key_digest, digest, record.asset_id),
                )
            return record.view()
        except BaseException as error:
            if created_asset is not None:
                try:
                    self.files.remove(created_asset)
                except OSError as cleanup_error:
                    raise ProductError(
                        503, "SERVICE_UNAVAILABLE", "头像暂存未完成，请稍后检查并重试", retryable=True
                    ) from cleanup_error
            if isinstance(error, (OSError, sqlite3.Error)):
                raise ProductError(503, "SERVICE_UNAVAILABLE", "头像暂存失败，请稍后重试", retryable=True) from error
            raise

    def _readable(self, connection: sqlite3.Connection, actor_id: str, record: AvatarRecord, now: datetime) -> None:
        origin_allowed(self.settings, record.data_origin)
        if record.committed_child_id is not None:
            child = child_authority(connection, self.settings, actor_id, record.committed_child_id, now)
            if child.avatar_asset_id != record.asset_id or child.data_origin != record.data_origin:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的儿童头像资源")
            return
        if record.owner_id != actor_id:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的头像资源")
        if record.expires_at <= now:
            raise ProductError(410, "RESOURCE_EXPIRED", "头像候选已过期，请重新选择")
        if record.scope_child_id is not None:
            child = child_authority(connection, self.settings, actor_id, record.scope_child_id, now)
            if child.data_origin != record.data_origin:
                raise ProductError(403, "GRANT_DENIED", "头像与儿童资料来源不符")
        elif record.onboarding_consent_id is not None:
            current = prepared(connection, self.settings, actor_id, record.onboarding_consent_id, now)
            if current.data_origin != record.data_origin:
                raise ProductError(403, "GRANT_DENIED", "头像与提交准备的资料来源不符")

    def read(self, session: ActiveSession, asset_id: str) -> bytes:
        self.cleanup()
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            now = self.clock()
            self.identities.assert_current(connection, session, now, Role.GUARDIAN)
            record = find_asset(connection, asset_id)
            if record is None:
                receipt = connection.execute(
                    "SELECT 1 FROM product_avatar_uploads WHERE owner_id = ? AND asset_id = ? LIMIT 1",
                    (session.identity.user_id, asset_id),
                ).fetchone()
                if receipt is not None:
                    raise ProductError(410, "RESOURCE_EXPIRED", "该次头像资源已清理，请重新选择并提交")
                raise ProductError(404, "RESOURCE_NOT_FOUND", "头像资源不存在或已清理")
            self._readable(connection, session.identity.user_id, record, now)
            return self.files.read(record.asset_id, record.byte_size)

    def bind(
        self,
        connection: sqlite3.Connection,
        actor_id: str,
        child_id: str,
        asset_id: str | None,
        consent_id: str | None,
        data_origin: str,
        now: datetime,
    ) -> None:
        if asset_id is None or is_builtin(asset_id):
            return
        try:
            value = str(UUID(asset_id))
        except ValueError as error:
            raise ProductError(422, "VALIDATION_FAILED", "头像资源标识格式不正确") from error
        if value != asset_id:
            raise ProductError(422, "VALIDATION_FAILED", "头像资源标识格式不正确")
        actor_allowed(connection, actor_id)
        record = require_asset(connection, asset_id)
        origin_allowed(self.settings, record.data_origin)
        if record.owner_id != actor_id or record.data_origin != data_origin:
            raise ProductError(403, "GRANT_DENIED", "头像不属于当前账号或资料来源不符")
        target = connection.execute(
            "SELECT data_origin FROM product_children WHERE child_id = ?", (child_id,)
        ).fetchone()
        if target is None or target[0] != data_origin:
            raise ProductError(403, "GRANT_DENIED", "头像与目标儿童资料不符")
        if record.committed_child_id is not None:
            if record.committed_child_id != child_id:
                raise ProductError(409, "CONFLICT", "此头像已关联其他儿童，请重新上传")
            self._readable(connection, actor_id, record, now)
            self.files.read(record.asset_id, record.byte_size)
            return
        if record.expires_at <= now:
            raise ProductError(410, "RESOURCE_EXPIRED", "头像候选已过期，请重新选择")
        if record.scope_child_id is not None:
            if record.scope_child_id != child_id or consent_id is not None:
                raise ProductError(403, "GRANT_DENIED", "头像不是为当前儿童准备的")
            child_authority(connection, self.settings, actor_id, child_id, now)
        else:
            if record.onboarding_consent_id is None or record.onboarding_consent_id != consent_id:
                raise ProductError(403, "GRANT_DENIED", "头像与本次建档准备不符")
            registration = prepared(connection, self.settings, actor_id, record.onboarding_consent_id, now)
            if registration.reserved_child_id != child_id or registration.data_origin != data_origin:
                raise ProductError(403, "GRANT_DENIED", "头像与本次儿童建档不符")
        self.files.read(record.asset_id, record.byte_size)
        changed = connection.execute(
            "UPDATE product_avatar_assets SET committed_child_id = ? WHERE asset_id = ? AND committed_child_id IS NULL",
            (child_id, asset_id),
        ).rowcount
        if changed != 1:
            raise ProductError(409, "CONFLICT", "头像关联状态已变化，请重新检查")
