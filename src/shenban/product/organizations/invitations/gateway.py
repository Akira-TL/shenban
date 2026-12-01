from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.gateway import GatewayTransport
from shenban.product.organizations.invitations.models import (
    InvitationAcceptanceQuery,
    MemberInvitationContext,
    MemberPolicyQuery,
    PreparedInvitee,
    PrepareInviteeQuery,
    VerifiedInvitationEvidence,
)


class MemberGateway:
    def __init__(self, settings: ProductSettings) -> None:
        self.transport = GatewayTransport(
            settings.member_gateway_url, settings.member_gateway_token, failure=self.unavailable, denied=self.denied
        )

    @staticmethod
    def unavailable() -> ProductError:
        return ProductError(503, "SERVICE_UNAVAILABLE", "机构验证服务暂不可用，请联系管理员", retryable=True)

    @staticmethod
    def denied() -> ProductError:
        return ProductError(403, "GRANT_DENIED", "邀请身份匹配验证未通过或已失效，请重新验证")

    def context(self, query: MemberPolicyQuery) -> MemberInvitationContext:
        return self.transport.post("context", query, MemberInvitationContext)

    def prepare(self, query: PrepareInviteeQuery) -> PreparedInvitee:
        return self.transport.post("recipients/prepare", query, PreparedInvitee, verify=True)

    def verify(self, query: InvitationAcceptanceQuery) -> VerifiedInvitationEvidence:
        return self.transport.post("verify", query, VerifiedInvitationEvidence, verify=True)
