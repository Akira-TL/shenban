from shenban.product.children.models import ConsentPurpose

PCM_HEADER_BYTES = 44
PCM_BYTES_PER_MILLISECOND = 32
MIN_DURATION_MS = 100
STANDARD_DURATION_MS = 30_000
RECOGNITION_DURATION_MS = 60_000
ASSESSMENT_DURATION_MS = 60_000


def pcm_size(duration_ms: int) -> int:
    return PCM_HEADER_BYTES + duration_ms * PCM_BYTES_PER_MILLISECOND


def duration_limit(purpose: ConsentPurpose, *, assessment: bool = False) -> int:
    if assessment:
        return ASSESSMENT_DURATION_MS
    return RECOGNITION_DURATION_MS if purpose == "recognition_adaptation" else STANDARD_DURATION_MS
