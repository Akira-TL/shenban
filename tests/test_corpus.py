import io
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from test_audio import wav_bytes

from shenban.corpus import audit_corpus


def archive_bytes(members: tuple[tuple[str, bytes], ...]) -> bytes:
    output = io.BytesIO()
    with ZipFile(output, "w") as archive:
        for name, payload in members:
            archive.writestr(name, payload)
    return output.getvalue()


def corpus_archive(root: Path, members: tuple[tuple[str, bytes], ...]) -> Path:
    path = root / "source.zip"
    path.write_bytes(archive_bytes((("素材/Control.zip", archive_bytes(members)),)))
    return path


class CorpusAuditTests(unittest.TestCase):
    def test_nested_archive_produces_traceable_manifest_without_system_files(self) -> None:
        members = (
            ("Control/train/wav/CM0001/CM0001_0001.wav", wav_bytes((100, -100, 100, -100))),
            ("Control/train/transcript/label.txt", "CM0001_0001 你好\n".encode()),
            ("__MACOSX/._sample.wav", b"system"),
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            summary = audit_corpus(corpus_archive(root, members), root / "audit")
            self.assertEqual(summary.samples, 1)
            self.assertEqual(summary.duration_seconds, 1.0)
            self.assertEqual(summary.ignored_files, 1)
            self.assertTrue((root / "audit/manifest.jsonl").is_file())
            self.assertTrue((root / "audit/audio/Control/CM0001_0001.wav").is_file())

    def test_missing_label_and_orphan_label_are_reported(self) -> None:
        members = (
            ("Control/train/wav/CM0001/CM0001_0001.wav", wav_bytes((100, -100))),
            ("Control/train/transcript/label.txt", "CM0001_0002 你好\n".encode()),
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            summary = audit_corpus(corpus_archive(root, members), root / "audit")
            self.assertEqual(summary.eligible, 0)
            self.assertEqual(tuple(item.code for item in summary.findings), ("orphan_transcript",))

    def test_same_speaker_in_training_and_validation_is_flagged(self) -> None:
        members = (
            ("Control/train/wav/CM0001/CM0001_0001.wav", wav_bytes((100, -100))),
            ("Control/dev/wav/CM0001/CM0001_0002.wav", wav_bytes((100, -100))),
            ("Control/train/transcript/label.txt", "CM0001_0001 你好\nCM0001_0002 再见\n".encode()),
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            summary = audit_corpus(corpus_archive(root, members), root / "audit")
            self.assertIn("speaker_leakage", tuple(item.code for item in summary.findings))

    def test_transcript_from_another_partition_is_not_eligible(self) -> None:
        members = (
            ("Control/dev/wav/CM0001/CM0001_0001.wav", wav_bytes((100, -100))),
            ("Control/train/transcript/label.txt", "CM0001_0001 你好\n".encode()),
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            summary = audit_corpus(corpus_archive(root, members), root / "audit")
            self.assertEqual(summary.eligible, 0)
