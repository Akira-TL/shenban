import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, FastAPI, Header, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.access import ProductAccess
from shenban.product.children.onboarding.service import require_key
from shenban.product.database import connect
from shenban.product.devices.actions import DeviceActions
from shenban.product.devices.adapter import DeviceAdapter, DeviceSettings
from shenban.product.devices.authority import AuthorityIdentity, DeviceAuthority
from shenban.product.devices.bindings import DeviceBindings
from shenban.product.devices.discovery import DiscoveryService
from shenban.product.devices.firmware import DeviceFirmware
from shenban.product.devices.models import (
    Binding,
    BindingStatus,
    BindInput,
    CommandInput,
    ConfirmGuardian,
    DeviceGuardianProof,
    DeviceWorkspace,
    OperationView,
    PairingInput,
    PairingView,
    RecoverInput,
    ScanInput,
    ScanView,
    UnbindInput,
    UpgradeInput,
)
from shenban.product.devices.schema import SCHEMA
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.responses import ApiReply, response_meta

RequestKey = Annotated[str | None, Header(alias="Idempotency-Key")]


class CommandSubmission(OperationView):
    command_id: UUID


class UnbindSubmission(OperationView):
    unbind_job_id: UUID


class UpgradeSubmission(OperationView):
    upgrade_job_id: UUID


class RecoverySubmission(OperationView):
    recovery_job_id: UUID


class BrowserDeviceAuthority(DeviceAuthority):
    def child(
        self, conn: sqlite3.Connection, session: ActiveSession, child_id: UUID, *, guardian: bool = False
    ) -> AuthorityIdentity:
        if session.demo_portal:
            raise ProductError(403, "GRANT_DENIED", "直达演示会话无法访问实体设备")
        return super().child(conn, session, child_id, guardian=guardian)


def request_key(request: Request, value: str | None, default: str | None = None) -> str:
    if len(request.headers.getlist("idempotency-key")) > 1:
        raise ProductError(422, "VALIDATION_FAILED", "每次设备提交只能提供一个幂等标识")
    return require_key(value if value is not None else default)


