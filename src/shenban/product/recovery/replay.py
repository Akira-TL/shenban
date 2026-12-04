import sqlite3
from itertools import chain
from pathlib import Path

from shenban.product.access import ProductAccess
from shenban.product.adaptation.process import storage_root as adaptation_root
from shenban.product.consents.recovery import restore_withdrawal
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.deletion_requests import repository, voice
from shenban.product.deletion_requests.adaptations import run_folders
from shenban.product.deletion_requests.child_records import ASSESSMENTS, FAMILY_OBSERVATIONS, reports_remain
from shenban.product.deletion_requests.worker import erase_step
from shenban.product.devices.erasure_pairings import register_device_pairings, restore_pairing_dispositions
from shenban.product.devices.media.erasure import pending_captures, pending_playbacks
from shenban.product.devices.media.erasure_bindings import (
    pending_bindings,
    register_device_bindings,
    restore_device_releases,
)
from shenban.product.errors import ProductError
from shenban.product.grants.recovery import apply_restriction, apply_revocation
from shenban.product.personal_voice.consent_recovery import apply_disabled_voice
from shenban.product.recording_uploads.lifecycle import clean as clean_recording_retention
from shenban.product.recording_uploads.schema import REPLAYED_DELETIONS
from shenban.product.recordings.files import storage_root as recording_root
from shenban.product.recovery.events import (
    AcceptedErasure,
    ConsentWithdrawal,
    ErasureEntry,
    ExpressionRecordErasure,
    GrantRestriction,
    GrantRevocation,
    LedgerEntry,
    RecordingErasure,
    VoiceDisabled,
)
from shenban.product.recovery.expression_record import restore_record
from shenban.product.recovery.lease import store_lease
from shenban.product.recovery.ledger import (
    RecoveryError,
    acknowledge,
    attach,
    matching_sequences,
    require_current,
    require_synthetic_store,
    stage_restore,
)
from shenban.product.recovery.recording import restore_recording
from shenban.product.recovery.targets import register, require_scope


def event_at(connection: sqlite3.Connection, sequence: int) -> ErasureEntry:
    row = connection.execute(
        "SELECT event_id,command_json FROM erasure.erasure_events WHERE seq=?", (sequence,)
    ).fetchone()
    if row is None:
        raise RecoveryError("删除清单的序号有缺口")
    command = LedgerEntry.model_validate_json(row[1]).root
    if str(command.job_id) != row[0]:
        raise RecoveryError("删除清单的申请编号不一致")
    return command


def require_removed(settings: ProductSettings, event: AcceptedErasure) -> None:
    raw = recording_root(settings)
    avatars = settings.database_path.parent / "avatars"
    paths: tuple[Path, ...] = (
        *(raw / f"{target}.wav" for target in event.targets.recordings),
        *(avatars / f"{target.asset_id}.webp" for target in event.targets.avatars),
    )
    for path in paths:
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        else:
            raise RecoveryError("恢复副本仍包含清单中的文件")
    for target in event.targets.adaptations:
        if run_folders(adaptation_root(settings), target, None):
            raise RecoveryError("恢复副本仍包含清单中的个人模型")
    with connect(settings) as connection:
        connection.execute("BEGIN")
        child = str(event.scope.child_id) if event.scope.whole_child else None
        if (child is not None and pending_captures(connection, child)) or pending_playbacks(
            connection, str(event.job_id), child
        ):
            raise RecoveryError("恢复副本仍有与删除申请关联的外设停止回执待核对")
        if child is not None:
            if pending_bindings(connection, str(event.job_id), child):
                raise RecoveryError("恢复副本仍有该儿童待确认的外设凭据")
            if FAMILY_OBSERVATIONS.remains(connection, child):
                raise RecoveryError("恢复副本仍包含已删除儿童的家庭观察或提交回执")
            if ASSESSMENTS.remains(connection, child):
                raise RecoveryError("恢复副本仍包含已删除儿童的评估任务或提交回执")
            if reports_remain(connection, child):
                raise RecoveryError("恢复副本仍包含已删除儿童的报告版本、导出任务、提交回执或签发事件")


