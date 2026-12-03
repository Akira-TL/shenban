import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import guardian_authority, require_child_activity
from shenban.product.deletion_requests.whole_child import require_open
from shenban.product.devices.action_store import ensure_idle, in_progress
from shenban.product.devices.adapter import DeviceAdapter, denied, unavailable
from shenban.product.devices.models import ConfirmGuardian, DeviceGuardianProof, GuardianScope
from shenban.product.devices.store import BindingRecord, binding, busy, conflict, missing, transaction
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.identity.store import consume_credential, secret_digest


class AuthorityIdentity(ApiModel):
    child_id: UUID
    actor_id: str
    guardian_id: str
    relationship_id: str
    relationship_revision: int
    consent_id: str
    consent_revision: int


@dataclass(frozen=True)
class DeviceAuthority:
    access: ProductAccess
    adapter: DeviceAdapter

    def child(
        self, conn: sqlite3.Connection, session: ActiveSession, child_id: UUID, *, guardian: bool = False
    ) -> AuthorityIdentity:
        access = self.access
        now = access.clock()
        require_open(conn, str(child_id))
        activity = require_child_activity(conn, access.settings, access.identities, session, str(child_id), now)
        if guardian and (Role.CHILD in session.identity.roles or activity.actor_id != activity.primary_guardian_id):
            raise denied()
        identity = access.identities.identity(conn, activity.primary_guardian_id, now=now)
        scope = guardian_authority(conn, access.settings, identity, str(child_id), activity.actor_id, now)
        return AuthorityIdentity(
            child_id=child_id,
            actor_id=activity.actor_id,
            guardian_id=activity.primary_guardian_id,
            relationship_id=scope.relationship_id,
            relationship_revision=scope.relationship_revision,
            consent_id=scope.consent_id,
            consent_revision=scope.consent_revision,
        )

    def enable(self, conn: sqlite3.Connection, scope: AuthorityIdentity, now: datetime) -> None:
        self.adapter.require_policy(now)
        row = conn.execute(
            "SELECT data_origin FROM product_children WHERE child_id = ?", (str(scope.child_id),)
        ).fetchone()
        if row is None:
            raise missing()
        if row[0] == "synthetic" and not self.adapter.config.allow_synthetic:
            raise unavailable()

    def for_binding(
        self, conn: sqlite3.Connection, session: ActiveSession, binding_id: UUID, *, guardian: bool = False
    ) -> tuple[BindingRecord, AuthorityIdentity]:
        record = binding(conn, binding_id)
        scope = self.child(conn, session, record.view.child_id, guardian=guardian)
        if scope.guardian_id != str(record.view.guardian_id):
            raise missing()
        return record, scope

    def verify(self, session: ActiveSession, binding_id: UUID, request: ConfirmGuardian) -> DeviceGuardianProof:
        with transaction(self.access.settings, write=True) as conn:
            record, scope = self.for_binding(conn, session, binding_id, guardian=True)
            now = self.access.clock()
            self.enable(conn, scope, now)
            if record.view.revision != request.expected_revision:
                raise conflict(record.view.revision)
            if record.view.status != "bound":
                raise missing()
            if request.action == "recover":
                active = in_progress(conn, binding_id)
                if (
                    active is None
                    or active.view.kind != "upgrade"
                    or active.view.status != "recovery_required"
                    or active.view.operation_id != request.upgrade_job_id
                ):
                    raise busy()
            else:
                ensure_idle(conn, record)
            credential = request.credential.get_secret_value()
            if consume_credential(conn, credential, now, user_id=scope.guardian_id) is None:
                raise ProductError(403, "DEVICE_PROOF_INVALID", "监护人核验凭证无效、已使用或已过期")
            code = secrets.token_urlsafe(32)
            expiry = min(session.expires_at, now + timedelta(seconds=self.access.settings.credential_ttl_seconds))
            intent = GuardianScope.model_validate(request.model_dump(exclude={"credential"}))
            conn.execute("DELETE FROM product_device_guardian_proofs WHERE expires_at <= ?", (now.timestamp(),))
            conn.execute(
                "INSERT INTO product_device_guardian_proofs VALUES (?, ?, ?, NULL)",
                (secret_digest(code), proof_scope(session, record, scope, intent), expiry.timestamp()),
            )
        return DeviceGuardianProof(guardian_proof_ref=code, valid_until=expiry)


def proof_scope(session: ActiveSession, record: BindingRecord, scope: AuthorityIdentity, intent: GuardianScope) -> str:
    input_text = "\n".join(
        (session.session_id, str(record.view.binding_id), scope.model_dump_json(), intent.model_dump_json())
    )
    return secret_digest(input_text)


def consume_proof(
    conn: sqlite3.Connection,
    session: ActiveSession,
    record: BindingRecord,
    scope: AuthorityIdentity,
    intent: GuardianScope,
    proof: str,
    now: datetime,
) -> None:
    result = conn.execute(
        "UPDATE product_device_guardian_proofs SET used_at = ? WHERE digest = ? AND scope_digest = ? "
        "AND used_at IS NULL AND expires_at > ?",
        (now.timestamp(), secret_digest(proof), proof_scope(session, record, scope, intent), now.timestamp()),
    )
    if result.rowcount != 1:
        raise ProductError(403, "DEVICE_PROOF_INVALID", "监护人核验已失效或与本次设备操作不一致")


def require_proof(
    conn: sqlite3.Connection,
    session: ActiveSession,
    record: BindingRecord,
    scope: AuthorityIdentity,
    intent: GuardianScope,
    proof: str,
    now: datetime,
) -> None:
    row = conn.execute(
        "SELECT 1 FROM product_device_guardian_proofs WHERE digest = ? AND scope_digest = ? "
        "AND used_at IS NULL AND expires_at > ?",
        (secret_digest(proof), proof_scope(session, record, scope, intent), now.timestamp()),
    ).fetchone()
    if row is None:
        raise ProductError(403, "DEVICE_PROOF_INVALID", "监护人核验已失效或与本次设备操作不一致")
