from uuid import uuid4

from fastapi import Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", alias_generator=to_camel, populate_by_name=True)


class FieldError(ApiModel):
    field: str
    code: str
    message: str


class ErrorInfo(ApiModel):
    code: str
    message: str
    field_errors: tuple[FieldError, ...] = ()
    retryable: bool = False
    request_id: str
    current_revision: int | None = None


class ErrorResponse(ApiModel):
    error: ErrorInfo


class ProductError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        field_errors: tuple[FieldError, ...] = (),
        *,
        retryable: bool = False,
        retry_after: int | None = None,
        current_revision: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.field_errors = field_errors
        self.retryable = retryable
        self.retry_after = retry_after
        self.current_revision = current_revision


async def handle_product_error(request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, ProductError):
        raise error
    request_id = str(uuid4())
    body = ErrorResponse(
        error=ErrorInfo(
            code=error.code,
            message=error.message,
            field_errors=error.field_errors,
            retryable=error.retryable,
            request_id=request_id,
            current_revision=error.current_revision,
        )
    )
    response = JSONResponse(
        body.model_dump(mode="json", by_alias=True),
        status_code=error.status,
        headers={"Cache-Control": "no-store", "X-Request-ID": request_id},
    )
    if error.retry_after is not None:
        response.headers["Retry-After"] = str(error.retry_after)
    return response


async def handle_product_validation(request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, RequestValidationError):
        raise error
    if not request.url.path.startswith("/api/v1/"):
        return await request_validation_exception_handler(request, error)
    allowed_fields = (
        "credential",
        "sessionId",
        "nickname",
        "birthDate",
        "ageYears",
        "gender",
        "avatarAssetId",
        "verificationRef",
        "consentId",
        "operationId",
        "policyVersion",
        "service",
        "modelImprovement",
        "profile",
        "cursor",
        "limit",
        "q",
        "expectedRevision",
        "reason",
        "purpose",
        "evidenceRef",
        "expiresAt",
        "role",
        "status",
        "x-organization-id",
        "resourceId",
        "actorId",
        "start",
        "end",
        "orgId",
        "inviteeContact",
        "name",
        "resourceIds",
        "actions",
        "token",
        "identityProofRef",
        "date",
        "text",
        "week",
        "Idempotency-Key",
        "childId",
        "action",
        "type",
        "scaleVersionId",
        "observation",
        "score",
        "recordingId",
        "advance",
        "conclusion",
        "scoresRef",
        "version",
        "snapshotHash",
    )
    fields = tuple(
        FieldError(
            field=next((str(part) for part in reversed(item["loc"]) if part in allowed_fields), "request"),
            code="INVALID_FIELD",
            message="请检查此项输入",
        )
        for item in error.errors()
    )
    return await handle_product_error(
        request, ProductError(422, "VALIDATION_FAILED", "填写内容不正确，请检查后再试", fields)
    )
