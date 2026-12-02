from collections.abc import Callable, Coroutine
from typing import Annotated
from uuid import UUID

from fastapi import Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic.alias_generators import to_camel

from shenban.product.errors import ApiModel, FieldError, ProductError
from shenban.product.plan_withdrawals.models import WithdrawPlan
from shenban.product.plans.models import CreateDraft, PublishPlan, ReplaceDraft, TaskInput

Organization = Annotated[UUID | None, Header(alias="X-Organization-ID")]
IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]


def require_unique_key(request: Request) -> None:
    if len(request.headers.getlist("idempotency-key")) != 1:
        error = FieldError(field="Idempotency-Key", code="INVALID_FIELD", message="请提供唯一的操作编号")
        raise ProductError(422, "VALIDATION_FAILED", "请提供唯一的计划操作编号", (error,))


def public_alias(model: type[ApiModel], name: str) -> str | None:
    if (field := model.model_fields.get(name)) is not None:
        return field.alias or name
    return name if any(field.alias == name for field in model.model_fields.values()) else None


def validation_field(location: tuple[str | int, ...]) -> str:
    match location:
        case ("body", "tasks", int(index), str(name)):
            field = public_alias(TaskInput, name)
            return f"tasks.{index}.{field}" if field is not None else f"tasks.{index}"
        case ("body", "tasks", int(index)):
            return f"tasks.{index}"
        case ("body", str(name)):
            return (
                public_alias(CreateDraft, name)
                or public_alias(ReplaceDraft, name)
                or public_alias(PublishPlan, name)
                or public_alias(WithdrawPlan, name)
                or "request"
            )
        case ("path", ("child_id" | "plan_id" | "plan_version_id" | "withdrawal_id") as name):
            return to_camel(name)
        case ("query", ("cursor" | "limit" | "status" | "effectiveDate") as name):
            return name
        case ("header", ("Idempotency-Key" | "X-Organization-ID") as name):
            return name
        case _:
            return "request"


class PlanRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[None, None, Response]]:
        handler = super().get_route_handler()

        async def validate(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as error:
                fields = tuple(
                    FieldError(
                        field=validation_field(item["loc"]),
                        code="INVALID_FIELD",
                        message="请检查此项输入",
                    )
                    for item in error.errors()
                )
                raise ProductError(422, "VALIDATION_FAILED", "请检查训练计划请求中的字段", fields) from None

        return validate
