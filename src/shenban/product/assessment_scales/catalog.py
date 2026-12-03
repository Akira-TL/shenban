import sqlite3
from datetime import datetime
from uuid import UUID

from shenban.product.assessment_scales.models import AssessmentType, ScaleApproval, ScaleOption, ScaleSnapshot
from shenban.product.assessment_scales.store import StoredScale, initialize, read_versions
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin


def _not_found() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有适用的已批准量表版本")


def _require_usable(
    stored: StoredScale, age_years: int, now: datetime, assessment_type: AssessmentType | None = None
) -> ScaleApproval:
    approval = stored.approval()
    scale = approval.scale
    if (
        (assessment_type is not None and scale.snapshot.type != assessment_type)
        or not scale.age_range.min_years <= age_years <= scale.age_range.max_years
        or now.timestamp() < stored.published_at
    ):
        raise _not_found()
    if stored.withdrawn_at is not None:
        raise ProductError(410, "RESOURCE_EXPIRED", "量表版本已撤下")
    if now >= approval.expires_at:
        raise ProductError(410, "RESOURCE_EXPIRED", "量表版本的审核已到期")
    return approval


class AssessmentScales:
    def __init__(self, settings: ProductSettings) -> None:
        self.settings = settings
        initialize(settings)

    def available(
        self, conn: sqlite3.Connection, *, origin: DataOrigin, age_years: int, now: datetime
    ) -> tuple[ScaleOption, ...]:
        if origin == "synthetic" and not self.settings.allow_synthetic_data:
            return ()
        if now.utcoffset() is None:
            raise ValueError("量表查询时间须包含时区")
        versions = read_versions(
            conn,
            "WHERE v.origin=? AND w.version_id IS NULL ORDER BY v.scale_id,v.version DESC",
            (origin,),
        )
        options: list[ScaleOption] = []
        for stored in versions:
            try:
                approval = _require_usable(stored, age_years, now)
            except ProductError as error:
                if error.status not in (404, 410):
                    raise
                continue
            options.append(approval.scale.snapshot.option())
        return tuple(options)

    def require(
        self,
        conn: sqlite3.Connection,
        scale_version_id: UUID,
        *,
        assessment_type: AssessmentType,
        origin: DataOrigin,
        age_years: int,
        now: datetime,
    ) -> ScaleSnapshot:
        return self.approved(
            conn,
            scale_version_id,
            assessment_type=assessment_type,
            origin=origin,
            age_years=age_years,
            now=now,
        ).scale.snapshot

    def approved(
        self,
        conn: sqlite3.Connection,
        scale_version_id: UUID,
        *,
        assessment_type: AssessmentType,
        origin: DataOrigin,
        age_years: int,
        now: datetime,
    ) -> ScaleApproval:
        if origin == "synthetic" and not self.settings.allow_synthetic_data:
            raise _not_found()
        if now.utcoffset() is None:
            raise ValueError("量表查询时间须包含时区")
        versions = read_versions(conn, "WHERE v.version_id=? AND v.origin=?", (str(scale_version_id), origin))
        if not versions:
            raise _not_found()
        return _require_usable(versions[0], age_years, now, assessment_type)
