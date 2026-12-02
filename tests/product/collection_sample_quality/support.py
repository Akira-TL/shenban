from uuid import UUID

from shenban.product.collections.sample_quality.models import QualityPolicy


def sample_policy() -> QualityPolicy:
    return QualityPolicy(
        policy_ref=UUID(int=1),
        version="synthetic-1",
        kind="recognition",
        data_origin="synthetic",
        locale="zh-CN",
        sample_rate=16000,
        created_by=UUID(int=2),
        algorithm_version="pcm16-window-rms-v1",
        min_duration_ms=400,
        max_duration_ms=1500,
        min_rms_dbfs=-25,
        max_peak_dbfs=-1,
        max_noise_floor_dbfs=-40,
        max_clipped_fraction=0.01,
    )
