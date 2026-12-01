import hmac
import logging
import re
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.middleware.base import RequestResponseEndpoint

from shenban.product.app import mount_product
from shenban.product.database import connect, utc_now
from shenban.product.errors import ProductError, handle_product_error
from shenban.product.families.invitation_revocations.models import RevokeFamilyInvitation
from shenban.product.families.invitations.models import (
    CanonicalFamilyRecipient,
    FamilyAcceptanceQuery,
    FamilyAcceptanceVerification,
    FamilyInvitationContext,
    FamilyOwnerBinding,
    FamilyPrepareQuery,
)
from shenban.product.families.invitations.resources import CreateFamilyInvitation
from shenban.product.organizations.invitations.models import AcceptInvitation
from shenban.web.routes import mount_web
from tests.product.family_demo.authority import SyntheticFamilyGateway
from tests.product.family_demo.workspace import HOST, RECIPIENT_NAME, REVOCATION_REASON, Instance


def local(request: Request, port: int) -> bool:
    return (
        request.client is not None
        and request.client.host == HOST
        and (request.headers.getlist("host") == [f"{HOST}:{port}"])
    )


def small_json(request: Request) -> bool:
    lengths = request.headers.getlist("content-length")
    return (
        request.headers.get("content-type", "").split(";")[0].strip().lower() == "application/json"
        and len(lengths) == 1
        and re.fullmatch(r"[0-9]{1,5}", lengths[0]) is not None
        and 0 < int(lengths[0]) <= 16384
    )


def gateway_app(instance: Instance, logger: logging.Logger) -> FastAPI:
    app = FastAPI(openapi_url=None)
    authority = SyntheticFamilyGateway(instance)
    operations = {"/families/context", "/families/prepare", "/families/verify"}
    authorization = f"Bearer {instance.settings.guardian_gateway_token}".encode()

    @app.middleware("http")
    async def guard(request: Request, call_next: RequestResponseEndpoint) -> Response:
        if (
            not local(request, instance.manifest.gateway_port)
            or request.url.query
            or request.method != "POST"
            or request.url.path not in operations
        ):
            return Response(status_code=404)
        headers = request.headers.getlist("authorization")
        if len(headers) != 1 or not hmac.compare_digest(headers[0].encode(), authorization):
            return Response(status_code=403)
        response = await call_next(request) if small_json(request) else Response(status_code=422)
        logger.info("synthetic %s %d", request.url.path, response.status_code)
        return response

    @app.exception_handler(ProductError)
    async def denied(request: Request, error: ProductError) -> Response:
        return Response(status_code=403 if error.status < 500 else 503)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError) -> Response:
        return Response(status_code=422)

    @app.post("/families/context")
    def context(body: FamilyOwnerBinding) -> FamilyInvitationContext:
        with connect(instance.settings) as db:
            db.execute("BEGIN")
            return authority.context(db, body, utc_now())

    @app.post("/families/prepare")
    def prepare(body: FamilyPrepareQuery) -> CanonicalFamilyRecipient:
        with connect(instance.settings) as db:
            db.execute("BEGIN")
            return authority.prepare(db, body, utc_now())

    @app.post("/families/verify")
    def verify(body: FamilyAcceptanceQuery) -> FamilyAcceptanceVerification:
        with connect(instance.settings) as db:
            db.execute("BEGIN")
            return authority.verify(db, body, utc_now())

    return app


def allowed_write(instance: Instance, path: str, payload: bytes) -> bool:
    if path in ("/api/v1/session/login", "/api/v1/session/logout"):
        return True
    if path == "/api/v1/family-invitations":
        body = CreateFamilyInvitation.model_validate_json(payload, strict=True)
        return (
            body.child_id == instance.manifest.owner.child_id
            and body.name == RECIPIENT_NAME
            and body.invitee_contact == instance.manifest.contact
        )
    parts = path.split("/")
    if len(parts) == 6 and parts[:4] == ["", "api", "v1", "invitations"] and parts[-1] == "accept":
        UUID(parts[4])
        acceptance = AcceptInvitation.model_validate_json(payload, strict=True)
        return re.fullmatch(r"synthetic-family-[a-f0-9]{64}", acceptance.identity_proof_ref) is not None
    if (
        len(parts) == 8
        and parts[:5] == ["", "api", "v1", "children", str(instance.manifest.owner.child_id)]
        and parts[5] in ("family-invitations", "guardian-relationships")
        and parts[-1] == "revoke"
    ):
        UUID(parts[6])
        return RevokeFamilyInvitation.model_validate_json(payload, strict=True).reason == REVOCATION_REASON
    return False


def product_app(instance: Instance, frontend: Path) -> FastAPI:
    app = FastAPI(openapi_url=None)
    mount_product(app, instance.settings)

    def unavailable_audio() -> bytes:
        raise ValueError("合成家庭演示不提供原始录音")

    mount_web(app, unavailable_audio, frontend_dist=frontend)

    @app.get("/health")
    def health() -> str:
        return "synthetic"

    @app.middleware("http")
    async def guard(request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not local(request, instance.manifest.http_port):
            return Response(status_code=403)
        if any(k.lower() in {"token", "identityproofref", "credential", "csrftoken"} for k in request.query_params):
            return Response(status_code=400)
        path = request.url.path
        if request.method in ("GET", "HEAD"):
            allowed = path in ("/account", "/children", "/family", "/invitations/accept", "/health") or path.startswith(
                ("/assets/", "/api/v1/")
            )
        elif request.method == "POST" and not request.url.query and small_json(request):
            try:
                allowed = allowed_write(instance, path, await request.body())
            except ValueError:
                allowed = False
        else:
            allowed = False
        if not allowed:
            return await handle_product_error(
                request, ProductError(403, "GRANT_DENIED", "此实例仅接受本轮合成家庭的指定资料与操作")
            )
        response = await call_next(request)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        return response

    return app
