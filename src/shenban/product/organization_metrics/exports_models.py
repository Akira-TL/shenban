from datetime import date, timedelta
from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, model_validator

from shenban.product.expression_exports.models import Purpose
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.organization_metrics.models import OrganizationMetrics
from shenban.product.trends.models import Granularity


class OrganizationExportFilters(FrozenModel):
    org_id: UUID
    group_id: UUID | None = None
    start: date
    end: date
    granularity: Granularity
    comparison_start: date | None = None
    comparison_end: date | None = None

    @model_validator(mode="after")
    def validate_periods(self) -> Self:
        if self.start > self.end:
            raise ValueError("结束日期不得早于起始日期")
        start, end = self.comparison_start, self.comparison_end
        if (start is None) != (end is None):
            raise ValueError("对照周期必须同时提供起止日期")
        if start is not None and end is not None:
            if start > end or (self.start - end) != timedelta(days=1) or end - start != self.end - self.start:
                raise ValueError("对照周期须紧邻当前周期且等长")
        return self


class CreateOrganizationExport(FrozenModel):
    resource_type: Literal["organization_metrics"]
    filters: OrganizationExportFilters
    format: Literal["json"]
    purpose: Purpose


class OrganizationExportReceipt(FrozenModel):
    resource_type: Literal["organization_metrics"] = "organization_metrics"
    export_id: UUID
    filter_snapshot: OrganizationExportFilters
    format: Literal["json"] = "json"
    status: Literal["completed", "expired"] = "completed"
    expires_at: AwareDatetime
    revision: Literal[1, 2] = 1


class OrganizationExportFile(FrozenModel):
    version: Literal[1] = 1
    generated_at: AwareDatetime
    filter_snapshot: OrganizationExportFilters
    current: OrganizationMetrics
    comparison: OrganizationMetrics | None
