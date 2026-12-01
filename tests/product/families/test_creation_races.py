from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from httpx import Response

from shenban.product.database import connect
from shenban.product.families.invitations.models import FamilyPrepareQuery
from shenban.product.families.invitations.resources import CreatedFamilyInvitation
from shenban.product.responses import ApiReply

from .creation_support import CreationCounts, FamilyCreationCase


class FamilyInvitationCreationRaceTests(FamilyCreationCase):
    def test_confirmed_policy_a_is_not_silently_expanded_by_same_version_policy_b(self) -> None:
        confirmed = self.body()
        self.network.actions = ("progress.read", "plan.read")
        response = self.family.post(
            "/api/v1/family-invitations",
            json=confirmed.model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 409, "服务端不得按扩大后的政策替换用户确认内容")
        self.assertEqual(self.counts(), CreationCounts(0, 0, 0, 0, 0, 1, 0))

    def test_confirmed_policy_version_cannot_be_replaced_before_submission(self) -> None:
        confirmed = self.body()
        self.network.policy_suffix = "v2"
        response = self.family.post(
            "/api/v1/family-invitations",
            json=confirmed.model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.counts(), CreationCounts(0, 0, 0, 0, 0, 1, 0))

    def test_policy_change_during_external_prepare_cannot_reach_commit(self) -> None:
        confirmed = self.body()

        def change_policy(query: FamilyPrepareQuery) -> None:
            self.network.actions = ("progress.read", "plan.read")

        self.network.after_prepare = change_policy
        response = self.family.post(
            "/api/v1/family-invitations",
            json=confirmed.model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 409, "外部准备期间政策变化必须重新核对")
        self.assertEqual(self.counts(), CreationCounts(0, 0, 0, 0, 0, 1, 0))

    def test_concurrent_same_key_requests_commit_one_invitation_and_one_receipt(self) -> None:
        barrier = Barrier(2)
        body, key = self.body(), str(uuid4())

        def synchronize(query: FamilyPrepareQuery) -> None:
            barrier.wait(timeout=15)

        def submit() -> Response:
            response: Response = self.family.post(
                "/api/v1/family-invitations",
                json=body.model_dump(mode="json", by_alias=True),
                headers=self.owner.headers(key),
            )
            return response

        self.network.after_prepare = synchronize
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(submit) for _ in range(2)]
            responses = [future.result(timeout=30) for future in futures]
        self.assertEqual([response.status_code for response in responses], [201, 201])
        replies = [ApiReply[CreatedFamilyInvitation].model_validate_json(response.content) for response in responses]
        self.assertEqual(replies[0].data, replies[1].data)
        self.assertEqual(replies[0].meta.operation_id, replies[1].meta.operation_id)
        self.assertEqual(self.counts(), CreationCounts(1, 1, 1, 1, 1, 1, 0))

    def test_concurrent_different_keys_cannot_duplicate_the_pending_recipient(self) -> None:
        barrier = Barrier(2)
        body = self.body()

        def synchronize(query: FamilyPrepareQuery) -> None:
            barrier.wait(timeout=15)

        def submit() -> Response:
            response: Response = self.family.post(
                "/api/v1/family-invitations",
                json=body.model_dump(mode="json", by_alias=True),
                headers=self.owner.headers(),
            )
            return response

        self.network.after_prepare = synchronize
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(submit) for _ in range(2)]
            responses = [future.result(timeout=30) for future in futures]
        self.assertEqual(sorted(response.status_code for response in responses), [201, 409])
        self.assertEqual(self.counts(), CreationCounts(1, 1, 1, 1, 1, 1, 0))

    def test_primary_revision_change_during_external_prepare_prevents_commit(self) -> None:
        def change_owner(query: FamilyPrepareQuery) -> None:
            with connect(self.settings) as connection:
                connection.execute(
                    "UPDATE guardian_children SET revision = revision + 1 WHERE child_id = ?",
                    (str(query.binding.owner.child_id),),
                )

        self.network.after_prepare = change_owner
        response = self.family.post(
            "/api/v1/family-invitations",
            json=self.body().model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.counts(), CreationCounts(0, 0, 0, 0, 0, 1, 0))

    def test_revocation_during_prepare_is_not_saved_as_an_invitation(self) -> None:
        def revoke_owner(query: FamilyPrepareQuery) -> None:
            with connect(self.settings) as connection:
                connection.execute(
                    "UPDATE guardian_children SET status = 'revoked' WHERE child_id = ?",
                    (str(query.binding.owner.child_id),),
                )

        self.network.after_prepare = revoke_owner
        response = self.family.post(
            "/api/v1/family-invitations",
            json=self.body().model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(self.counts(), CreationCounts(0, 0, 0, 0, 0, 1, 0))

    def test_outbox_failure_rolls_back_invitation_policy_audit_and_operation(self) -> None:
        with connect(self.settings) as connection:
            connection.executescript("""
                CREATE TRIGGER controlled_family_outbox_failure BEFORE INSERT ON product_outbox
                WHEN NEW.event_type = 'family_invitation.created'
                BEGIN SELECT RAISE(ABORT, 'controlled outbox failure'); END;
            """)
        response = self.family.post(
            "/api/v1/family-invitations",
            json=self.body().model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.counts(), CreationCounts(0, 0, 0, 0, 0, 1, 0))
