from datetime import UTC, datetime, timedelta
from unittest import TestCase
from uuid import UUID, uuid4

from pydantic import ValidationError

from shenban.product.analysis.approvals import ApprovedItem, ApprovedVersion
from shenban.product.analysis.errors import summarize_errors
from shenban.product.errors import ProductError
from shenban.product.pronunciation.models import (
    ErrorBreakdown,
    Evaluation,
    EvaluationRequest,
    InputRef,
    MaterialRef,
    Policy,
)
from shenban.product.pronunciation.service import validate


class ErrorStatisticsTests(TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 4, tzinfo=UTC)
        self.classification = uuid4()
        self.policy = Policy(
            status="approved",
            purpose="training_feedback",
            policy_version_id=uuid4(),
            model_version_id=uuid4(),
            model_label="临时测试评分模型",
            validation_report_id=uuid4(),
            professional_approval_id=uuid4(),
            issued_by=uuid4(),
            reviewed_by=uuid4(),
            verified_at=self.now - timedelta(days=1),
            valid_until=self.now + timedelta(days=1),
            min_age_years=4,
            max_age_years=10,
            scale_label="临时测试量纲",
            scale_min=0,
            scale_max=10,
            error_classification_version=self.classification,
        )
        self.material = MaterialRef(content_version_id=uuid4(), item_id=uuid4(), kind="phoneme")
        self.version = ApprovedVersion(
            analysis_version=uuid4(),
            approval_id=uuid4(),
            purpose="guardian_pronunciation_analysis",
            aggregation="arithmetic_mean_per_recording",
            issued_by=uuid4(),
            reviewed_by=uuid4(),
            valid_from=self.policy.verified_at,
            valid_until=self.policy.valid_until,
            minimum_samples=5,
            minimum_phoneme_samples=5,
            minimum_error_samples=2,
            items=(ApprovedItem(material=self.material, policy=self.policy),),
        )

    def evaluation(self, counts: tuple[int, int, int] | None, version: UUID | None = None) -> Evaluation:
        proof = None
        if counts is not None:
            proof = ErrorBreakdown(
                classification_version=version or self.classification,
                substitution=counts[0],
                omission=counts[1],
                addition=counts[2],
            )
        return Evaluation(
            request=EvaluationRequest(
                source=InputRef(
                    training_session_id=uuid4(),
                    attempt_id=uuid4(),
                    content_version_id=self.material.content_version_id,
                    item_id=self.material.item_id,
                    recording_id=uuid4(),
                    recording_revision=1,
                    recording_sha256="0" * 64,
                    duration_ms=1000,
                    kind=self.material.kind,
                ),
                operation_id=uuid4(),
                policy_version_id=self.policy.policy_version_id,
                model_version_id=self.policy.model_version_id,
            ),
            evaluation_id=uuid4(),
            observed_at=self.now,
            status="scored",
            score=4.2,
            error_breakdown=proof,
        )

    def test_legacy_scores_do_not_count_as_classified_zeros(self) -> None:
        legacy = self.evaluation(None)
        self.assertNotIn("errorBreakdown", legacy.model_dump(by_alias=True))
        self.assertEqual(Evaluation.model_validate_json(legacy.model_dump_json(by_alias=True)), legacy)
        summary = summarize_errors(self.version, (legacy,))
        self.assertEqual(summary.reason, "NO_RESULTS")
        self.assertEqual(summary.classification_version, self.classification)
        self.assertEqual([(point.count, point.sample_count) for point in summary.metrics], [(None, 0)] * 3)

    def test_only_matching_evidence_can_meet_the_independent_threshold(self) -> None:
        first = self.evaluation((2, 0, 1))
        legacy = self.evaluation(None)
        mismatched = self.evaluation((9, 9, 9), uuid4())
        pending = summarize_errors(self.version, (first, legacy, mismatched))
        self.assertEqual(pending.reason, "INSUFFICIENT_SAMPLES")
        self.assertEqual([(point.count, point.sample_count) for point in pending.metrics], [(None, 1)] * 3)

        second = self.evaluation((0, 0, 2))
        available = summarize_errors(self.version, (first, second, legacy, mismatched))
        self.assertIsNone(available.reason)
        self.assertEqual(
            [(point.kind, point.count, point.sample_count, point.minimum_samples) for point in available.metrics],
            [("substitution", 2, 2, 2), ("omission", 0, 2, 2), ("addition", 3, 2, 2)],
        )
        unapproved = self.version.model_copy(update={"minimum_error_samples": None})
        self.assertEqual(summarize_errors(unapproved, (first, second)).metrics, ())

    def test_receipt_must_match_the_approved_classification_version(self) -> None:
        receipt = self.evaluation((1, 0, 0))
        validate(receipt, receipt.request, self.policy, self.now)
        mismatched = self.evaluation((1, 0, 0), uuid4())
        with self.assertRaises(ProductError) as failure:
            validate(mismatched, mismatched.request, self.policy, self.now)
        self.assertEqual(failure.exception.status, 503)
        original = self.policy.model_copy(update={"error_classification_version": None})
        with self.assertRaises(ProductError) as failure:
            validate(receipt, receipt.request, original, self.now)
        self.assertEqual(failure.exception.status, 503)

    def test_analysis_approval_cannot_mix_classification_versions(self) -> None:
        current = self.version.items[0]
        other = ApprovedItem(
            material=self.material.model_copy(update={"item_id": uuid4()}),
            policy=self.policy.model_copy(update={"error_classification_version": uuid4()}),
        )
        with self.assertRaisesRegex(ValidationError, "只包含同口径材料"):
            ApprovedVersion.model_validate(self.version.model_dump() | {"items": (current, other)})

        no_classification = ApprovedItem(
            material=self.material,
            policy=self.policy.model_copy(update={"error_classification_version": None}),
        )
        with self.assertRaisesRegex(ValidationError, "只包含同口径材料"):
            ApprovedVersion.model_validate(self.version.model_dump() | {"items": (no_classification,)})

    def test_unscored_receipt_cannot_return_counts_and_counts_cannot_be_negative(self) -> None:
        receipt = self.evaluation((1, 0, 0))
        invalid = receipt.model_dump() | {"status": "unscored", "score": None, "reason": "NO_AUDIO"}
        with self.assertRaises(ValidationError):
            Evaluation.model_validate(invalid)
        with self.assertRaises(ValidationError):
            ErrorBreakdown(classification_version=self.classification, substitution=-1, omission=0, addition=0)
