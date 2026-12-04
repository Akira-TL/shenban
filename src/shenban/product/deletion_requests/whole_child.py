import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from uuid import UUID

from shenban.product.database import ProductSettings
from shenban.product.deletion_requests.child_records import (
    ASSESSMENTS,
    FAMILY_OBSERVATIONS,
    REPORT_EXPORTS,
    REPORTS,
    reports_remain,
)
from shenban.product.deletion_requests.inventory import TARGETS, target_parameters
from shenban.product.deletion_requests.models import (
    ChildDisposition,
    DeviceBindingErasureTarget,
    DevicePairingErasureTarget,
    PreviewRequest,
)
from shenban.product.devices.erasure_pairings import register_device_pairings
from shenban.product.devices.media.erasure import discard_child_captures, erase_child_media
from shenban.product.devices.media.erasure_bindings import purge_device_data, register_device_bindings
from shenban.product.errors import ProductError
from shenban.product.plans.store import erase_child_plans
from shenban.product.recordings.files import private_directory
from shenban.product.training_practice.schema import erase_child_training

ACTORS = "SELECT actor_id FROM product_child_principals WHERE child_id=?"
CONSENTS = "SELECT consent_id FROM product_consents WHERE child_id=?"
INVITATIONS = "SELECT invitation_id FROM product_family_invitations WHERE child_id=?"
RECORDINGS = "SELECT recording_id FROM product_recordings WHERE child_id=?"
UPLOADS = "SELECT upload_id FROM recording_uploads WHERE child_id=?"
PROCESSING = f"SELECT job_id FROM recording_processing_jobs WHERE upload_id IN ({UPLOADS})"
COLLECTIONS = "SELECT collection_id FROM product_collections WHERE child_id=?"
AVATARS = "SELECT asset_id FROM product_data_deletion_avatars WHERE job_id=?"

IMMUTABLE_HISTORY = (
    "product_scene_operations",
    "product_grant_history",
    "product_family_invitation_operations",
    "product_family_invitation_revocations",
    "product_family_invitation_policies",
    "product_family_invitation_acceptances",
    "product_family_relationship_permissions",
    "product_family_acceptance_operations",
    "product_family_relationship_revocations",
    "product_family_relationship_operations",
    "product_recording_stage_operations",
)


def unavailable() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "这份儿童档案已进入整档处置")


def is_closed(connection: sqlite3.Connection, child_id: str) -> bool:
    return (
        connection.execute("SELECT 1 FROM product_data_deletion_children WHERE child_id=?", (child_id,)).fetchone()
        is not None
    )


def require_open(connection: sqlite3.Connection, child_id: str) -> None:
    if is_closed(connection, child_id):
        raise unavailable()


def register(
    connection: sqlite3.Connection,
    scope: PreviewRequest,
    job_id: str,
    now: datetime,
    *,
    device_bindings: tuple[DeviceBindingErasureTarget, ...] | None = None,
    device_pairings: tuple[DevicePairingErasureTarget, ...] | None = None,
) -> None:
    child = str(scope.child_id)
    connection.execute(
        TARGETS + "INSERT INTO product_data_deletion_avatars(asset_id,job_id,byte_size) "
        "SELECT asset_id,?,byte_size FROM avatars",
        (*target_parameters(scope), job_id),
    )
    discard_child_captures(connection, child)
    register_device_bindings(connection, job_id, child, device_bindings)
    register_device_pairings(connection, job_id, child, device_pairings)
    connection.execute("INSERT INTO product_data_deletion_children(child_id,job_id) VALUES (?,?)", (child, job_id))
    connection.execute(
        "UPDATE product_children SET status='archived',revision=revision+1,updated_at=? WHERE child_id=?",
        (now.timestamp(), child),
    )
    connection.execute(
        f"UPDATE identity_sessions SET revoked_at=? WHERE revoked_at IS NULL AND user_id IN ({ACTORS})",
        (now.timestamp(), child),
    )


