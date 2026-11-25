from collections import defaultdict
from collections.abc import Sequence
from typing import Literal

from shenban.asr.baseline import BaselineSummary, EvaluationRun, Prediction
from shenban.asr.evaluation.config import ComparisonPlan
from shenban.asr.evaluation.statistics import PairedInterval, PairedSpeakerScore, paired_interval
from shenban.asr.metrics import CharacterScore, aggregate_scores
from shenban.records import Record


class SpeakerComparison(Record):
    paired: PairedSpeakerScore
    before_cer: float
    after_cer: float
    improvement_percentage_points: float


class ComparisonCase(Record):
    sample_id: str
    speaker_id: str
    reference: str
    before_prediction: str
    after_prediction: str
    before_errors: int
    after_errors: int
    error_change: int
    kind: Literal["improved", "regressed"]


class TextCoverageComparison(Record):
    samples: int
    before: CharacterScore
    after: CharacterScore


class ComparisonReport(Record):
    plan: ComparisonPlan
    before_run: EvaluationRun
    after_run: EvaluationRun
    samples: int
    before: CharacterScore
    after: CharacterScore
    improvement_percentage_points: float
    relative_error_reduction: float | None
    paired_interval: PairedInterval
    speakers: tuple[SpeakerComparison, ...]
    improved_recordings: int
    unchanged_recordings: int
    regressed_recordings: int
    before_exact_matches: int
    after_exact_matches: int
    gained_exact_matches: int
    lost_exact_matches: int
    seen_training_text: TextCoverageComparison | None
    unseen_training_text: TextCoverageComparison | None
    improved_cases: tuple[ComparisonCase, ...]
    regression_cases: tuple[ComparisonCase, ...]


def pair_predictions(before: Sequence[Prediction], after: Sequence[Prediction]) -> tuple[PairedSpeakerScore, ...]:
    left = {prediction.sample_id: prediction for prediction in before}
    right = {prediction.sample_id: prediction for prediction in after}
    if not left or len(left) != len(before) or len(right) != len(after) or left.keys() != right.keys():
        raise ValueError("成对预测必须完整、无重复且样本标识集合相同")
    grouped: defaultdict[str, list[tuple[Prediction, Prediction]]] = defaultdict(list)
    for sample_id, original in left.items():
        adapted = right[sample_id]
        if original.speaker_id != adapted.speaker_id or original.reference != adapted.reference:
            raise ValueError("成对预测的说话者或参考文本不符")
        if (
            original.score.reference_characters != adapted.score.reference_characters
            or original.seen_in_mdsc_training != adapted.seen_in_mdsc_training
        ):
            raise ValueError("成对预测的计分分母或文本覆盖划分不符")
        grouped[original.speaker_id].append((original, adapted))
    return tuple(
        PairedSpeakerScore(
            speaker_id=speaker,
            samples=len(entries),
            reference_characters=sum(original.score.reference_characters for original, _ in entries),
            before_errors=sum(original.score.errors for original, _ in entries),
            after_errors=sum(adapted.score.errors for _, adapted in entries),
        )
        for speaker, entries in sorted(grouped.items())
    )


def same_conditions(before: EvaluationRun, after: EvaluationRun) -> None:
    if before.adapter is not None or after.adapter is None or after.adapter.training.global_step <= 0:
        raise ValueError("对照必须为原始模型和完成训练的适配模型")
    if (
        before.model != after.model
        or before.data != after.data
        or before.split != after.split
        or before.batch_size != after.batch_size
        or before.normalization_version != after.normalization_version
        or before.torch_version != after.torch_version
        or before.transformers_version != after.transformers_version
        or before.converter_version != after.converter_version
        or before.gpu_name != after.gpu_name
    ):
        raise ValueError("模型底座、数据、解码、计分、依赖或设备条件不同")


def coverage(before: list[Prediction], after: dict[str, Prediction], seen: bool) -> TextCoverageComparison | None:
    selected = [prediction for prediction in before if prediction.seen_in_mdsc_training == seen]
    if not selected:
        return None
    return TextCoverageComparison(
        samples=len(selected),
        before=aggregate_scores(prediction.score for prediction in selected),
        after=aggregate_scores(after[prediction.sample_id].score for prediction in selected),
    )


