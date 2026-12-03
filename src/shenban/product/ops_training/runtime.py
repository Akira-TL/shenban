import os
import sqlite3
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.ops_datasets.evidence import invalid_evidence
from shenban.product.ops_datasets.models import FrozenDataset, SampleEvidence
from shenban.product.ops_datasets.policy import ProjectScope
from shenban.product.ops_datasets.store import transaction
from shenban.product.ops_training import store
from shenban.product.ops_training.gateway import denied
from shenban.product.ops_training.models import InputSplit, RuntimeInput, RuntimeSample
from shenban.product.ops_training.service import TrainingRuns
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.models import RecordingRecord
from shenban.product.recordings.repository import load_recording, require_ready


class RuntimeInputs:
    def __init__(self, runs: TrainingRuns) -> None:
        self.runs = runs

    def authorized(
        self,
        conn: sqlite3.Connection,
        run: UUID,
        digest: str,
        split: InputSplit,
    ) -> tuple[sqlite3.Row, ProjectScope, FrozenDataset]:
        row = store.run_row(conn, run)
        now = self.runs.access.clock()
        if (
            row["input_digest"] != digest
            or row["status"] not in ("queued", "running")
            or store.known_block(conn, row, now)
        ):
            raise denied()
        current = self.runs.original_scope(conn, row, now)
        snapshot = store.inputs(row)
        self.runs.verify_run_policy(snapshot)
        reference = snapshot.training if split == "train" else snapshot.evaluation_only
        if reference is None:
            raise denied()
        return row, current, reference

    def manifest(self, run: UUID, digest: str, split: InputSplit) -> RuntimeInput:
        with transaction(self.runs.access.settings) as conn:
            row, scope, expected = self.authorized(conn, run, digest, split)
            fixed, input_samples = self.runs.datasets.frozen(conn, scope, expected.dataset_version_id, split)
            if fixed != expected:
                raise invalid_evidence()
            collection: list[RuntimeSample] = []
            for sample in input_samples:
                annotation = conn.execute(
                    "SELECT r.confirmed_text FROM product_sample_annotation_revisions r "
                    "JOIN product_sample_annotation_reviews v USING(annotation_id,revision) "
                    "WHERE r.annotation_id=? AND r.revision=? AND v.decision='approve'",
                    (str(sample.annotation_id), sample.annotation_revision),
                ).fetchone()
                if annotation is None or not annotation[0]:
                    raise invalid_evidence()
                collection.append(
                    RuntimeSample(
                        sample_id=sample.sample_id,
                        speaker_key=sample.speaker_key,
                        recording_sha256=sample.recording_sha256,
                        annotation_revision=sample.annotation_revision,
                        confirmed_text=annotation[0],
                        audio_path=f"/api/v1/ops/training-runs/{run}/inputs/{split}/{sample.sample_id}/audio",
                    )
                )
            return RuntimeInput(
                binding=store.binding(row),
                dataset=fixed,
                purpose="training" if split == "train" else "evaluation_only",
                samples=tuple(collection),
            )

    def authorize_sample(
        self, conn: sqlite3.Connection, run: UUID, digest: str, split: InputSplit, sample_id: UUID
    ) -> tuple[SampleEvidence, RecordingRecord]:
        _, scope, header = self.authorized(conn, run, digest, split)
        data = self.runs.datasets.scope_row(conn, scope, header.dataset_version_id)
        if (
            data["status"] != "frozen"
            or (data["dataset_id"], data["split"], data["manifest_hash"])
            != (str(header.dataset_id), split, header.manifest_hash)
            or data["snapshot_id"] != str(header.consent_snapshot_id)
            or data["isolation_report_id"] != str(header.isolation_report_id)
            or data["project_approval_ref"] != str(scope.approval.approval_ref)
        ):
            raise denied()
        saved = conn.execute(
            "SELECT evidence_json FROM ops_dataset_samples WHERE snapshot_id=? AND sample_id=?",
            (data["snapshot_id"], str(sample_id)),
        ).fetchone()
        if saved is None:
            raise denied()
        recorded = SampleEvidence.model_validate_json(saved[0])
        now = self.runs.access.clock()
        author = self.runs.access.identities.identity(conn, data["snapshot_actor"], now=now)
        source_scope = self.runs.authority.require_identity(
            conn, author, scope.approval.project_id, "ops.datasets.write", now
        )
        if source_scope.approval != scope.approval:
            raise denied()
        registry = self.runs.datasets.speakers.registry(conn)
        current = self.runs.datasets.evidence.load(
            conn, source_scope, registry, sample_id, now, annotation_revision=recorded.annotation_revision
        )
        if current != recorded:
            raise invalid_evidence()
        record = load_recording(conn, str(recorded.recording_id))
        require_ready(record, now)
        return recorded, record

    def audio(self, run: UUID, digest: str, split: InputSplit, sample_id: UUID) -> bytes:
        with transaction(self.runs.access.settings) as conn:
            recorded, record = self.authorize_sample(conn, run, digest, split, sample_id)
        audio = open_recording(self.runs.access.settings, record)
        try:
            with os.fdopen(os.dup(audio.descriptor), "rb") as stream:
                payload = stream.read(record.view.byte_size + 1)
            if len(payload) != record.view.byte_size:
                raise ProductError(503, "MEDIA_STORAGE_UNAVAILABLE", "训练输入音频未能完整读取")
            with transaction(self.runs.access.settings) as conn:
                if self.authorize_sample(conn, run, digest, split, sample_id) != (recorded, record):
                    raise denied()
                audio.validate(record)
                if recorded.valid_until <= self.runs.access.clock():
                    raise denied()
        finally:
            audio.close()
        return payload
