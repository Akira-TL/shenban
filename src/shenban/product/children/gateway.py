from http.client import HTTPException, HTTPMessage, HTTPResponse
from typing import IO, Literal, cast
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from shenban.product.children.models import (
    ConsentPurpose,
    OnboardingContext,
    ProfileRules,
    VerificationQuery,
    VerifiedEvidence,
)
from shenban.product.consents.issuance.models import (
    ConsentPolicy,
    ConsentPolicyQuery,
    ConsentVerificationQuery,
    VerifiedConsentEvidence,
    evidence_binding,
)
from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import IdentityView

_MAX_RESPONSE_BYTES = 1024 * 1024


class _ContextQuery(ApiModel):
    identity_provider: str
    identity_subject: str


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str
    ) -> None:
        return None


class GuardianGateway:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self._settings = settings
        self._clock = clock

    def context(self, identity: IdentityView) -> OnboardingContext:
        if not self._settings.guardian_gateway_url or not self._settings.guardian_gateway_token:
            return self._unavailable("尚未配置受信监护验证服务及服务凭据，不能接入真实儿童资料")
        context = self._post(
            "context",
            _ContextQuery(identity_provider=identity.identity_provider, identity_subject=identity.identity_subject),
            OnboardingContext,
        )
        if context.data_origin != "real":
            return self._unavailable("监护验证服务未提供真实来源的协议与规则，暂不能接入真实儿童资料")
        if not context.available:
            return self._unavailable("受信监护验证服务当前未开放建档，请稍后重试或联系服务负责人")
        if not context.approval_ref or not context.approval_ref.strip() or context.approved_at is None:
            return self._unavailable("监护验证服务缺少协议与规则的批准引用或批准时间，暂不能接入真实儿童资料")
        if context.rules.provisional:
            return self._unavailable("监护验证服务提供的档案规则仍为暂定版本，暂不能接入真实儿童资料")
        if not context.policy_version or not context.policy_version.strip() or not context.documents:
            return self._unavailable("监护验证服务未提供完整协议正文及协议版本，暂不能接入真实儿童资料")
        if any(
            not document.document_id.strip() or not document.title.strip() or not document.text.strip()
            for document in context.documents
        ):
            return self._unavailable("监护验证服务提供的协议内容不完整，暂不能接入真实儿童资料")
        return context

    def verify(self, query: VerificationQuery) -> VerifiedEvidence:
        evidence = self._post("verify", query, VerifiedEvidence)
        now = self._clock()
        if (
            evidence.data_origin != "real"
            or evidence.identity_provider != query.identity_provider
            or evidence.identity_subject != query.identity_subject
            or evidence.verification_ref != query.verification_ref
            or evidence.profile_digest != query.profile_digest
            or evidence.policy_version != query.policy_version
            or not evidence.evidence_ref.strip()
            or not evidence.verified_at <= now < evidence.expires_at
        ):
            raise self._denied()
        return evidence

    def _post[Model: ApiModel](
        self,
        operation: Literal["context", "verify", "consents/context", "consents/verify"],
        query: ApiModel,
        model: type[Model],
    ) -> Model:
        try:
            url = self._endpoint(operation)
            token = self._settings.guardian_gateway_token
            if not token or not token.isascii() or not token.isprintable() or any(part.isspace() for part in token):
                raise self._failure()
            request = Request(
                url,
                data=query.model_dump_json(by_alias=True).encode("utf-8"),
                headers={
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {token}",
                },
                method="POST",
            )
            with cast(HTTPResponse, build_opener(_RejectRedirects()).open(request, timeout=10)) as response:
                if operation in ("verify", "consents/verify") and response.status in (401, 403):
                    raise self._denied()
                if not 200 <= response.status < 300:
                    raise self._failure()
                payload = self._read(response)
            return model.model_validate_json(payload, strict=True)
        except HTTPError as error:
            denied = operation in ("verify", "consents/verify") and error.code in (401, 403)
            try:
                error.close()
            except OSError:
                pass
            if denied:
                raise self._denied() from None
            raise self._failure() from None
        except (HTTPException, OSError, ValueError):
            raise self._failure() from None

    def _endpoint(self, operation: Literal["context", "verify", "consents/context", "consents/verify"]) -> str:
        root = self._settings.guardian_gateway_url
        if not root or any(ord(part) <= 32 or ord(part) == 127 for part in root):
            raise self._failure()
        parsed = urlsplit(root)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or "?" in root
            or "#" in root
        ):
            raise self._failure()
        _ = parsed.port
        return f"{root.rstrip('/')}/{operation}"

    @staticmethod
    def _read(response: HTTPResponse) -> bytes:
        content_type = response.headers.get_content_type()
        if content_type != "application/json" and not (
            content_type.startswith("application/") and content_type.endswith("+json")
        ):
            raise GuardianGateway._failure()
        encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
        if encoding != "identity":
            raise GuardianGateway._failure()
        lengths = response.headers.get_all("Content-Length", [])
        if len(lengths) > 1:
            raise GuardianGateway._failure()
        declared_length: int | None = None
        if lengths:
            value = lengths[0].strip()
            if not value.isascii() or not value.isdecimal():
                raise GuardianGateway._failure()
            declared_length = int(value)
            if declared_length > _MAX_RESPONSE_BYTES:
                raise GuardianGateway._failure()
        payload = response.read(_MAX_RESPONSE_BYTES)
        if declared_length is not None and len(payload) != declared_length:
            raise GuardianGateway._failure()
        if len(payload) == _MAX_RESPONSE_BYTES and not response.isclosed():
            raise GuardianGateway._failure()
        return payload

    @staticmethod
    def _unavailable(reason: str) -> OnboardingContext:
        return OnboardingContext(
            available=False,
            data_origin="real",
            rules=ProfileRules(),
            documents=(),
            policy_version=None,
            reason=reason,
        )

    @staticmethod
    def _failure() -> ProductError:
        return ProductError(
            503,
            "GUARDIAN_GATEWAY_UNAVAILABLE",
            "受信监护验证服务暂不可用，请稍后重试或联系服务负责人",
            retryable=True,
        )

    @staticmethod
    def _denied() -> ProductError:
        return ProductError(403, "GUARDIAN_VERIFICATION_DENIED", "监护验证未通过或已失效，请重新完成验证")

    def consent_context(self, identity: IdentityView, child_id: str, purpose: ConsentPurpose) -> ConsentPolicy:
        return self._post(
            "consents/context",
            ConsentPolicyQuery(
                identity_provider=identity.identity_provider,
                identity_subject=identity.identity_subject,
                child_id=child_id,
                purpose=purpose,
            ),
            ConsentPolicy,
        )

    def verify_consent(self, query: ConsentVerificationQuery) -> VerifiedConsentEvidence:
        evidence = self._post("consents/verify", query, VerifiedConsentEvidence)
        if (
            evidence_binding(evidence) != query
            or evidence.data_origin != "real"
            or not evidence.guardian_confirmed
            or not evidence.verified_at <= self._clock() < evidence.valid_until
        ):
            raise self._denied()
        return evidence
