import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from shenban.asr.config import ModelConfig
from shenban.asr.personal.contracts import PersonalAudio, PersonalRun
from shenban.asr.personal.files import open_run, read_request


def request_for(model_path: Path) -> PersonalRun:
    return PersonalRun(
        model=ModelConfig(revision="a" * 40, local_directory=model_path),
        samples=(
            PersonalAudio(sample_id=uuid4(), recording_id=uuid4(), reference="阅读", split="train"),
            PersonalAudio(sample_id=uuid4(), recording_id=uuid4(), reference="早上好", split="validation"),
            PersonalAudio(sample_id=uuid4(), recording_id=uuid4(), reference="喝水", split="test"),
        ),
        device="cpu",
        steps=1,
        rank=2,
        learning_rate=0.001,
        seed=1,
        thread_count=1,
    )


class PersonalRunBoundaryTests(unittest.TestCase):
    def test_frozen_request_rejects_shared_ids_missing_splits_and_zero_steps(self) -> None:
        request = request_for(Path("models/whisper-small"))
        train, validation, test = request.samples
        missing_test_split = test.model_copy(update={"split": "validation"})
        invalid = (
            request.model_copy(update={"samples": (train, validation, missing_test_split)}),
            request.model_copy(
                update={"samples": (train, validation, test.model_copy(update={"sample_id": train.sample_id}))}
            ),
            request.model_copy(
                update={"samples": (train, validation, test.model_copy(update={"recording_id": train.recording_id}))}
            ),
            request.model_copy(update={"steps": 0}),
        )
        for candidate in invalid:
            with self.assertRaises(ValidationError):
                PersonalRun.model_validate_json(candidate.model_dump_json())

    def test_request_and_recording_paths_must_stay_private(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary).resolve()
            request = request_for(directory)
            manifest = directory / "request.json"
            manifest.write_text(request.model_dump_json(), encoding="utf-8")
            manifest.chmod(0o600)
            audio = directory / "audio"
            audio.mkdir(mode=0o700)
            for sample in request.samples:
                (audio / f"{sample.recording_id}.wav").touch(mode=0o600)
            with open_run(directory) as opened:
                read, recordings = read_request(opened)
                self.assertEqual(read, request)
                self.assertEqual(tuple(recording.sample for recording in recordings), request.samples)
                with self.assertRaises(BlockingIOError), open_run(directory):
                    self.fail("两个进程不能共用同一运行目录")
                manifest.chmod(0o644)
                with self.assertRaises(ValueError):
                    read_request(opened)
                manifest.chmod(0o600)
                recordings[2].path.unlink()
                recordings[2].path.symlink_to(recordings[0].path)
                with self.assertRaises(ValueError):
                    read_request(opened)
