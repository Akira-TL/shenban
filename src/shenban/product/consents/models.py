import unicodedata
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, field_validator

from shenban.product.children.models import ConsentView
from shenban.product.errors import ApiModel


class RevokeConsent(ApiModel):
    reason: str
    expected_revision: Annotated[int, Field(strict=True, ge=1)]

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str) -> str:
        value = unicodedata.normalize("NFC", value.strip())
        if not value or len(value) > 2000:
            raise ValueError("撤回理由需要1至2000个字符")
        return value


class RevokedConsent(ConsentView):
    impact_job_id: str


class ConsentImpactInput(ApiModel):
    action: Literal["consent_revocation"] = "consent_revocation"
    consent_id: str
    purpose: Literal["service", "recognition_adaptation", "voice_synthesis", "model_improvement"]
    revoked_at: AwareDatetime


class DeviceStopCounts(ApiModel):
    confirmed_count: Annotated[int, Field(ge=0)]
    pending_count: Annotated[int, Field(ge=0)]


class DevicePlaybackStopCounts(DeviceStopCounts):
    pass


class ConsentImpactJob(ApiModel):
    job_id: str
    child_id: str
    kind: Literal["deletion"] = "deletion"
    input_snapshot: ConsentImpactInput
    status: Literal["queued", "running", "succeeded", "failed"]
    progress: Annotated[float | None, Field(ge=0, le=100)] = None
    parent_job_id: str | None = None
    result_ref: str | None = None
    error_code: str | None = None
    device_playback_stops: DevicePlaybackStopCounts | None = None
    device_recording_stops: DeviceStopCounts | None = None
    revision: int = 1
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: str


class ConsentRevokedEvent(ApiModel):
    consent_id: str
    impact_job_id: str
    purpose: Literal["service", "recognition_adaptation", "voice_synthesis", "model_improvement"]
