from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from shenban.product.analysis.approvals import ApprovedVersion
from shenban.product.analysis.models import ErrorKind, ErrorMetric, ErrorReason
from shenban.product.pronunciation.models import Evaluation


@dataclass(frozen=True)
class ErrorStatistics:
    classification_version: UUID | None = None
    reason: ErrorReason | None = "ERROR_TYPES_UNAVAILABLE"
    metrics: tuple[ErrorMetric, ...] = ()


def summarize_errors(version: ApprovedVersion, receipts: Iterable[Evaluation]) -> ErrorStatistics:
    minimum = version.minimum_error_samples
    classification = version.items[0].policy.error_classification_version
    if minimum is None or classification is None:
        return ErrorStatistics()

    classified = tuple(
        evidence
        for receipt in receipts
        if (evidence := receipt.error_breakdown) is not None and evidence.classification_version == classification
    )
    samples = len(classified)
    reason: ErrorReason | None = None
    totals: tuple[tuple[ErrorKind, int | None], ...]
    if samples < minimum:
        reason = "NO_RESULTS" if not samples else "INSUFFICIENT_SAMPLES"
        totals = (("substitution", None), ("omission", None), ("addition", None))
    else:
        totals = (
            ("substitution", sum(evidence.substitution for evidence in classified)),
            ("omission", sum(evidence.omission for evidence in classified)),
            ("addition", sum(evidence.addition for evidence in classified)),
        )
    metrics = tuple(
        ErrorMetric(kind=kind, count=count, sample_count=samples, minimum_samples=minimum) for kind, count in totals
    )
    return ErrorStatistics(classification, reason, metrics)
