import sqlite3
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from shenban.product.devices.action_store import ensure_idle
from shenban.product.devices.adapter import BindRequest, BindResult, PairRequest, ScanRequest, StartScan, unavailable
from shenban.product.devices.authority import DeviceAuthority
from shenban.product.devices.discovery_store import (
    BindingClaim,
    Discovery,
    DiscoveryKind,
    binding_claim,
    discovery,
    find_discovery,
    pending_pair,
    save_discovery,
    scoped,
    update_discovery,
)
from shenban.product.devices.models import BindInput, Binding, Candidate, PairingInput, PairingView, ScanInput, ScanView
from shenban.product.devices.store import BindingRecord, active_binding, audit_device, binding, busy, mismatch, missing
from shenban.product.devices.store import save_binding, transaction
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest

_PAIR_TERMINAL = frozenset({"bound", "cancelled", "rejected", "expired"})


def _scan_at(view: ScanView, now: datetime) -> ScanView:
    if now >= view.expires_at:
        return view.model_copy(update={"status": "expired", "candidates": ()})
    return view


def _pair_at(view: PairingView, now: datetime) -> PairingView:
    if now >= view.expires_at and view.status not in _PAIR_TERMINAL:
        return view.model_copy(update={"status": "expired", "physical_confirmation_at": None})
    return view


