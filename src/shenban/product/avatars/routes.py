from threading import BoundedSemaphore
from uuid import UUID

from fastapi import APIRouter, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData, UploadFile
from starlette.exceptions import HTTPException

from shenban.product.access import ProductAccess
from shenban.product.avatars.authorization import AvatarAuthorization
from shenban.product.avatars.codec import MAX_INPUT_BYTES, ProcessedAvatar, process_avatar
from shenban.product.avatars.models import AvatarView
from shenban.product.avatars.storage.builtin import read_builtin
from shenban.product.avatars.store import AvatarStore, request_digest, require_key
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.responses import ApiReply, response_meta

MAX_BODY_BYTES = MAX_INPUT_BYTES + 65536
MAX_CONCURRENT_DECODES = 2
DECODE_SLOTS = BoundedSemaphore(MAX_CONCURRENT_DECODES)


def decode_avatar(payload: bytes, content_type: str) -> ProcessedAvatar:
    if not DECODE_SLOTS.acquire(blocking=False):
        raise ProductError(429, "RATE_LIMITED", "当前图片处理较多，请稍后重试", retryable=True, retry_after=1)
    try:
        return process_avatar(payload, content_type)
    finally:
        DECODE_SLOTS.release()


def require_guardian(session: ActiveSession) -> None:
    if Role.GUARDIAN not in session.identity.roles:
        raise ProductError(403, "GRANT_DENIED", "当前身份没有可用的监护管理权限")


def unique_header(request: Request, name: str) -> str | None:
    values = request.headers.getlist(name)
    if len(values) > 1:
        raise ProductError(422, "VALIDATION_FAILED", "请勿重复提交头像请求头")
    return values[0] if values else None


def identifier(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as error:
        raise ProductError(422, "VALIDATION_FAILED", "头像目标或提交准备标识格式不正确") from error


def avatar_form(form: FormData) -> tuple[UploadFile, str | None]:
    file: UploadFile | None = None
    child_id: str | None = None
    seen: set[str] = set()
    for name, value in form.multi_items():
        if name in seen:
            raise ProductError(422, "VALIDATION_FAILED", "每次只能提交一张头像和一个目标")
        seen.add(name)
        if name == "file" and isinstance(value, UploadFile):
            file = value
        elif name == "childId" and isinstance(value, str):
            child_id = identifier(value)
        else:
            raise ProductError(422, "VALIDATION_FAILED", "头像提交包含不支持的字段")
    if file is None:
        raise ProductError(422, "VALIDATION_FAILED", "请选择一张有效图片")
    return file, child_id


async def read_file(file: UploadFile) -> bytes:
    chunks = bytearray()
    while chunk := await file.read(65536):
        if len(chunks) + len(chunk) > MAX_INPUT_BYTES:
            raise ProductError(413, "PAYLOAD_TOO_LARGE", "原始图片不能超过5 MiB")
        chunks.extend(chunk)
    return bytes(chunks)


def mount_avatars(router: APIRouter, access: ProductAccess) -> None:
    store = AvatarStore(access.settings, access.clock)
    authority = AvatarAuthorization(access.settings, access.clock)

    @router.post("/assets/avatar", status_code=201, max_body_size=MAX_BODY_BYTES)
    async def upload(request: Request, response: Response) -> ApiReply[AvatarView]:
        session = await run_in_threadpool(access.write, request)
        require_guardian(session)
        key = require_key(unique_header(request, "idempotency-key"))
        consent_header = unique_header(request, "x-onboarding-consent")
        consent_id = identifier(consent_header) if consent_header is not None else None
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "multipart/form-data":
            raise ProductError(415, "UNSUPPORTED_MEDIA_TYPE", "请使用图片表单提交头像")
        try:
            async with request.form(max_files=1, max_fields=1, max_part_size=65536) as form:
                file, child_id = avatar_form(form)
                if child_id is not None and consent_id is not None:
                    raise ProductError(422, "VALIDATION_FAILED", "儿童目标与首次建档准备不能同时提交")
                if child_id is None and consent_id is None:
                    raise ProductError(403, "GRANT_DENIED", "首次建档头像需要有效的提交准备")
                payload = await read_file(file)
                content_type = file.content_type or ""
                value = await run_in_threadpool(store.replay, session, key, payload, content_type, child_id, consent_id)
                if value is None:
                    if child_id is not None:
                        target = await run_in_threadpool(authority.child, session, child_id)
                    elif consent_id is not None:
                        target = await run_in_threadpool(authority.onboarding, session, consent_id)
                    else:
                        raise ProductError(403, "GRANT_DENIED", "首次建档头像需要有效的提交准备")
                    image = await run_in_threadpool(decode_avatar, payload, content_type)
                    if consent_id is not None:
                        target = await run_in_threadpool(authority.onboarding, session, consent_id)
                    digest = request_digest(payload, content_type, target)
                    value = await run_in_threadpool(store.put, session, target, key, digest, image)
        except HTTPException as error:
            if error.status_code == 413:
                raise ProductError(413, "PAYLOAD_TOO_LARGE", "头像请求超过允许大小") from error
            raise ProductError(400, "VALIDATION_FAILED", "图片表单无法读取，请检查字段和文件后重试") from error
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @router.get("/assets/avatar/{asset_id}")
    def avatar(asset_id: UUID, request: Request) -> Response:
        session = access.session(request)
        access.origin(request)
        payload = read_builtin(str(asset_id))
        if payload is None:
            require_guardian(session)
            payload = store.read(session, str(asset_id))
        else:
            store.cleanup()
        response = Response(
            payload,
            media_type="image/webp",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )
        response_meta(response, access.clock)
        return response
