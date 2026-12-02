import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from shenban.asr.metrics import normalize_text
from shenban.asr.personal.contracts import PERSONAL_WINDOW_MS, PersonalAudio
from shenban.product.adaptation.models import FrozenSample
from shenban.product.adaptation.policy import AdaptationPolicy
from shenban.product.collections.models import CollectionView
from shenban.product.collections.plans.models import CollectionPlanVersion
from shenban.product.collections.samples.authority import attached_source
from shenban.product.collections.samples.links import active_samples
from shenban.product.collections.samples.repository import sample_row
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.recording_uploads.models import UploadBinding
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.limits import pcm_size


@dataclass(frozen=True)
class SampleSelection:
    samples: tuple[FrozenSample, ...]
    excluded_long_recording: bool


def split_for(item: UUID, policy: AdaptationPolicy) -> Literal["train", "validation", "test"]:
    if item in policy.validation_item_ids:
        return "validation"
    if item in policy.test_item_ids:
        return "test"
    return "train"


def same_authorization(original: UploadBinding, current: UploadBinding) -> bool:
    return (
        original.model_copy(
            update={
                "session_id": current.session_id,
                "actor_id": current.actor_id,
                "provider": current.provider,
                "subject": current.subject,
            }
        )
        == current
    )


def select(
    connection: sqlite3.Connection,
    settings: ProductSettings,
    collection: CollectionView,
    plan: CollectionPlanVersion,
    policy: AdaptationPolicy,
    authority: UploadBinding,
    now: datetime,
    *,
    only: frozenset[UUID] | None = None,
) -> SampleSelection:
    linked = active_samples(connection, collection.collection_id, now)
    selected: list[FrozenSample] = []
    digests: set[str] = set()
    excluded_long_recording = False
    for item in plan.items:
        sample_id = linked.get(item.item_id)
        if sample_id is None or (only is not None and item.item_id not in only):
            continue
        source = sample_row(connection, sample_id)
        if source is None or not normalize_text(item.text):
            continue
        original = UploadBinding.model_validate_json(source["authority_json"])
        if not same_authorization(original, authority):
            continue
        recording = UUID(source["recording_id"])
        try:
            valid = attached_source(connection, original, recording, now, revision=source["recording_revision"])
            open_recording(settings, valid).close()
        except ProductError:
            continue
        if valid.view.byte_size > pcm_size(PERSONAL_WINDOW_MS):
            excluded_long_recording = True
            continue
        digest = valid.view.sha256
        if digest in digests:
            raise ProductError(409, "ADAPTATION_SAMPLE_OVERLAP", "适配样本中存在重复录音，需核对后重新采集。")
        digests.add(digest)
        selected.append(
            FrozenSample(
                item_id=item.item_id,
                audio=PersonalAudio(
                    sample_id=sample_id,
                    recording_id=recording,
                    reference=item.text,
                    split=split_for(item.item_id, policy),
                ),
                recording_revision=valid.view.revision,
                recording_digest=digest,
            )
        )
    return SampleSelection(tuple(selected), excluded_long_recording)