def prepare(access: ProductAccess, event: AcceptedErasure) -> bool:
    identifier = str(event.job_id)
    scope = event.scope
    frozen = scope.voice_plan if scope.includes_voices else None
    with connect(access.settings) as connection:
        connection.execute("PRAGMA secure_delete=ON")
        connection.execute("BEGIN IMMEDIATE")
        now = access.clock()
        if not require_scope(connection, scope.child_id, event.owner.family_id):
            if frozen is not None:
                voice.erase_reuses(
                    connection,
                    scope.child_id,
                    frozen.reuse_ids,
                    now,
                    recorded=frozen.reuse_erasure,
                    whole_child=scope.whole_child,
                )
            return False
        row = repository.by_id(connection, identifier)
        if row is None:
            register(connection, event, now)
            if scope.whole_child:
                restore_pairing_dispositions(
                    connection, access.settings, identifier, legacy=event.targets.device_pairings is None
                )
                restore_device_releases(
                    connection, access.settings, identifier, legacy=event.targets.device_bindings is None
                )
            return True
        if (
            row["child_id"] != str(scope.child_id)
            or row["actor_id"] != str(event.owner.actor_id)
            or row["operation_id"] != str(event.operation_id)
            or row["request_digest"] != event.request_digest
            or row["scope_json"] != scope.model_dump_json()
        ):
            raise RecoveryError("旧快照里的删除申请与独立清单不一致")
        if row["status"] == "failed":
            connection.execute(
                "UPDATE product_data_deletion_jobs SET status='queued',error_code=NULL,revision=revision+1,"
                "updated_at=? WHERE job_id=?",
                (now.timestamp(), identifier),
            )
        if row["status"] != "succeeded" and scope.whole_child:
            register_device_bindings(connection, identifier, str(scope.child_id), event.targets.device_bindings)
            register_device_pairings(connection, identifier, str(scope.child_id), event.targets.device_pairings)
            restore_pairing_dispositions(
                connection, access.settings, identifier, legacy=event.targets.device_pairings is None
            )
            restore_device_releases(
                connection, access.settings, identifier, legacy=event.targets.device_bindings is None
            )
        if row["status"] == "succeeded" and frozen is not None:
            voice.erase_reuses(
                connection,
                scope.child_id,
                frozen.reuse_ids,
                now,
                recorded=frozen.reuse_erasure,
                whole_child=scope.whole_child,
            )
        return str(row["status"]) != "succeeded"


def apply_event(access: ProductAccess, event: ErasureEntry) -> None:
    if isinstance(event, ConsentWithdrawal):
        restore_withdrawal(access.settings, event)
        return
    if isinstance(event, VoiceDisabled):
        with connect(access.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            apply_disabled_voice(connection, event)
        return
    if isinstance(event, (GrantRevocation, GrantRestriction)):
        with connect(access.settings) as connection:
            connection.execute("PRAGMA secure_delete=ON")
            connection.execute("BEGIN IMMEDIATE")
            if isinstance(event, GrantRevocation):
                apply_revocation(connection, event)
            else:
                apply_restriction(connection, event)
        return
    if isinstance(event, ExpressionRecordErasure):
        restore_record(access.settings, event, access.clock())
        return
    if isinstance(event, RecordingErasure):
        restore_recording(access, event)
        return
    if prepare(access, event):
        while True:
            with connect(access.settings) as connection:
                connection.execute("PRAGMA secure_delete=ON")
                connection.execute("BEGIN IMMEDIATE")
                row = repository.by_id(connection, str(event.job_id))
                if row is None or row["status"] != "queued":
                    raise RecoveryError("恢复中的删除申请缺少可核对的处置状态")
                if erase_step(connection, access, row, access.clock(), restoring=True):
                    continue
                done = repository.by_id(connection, str(event.job_id))
                if done is None or done["status"] != "succeeded":
                    raise RecoveryError("恢复副本还有未结束的文件、模型或外设处置")
                break
    require_removed(access.settings, event)


def begin_replay(settings: ProductSettings) -> tuple[int, int, tuple[int, ...]]:
    with connect(settings) as connection:
        attach(connection, settings)
        connection.execute("BEGIN IMMEDIATE")
        applied, latest = matching_sequences(connection)
        require_synthetic_store(connection)
        stage_restore(connection)
        connection.execute(REPLAYED_DELETIONS)
        pending = connection.execute(
            "WITH pending(job_id) AS (SELECT job_id FROM product_data_deletion_jobs WHERE status!='succeeded' "
            "UNION ALL SELECT job_id FROM recording_deletion_jobs WHERE status!='succeeded') "
            "SELECT e.seq FROM pending p LEFT JOIN erasure.erasure_events e ON p.job_id=e.event_id ORDER BY e.seq"
        ).fetchall()
    if any(sequence is None for (sequence,) in pending):
        raise RecoveryError("旧快照含有无法核对的未结束删除申请")
    return applied, latest, tuple(int(sequence) for (sequence,) in pending if sequence <= applied)


def replay(settings: ProductSettings, clock: Clock = utc_now) -> int:
    if not settings.allow_synthetic_data:
        raise RecoveryError("本地重放只接受已明确启用的合成资料环境")
    with store_lease(settings, offline=True):
        applied, latest, pending = begin_replay(settings)
        access = ProductAccess(settings, clock)
        for sequence in chain(pending, range(applied + 1, latest + 1)):
            with connect(settings) as connection:
                attach(connection, settings)
                connection.execute("BEGIN")
                matching_sequences(connection)
                event = event_at(connection, sequence)
            apply_event(access, event)
            if sequence > applied:
                with connect(settings) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    acknowledge(connection, sequence)
        try:
            clean_recording_retention(access, strict=True)
        except (OSError, sqlite3.Error, ProductError):
            raise RecoveryError("恢复副本的过期录音或暂存文件尚未完成处置") from None
        with connect(settings) as connection:
            attach(connection, settings)
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("DROP TABLE main.product_erasure_restore")
            require_current(connection)
            if connection.execute("PRAGMA main.foreign_key_check").fetchone():
                raise RecoveryError("恢复后的关联校验失败")
        return latest - applied + len(pending)
