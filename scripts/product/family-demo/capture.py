import os
import pwd
from datetime import UTC, datetime, timedelta
from pathlib import Path
from stat import S_ISSOCK
from typing import Literal
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import guardian_authority, principal_child, principal_provider
from shenban.product.child_workspace.schema import initialize as initialize_child_workspace
from shenban.product.child_workspace.service import child_identity
from shenban.product.consents.current import effective_consents
from shenban.product.database import ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import Role
from shenban.product.recording_uploads.policy import approve_test_capture

CapturePurpose = Literal["service", "recognition_adaptation", "voice_synthesis"]
CAPTURE_PURPOSES: tuple[CapturePurpose, ...] = ("service", "recognition_adaptation", "voice_synthesis")
MAX_HOURS = 24
SCANNER_VARIABLE = "SHENBAN_RECORDING_CLAMD_SOCKET"


def checked_scanner_socket(path: Path | None) -> Path | None:
    if path is None:
        return None
    if not path.is_absolute():
        raise ValueError("ClamAV 套接字须使用绝对路径")
    actual = path.parent.resolve(strict=True) / path.name
    info = actual.lstat()
    owners = {0, os.geteuid()}
    try:
        owners.add(pwd.getpwnam("clamav").pw_uid)
    except KeyError:
        pass
    if not S_ISSOCK(info.st_mode) or info.st_uid not in owners or not os.access(actual, os.W_OK, effective_ids=True):
        raise ValueError("ClamAV 套接字类型、归属或访问权限不符合录音扫描要求")
    return actual


def issue_capture_approval(
    settings: ProductSettings,
    guardian_id: UUID,
    child_id: UUID,
    purpose: CapturePurpose,
    hours: int,
) -> tuple[str, datetime]:
    if not settings.allow_synthetic_data or purpose not in CAPTURE_PURPOSES or not 1 <= hours <= MAX_HOURS:
        raise ValueError("请选择 1 至 24 小时有效期及单一合成录音用途")
    access = ProductAccess(settings, utc_now)
    initialize_child_workspace(settings)
    with connect(settings) as connection:
        connection.execute("BEGIN IMMEDIATE")
        now = access.clock()
        guardian = access.identities.identity(connection, str(guardian_id), now=now)
        scope = guardian_authority(connection, settings, guardian, str(child_id), guardian.user_id, now)
        if scope.activity.data_origin != "synthetic":
            raise ProductError(403, "GRANT_DENIED", "录音许可仅供本实例的合成儿童")
        approvals = effective_consents(connection, guardian.user_id, purpose, now, child_id=str(child_id))
        if len(approvals) != 1:
            raise ProductError(403, "GRANT_DENIED", "所选录音用途需要当前有效的独立同意")
        consent_id = approvals[0].consent_id
        consent = connection.execute(
            "SELECT revision,expires_at FROM product_consents WHERE consent_id=? AND data_origin='synthetic'",
            (consent_id,),
        ).fetchone()
        if consent is None:
            raise ProductError(403, "GRANT_DENIED", "无法核对本实例的合成录音用途同意")
        until = now + timedelta(hours=hours)
        for cutoff in (scope.expires_at, datetime.fromtimestamp(consent[1], UTC) if consent[1] is not None else None):
            if cutoff is not None:
                until = min(until, cutoff)

        actor = child_identity(connection, access.identities, scope, now)
        if (
            actor.roles != (Role.CHILD,)
            or actor.memberships
            or actor.identity_provider != principal_provider("synthetic")
            or actor.identity_subject != actor.user_id
            or principal_child(connection, actor.user_id) != str(child_id)
        ):
            raise ProductError(403, "GRANT_DENIED", "当前账号与演示儿童受限主体不匹配")

    permit_id = approve_test_capture(
        settings,
        UUID(actor.user_id),
        child_id,
        purpose,
        f"synthetic-demo-consent:{consent_id}:r{consent[0]}",
        until,
        until,
        clock=access.clock,
    )
    return permit_id, until
