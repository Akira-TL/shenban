from pathlib import Path
from typing import Literal

from pydantic import Field

from shenban.records import Record


class ComparisonPlan(Record):
    version: Literal["paired-comparison-v1"] = "paired-comparison-v1"
    baseline_root: Path = Path("outputs/whisper-small-baseline-v1")
    adapted_root: Path = Path("outputs/whisper-small-adapted-v1")
    output_root: Path = Path("outputs/paired-comparison-v1")
    confidence_level: float = Field(default=0.95, gt=0, lt=1)
    resamples: int = Field(default=10000, ge=1000, le=1000000)
    seed: int = Field(default=20261125, ge=0)
    resampling_unit: Literal["speaker"] = "speaker"
    statistic: Literal["after_minus_before_micro_cer"] = "after_minus_before_micro_cer"
    method: Literal["percentile"] = "percentile"


def load_comparison_plan(path: Path = Path("configs/paired-comparison.json")) -> ComparisonPlan:
    return ComparisonPlan.model_validate_json(path.read_text())