def dispose_avatar(connection: sqlite3.Connection, settings: ProductSettings, job_id: str, now: datetime) -> bool:
    found = connection.execute(
        "SELECT asset_id,byte_size FROM product_data_deletion_avatars WHERE job_id=? AND disposed_at IS NULL "
        "ORDER BY asset_id LIMIT 1",
        (job_id,),
    ).fetchone()
    if found is None:
        return False
    asset, size = found
    name = f"{UUID(asset)}.webp"
    try:
        directory = private_directory(settings.database_path.parent / "avatars")
    except FileNotFoundError:
        directory = None
    if directory is not None:
        try:
            try:
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) != 0o600
                    or info.st_nlink != 1
                    or info.st_size != size
                ):
                    raise ProductError(503, "MEDIA_STORAGE_UNAVAILABLE", "头像存储身份暂时无法核对")
                os.unlink(name, dir_fd=directory)
                os.fsync(directory)
        finally:
            os.close(directory)
    connection.execute(
        "UPDATE product_data_deletion_avatars SET disposed_at=? WHERE asset_id=?", (now.timestamp(), asset)
    )
    return True


def disposition(connection: sqlite3.Connection, job_id: str) -> ChildDisposition:
    planned, disposed = connection.execute(
        "SELECT count(*),count(disposed_at) FROM product_data_deletion_avatars WHERE job_id=?", (job_id,)
    ).fetchone()
    profile = connection.execute(
        "SELECT disposed_at IS NOT NULL FROM product_data_deletion_children WHERE job_id=?", (job_id,)
    ).fetchone()
    return ChildDisposition(
        avatar_assets=planned, avatar_assets_disposed=disposed, profile_disposed=bool(profile and profile[0])
    )


@contextmanager
def mutable_history(connection: sqlite3.Connection) -> Iterator[None]:
    slots = ",".join("?" for _ in IMMUTABLE_HISTORY)
    triggers = connection.execute(
        f"SELECT name,sql FROM sqlite_master WHERE type='trigger' AND tbl_name IN ({slots})",
        IMMUTABLE_HISTORY,
    ).fetchall()
    for name, _ in triggers:
        quoted = name.replace('"', '""')
        connection.execute(f'DROP TRIGGER "{quoted}"')
    yield
    for _, statement in triggers:
        connection.execute(statement)


def erase_recording_rows(connection: sqlite3.Connection, child: str) -> None:
    for table, field, selection in (
        ("recording_complete_keys", "job_id", PROCESSING),
        (
            "recording_publish_intents",
            "recording_id",
            f"SELECT recording_id FROM recording_processing_jobs WHERE upload_id IN ({UPLOADS})",
        ),
        ("recording_processing_jobs", "upload_id", UPLOADS),
        ("recording_upload_objects", "upload_id", UPLOADS),
        ("recording_deletion_jobs", "recording_id", RECORDINGS),
        ("recording_file_cleanup", "recording_id", RECORDINGS),
        ("product_recording_stage_operations", "recording_id", RECORDINGS),
        ("product_collection_confirmed_items", "collection_id", COLLECTIONS),
        ("product_collection_operations", "collection_id", COLLECTIONS),
    ):
        connection.execute(f"DELETE FROM {table} WHERE {field} IN ({selection})", (child,))
    for table in ("recording_uploads", "recording_test_capture_permits", "product_recordings", "product_collections"):
        connection.execute(f"DELETE FROM {table} WHERE child_id=?", (child,))


def erase_family_rows(connection: sqlite3.Connection, child: str) -> None:
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in (
        "product_family_acceptance_operations",
        "product_family_invitation_acceptances",
        "product_family_relationship_permissions",
        "product_synthetic_invitation_evidence",
    ):
        if table in tables:
            connection.execute(f"DELETE FROM {table} WHERE invitation_id IN ({INVITATIONS})", (child,))
    for table in (
        "product_family_invitation_revocations",
        "product_family_invitation_operations",
        "product_family_invitations",
        "product_family_invitation_policies",
        "product_family_relationship_revocations",
        "product_family_relationship_operations",
        "product_grant_operations",
    ):
        connection.execute(f"DELETE FROM {table} WHERE child_id=?", (child,))
    connection.execute(
        "DELETE FROM product_grant_history WHERE grant_id IN (SELECT grant_id FROM product_grants WHERE child_id=?)",
        (child,),
    )
    connection.execute("DELETE FROM product_grants WHERE child_id=?", (child,))
    connection.execute("DELETE FROM guardian_children WHERE child_id=? AND role!='primary'", (child,))


