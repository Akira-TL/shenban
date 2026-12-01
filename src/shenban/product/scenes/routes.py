from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.responses import ApiMeta, ApiReply, response_meta
from shenban.product.scenes.catalog import BASIC_PHRASES
from shenban.product.scenes.models import CreateScene, DeleteScene, PatchScene, SceneReceipt, SceneView
from shenban.product.scenes.mutations import SceneMutations
from shenban.product.scenes.store import SceneStore


def mount_scenes(router: APIRouter, access: ProductAccess) -> None:
    store = SceneStore(access)
    mutations = SceneMutations(store)

    def mutation_meta(response: Response, receipt: SceneReceipt, request_id: str) -> ApiMeta:
        meta = response_meta(response, access.clock, revision=receipt.result.revision)
        meta.request_id, meta.operation_id = request_id, str(receipt.operation_id)
        response.headers["X-Request-ID"] = request_id
        return meta

    @router.get("/scenes/system")
    def system_scenes(request: Request, response: Response) -> ApiReply[tuple[SceneView, ...]]:
        access.transport(request)
        return ApiReply(data=store.system, meta=response_meta(response, access.clock))

    @router.get("/scenes/basic-phrases")
    def basic_phrases(request: Request, response: Response) -> ApiReply[tuple[str, ...]]:
        access.transport(request)
        return ApiReply(data=BASIC_PHRASES, meta=response_meta(response, access.clock))

    @router.get("/children/{child_id}/scenes")
    def child_scenes(child_id: UUID, request: Request, response: Response) -> ApiReply[tuple[SceneView, ...]]:
        scenes = store.list(request, child_id)
        return ApiReply(data=scenes, meta=response_meta(response, access.clock))

    @router.post("/children/{child_id}/scenes", status_code=201)
    def create_scene(
        child_id: UUID,
        body: CreateScene,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID | None, Header()] = None,
    ) -> ApiReply[SceneView]:
        request_id = str(uuid4())
        receipt = mutations.create(request, child_id, body, idempotency_key, request_id)
        return ApiReply(data=receipt.result, meta=mutation_meta(response, receipt, request_id))

    @router.patch("/scenes/{scene_id}")
    def patch_scene(
        scene_id: UUID,
        body: PatchScene,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID | None, Header()] = None,
    ) -> ApiReply[SceneView]:
        request_id = str(uuid4())
        receipt = mutations.change(request, scene_id, body, idempotency_key, request_id)
        return ApiReply(data=receipt.result, meta=mutation_meta(response, receipt, request_id))

    @router.delete("/scenes/{scene_id}", status_code=204)
    def delete_scene(
        scene_id: UUID,
        body: DeleteScene,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID | None, Header()] = None,
    ) -> Response:
        request_id = str(uuid4())
        receipt = mutations.change(request, scene_id, body, idempotency_key, request_id)
        mutation_meta(response, receipt, request_id)
        response.status_code = 204
        return response