class DiscoveryService:
    def __init__(self, authority: DeviceAuthority) -> None:
        self.authority = authority
        self.access, self.adapter = authority.access, authority.adapter

    def _read(self, conn: sqlite3.Connection, session: ActiveSession, id: UUID, kind: DiscoveryKind) -> Discovery:
        value = discovery(conn, id, kind)
        scope = self.authority.child(conn, session, value.child_id, guardian=True)
        scoped(value, session, scope)
        return value

    def start_scan(self, session: ActiveSession, body: ScanInput, key: str) -> ScanView:
        key_digest, digest = secret_digest(key), secret_digest(body.model_dump_json())
        with transaction(self.access.settings, write=True) as conn:
            now = self.access.clock()
            scope = self.authority.child(conn, session, body.child_id, guardian=True)
            self.authority.enable(conn, scope, now)
            policy = self.adapter.require_policy(now)
            if not any(body.platform in item.platforms for item in policy.protocols):
                raise ProductError(409, "DEVICE_PLATFORM_UNAVAILABLE", "当前平台的附近设备权限适配未开放")
            old = find_discovery(
                conn, session, scope, kind="scan", scope=body.child_id, key_digest=key_digest, request_digest=digest
            )
            now = self.access.clock()
            if old is not None:
                return _scan_at(old.scan(), now)
            expires_at = min(session.expires_at, now + timedelta(seconds=policy.scan_seconds))
            view = ScanView(scan_id=uuid4(), status="scanning", expires_at=expires_at)
            row = save_discovery(conn, session, scope, view, body.platform, now, key_digest, digest)
        request = StartScan(
            scan_id=row.id,
            child_id=body.child_id,
            session_id=UUID(session.session_id),
            platform=body.platform,
            platform_ref=body.platform_ref,
            expires_at=expires_at,
        )
        return self._observe_scan(session, row, "discovery/start", request)

    def scan(self, session: ActiveSession, scan_id: UUID, *, stop: bool = False) -> ScanView:
        with transaction(self.access.settings, write=stop) as conn:
            row = self._read(conn, session, scan_id, "scan")
            view = _scan_at(row.scan(), self.access.clock())
            if view.status in ("cancelled", "expired", "denied", "blocked", "unsupported"):
                return view
            if stop:
                row = update_discovery(
                    conn, row, view.model_copy(update={"status": "unknown", "candidates": ()}), stop=True
                )
        operation = "discovery/cancel" if stop else "discovery/status"
        return self._observe_scan(session, row, operation, ScanRequest(scan_id=scan_id))

    def _observe_scan(self, session: ActiveSession, row: Discovery, operation: str, request: ScanRequest) -> ScanView:
        old = row.scan()
        try:
            result = self.adapter.call(operation, request, ScanView, self.access.clock())
            if (result.scan_id, result.expires_at) != (row.id, old.expires_at):
                raise unavailable()
            candidates = self._candidates(row, result)
            if row.stopped and result.status not in ("cancelled", "expired"):
                result = old.model_copy(update={"status": "unknown", "candidates": ()})
            else:
                result = result.model_copy(update={"candidates": candidates})
        except ProductError as error:
            status = "denied" if error.status == 403 and operation == "discovery/start" else "unknown"
            result = old.model_copy(update={"status": status, "candidates": ()})
        with transaction(self.access.settings, write=True) as conn:
            self._read(conn, session, row.id, "scan")
            now = self.access.clock()
            updated = update_discovery(conn, row, _scan_at(result, now))
            return _scan_at(updated.scan(), now)

    def _candidates(self, row: Discovery, result: ScanView) -> tuple[Candidate, ...]:
        if result.status not in ("scanning", "complete") or len(result.candidates) > 100:
            return ()
        if len({device.device_id for device in result.candidates}) != len(result.candidates):
            raise unavailable()
        candidates = []
        for device in result.candidates:
            try:
                abilities = self.adapter.approved_capabilities(device, self.access.clock(), row.platform)
            except ProductError as error:
                if error.code != "DEVICE_PROTOCOL_UNAVAILABLE":
                    raise
                continue
            candidates.append(device.model_copy(update={"capabilities": abilities}))
        return tuple(candidates)

    def start_pairing(self, session: ActiveSession, scan_id: UUID, body: PairingInput, key: str) -> PairingView:
        key_digest, digest = secret_digest(key), secret_digest(body.model_dump_json())
        with transaction(self.access.settings, write=True) as conn:
            now = self.access.clock()
            scan = self._read(conn, session, scan_id, "scan")
            scope = self.authority.child(conn, session, scan.child_id, guardian=True)
            self.authority.enable(conn, scope, now)
            old = find_discovery(
                conn, session, scope, kind="pair", scope=scan.id, key_digest=key_digest, request_digest=digest
            )
            now = self.access.clock()
            if old is not None:
                pair = old.pair()
                claim = binding_claim(conn, pair.device_id)
                return pair if claim is not None and claim.pairing_id == old.id else _pair_at(pair, now)
            view = scan.scan()
            if scan.stopped or view.status not in ("scanning", "complete") or view.expires_at <= now:
                raise ProductError(409, "DEVICE_SCAN_EXPIRED", "请重新搜索后选择设备")
            target = next((device for device in view.candidates if device.device_id == body.device_id), None)
            if target is None:
                raise missing()
            self.adapter.protocol(target, now, scan.platform)
            pending_pair(conn, scan.id, now)
            expires_at = min(
                session.expires_at, now + timedelta(seconds=self.adapter.require_policy(now).pairing_seconds)
            )
            pairing = PairingView(
                pairing_id=uuid4(), device_id=target.device_id, status="waiting", expires_at=expires_at
            )
            row = save_discovery(
                conn,
                session,
                scope,
                pairing,
                scan.platform,
                now,
                key_digest,
                digest,
                parent_id=scan.id,
                candidate=target,
            )
        return self._observe_pairing(session, row, "pairing/start")

    def pairing(self, session: ActiveSession, pairing_id: UUID, request_id: str, *, stop: bool = False) -> PairingView:
        with transaction(self.access.settings, write=stop) as conn:
            row = self._read(conn, session, pairing_id, "pair")
            view = row.pair()
            claim = binding_claim(conn, view.device_id)
            if view.status in _PAIR_TERMINAL:
                return view
            if claim is not None and claim.pairing_id == row.id:
                if stop:
                    raise busy()
            else:
                claim = None
                view = _pair_at(view, self.access.clock())
                if view.status == "expired":
                    return view
                if stop:
                    row = update_discovery(conn, row, view.model_copy(update={"status": "unknown"}), stop=True)
        if claim is not None:
            return self._observe_binding(session, row, claim, "pairing/binding", request_id)[0]
        return self._observe_pairing(session, row, "pairing/cancel" if stop else "pairing/status")

    def _pair_request(self, row: Discovery) -> PairRequest:
        if row.parent_id is None or row.candidate is None:
            raise missing()
        return PairRequest(
            scan_id=row.parent_id,
            pairing_id=row.id,
            device_id=row.candidate.device_id,
            protocol_version=row.candidate.protocol_version,
            expires_at=row.pair().expires_at,
        )

    def _observe_pairing(self, session: ActiveSession, row: Discovery, operation: str) -> PairingView:
        old = row.pair()
        try:
            result = self.adapter.call(operation, self._pair_request(row), PairingView, self.access.clock())
            if (result.pairing_id, result.device_id, result.expires_at) != (
                old.pairing_id,
                old.device_id,
                old.expires_at,
            ):
                raise unavailable()
            if result.status == "bound" or result.binding_id is not None:
                raise unavailable()
            if result.status == "confirmed":
                event_at = result.physical_confirmation_at
                if (
                    event_at is None
                    or not row.created_at <= event_at <= self.access.clock()
                    or event_at >= old.expires_at
                ):
                    raise unavailable()
            if row.stopped and result.status not in ("cancelled", "expired", "rejected"):
                raise unavailable()
        except ProductError:
            result = old.model_copy(update={"status": "unknown", "physical_confirmation_at": None})
        with transaction(self.access.settings, write=True) as conn:
            current = self._read(conn, session, row.id, "pair")
            now = self.access.clock()
            claim = binding_claim(conn, old.device_id)
            if claim is not None:
                pair = current.pair()
                return pair if claim.pairing_id == row.id else _pair_at(pair, now)
            updated = update_discovery(conn, row, _pair_at(result, now))
            return _pair_at(updated.pair(), now)

    def bind(self, session: ActiveSession, body: BindInput, key: str, request_id: str) -> Binding:
        digest, key_digest = secret_digest(body.model_dump_json()), secret_digest(key)
        with transaction(self.access.settings, write=True) as conn:
            now = self.access.clock()
            row = self._read(conn, session, body.pairing_proof, "pair")
            candidate, pair = row.candidate, row.pair()
            if candidate is None or (row.child_id, candidate.device_id, candidate.protocol_version) != (
                body.child_id,
                body.device_id,
                body.protocol_version,
            ):
                raise missing()
            scope = self.authority.child(conn, session, row.child_id, guardian=True)
            self.authority.enable(conn, scope, now)
            self.adapter.protocol(candidate, now, row.platform)
            used_key = conn.execute(
                "SELECT pairing_id, request_digest FROM product_device_binding_keys "
                "WHERE actor_id = ? AND key_digest = ?",
                (scope.actor_id, key_digest),
            ).fetchone()
            if used_key is not None and (used_key[0], used_key[1]) != (str(row.id), digest):
                raise mismatch()
            previous = binding_claim(conn, body.device_id)
            if pair.status == "bound" and pair.binding_id is not None:
                expected = secret_digest(f"{key_digest}\n{digest}")
                if row.binding_digest != expected:
                    raise mismatch()
                current, _ = self.authority.for_binding(conn, session, pair.binding_id, guardian=True)
                if current.view.status != "bound":
                    raise missing()
                return current.view
            if previous is not None:
                if previous.pairing_id != row.id:
                    raise busy()
                if (previous.key_digest, previous.request_digest) != (key_digest, digest):
                    raise mismatch()
                claim, operation = previous, "pairing/binding"
            else:
                if (
                    row.stopped
                    or pair.status != "confirmed"
                    or pair.physical_confirmation_at is None
                    or pair.expires_at <= now
                ):
                    raise ProductError(409, "PHYSICAL_CONFIRMATION_REQUIRED", "请在指定设备上确认后重新核对配对状态")
                if row.parent_id is None or self._read(conn, session, row.parent_id, "scan").stopped:
                    raise missing()
                existing = active_binding(conn, body.device_id)
                if existing is not None:
                    if existing.view.child_id != row.child_id or existing.view.guardian_id != UUID(scope.guardian_id):
                        raise ProductError(409, "DEVICE_BINDING_EXISTS", "这台设备已有绑定，请先在原账号解除")
                    ensure_idle(conn, existing)
                claim = BindingClaim(
                    row.id, existing.view.binding_id if existing is not None else uuid4(), key_digest, digest
                )
                conn.execute(
                    "INSERT INTO product_device_binding_claims VALUES (?,?,?,?,?)",
                    (str(body.device_id), str(row.id), str(claim.binding_id), key_digest, digest),
                )
                conn.execute(
                    "INSERT INTO product_device_binding_keys VALUES (?,?,?,?)",
                    (scope.actor_id, key_digest, str(row.id), digest),
                )
                operation = "pairing/bind"
        _, value = self._observe_binding(session, row, claim, operation, request_id)
        if value is None:
            raise ProductError(409, "DEVICE_BINDING_UNCONFIRMED", "绑定结果待设备核对，请查询原配对操作")
        return value

    def _observe_binding(
        self, session: ActiveSession, row: Discovery, claim: BindingClaim, operation: str, request_id: str
    ) -> tuple[PairingView, Binding | None]:
        pair = row.pair()
        request = BindRequest(**self._pair_request(row).model_dump(), binding_id=claim.binding_id)
        try:
            reply = self.adapter.call(operation, request, BindResult, self.access.clock())
            if (reply.binding_id, reply.pairing_id, reply.device_id) != (claim.binding_id, row.id, pair.device_id):
                raise unavailable()
        except ProductError:
            return pair.model_copy(update={"status": "unknown"}), None
        with transaction(self.access.settings, write=True) as conn:
            current = self._read(conn, session, row.id, "pair")
            current_view = current.pair()
            if binding_claim(conn, pair.device_id) != claim:
                value = binding(conn, current_view.binding_id).view if current_view.binding_id is not None else None
                return current_view, value
            if reply.status == "rejected" and reply.receipt is None:
                conn.execute("DELETE FROM product_device_binding_claims WHERE pairing_id = ?", (str(row.id),))
                failed = current_view.model_copy(update={"status": "rejected", "physical_confirmation_at": None})
                return update_discovery(conn, current, failed).pair(), None
            return self._finish_binding(conn, session, current, claim, reply, request_id)

    def _finish_binding(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        row: Discovery,
        claim: BindingClaim,
        reply: BindResult,
        request_id: str,
    ) -> tuple[PairingView, Binding | None]:
        pair, selected, receipt, now = row.pair(), row.candidate, reply.receipt, self.access.clock()
        if (
            reply.status != "bound"
            or receipt is None
            or selected is None
            or pair.physical_confirmation_at is None
            or (receipt.binding_id, receipt.pairing_id) != (claim.binding_id, row.id)
            or (
                receipt.device.device_id,
                receipt.device.model_id,
                receipt.device.protocol_version,
                receipt.device.identifier_suffix,
            )
            != (selected.device_id, selected.model_id, selected.protocol_version, selected.identifier_suffix)
            or not (receipt.authenticated and receipt.physically_confirmed and receipt.capabilities_read)
            or receipt.telemetry.observed_at < pair.physical_confirmation_at
            or self.adapter.live(receipt.telemetry, now) != "connected"
        ):
            return pair.model_copy(update={"status": "unknown"}), None
        scope = self.authority.child(conn, session, row.child_id, guardian=True)
        self.authority.enable(conn, scope, now)
        capabilities = self.adapter.approved_capabilities(receipt.device, now, row.platform)
        before = active_binding(conn, pair.device_id)
        if before is not None and before.view.binding_id != claim.binding_id:
            raise busy()
        details = receipt.device.model_dump(exclude={"capabilities"})
        value = Binding(
            **details,
            binding_id=claim.binding_id,
            child_id=row.child_id,
            guardian_id=UUID(scope.guardian_id),
            status="bound",
            revision=before.view.revision + 1 if before is not None else 1,
            paired_at=pair.physical_confirmation_at,
            capabilities=capabilities,
        )
        save_binding(conn, BindingRecord(value, receipt.telemetry, receipt.adapter_ref), before)
        conn.execute("DELETE FROM product_device_binding_claims WHERE pairing_id = ?", (str(row.id),))
        conn.execute(
            "UPDATE product_device_discovery SET binding_digest = ? WHERE discovery_id = ?",
            (secret_digest(f"{claim.key_digest}\n{claim.request_digest}"), str(row.id)),
        )
        value_view = pair.model_copy(update={"status": "bound", "binding_id": value.binding_id})
        update_discovery(conn, row, value_view)
        audit_device(
            conn,
            scope.actor_id,
            row.child_id,
            value.binding_id,
            "device.bound",
            value.revision,
            ("status", "capabilities"),
            request_id,
            now,
        )
        return value_view, value
