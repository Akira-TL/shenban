from datetime import UTC, datetime
from uuid import UUID

from pydantic import AwareDatetime, Field, field_validator

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ApiModel, FieldError, ProductError
from shenban.product.organizations.mutations.models import MemberPermissions


class AuditFilters(ApiModel):
    resource_id: UUID | None = None
    actor_id: UUID | None = None
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None

    @field_validator("start", "end")
    @classmethod
    def utc_period(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None

    def validate_period(self) -> None:
        if (self.start is None) != (self.end is None):
            field = "start" if self.start is None else "end"
            raise ProductError(
                422,
                "VALIDATION_FAILED",
                "请同时提供审计查询的开始和结束时刻",
                (FieldError(field=field, code="REQUIRED", message="开始和结束时刻必须同时填写"),),
            )
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise ProductError(
                422,
                "VALIDATION_FAILED",
                "审计查询结束时刻必须晚于开始时刻",
                (FieldError(field="end", code="INVALID_FIELD", message="请提供晚于开始时刻的结束时刻"),),
            )


class AuditView(ApiModel):
    audit_id: str
    actor_id: str
    org_id: str | None
    child_id: str | None
    resource_type: str
    resource_id: str
    action: str
    diff: AuditDiff
    purpose: str | None
    request_id: str
    server_time: AwareDatetime
    result: str


class PermissionChange(ApiModel):
    operation_id: str
    membership_id: str
    before: MemberPermissions
    after: MemberPermissions
    policy_version: str | None
    suspension_event_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)


class AuditDetail(ApiModel):
    event: AuditView
    permission_change: PermissionChange | None
