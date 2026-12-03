from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictInt

from shenban.asr.personal.contracts import PersonalAudio, PersonalResult, PersonalRun
from shenban.product.adaptation.policy import AdaptationPolicy
from shenban.product.contents.models import Positive, Reason
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.recording_uploads.models import UploadBinding
from shenban.product.scenes.models import Revision

Status = Literal["queued", "running", "cancelling", "succeeded", "failed", "cancelled"]
Phase = Literal["preparing", "modeling", "training", "validating"]
CommandAction = Literal["cancel", "retry"]
Action = Literal["build", CommandAction]
Count = Annotated[StrictInt, Field(ge=0)]


class BuildRequest(FrozenModel):
    purpose: Literal["recognition_adaptation"]
    consent_id: UUID
    expected_revision: Revision


class AdaptationCommand(FrozenModel):
    expected_revision: Revision
    reason: Reason | None = None


class Accepted(FrozenModel):
    job_id: UUID


class InputSummary(FrozenModel):
    plan_version_id: UUID
    policy_ref: UUID
    model_revision: str
    training_samples: Count
    validation_samples: Count
    test_samples: Count


class ProfileReadyReceipt(FrozenModel):
    event_id: UUID
    profile_id: UUID
    version: Positive


class AdaptationJob(FrozenModel):
    kind: Literal["recognition_adaptation"] = "recognition_adaptation"
    job_id: UUID
    collection_id: UUID
    child_id: UUID
    consent_id: UUID
    input_snapshot: InputSummary
    status: Status
    phase: Phase | None
    progress: None = None
    revision: Revision
    parent_job_id: UUID | None
    result_ref: UUID | None
    error_code: str | None
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: UUID
    ready_event: ProfileReadyReceipt | None = Field(default=None, exclude_if=lambda value: value is None)


class BuildPreview(FrozenModel):
    collection_id: UUID
    child_id: UUID
    consent_id: UUID
    collection_revision: Revision
    available: bool = False
    reason: str | None = None
    error_code: str | None = None
    training_samples: Count | None = None
    validation_samples: Count | None = None
    test_samples: Count | None = None
    minimum_training_samples: Count | None = None
    required_validation_samples: Count | None = None
    required_test_samples: Count | None = None
    latest_job: AdaptationJob | None = None


class FrozenSample(FrozenModel):
    item_id: UUID
    audio: PersonalAudio
    recording_revision: Revision
    recording_digest: str


class FrozenJobInput(FrozenModel):
    authority: UploadBinding
    policy: AdaptationPolicy
    samples: tuple[FrozenSample, ...]

    @property
    def summary(self) -> InputSummary:
        roles = tuple(sample.audio.split for sample in self.samples)
        return InputSummary(
            plan_version_id=self.policy.plan_version_id,
            policy_ref=self.policy.policy_ref,
            model_revision=self.policy.model.revision,
            training_samples=roles.count("train"),
            validation_samples=roles.count("validation"),
            test_samples=roles.count("test"),
        )

    def run(self) -> PersonalRun:
        approval = self.policy
        return PersonalRun(
            model=approval.model,
            samples=tuple(sample.audio for sample in self.samples),
            device=approval.device,
            steps=approval.steps,
            rank=approval.rank,
            learning_rate=approval.learning_rate,
            seed=approval.seed,
            thread_count=approval.thread_count,
        )


class Candidate(FrozenModel):
    profile_id: UUID
    job_id: UUID
    child_id: UUID
    consent_id: UUID
    artifact: str
    evaluation: PersonalResult
