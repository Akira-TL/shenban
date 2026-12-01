import sqlite3
from contextlib import closing
from dataclasses import replace

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.families.invitations.resources import (
    CreatedFamilyInvitation,
    FamilyInvitationOperation,
    operation_view,
)
from shenban.product.families.invitations.schema import initialize
from shenban.product.responses import ApiReply
from tests.product.support import NoSpeech

from .creation_support import FamilyCreationCase


class FamilyInvitationCreationSchemaTests(FamilyCreationCase):
    def legacy_copy(self) -> tuple[ProductSettings, ApiReply[CreatedFamilyInvitation]]:
        created = self.create_invitation(self.body())
        settings = replace(self.settings, database_path=self.root / "legacy-creation.sqlite3")
        with connect(self.settings) as source, closing(sqlite3.connect(settings.database_path)) as destination:
            source.backup(destination)
        with connect(settings) as connection:
            connection.execute("DROP TRIGGER product_family_invitation_creator_immutable")
            connection.execute("DROP TRIGGER product_family_invitation_creator_required")
            connection.execute("ALTER TABLE product_family_invitations DROP COLUMN created_by")
        return settings, created

    def test_legacy_creator_backfill_uses_committed_operation_actor_and_public_replay_is_typed(self) -> None:
        settings, created = self.legacy_copy()
        app = create_app(
            SpeechService(NoSpeech(), self.root / "audio"), product_settings=settings, product_clock=self.clock
        )
        with TestClient(app, base_url="https://testserver") as client:
            client.cookies.update(self.family.cookies)
            response = client.get(self.path(f"family-invitation-operations/{created.meta.operation_id}"))
            self.assertEqual(response.status_code, 200, response.text)
            replay = ApiReply[FamilyInvitationOperation].model_validate_json(response.content)
            self.assertEqual(replay.data.result.created_by, self.owner.actor_id)
        with connect(settings) as connection:
            row = connection.execute(
                "SELECT created_by FROM product_family_invitations WHERE invitation_id = ?",
                (created.data.invitation_id,),
            ).fetchone()
            actor = connection.execute(
                "SELECT actor_id, json_remove(result_json, '$.createdBy', '$.policyDigest') "
                "FROM product_family_invitation_operations WHERE operation_id = ?",
                (created.meta.operation_id,),
            ).fetchone()
            self.assertEqual(row[0], actor[0])
            snapshot = operation_view(str(actor[1]), str(actor[0]), created.data.policy_digest)
            self.assertEqual(snapshot.created_by, self.owner.actor_id)
            self.assertEqual(snapshot.policy_digest, created.data.policy_digest)

    def test_legacy_rows_without_unique_creation_fact_are_not_guessed_from_inviter(self) -> None:
        settings, created = self.legacy_copy()
        with connect(settings) as connection:
            connection.execute("DROP TRIGGER product_family_operation_no_delete")
            connection.execute(
                "DELETE FROM product_family_invitation_operations WHERE operation_id = ?", (created.meta.operation_id,)
            )
        with self.assertRaises(ProductError) as raised:
            initialize(settings)
        self.assertEqual(raised.exception.status, 503)
