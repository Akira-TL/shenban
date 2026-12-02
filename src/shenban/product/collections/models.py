from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from shenban.product.collections.plans.models import CollectionPlanVersion, PlanKind
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.scenes.models import Revision


class CreateCollection(FrozenModel):
    kind: PlanKind
    collection_plan_version_id: UUID
    consent_id: UUID


class DiscardCollection(FrozenModel):
    expected_revision: Revision


class CollectionDirectory(FrozenModel):
    child_id: UUID
    kind: PlanKind
    consent_id: UUID | None
    plans: tuple[CollectionPlanVersion, ...]


class CollectionView(FrozenModel):
    collection_id: UUID
    child_id: UUID
    kind: PlanKind
    collection_plan_version_id: UUID
    consent_id: UUID
    status: Literal["draft", "discarded"]
    confirmed_item_ids: tuple[UUID, ...]
    revision: Revision
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: UUID


class CollectionCursor(FrozenModel):
    actor_id: UUID
    child_id: UUID
    kind: PlanKind | None
    service_consent_id: UUID
    recognition_consent_id: UUID | None
    voice_consent_id: UUID | None
    created_at: AwareDatetime
    collection_id: UUID
