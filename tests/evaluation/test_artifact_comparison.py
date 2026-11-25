import tempfile
import unittest
from pathlib import Path

from shenban.asr.baseline import EvaluationRun, Prediction, summarize
from shenban.asr.config import ModelConfig
from shenban.asr.data import DataSelection
from shenban.asr.evaluation.comparison import compare
from shenban.asr.evaluation.config import ComparisonPlan
from shenban.asr.metrics import CharacterScore
from shenban.asr.training.artifacts import AdapterMetadata, TrainedAdapter
from shenban.asr.training.config import TrainingSettings
from shenban.asr.training.records import TrainingResult


class ArtifactComparisonTests(unittest.TestCase):
    def test_complete_paired_artifacts_produce_known_weighted_effect(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan = ComparisonPlan(
                baseline_root=root / "before", adapted_root=root / "after", output_root=root / "report"
            )
            model = ModelConfig(revision="a" * 40)
            data = DataSelection(
                training_speakers=("train",),
                validation_speakers=("a", "b"),
                test_speakers=("test",),
                train_samples=1,
                validation_samples=2,
                test_samples=1,
            )
            training = TrainingResult(
                settings=TrainingSettings(output_directory=root),
                global_step=1,
                training_loss=1,
                selected_checkpoint=str(root / "checkpoint-1"),
                adapter_directory=root / "adapter",
            )
            adapter = TrainedAdapter(
                directory=root / "adapter",
                result_path=root / "result.json",
                training=training,
                metadata=AdapterMetadata(
                    base_model_name_or_path=model.repo_id,
                    revision=model.revision,
                    r=8,
                    lora_alpha=16,
                    lora_dropout=0.05,
                    target_modules=frozenset(("q_proj", "v_proj")),
                ),
            )
            for adapted, destination in ((False, plan.baseline_root), (True, plan.adapted_root)):
                run = EvaluationRun(
                    model=model,
                    data=data,
                    split="dev",
                    batch_size=4,
                    adapter=adapter if adapted else None,
                    torch_version="fixed",
                    transformers_version="fixed",
                    converter_version="fixed",
                    gpu_name="fixed",
                )
                predictions: list[Prediction] = []
                for sample in ("a", "b"):
                    errors = 0 if adapted and sample == "a" else 1
                    predictions.append(
                        Prediction(
                            sample_id=sample,
                            speaker_id=sample,
                            reference="喝水",
                            prediction="喝水" if not errors else "水",
                            score=CharacterScore(errors=errors, reference_characters=2, cer=errors / 2),
                            seen_in_mdsc_training=False,
                            amortized_latency_ms=1,
                            peak_gpu_bytes=None,
                        )
                    )
                folder = destination / "dev"
                folder.mkdir(parents=True)
                (folder / "summary.json").write_text(summarize(run, predictions, 2).model_dump_json())
                (folder / "predictions.jsonl").write_text("\n".join(row.model_dump_json() for row in predictions))
            report = compare(plan, "dev")
            self.assertEqual(report.improvement_percentage_points, 25.0)
            self.assertEqual(report.relative_error_reduction, 0.5)
            self.assertEqual(
                (report.improved_recordings, report.unchanged_recordings, report.regressed_recordings), (1, 1, 0)
            )
            self.assertEqual((report.paired_interval.lower, report.paired_interval.upper), (-0.5, 0.0))
            self.assertTrue((plan.output_root / "dev/comparison.json").is_file())
