from collections.abc import Callable
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BeforeValidator, Field

from shenban.api.models import ServiceResult
from shenban.asr.personal.inference import PersonalInferenceTarget
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.scenes.models import Revision, normalized_text

InferenceEngine = Callable[[bytes], ServiceResult]
PersonalEngine = Callable[[bytes, PersonalInferenceTarget], ServiceResult]
JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]
Failure = Literal[
    "NO_TRANSCRIPT",
    "INFERENCE_UNAVAILABLE",
    "INFERENCE_INPUT_UNAVAILABLE",
    "INFERENCE_TIMEOUT",
    "INFERENCE_ACCESS_LOST",
]


class ExpectedVersion(FrozenModel):
    expected_revision: Revision


class RetryVersion(ExpectedVersion):
    reason: Annotated[str, BeforeValidator(normalized_text), Field(min_length=1, max_length=200)] | None = None


class InferenceAccepted(FrozenModel):
    inference_job_id: UUID


class RecognitionJob(FrozenModel):
    job_id: UUID
    session_id: UUID
    child_id: UUID
    kind: Literal["expression_recognition"] = "expression_recognition"
    status: JobStatus
    progress: None = None
    parent_job_id: UUID | None
    result_ref: UUID | None
    result_revision: Revision | None
    error_code: Failure | None
    model_version: str | None
    created_at: AwareDatetime
    updated_at: AwareDatetime
    revision: Revision
