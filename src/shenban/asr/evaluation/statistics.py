from collections.abc import Sequence
from typing import Literal

import numpy as np
from pydantic import Field

from shenban.records import Record


class PairedSpeakerScore(Record):
    speaker_id: str = Field(min_length=1)
    samples: int = Field(ge=1)
    reference_characters: int = Field(ge=1)
    before_errors: int = Field(ge=0)
    after_errors: int = Field(ge=0)


class PairedInterval(Record):
    estimate: float
    lower: float
    upper: float
    confidence_level: float
    speakers: int
    resamples: int
    seed: int
    unit: Literal["speaker"] = "speaker"
    difference: Literal["after_minus_before_cer"] = "after_minus_before_cer"


def paired_interval(
    scores: Sequence[PairedSpeakerScore],
    resamples: int = 10000,
    seed: int = 20261125,
    confidence_level: float = 0.95,
) -> PairedInterval:
    if len(scores) < 2 or len({score.speaker_id for score in scores}) != len(scores):
        raise ValueError("成对区间需要至少两位不同的说话者")
    if resamples < 1000 or not 0 < confidence_level < 1:
        raise ValueError("重采样次数或置信水平无效")
    before = np.asarray([score.before_errors for score in scores], dtype=np.float64)
    after = np.asarray([score.after_errors for score in scores], dtype=np.float64)
    characters = np.asarray([score.reference_characters for score in scores], dtype=np.float64)
    rng = np.random.default_rng(seed)
    indices = rng.integers(0, len(scores), size=(resamples, len(scores)))
    changes = (after[indices].sum(axis=1) - before[indices].sum(axis=1)) / characters[indices].sum(axis=1)
    tail = (1 - confidence_level) / 2
    lower, upper = np.quantile(changes, (tail, 1 - tail))
    return PairedInterval(
        estimate=float((after.sum() - before.sum()) / characters.sum()),
        lower=float(lower),
        upper=float(upper),
        confidence_level=confidence_level,
        speakers=len(scores),
        resamples=resamples,
        seed=seed,
    )
