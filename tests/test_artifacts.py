import tempfile
import unittest
from pathlib import Path

from shenban.asr.config import ModelConfig
from shenban.asr.training.artifacts import AdapterMetadata, load_trained_adapter
from shenban.asr.training.config import TrainingSettings
from shenban.asr.training.records import TrainingResult


class TrainedArtifactTests(unittest.TestCase):
    def test_zero_step_artifact_cannot_be_used_as_a_trained_model(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            adapter = root / "adapter"
            adapter.mkdir()
            result = TrainingResult(
                settings=TrainingSettings(output_directory=root),
                global_step=0,
                training_loss=0,
                selected_checkpoint=str(root / "checkpoint-0"),
                adapter_directory=adapter,
            )
            (root / "result.json").write_text(result.model_dump_json())
            with self.assertRaisesRegex(ValueError, "训练步数"):
                load_trained_adapter(adapter, ModelConfig(revision="a" * 40))

    def test_wrong_base_revision_is_rejected_before_inference(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            adapter = root / "adapter"
            selected = root / "checkpoint-1"
            adapter.mkdir()
            selected.mkdir()
            result = TrainingResult(
                settings=TrainingSettings(output_directory=root),
                global_step=1,
                training_loss=1,
                selected_checkpoint=str(selected),
                adapter_directory=adapter,
            )
            (root / "result.json").write_text(result.model_dump_json())
            metadata = AdapterMetadata(
                base_model_name_or_path="openai/whisper-small",
                revision="b" * 40,
                r=8,
                lora_alpha=16,
                lora_dropout=0.05,
                target_modules=frozenset(("q_proj", "v_proj")),
            )
            (adapter / "adapter_config.json").write_text(metadata.model_dump_json())
            with self.assertRaisesRegex(ValueError, "版本"):
                load_trained_adapter(adapter, ModelConfig(revision="a" * 40))
