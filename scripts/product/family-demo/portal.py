from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import FastAPI, Form, Request
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import Field

from scripts.product.demo.ops import DemoAccess, demo_settings, preparation_lock, prepare_viewer, private_path
from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import retire_replaced_child_session
from shenban.product.child_workspace.service import ChildWorkspace
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.identity.models import Role

Entry = Literal["child", "guardian", "therapist", "collaborator", "ops"]
NO_STORE = {"Cache-Control": "no-store"}


class PortalAccounts(DemoAccess):
    guardian_id: UUID = Field(alias="guardianId")
    therapist_id: UUID = Field(alias="therapistId")
    collaborator_id: UUID = Field(alias="collaboratorId")
    child_id: UUID = Field(alias="childId")


def mount_demo_portal(app: FastAPI, settings: ProductSettings, directory: Path, frontend: Path) -> None:
    marker = directory / "access.json"
    document = frontend / "pages/demo-portal/index.html"
    if not settings.allow_synthetic_data or not marker.is_file() or not document.is_file():
        return
    private = directory / "private"
    private_path(private, directory=True)
    private_path(marker)
    prepared = PortalAccounts.model_validate_json(marker.read_bytes())
    with preparation_lock(private / "ops-preparation.lock"):
        ops_settings, deadline = demo_settings(directory, private)
        viewer = prepare_viewer(private, ProductAccess(ops_settings), deadline)
    access = ProductAccess(settings)
    workspace = ChildWorkspace(settings, access.identities, access.clock)
    targets: dict[Entry, tuple[str, Role, str]] = {
        "child": (str(prepared.guardian_id), Role.GUARDIAN, "/"),
        "guardian": (str(prepared.guardian_id), Role.GUARDIAN, "/parent"),
        "therapist": (str(prepared.therapist_id), Role.THERAPIST, "/therapist"),
        "collaborator": (str(prepared.collaborator_id), Role.COLLABORATOR, "/collaboration"),
        "ops": (viewer, Role.SUPPORT, "/ops"),
    }

    @app.get("/account", include_in_schema=False)
    def portal() -> FileResponse:
        return FileResponse(document, headers=NO_STORE)

    @app.get("/account/sign-in", include_in_schema=False)
    def sign_in() -> FileResponse:
        return FileResponse(frontend / "account.html", headers=NO_STORE)

    @app.post("/account/enter", include_in_schema=False)
    def enter(request: Request, role: Annotated[Entry, Form()]) -> RedirectResponse:
        access.origin(request)
        access.transport(request)
        now = access.clock()
        if prepared.role_expires_at <= now:
            raise ProductError(403, "GRANT_DENIED", "合成联测账号已过期。")
        actor, expected, path = targets[role]
        credential = access.identities.issue(actor, now)
        session = access.identities.exchange(credential.credential, now, demo_portal=True)
        try:
            if session.identity.roles != (expected,):
                raise ProductError(403, "GRANT_DENIED", "入口身份与合成联测配置不一致。")
            if role == "child":
                result = workspace.activate(session, str(prepared.child_id))
                session = result.session
                if result.authority is None or result.authority.activity.data_origin != "synthetic":
                    raise ProductError(403, "GRANT_DENIED", "儿童入口仅用于合成联测资料。")
            old_token = request.cookies.get(settings.cookie_name)
            if old_token:
                retire_replaced_child_session(settings, old_token, now)
        except ProductError:
            access.identities.revoke(session, now)
            raise
        response = RedirectResponse(path, status_code=303, headers=NO_STORE)
        response.set_cookie(
            settings.cookie_name,
            session.token,
            max_age=max(0, int((min(session.expires_at, prepared.role_expires_at) - now).total_seconds())),
            secure=settings.secure_cookie,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response
