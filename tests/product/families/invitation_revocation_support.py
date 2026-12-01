from dataclasses import dataclass
from uuid import uuid4

from fastapi.testclient import TestClient
from httpx import Response

from shenban.product.database import connect
from shenban.product.errors import ApiModel
from shenban.product.families.invitations.resources import FamilyInvitationView
from shenban.product.responses import ApiReply

from .creation_support import FamilyCreationCase


class RevocationBody(ApiModel):
    reason: str
    expected_revision: int


@dataclass(frozen=True)
class RevocationCounts:
    receipts: int
    audit: int
    outbox: int


class RevocationCase(FamilyCreationCase):
    family: TestClient

    def revoke(
        self,
        invitation_id: str,
        *,
        key: str | None = None,
        revision: int = 1,
        reason: str = "本次合成家庭邀请不再使用",
        client: TestClient | None = None,
        child_id: str | None = None,
        csrf: str | None = None,
    ) -> Response:
        headers = self.owner.headers(key or str(uuid4()))
        if csrf is not None:
            headers["X-CSRF-Token"] = csrf
        response = (client or self.family).post(
            f"/api/v1/children/{child_id or self.owner.child.child_id}/family-invitations/{invitation_id}/revoke",
            json=RevocationBody(reason=reason, expected_revision=revision).model_dump(by_alias=True),
            headers=headers,
        )
        if not isinstance(response, Response):
            raise AssertionError("应用入口未返回真实HTTP响应")
        return response

    def invitation(self, invitation_id: str) -> FamilyInvitationView:
        response = self.family.get(self.path(f"family-invitations/{invitation_id}"))
        self.assertEqual(response.status_code, 200)
        return ApiReply[FamilyInvitationView].model_validate_json(response.content).data

    def revocation_counts(self) -> RevocationCounts:
        with connect(self.settings) as connection:
            return RevocationCounts(
                int(connection.execute("SELECT count(*) FROM product_family_invitation_revocations").fetchone()[0]),
                int(
                    connection.execute(
                        "SELECT count(*) FROM product_audit_events WHERE action = 'family_invitation.revoked'"
                    ).fetchone()[0]
                ),
                int(
                    connection.execute(
                        "SELECT count(*) FROM product_outbox WHERE event_type = 'family_invitation.revoked'"
                    ).fetchone()[0]
                ),
            )
