import json
from pathlib import Path
from subprocess import PIPE, Popen
from typing import Literal

from pydantic import BaseModel

from tests.product.child_workspace.support import WorkspaceCase


class SceneRequest(BaseModel):
    method: Literal["GET", "POST", "PATCH", "DELETE"]
    path: str
    csrf: str | None
    key: str | None
    body: str | None


class ScenePageIntegrationTests(WorkspaceCase):
    def test_public_and_activated_child_page_use_real_scene_operations(self) -> None:
        owner = self.owner()
        sibling = self.sibling(owner)
        self.child_mode(owner)
        owner_path = f"/api/v1/children/{owner.child.child_id}"
        frontend = Path(__file__).resolve().parents[3]
        args = [
            "node",
            "--import",
            "./src/grants/controller/test-loader.ts",
            "./src/expression-scenes/tests/page-api.ts",
            owner.child.child_id,
            sibling.child_id,
        ]
        with Popen(args, cwd=frontend, stdin=PIPE, stdout=PIPE, text=True) as process:
            assert process.stdin is not None and process.stdout is not None
            try:
                for line in process.stdout:
                    call = SceneRequest.model_validate_json(line)
                    self.assertTrue(
                        call.path == "/api/v1/me"
                        or call.path.startswith("/api/v1/scenes/")
                        or call.path
                        in {f"/api/v1/children/{key}/scenes" for key in (owner.child.child_id, sibling.child_id)}
                        or (call.method == "POST" and call.path == owner_path + "/expression-sessions")
                        or (
                            call.method == "GET"
                            and call.path.startswith(owner_path + "/expression-session-operations/")
                        )
                    )
                    headers = {"Accept": "application/json"}
                    if call.body is not None:
                        headers["Content-Type"] = "application/json"
                    if call.csrf is not None:
                        headers["X-CSRF-Token"] = call.csrf
                    if call.key is not None:
                        headers["Idempotency-Key"] = call.key
                    reply = owner.client.request(call.method, call.path, headers=headers, content=call.body)
                    process.stdin.write(
                        json.dumps(
                            {
                                "status": reply.status_code,
                                "body": reply.text,
                                "requestId": reply.headers["X-Request-ID"],
                            }
                        )
                        + "\n"
                    )
                    process.stdin.flush()
                self.assertEqual(process.wait(timeout=20), 0)
            finally:
                if process.poll() is None:
                    process.terminate()
