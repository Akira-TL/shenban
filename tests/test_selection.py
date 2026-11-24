import tempfile
import unittest
from pathlib import Path

from test_audio import wav_bytes

from shenban.asr.data import DataSelection, load_split
from shenban.records import PreparedSample


class SelectionTests(unittest.TestCase):
    def test_validation_excludes_enrollment_and_training_speakers(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            records = (
                PreparedSample(
                    sample_id="DF0002_0001",
                    speaker_id="DF0002",
                    group="Uncontrol",
                    split="dev",
                    subset="enrollment",
                    audio_path="enroll.wav",
                    duration_seconds=0.00025,
                    reference_text="喝水",
                    training_text="喝水",
                    intelligibility=None,
                    processing=(),
                ),
                PreparedSample(
                    sample_id="DF0002_0002",
                    speaker_id="DF0002",
                    group="Uncontrol",
                    split="dev",
                    subset="eval",
                    audio_path="eval.wav",
                    duration_seconds=0.00025,
                    reference_text="喝水",
                    training_text="喝水",
                    intelligibility=None,
                    processing=(),
                ),
            )
            manifest = root / "manifest.jsonl"
            manifest.write_text("\n".join(record.model_dump_json() for record in records))
            (root / "eval.wav").write_bytes(wav_bytes((100, -100, 100, -100), rate=16000))
            selection = DataSelection(
                manifest=manifest,
                training_speakers=("DF0001",),
                validation_speakers=("DF0002",),
                test_speakers=("DM0003",),
                train_samples=1,
                validation_samples=1,
                test_samples=1,
            )
            selected = load_split(selection, "dev")
            self.assertEqual(tuple(sample.sample_id for sample in selected), ("DF0002_0002",))