def erase_consent_rows(connection: sqlite3.Connection, child: str, job_id: str) -> None:
    connection.execute(f"DELETE FROM product_avatar_uploads WHERE asset_id IN ({AVATARS})", (job_id,))
    connection.execute(f"DELETE FROM product_avatar_assets WHERE asset_id IN ({AVATARS})", (job_id,))
    connection.execute(
        f"DELETE FROM synthetic_consent_permissions WHERE used_consent_id IN ({CONSENTS}) "
        "OR COALESCE(json_extract(evidence_json,'$.childId'),json_extract(evidence_json,'$.child_id'))=?",
        (child, child),
    )
    for table in ("product_consent_policy_snapshots", "product_consent_evidence", "product_consent_revocations"):
        connection.execute(f"DELETE FROM {table} WHERE consent_id IN ({CONSENTS})", (child,))
    for table in (
        "product_consent_current",
        "product_consent_jobs",
        "product_consent_creations",
        "product_consents",
        "synthetic_child_permissions",
        "used_child_verifications",
    ):
        column = "used_child_id" if table == "synthetic_child_permissions" else "child_id"
        connection.execute(f"DELETE FROM {table} WHERE {column}=?", (child,))
    connection.execute("DELETE FROM onboarding_preparations WHERE child_id=?", (child,))


def erase(connection: sqlite3.Connection, child: str, job_id: str, now: datetime) -> int:
    with mutable_history(connection):
        erase_child_training(connection, child)
        erase_child_plans(connection, child)
        FAMILY_OBSERVATIONS.erase(connection, child)
        REPORT_EXPORTS.erase(connection, child)
        REPORTS.erase(connection, child)
        ASSESSMENTS.erase(connection, child)
        for table in (
            "product_child_sessions",
            "product_expression_exports",
            "child_mutations",
            "book_reading_drafts",
            "book_reading_saves",
            "book_reading_progress",
            "product_scene_operations",
            "product_expression_scenes",
            "product_recognition_profile_operations",
            "product_recognition_profile_activation",
            "product_recognition_profile_version_floor",
            "product_outbox",
        ):
            connection.execute(f"DELETE FROM {table} WHERE child_id=?", (child,))
        if reports_remain(connection, child):
            raise sqlite3.IntegrityError("整档处置后仍有报告版本、导出任务、提交回执或签发事件")
        erase_child_media(connection, child)
        purge_device_data(connection, job_id, child)
        erase_recording_rows(connection, child)
        erase_family_rows(connection, child)
        erase_consent_rows(connection, child, job_id)
        for table in ("identity_roles", "identity_credentials", "identity_sessions"):
            connection.execute(f"DELETE FROM {table} WHERE user_id IN ({ACTORS})", (child,))
        connection.execute(
            f"UPDATE identity_users SET status='suspended',display_name='已删除儿童身份' WHERE user_id IN ({ACTORS})",
            (child,),
        )
        connection.execute("DELETE FROM product_child_principals WHERE child_id=?", (child,))
        connection.execute(
            "DELETE FROM product_audit_events WHERE child_id=? AND resource_type!='deletion_request'", (child,)
        )
        connection.execute(
            "UPDATE guardian_children SET verification_ref='privacy_receipt',archived_at=COALESCE(archived_at,?),"
            "archive_reason=NULL,updated_at=? WHERE child_id=? AND role='primary'",
            (now.timestamp(), now.timestamp(), child),
        )
        removed = connection.execute(
            "UPDATE product_children SET nickname='已删除儿童档案',birth_date=NULL,age_years=NULL,"
            "gender='undisclosed',avatar_asset_id=NULL,revision=revision+1,updated_at=? "
            "WHERE child_id=? AND status='archived'",
            (now.timestamp(), child),
        ).rowcount
        if removed != 1:
            raise unavailable()
        connection.execute(
            "UPDATE product_data_deletion_children SET disposed_at=? WHERE child_id=? AND job_id=?",
            (now.timestamp(), child, job_id),
        )
        return removed
