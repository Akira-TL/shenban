from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

from httpx import Response

from shenban.product.database import ProductSettings, connect
from shenban.product.deletion_requests.models import DeletionPreview, ImpactEntry, PreviewRequest
from shenban.product.identity import issue_credential
from shenban.product.observations.models import FamilyObservation, ObservationPage
from shenban.product.recordings.models import SyntheticRecordingInput
from shenban.product.recordings.stage import stage_synthetic_recording
from shenban.product.recovery.replay import replay
from shenban.product.responses import ApiReply
from tests.product.deletion_requests.support import REQUESTS, wait_for_deletion
from tests.product.expression_exports.support import ExportCase
from tests.product.recordings.support import RecordingCase
from tests.product.support import ChildFixture


class FamilyObservationErasureTests(ExportCase):
    def setUp(self) -> None:
        super().setUp()
        self.settings = replace(self.settings, erasure_ledger_path=self.root / "ledger.sqlite3")

    def proof(self, owner: ChildFixture, scope: PreviewRequest) -> str:
        credential = issue_credential(self.settings, owner.actor_id, clock=lambda: self.now).credential
        verified = owner.client.post(
            f"{REQUESTS}/verification",
            json={**scope.model_dump(mode="json", by_alias=True), "credential": credential},
            headers=owner.headers(),
        )
        self.assertEqual(verified.status_code, 201, verified.text)
        return str(verified.json()["data"]["guardianProofRef"])

    def submit_deletion(self, owner: ChildFixture, scope: PreviewRequest, proof: str) -> Response:
        response: Response = owner.client.post(
            REQUESTS,
            json={
                **scope.model_dump(mode="json", by_alias=True),
                "reason": "核对家庭观察的整档处置",
                "guardianProofRef": proof,
            },
            headers=owner.headers(),
        )
        return response

    def inventory(self, owner: ChildFixture, scope: PreviewRequest) -> tuple[ImpactEntry, ...]:
        preview = owner.client.post(
            f"{REQUESTS}/preview", json=scope.model_dump(mode="json", by_alias=True), headers=owner.headers()
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        return ApiReply[DeletionPreview].model_validate_json(preview.content).data.impact_summary.inventory

    def observation_path(self, owner: ChildFixture) -> str:
        return f"/api/v1/children/{owner.child.child_id}/observations"

    def observe(self, owner: ChildFixture, text: str, key: str | None = None) -> FamilyObservation:
        saved = owner.client.post(
            self.observation_path(owner), json={"date": "2026-12-01", "text": text}, headers=owner.headers(key)
        )
        self.assertEqual(saved.status_code, 201, saved.text)
        return ApiReply[FamilyObservation].model_validate_json(saved.content).data

    def revise(
        self, owner: ChildFixture, observation: FamilyObservation, text: str, key: str | None = None
    ) -> FamilyObservation:
        edited = owner.client.patch(
            f"{self.observation_path(owner)}/{observation.observation_id}",
            json={"date": observation.date.isoformat(), "text": text, "expectedRevision": observation.revision},
            headers=owner.headers(key),
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        revised = ApiReply[FamilyObservation].model_validate_json(edited.content).data
        self.assertEqual(revised.revision, observation.revision + 1)
        return revised

    def backup(self, directory: str) -> ProductSettings:
        path = self.root / directory
        path.mkdir(mode=0o700)
        staged = replace(self.settings, database_path=path / "state.sqlite3")
        with connect(self.settings) as source, connect(staged) as destination:
            source.backup(destination)
        return staged

    def succeeded(self, owner: ChildFixture, accepted: Response) -> UUID:
        self.assertEqual(accepted.status_code, 202, accepted.text)
        job_id = UUID(accepted.json()["data"]["job"]["jobId"])
        result = wait_for_deletion(self, owner, job_id)
        self.assertEqual(result.status, "succeeded", result.error_code)
        return job_id

    def persisted(self, settings: ProductSettings) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
        with connect(settings) as connection:
            observations = set(connection.execute("SELECT child_id,observation_id FROM product_family_observations"))
            receipts = set(
                connection.execute("SELECT child_id,operation_id FROM product_family_observation_operations")
            )
        return observations, receipts

    def test_whole_child_deletion_replays_a_backup_without_observation_tables(self) -> None:
        owner = self.registered_child()
        sibling = self.another_child(owner)
        staged = self.backup("before-observations")
        with connect(staged) as connection:
            connection.execute("DROP TABLE IF EXISTS product_family_observation_operations")
            connection.execute("DROP TABLE IF EXISTS product_family_observations")
        scope = PreviewRequest(child_id=UUID(owner.child.child_id), resource_types=("child_profile",))
        self.assertIn(ImpactEntry(resource="family_observations", count=0), self.inventory(owner, scope))

        job_id = self.succeeded(owner, self.submit_deletion(owner, scope, self.proof(owner, scope)))
        self.assertEqual(replay(staged, clock=lambda: self.now), 1)

        self.settings = staged
        with self.client() as restored:
            restored.cookies.update(owner.client.cookies)
            receipt = restored.get(f"{REQUESTS}/{job_id}")
            self.assertEqual(receipt.status_code, 200, receipt.text)
            self.assertEqual(receipt.json()["data"]["job"]["status"], "succeeded")
            self.assertEqual(restored.get(f"/api/v1/children/{owner.child.child_id}").status_code, 404)
            self.assertEqual(restored.get(f"/api/v1/children/{sibling.child.child_id}").status_code, 200)

    def test_observation_creation_and_revision_invalidate_whole_child_confirmation(self) -> None:
        owner = self.registered_child()
        scope = PreviewRequest(child_id=UUID(owner.child.child_id), resource_types=("child_profile",))
        first = self.observe(owner, "第一次观察")
        proof = self.proof(owner, scope)
        self.observe(owner, "核验后新增的观察")

        denied = self.submit_deletion(owner, scope, proof)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json()["error"]["code"], "DELETION_PROOF_INVALID")
        self.assertIn(ImpactEntry(resource="family_observations", count=2), self.inventory(owner, scope))

        proof = self.proof(owner, scope)
        self.revise(owner, first, "核验后修订的观察")
        denied = self.submit_deletion(owner, scope, proof)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json()["error"]["code"], "DELETION_PROOF_INVALID")
        self.assertIn(ImpactEntry(resource="family_observations", count=2), self.inventory(owner, scope))

    def test_recording_and_expression_deletion_leaves_observations_and_receipts(self) -> None:
        owner = self.registered_child()
        expression = self.save_expression(owner, "仅删除这条合成表达")
        audio = self.root / "synthetic.wav"
        RecordingCase.write_wave(audio)
        recording = stage_synthetic_recording(
            self.settings,
            SyntheticRecordingInput(
                input_path=audio,
                child_id=UUID(owner.child.child_id),
                actor_id=UUID(owner.actor_id),
                purpose="service",
                retention_until=self.now + timedelta(hours=1),
                operation_id=uuid4(),
            ),
            clock=lambda: self.now,
        )
        scope = PreviewRequest(child_id=UUID(owner.child.child_id), resource_types=("recordings", "expression_records"))
        key = str(uuid4())
        saved = self.observe(owner, "独立家庭观察", key)
        proof = self.proof(owner, scope)
        added = self.observe(owner, "核验后新增的独立家庭观察")
        self.assertNotIn("family_observations", {item.resource for item in self.inventory(owner, scope)})

        self.succeeded(owner, self.submit_deletion(owner, scope, proof))

        self.assertEqual(owner.client.get(f"/api/v1/expression-records/{expression}").status_code, 404)
        media = owner.client.get(f"/api/v1/recordings/{recording.recording_id}/media?purpose=service")
        self.assertEqual(media.status_code, 404, media.text)
        listed = owner.client.get(self.observation_path(owner))
        self.assertEqual(listed.status_code, 200, listed.text)
        notes = ObservationPage.model_validate_json(listed.content).data
        self.assertEqual({note.observation_id for note in notes}, {saved.observation_id, added.observation_id})
        self.assertEqual(self.observe(owner, saved.text, key), saved)

    def test_whole_child_deletion_clears_observations_and_receipts_from_a_backup(self) -> None:
        owner = self.registered_child()
        sibling = self.another_child(owner)
        removed_key, edit_key, kept_key = str(uuid4()), str(uuid4()), str(uuid4())
        removed = self.observe(owner, "目标儿童的合成家庭观察", removed_key)
        self.revise(owner, removed, "目标儿童的合成家庭观察修订", edit_key)
        kept = self.observe(sibling, "对照儿童的合成家庭观察", kept_key)
        target = (owner.child.child_id, str(removed.observation_id))
        control = (sibling.child.child_id, str(kept.observation_id))
        target_receipts = {(owner.child.child_id, removed_key), (owner.child.child_id, edit_key)}
        kept_receipt = (sibling.child.child_id, kept_key)
        expected = ({control}, {kept_receipt})
        staged = self.backup("with-observations")
        self.assertEqual(self.persisted(staged), ({target, control}, {*target_receipts, kept_receipt}))
        scope = PreviewRequest(child_id=UUID(owner.child.child_id), resource_types=("child_profile",))
        self.assertIn(ImpactEntry(resource="family_observations", count=1), self.inventory(owner, scope))

        accepted = self.submit_deletion(owner, scope, self.proof(owner, scope))
        self.assertEqual(accepted.status_code, 202, accepted.text)
        path = self.observation_path(owner)
        payload = {"date": removed.date.isoformat(), "text": removed.text}
        self.assertIn(owner.client.get(path).status_code, (403, 404))
        self.assertIn(owner.client.post(path, json=payload, headers=owner.headers(removed_key)).status_code, (403, 404))
        job_id = self.succeeded(owner, accepted)
        self.assertEqual(self.persisted(self.settings), expected)

        self.assertEqual(replay(staged, clock=lambda: self.now), 1)
        self.assertEqual(self.persisted(staged), expected)
        self.settings = staged
        with self.client() as restored:
            restored.cookies.update(owner.client.cookies)
            self.assertIn(restored.get(path).status_code, (403, 404))
            self.assertIn(restored.post(path, json=payload, headers=owner.headers(removed_key)).status_code, (403, 404))
            listed = restored.get(self.observation_path(sibling))
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(listed.json()["data"], [kept.model_dump(mode="json", by_alias=True)])
            self.assertEqual(self.observe(replace(sibling, client=restored), kept.text, kept_key), kept)
            self.assertEqual(restored.get(f"{REQUESTS}/{job_id}").json()["data"]["job"]["status"], "succeeded")
