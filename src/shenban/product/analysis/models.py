from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from shenban.product.errors import ApiModel
from shenban.product.overview.models import MetricPeriod


class AnalysisExample(ApiModel):
    attempt_id: UUID
    item_id: UUID
    content_version_id: UUID
    item_label: str
    submitted_at: AwareDatetime
    status: Literal["unscored"] = "unscored"
    original_audio_url: str
    reference_audio_url: str | None = None


class ChildAnalysis(ApiModel):
    child_id: UUID
    today: date
    period: MetricPeriod
    updated_at: AwareDatetime
    phonemes: tuple[()] = ()
    errors: tuple[()] = ()
    sample_count: Literal[0] = 0
    confidence: None = None
    algorithm_version: None = None
    analysis_version: None = None
    reason: Literal["ASSESSMENT_UNAVAILABLE"] = "ASSESSMENT_UNAVAILABLE"
    examples: tuple[AnalysisExample, ...]