def cases(before: list[Prediction], after: dict[str, Prediction], improved: bool) -> tuple[ComparisonCase, ...]:
    ranked = sorted(
        before,
        key=lambda prediction: (
            (after[prediction.sample_id].score.errors - prediction.score.errors) * (1 if improved else -1),
            prediction.sample_id,
        ),
    )
    selected: list[ComparisonCase] = []
    for original in ranked:
        adapted = after[original.sample_id]
        change = adapted.score.errors - original.score.errors
        if (improved and change >= 0) or (not improved and change <= 0):
            continue
        selected.append(
            ComparisonCase(
                sample_id=original.sample_id,
                speaker_id=original.speaker_id,
                reference=original.reference,
                before_prediction=original.prediction,
                after_prediction=adapted.prediction,
                before_errors=original.score.errors,
                after_errors=adapted.score.errors,
                error_change=change,
                kind="improved" if improved else "regressed",
            )
        )
        if len(selected) == 5:
            break
    return tuple(selected)


def compare(plan: ComparisonPlan, split: Literal["dev", "test"]) -> ComparisonReport:
    before_root = plan.baseline_root / split
    after_root = plan.adapted_root / split
    before_summary = BaselineSummary.model_validate_json((before_root / "summary.json").read_text())
    after_summary = BaselineSummary.model_validate_json((after_root / "summary.json").read_text())
    same_conditions(before_summary.run, after_summary.run)
    before = [
        Prediction.model_validate_json(line) for line in (before_root / "predictions.jsonl").read_text().splitlines()
    ]
    after_rows = [
        Prediction.model_validate_json(line) for line in (after_root / "predictions.jsonl").read_text().splitlines()
    ]
    paired = pair_predictions(before, after_rows)
    if len(before) != before_summary.samples or len(after_rows) != after_summary.samples:
        raise ValueError("成对记录数与完整评估汇总不符")
    before_score = aggregate_scores(prediction.score for prediction in before)
    after_score = aggregate_scores(prediction.score for prediction in after_rows)
    if before_score != before_summary.score or after_score != after_summary.score:
        raise ValueError("逐条计分与整体汇总不符")
    after = {prediction.sample_id: prediction for prediction in after_rows}
    changes = [after[prediction.sample_id].score.errors - prediction.score.errors for prediction in before]
    report = ComparisonReport(
        plan=plan,
        before_run=before_summary.run,
        after_run=after_summary.run,
        samples=len(before),
        before=before_score,
        after=after_score,
        improvement_percentage_points=(before_score.cer - after_score.cer) * 100,
        relative_error_reduction=(before_score.cer - after_score.cer) / before_score.cer if before_score.cer else None,
        paired_interval=paired_interval(paired, plan.resamples, plan.seed, plan.confidence_level),
        speakers=tuple(
            SpeakerComparison(
                paired=score,
                before_cer=score.before_errors / score.reference_characters,
                after_cer=score.after_errors / score.reference_characters,
                improvement_percentage_points=(score.before_errors - score.after_errors)
                / score.reference_characters
                * 100,
            )
            for score in paired
        ),
        improved_recordings=sum(change < 0 for change in changes),
        unchanged_recordings=sum(change == 0 for change in changes),
        regressed_recordings=sum(change > 0 for change in changes),
        before_exact_matches=sum(prediction.score.errors == 0 for prediction in before),
        after_exact_matches=sum(prediction.score.errors == 0 for prediction in after_rows),
        gained_exact_matches=sum(
            prediction.score.errors > 0 and after[prediction.sample_id].score.errors == 0 for prediction in before
        ),
        lost_exact_matches=sum(
            prediction.score.errors == 0 and after[prediction.sample_id].score.errors > 0 for prediction in before
        ),
        seen_training_text=coverage(before, after, True),
        unseen_training_text=coverage(before, after, False),
        improved_cases=cases(before, after, True),
        regression_cases=cases(before, after, False),
    )
    destination = plan.output_root / split
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "comparison.json").write_text(report.model_dump_json(indent=2) + "\n")
    return report
