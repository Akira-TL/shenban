from datetime import timedelta
from uuid import UUID, uuid4

from shenban.product.database import connect
from shenban.product.recordings.models import SyntheticRecordingInput
from shenban.product.recordings.repository import initialize_recordings, load_recording
from shenban.product.recordings.schema import SCHEMA
from shenban.product.recordings.stage import stage_synthetic_recording
from shenban.product.recordings.wave_fixture import write_synthetic_wave
from tests.product.support import ProductTestCase


class RegistryMigrationTests(ProductTestCase):
    def test_legacy_fixture_row_and_idempotency_reference_survive_registry_change(self) -> None:
        owner = self.registered_child()
        source = self.root / "known-legacy.wav"
        write_synthetic_wave(source, duration_ms=100)
        request = SyntheticRecordingInput(
            input_path=source,
            child_id=UUID(owner.child.child_id),
            actor_id=UUID(owner.actor_id),
            purpose="service",
            retention_until=self.now + timedelta(minutes=15),
            operation_id=uuid4(),
        )
        view = stage_synthetic_recording(self.settings, request, clock=lambda: self.now)
        with connect(self.settings) as connection:
            connection.execute("PRAGMA foreign_keys=OFF")
            connection.execute("BEGIN IMMEDIATE")
            table = SCHEMA.partition(";")[0].replace("IF NOT EXISTS product_recordings", "legacy_recording_table")
            table = table.replace("fixture_provenance TEXT CHECK", "fixture_provenance TEXT NOT NULL CHECK")
            assessment = next(line for line in table.splitlines() if line.strip().startswith("assessment_id TEXT"))
            table = table.replace(assessment + "\n", "").replace("        OR assessment_id IS NOT NULL\n", "")
            connection.execute(table)
            fields = ", ".join(
                row[1]
                for row in connection.execute("PRAGMA table_info(product_recordings)")
                if row[1] != "assessment_id"
            )
            connection.execute(f"INSERT INTO legacy_recording_table SELECT {fields} FROM product_recordings")
            connection.execute("DROP TABLE product_recordings")
            connection.execute("ALTER TABLE legacy_recording_table RENAME TO product_recordings")
            legacy = load_recording(connection, view.recording_id)
            self.assertIsNone(legacy.assessment_id)
            self.assertEqual(legacy.view, view)
        initialize_recordings(self.settings)
        replay = stage_synthetic_recording(self.settings, request, clock=lambda: self.now)
        self.assertEqual(replay, view)
        self.assertEqual(replay.fixture_provenance, "synthetic-square-wave-400hz-v1")
        response = owner.client.get(view.media_path)
        self.assertEqual(response.status_code, 200, response.text[:0])
        self.assertEqual(response.content, source.read_bytes())
        with connect(self.settings) as connection:
            self.assertIsNone(connection.execute("PRAGMA foreign_key_check").fetchone())
            self.assertEqual(
                connection.execute("SELECT count(*) FROM product_recording_stage_operations").fetchone()[0], 1
            )
