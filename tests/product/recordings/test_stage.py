import os
import subprocess
import sys
import wave
from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role
from shenban.product.recordings.files import storage_root
from shenban.product.recordings.models import RecordingView, SyntheticRecordingInput
from shenban.product.recordings.stage import stage_synthetic_recording
from shenban.product.recordings.wave_fixture import write_synthetic_wave

from .support import RecordingCase


class RecordingStageTests(RecordingCase):
    def test_idempotent_stage_is_private_does_not_reprocess_source_and_preserves_original(self) -> None:
        request = self.stage_request()
        original = self.input_path.stat()
        first = self.stage(request)
        current = self.input_path.stat()
        self.assertEqual((current.st_size, current.st_mtime_ns), (original.st_size, original.st_mtime_ns))
        directory = storage_root(self.settings)
        private = directory / f"{first.recording_id}.wav"
        self.assertEqual((directory.stat().st_mode & 0o777, private.stat().st_mode & 0o777), (0o700, 0o600))
        self.input_path.unlink()
        self.assertEqual(self.stage(request), first)
        changed = SyntheticRecordingInput(
            input_path=request.input_path,
            child_id=request.child_id,
            actor_id=request.actor_id,
            purpose=request.purpose,
            retention_until=request.retention_until + timedelta(minutes=1),
            operation_id=request.operation_id,
        )
        with self.assertRaises(ProductError) as conflict:
            self.stage(changed)
        self.assertEqual(conflict.exception.code, "IDEMPOTENCY_MISMATCH")
        self.assertEqual(self.owner.client.get(first.media_path).status_code, 200)

    def test_bad_format_truncation_nonfixture_signal_and_size_never_become_ready(self) -> None:
        for index, variant in enumerate(("bad-header", "stereo", "rate", "not-fixture", "oversized", "truncated")):
            path = self.root / f"invalid-{index}.wav"
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as output:
                if variant == "bad-header":
                    output.write(b"RIFF")
                elif variant == "oversized":
                    output.truncate(1048577)
                else:
                    with wave.open(output, "wb") as writer:
                        writer.setparams(
                            (
                                2 if variant == "stereo" else 1,
                                2,
                                8000 if variant == "rate" else 16000,
                                16000,
                                "NONE",
                                "not compressed",
                            )
                        )
                        if variant == "truncated":
                            writer.writeframes((b"\xb0\x04" * 20 + b"\x50\xfb" * 20) * 400)
                        else:
                            writer.writeframes(b"\x00\x00" * 16000)
            if variant == "truncated":
                with path.open("r+b") as incomplete:
                    incomplete.truncate(32042)
            self.input_path = path
            with self.assertRaises(ProductError) as rejected:
                self.stage()
            self.assertEqual(rejected.exception.status, 422)
            self.assertEqual(tuple(storage_root(self.settings).glob("*.wav")), ())

    def test_actor_purpose_and_explicit_nonpermanent_retention_are_required(self) -> None:
        original = self.stage_request()
        for until in (self.now, self.now + timedelta(hours=25)):
            request = SyntheticRecordingInput(
                input_path=original.input_path,
                child_id=original.child_id,
                actor_id=original.actor_id,
                purpose="service",
                retention_until=until,
                operation_id=uuid4(),
            )
            with self.assertRaises(ProductError) as denied:
                self.stage(request)
            self.assertEqual(denied.exception.status, 422)
        with self.assertRaises(ProductError) as missing_consent:
            self.stage(self.stage_request("recognition_adaptation"))
        self.assertEqual(missing_consent.exception.status, 403)
        stranger = provision_identity(self.settings, "无归属监护人", (Role.GUARDIAN,), clock=lambda: self.now)
        request = SyntheticRecordingInput(
            input_path=original.input_path,
            child_id=original.child_id,
            actor_id=UUID(stranger.user_id),
            purpose="service",
            retention_until=original.retention_until,
            operation_id=uuid4(),
        )
        with self.assertRaises(ProductError) as foreign:
            self.stage(request)
        self.assertIn(foreign.exception.status, (403, 404))
        with self.assertRaises(ProductError) as closed:
            stage_synthetic_recording(replace(self.settings, allow_synthetic_data=False), original)
        self.assertEqual(closed.exception.status, 403)

    def test_database_failure_rolls_back_and_removes_only_the_new_private_file(self) -> None:
        directory = storage_root(self.settings)
        directory.mkdir(mode=0o700)
        kept = directory / "unrelated.wav"
        self.write_wave(kept)
        original_inode = kept.stat().st_ino
        with connect(self.settings) as connection:
            connection.executescript(
                "CREATE TRIGGER recording_controlled_fault BEFORE INSERT ON product_recording_stage_operations "
                "BEGIN SELECT RAISE(ABORT, 'controlled recording operation failure'); END;"
            )
        with self.assertRaises(ProductError) as rejected:
            self.stage()
        self.assertEqual(rejected.exception.status, 503)
        self.assertEqual(tuple(item.name for item in directory.iterdir()), ("unrelated.wav",))
        self.assertEqual(kept.stat().st_ino, original_inode)
        with connect(self.settings) as connection:
            connection.execute("DROP TRIGGER recording_controlled_fault")
        self.assertEqual(self.owner.client.get(self.stage().media_path).status_code, 200)

    def test_actual_cli_stage_is_idempotent_and_never_returns_paths_or_credentials(self) -> None:
        command = [
            sys.executable,
            "-m",
            "shenban.product.recordings",
            "--database",
            str(self.settings.database_path),
            "--allow-synthetic-data",
            "--input-path",
            str(self.input_path),
            "--actor-id",
            self.owner.actor_id,
            "--child-id",
            self.owner.child.child_id,
            "--purpose",
            "service",
            "--retention-until",
            (self.now + timedelta(hours=1)).isoformat(),
            "--operation-id",
            str(uuid4()),
        ]
        environment = os.environ.copy()
        environment["PYTHONPATH"] = "src"
        responses: list[RecordingView] = []
        for _ in range(2):
            result = subprocess.run(command, capture_output=True, text=True, timeout=20, check=False, env=environment)
            self.assertEqual(result.returncode, 0, "私有录音登记命令未完成")
            responses.append(RecordingView.model_validate_json(result.stdout))
            self.assertEqual(result.stderr, "")
            for private in (str(self.input_path), str(self.root), "storageKey", "credential"):
                self.assertTrue(private not in result.stdout)
        self.assertEqual(responses[0], responses[1])
        self.assertEqual(self.owner.client.get(responses[0].media_path).status_code, 200)

    def test_private_wave_generator_creates_an_actual_accepted_file_and_refuses_overwrite(self) -> None:
        generated = self.root / "generated.wav"
        write_synthetic_wave(generated, duration_ms=500)
        self.input_path = generated
        self.assertEqual(self.stage().duration_ms, 500)
        with self.assertRaises(FileExistsError):
            write_synthetic_wave(generated)