def mount_devices(
    router: APIRouter,
    access: ProductAccess,
    config: DeviceSettings | None = None,
    *,
    adapter: DeviceAdapter | None = None,
) -> DeviceBindings:
    with connect(access.settings) as conn:
        conn.executescript(SCHEMA)
    driver = adapter if adapter is not None else DeviceAdapter(config if config else DeviceSettings.from_environment())
    authority = BrowserDeviceAuthority(access, driver)
    bindings = DeviceBindings(authority)
    discovery = DiscoveryService(authority)
    actions = DeviceActions(bindings)
    firmware = DeviceFirmware(actions)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if not authority.adapter.configured:
            yield
            return
        stop = Event()
        worker = Thread(target=actions.maintain_unbinds, args=(stop,), name="device-unbinds", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            await run_in_threadpool(worker.join)

    device_routes = APIRouter(lifespan=lifespan)

    @device_routes.get("/children/{child_id}/device-bindings")
    def workspace(child_id: UUID, request: Request, response: Response) -> ApiReply[DeviceWorkspace]:
        value = bindings.workspace(access.session(request), child_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @device_routes.post("/device-scans", status_code=202)
    def scan_create(
        body: ScanInput, request: Request, response: Response, key: RequestKey = None
    ) -> ApiReply[ScanView]:
        session = access.write(request)
        value = discovery.start_scan(session, body, request_key(request, key))
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @device_routes.get("/device-scans/{scan_id}")
    def scan_status(scan_id: UUID, request: Request, response: Response) -> ApiReply[ScanView]:
        return ApiReply(
            data=discovery.scan(access.session(request), scan_id), meta=response_meta(response, access.clock)
        )

    @device_routes.delete("/device-scans/{scan_id}")
    def scan_stop(scan_id: UUID, request: Request, response: Response) -> ApiReply[ScanView]:
        value = discovery.scan(access.write(request), scan_id, stop=True)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @device_routes.post("/device-scans/{scan_id}/pairings", status_code=202)
    def pair_start(
        scan_id: UUID, body: PairingInput, request: Request, response: Response, key: RequestKey = None
    ) -> ApiReply[PairingView]:
        session = access.write(request)
        value = discovery.start_pairing(session, scan_id, body, request_key(request, key))
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @device_routes.get("/device-pairings/{pairing_id}")
    def pair_status(pairing_id: UUID, request: Request, response: Response) -> ApiReply[PairingView]:
        session, meta = access.session(request), response_meta(response, access.clock)
        return ApiReply(data=discovery.pairing(session, pairing_id, meta.request_id), meta=meta)

    @device_routes.delete("/device-pairings/{pairing_id}")
    def pair_stop(pairing_id: UUID, request: Request, response: Response) -> ApiReply[PairingView]:
        session, meta = access.write(request), response_meta(response, access.clock)
        return ApiReply(data=discovery.pairing(session, pairing_id, meta.request_id, stop=True), meta=meta)

    @device_routes.post("/device-bindings", status_code=201)
    def bind_device(body: BindInput, request: Request, response: Response, key: RequestKey = None) -> ApiReply[Binding]:
        session, meta = access.write(request), response_meta(response, access.clock)
        value = discovery.bind(session, body, request_key(request, key), meta.request_id)
        meta.revision, meta.server_time = value.revision, access.clock()
        return ApiReply(data=value, meta=meta)

    @device_routes.get("/device-bindings/{binding_id}")
    def read_binding(binding_id: UUID, request: Request, response: Response) -> ApiReply[BindingStatus]:
        value = bindings.state(access.session(request), binding_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.binding.revision))

    @device_routes.post("/device-bindings/{binding_id}/guardian-confirmations", status_code=201)
    def confirmation(
        binding_id: UUID, body: ConfirmGuardian, request: Request, response: Response
    ) -> ApiReply[DeviceGuardianProof]:
        value = authority.verify(access.write(request), binding_id, body)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @device_routes.delete("/device-bindings/{binding_id}", status_code=202)
    def unbind_device(
        binding_id: UUID, body: UnbindInput, request: Request, response: Response, key: RequestKey = None
    ) -> ApiReply[UnbindSubmission]:
        session, meta = access.write(request), response_meta(response, access.clock)
        value = actions.unbind(session, binding_id, body, request_key(request, key), meta.request_id)
        meta.operation_id = str(value.operation_id)
        return ApiReply(data=UnbindSubmission(**value.model_dump(), unbind_job_id=value.operation_id), meta=meta)

    @device_routes.get("/device-bindings/{binding_id}/unbind-jobs/{job_id}")
    def unbind_status(binding_id: UUID, job_id: UUID, request: Request, response: Response) -> ApiReply[OperationView]:
        session, meta = access.session(request), response_meta(response, access.clock)
        return ApiReply(data=actions.status(session, binding_id, job_id, "unbind", meta.request_id), meta=meta)

    @device_routes.post("/devices/{device_id}/commands", status_code=202)
    def send_command(
        device_id: UUID, body: CommandInput, request: Request, response: Response, key: RequestKey = None
    ) -> ApiReply[CommandSubmission]:
        session, meta = access.write(request), response_meta(response, access.clock)
        value = actions.command(
            session, device_id, body, request_key(request, key, str(body.command_id)), meta.request_id
        )
        meta.operation_id = str(value.operation_id)
        return ApiReply(data=CommandSubmission(**value.model_dump(), command_id=value.operation_id), meta=meta)

    @device_routes.get("/devices/{device_id}/commands/{command_id}")
    def command_status(
        device_id: UUID, command_id: UUID, request: Request, response: Response
    ) -> ApiReply[OperationView]:
        session, meta = access.session(request), response_meta(response, access.clock)
        binding_id = bindings.by_device(session, device_id).view.binding_id
        return ApiReply(data=actions.status(session, binding_id, command_id, "command", meta.request_id), meta=meta)

    @device_routes.post("/devices/{device_id}/firmware-upgrades", status_code=202)
    def upgrade_start(
        device_id: UUID, body: UpgradeInput, request: Request, response: Response, key: RequestKey = None
    ) -> ApiReply[UpgradeSubmission]:
        session, meta = access.write(request), response_meta(response, access.clock)
        value = firmware.upgrade(session, device_id, body, request_key(request, key), meta.request_id)
        meta.operation_id = str(value.operation_id)
        return ApiReply(data=UpgradeSubmission(**value.model_dump(), upgrade_job_id=value.operation_id), meta=meta)

    @device_routes.get("/devices/{device_id}/firmware-upgrades/{job_id}")
    def upgrade_status(device_id: UUID, job_id: UUID, request: Request, response: Response) -> ApiReply[OperationView]:
        session, meta = access.session(request), response_meta(response, access.clock)
        binding_id = bindings.by_device(session, device_id).view.binding_id
        return ApiReply(data=actions.status(session, binding_id, job_id, "upgrade", meta.request_id), meta=meta)

    @device_routes.post("/devices/{device_id}/firmware-upgrades/{job_id}/recoveries", status_code=202)
    def recover_start(
        device_id: UUID, job_id: UUID, body: RecoverInput, request: Request, response: Response, key: RequestKey = None
    ) -> ApiReply[RecoverySubmission]:
        session, meta = access.write(request), response_meta(response, access.clock)
        value = firmware.recover(session, device_id, job_id, body, request_key(request, key), meta.request_id)
        meta.operation_id = str(value.operation_id)
        return ApiReply(data=RecoverySubmission(**value.model_dump(), recovery_job_id=value.operation_id), meta=meta)

    @device_routes.get("/devices/{device_id}/firmware-recoveries/{job_id}")
    def recovery_status(device_id: UUID, job_id: UUID, request: Request, response: Response) -> ApiReply[OperationView]:
        session, meta = access.session(request), response_meta(response, access.clock)
        binding_id = bindings.by_device(session, device_id).view.binding_id
        return ApiReply(data=actions.status(session, binding_id, job_id, "recover", meta.request_id), meta=meta)

    router.include_router(device_routes)
    return bindings
