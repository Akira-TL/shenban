from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, StrictBool

from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.scenes.models import Revision

ProfileStatus = Literal["ready", "disabled", "revoked"]


class ProfileSummary(FrozenModel):
    profile_id: UUID
    child_id: UUID
    version: Revision
    model_version_id: str
    status: ProfileStatus
    active: bool
    revision: Revision


class RecognitionProfile(ProfileSummary):
    source_sample_ids: tuple[UUID, ...]
    consent_id: UUID
    verified_at: AwareDatetime
    active_version: Revision | None
    can_enable: bool
    unavailable_reason: str | None


class SetProfileActive(FrozenModel):
    active: StrictBool
    expected_revision: Revision
