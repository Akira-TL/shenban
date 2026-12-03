import os
import sqlite3
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from shenban.product.children.models import ConsentPurpose
from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.errors import ProductError
from shenban.product.recording_uploads.codec import is_fixture
from shenban.product.recording_uploads.models import ReserveUpload, UploadBinding
from shenban.product.recording_uploads.schema import initialize, transaction


def unavailable() -> ProductError:
    return ProductError(503, "CAPTURE_POLICY_UNAVAILABLE", "当前录音缺少适用的测试资料许可或保留期限")


def fixture_retention() -> int:
    value = os.environ.get("SHENBAN_RECORDING_TEST_RETENTION_SECONDS", "")
    if not value.isascii() or not value.isdecimal() or len(value) > 5 or not 1 <= int(value) <= 86400:
        raise unavailable()
    return int(value)


def approve_test_capture(
    settings: ProductSettings,
    actor_id: UUID,
    child_id: UUID,
    purpose: ConsentPurpose,
    evidence_ref: str,
    valid_until: datetime,
    retention_until: datetime,
    *,
    clock: Clock = utc_now,
) -> str:
    now = clock()
    if (
        not settings.allow_synthetic_data
        or valid_until.utcoffset() is None
        or retention_until.utcoffset() is None
        or not now < valid_until <= retention_until <= now + timedelta(hours=24)
        or not evidence_ref.strip()
        or len(evidence_ref) > 256
    ):
        raise unavailable()
    initialize(settings)
    with transaction(settings, write=True) as connection:
        row = connection.execute(
            "SELECT 1 FROM product_children c JOIN identity_users u ON u.user_id = ? "
            "WHERE c.child_id = ? AND c.data_origin = 'synthetic' AND c.status = 'active' AND u.status = 'active' "
            "AND u.identity_provider = 'local_research'",
            (str(actor_id), str(child_id)),
        ).fetchone()
        if row is None:
            raise unavailable()
        identifier = str(uuid4())
        connection.execute(
            "INSERT INTO recording_test_capture_permits VALUES (?,?,?,?,?,?,?,NULL,?)",
            (
                identifier,
                str(actor_id),
                str(child_id),
                purpose,
                evidence_ref,
                valid_until.timestamp(),
                retention_until.timestamp(),
                now.timestamp(),
            ),
        )
        return identifier


def permit(connection: sqlite3.Connection, scope: UploadBinding, now: datetime) -> sqlite3.Row | None:
    row: sqlite3.Row | None = connection.execute(
        "SELECT * FROM recording_test_capture_permits WHERE actor_id = ? AND child_id = ? "
        "AND purpose = ? AND revoked_at IS NULL AND created_at <= ? AND valid_until > ? AND retention_until > ? "
        "ORDER BY retention_until, permit_id LIMIT 1",
        (scope.actor_id, scope.child_id, scope.purpose, now.timestamp(), now.timestamp(), now.timestamp()),
    ).fetchone()
    return row


def retention(
    connection: sqlite3.Connection, scope: UploadBinding, request: ReserveUpload, now: datetime
) -> tuple[str | None, datetime, datetime]:
    row = permit(connection, scope, now)
    if row is not None:
        return (
            str(row["permit_id"]),
            datetime.fromtimestamp(row["valid_until"], UTC),
            datetime.fromtimestamp(row["retention_until"], UTC),
        )
    if scope.assessment is not None or not is_fixture(request):
        raise unavailable()
    until = now + timedelta(seconds=fixture_retention())
    return None, until, until


def recheck_policy(
    connection: sqlite3.Connection,
    identifier: str | None,
    scope: UploadBinding,
    request: ReserveUpload,
    created: float,
    retained: float,
    now: datetime,
) -> None:
    if now.timestamp() >= retained:
        raise ProductError(410, "RESOURCE_EXPIRED", "录音保留期限已结束")
    if identifier is None:
        if scope.assessment is not None or retained > created + fixture_retention() or not is_fixture(request):
            raise unavailable()
        return
    found = connection.execute(
        "SELECT 1 FROM recording_test_capture_permits WHERE permit_id = ? AND actor_id = ? "
        "AND child_id = ? AND purpose = ? AND revoked_at IS NULL AND valid_until > ? AND retention_until >= ?",
        (identifier, scope.actor_id, scope.child_id, scope.purpose, now.timestamp(), retained),
    ).fetchone()
    if found is None:
        raise unavailable()
