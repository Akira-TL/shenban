from shenban.product.identity import provision_identity
from shenban.product.identity.models import LoginRequest, Role
from shenban.product.responses import ApiReply
from tests.product.support import ProductTestCase


class ContentCatalogTests(ProductTestCase):
    def test_catalog_starts_empty_and_requires_an_active_session(self) -> None:
        url = "/api/v1/contents?type=book&locale=zh-CN"
        with self.client() as client:
            self.assertEqual(client.get(url).status_code, 401)
            account = provision_identity(self.settings, "目录合成读者", (Role.GUARDIAN,), clock=lambda: self.now)
            login = LoginRequest(credential=account.credential)
            self.assertEqual(client.post("/api/v1/session/login", json=login.model_dump()).status_code, 200)
            response = client.get(url)
            self.assertEqual(response.status_code, 200)
            reply = ApiReply[tuple[()]].model_validate_json(response.content)
            self.assertEqual(reply.data, ())
            self.assertFalse(reply.meta.has_more)
            self.assertIsNone(reply.meta.next_cursor)
            self.assertEqual(reply.meta.server_time, self.now)
