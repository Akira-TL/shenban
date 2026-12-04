from pathlib import Path

from fastapi import Request
from fastapi.responses import FileResponse
from pydantic import TypeAdapter

from shenban.product.database import ProductSettings, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import DEMO_PORTAL_TOKEN_PREFIX
from shenban.product.identity.store import IdentityStore


class PrdWorkspace:
    def __init__(self, settings: ProductSettings, frontend: Path) -> None:
        self.settings = settings
        self.document = frontend / "pages/prd-workspace/index.html"
        route_file = frontend / "assets/prd-workspace/routes.json"
        self.routes = (
            TypeAdapter(dict[str, str]).validate_json(route_file.read_bytes())
            if settings.allow_synthetic_data and route_file.is_file() and self.document.is_file()
            else {}
        )
        self.identities = IdentityStore(settings)

    def response(self, request: Request) -> FileResponse | None:
        page = self.routes.get(request.url.path)
        if request.method not in ("GET", "HEAD") or page is None:
            return None
        token = request.cookies.get(self.settings.cookie_name, "")
        if token and not page.startswith(("K", "M")):
            if not token.startswith(DEMO_PORTAL_TOKEN_PREFIX):
                return None
            try:
                session = self.identities.authenticate(token, utc_now())
            except ProductError:
                session = None
            if session is not None and session.identity.identity_provider != "local_research":
                return None
        return FileResponse(self.document, headers={"Cache-Control": "no-store"})
