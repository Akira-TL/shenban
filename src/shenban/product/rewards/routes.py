import os
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.responses import ApiReply, response_meta
from shenban.product.rewards.models import (
    CelebrationReceipt,
    Code,
    ExchangeReceipt,
    ExchangeRequest,
    Outfit,
    OutfitUpdate,
    TrainingReward,
)
from shenban.product.rewards.models import Rewards as RewardView
from shenban.product.rewards.schema import SCHEMA
from shenban.product.rewards.service import Rewards


def operation_id(request: Request, *, required: bool = False) -> UUID | None:
    values = request.headers.getlist("Idempotency-Key")
    if not values and not required:
        return None
    if len(values) == 1:
        try:
            parsed = UUID(values[0])
            if str(parsed) == values[0] and parsed.int:
                return parsed
        except ValueError:
            pass
    raise ProductError(422, "VALIDATION_FAILED", "操作编号须为有效的 UUID")


def environment_path(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value) if value else None


def mount_rewards(
    router: APIRouter, access: ProductAccess, *, approvals: Path | None = None, assets: Path | None = None
) -> Rewards:
    with connect(access.settings) as conn:
        conn.executescript(SCHEMA)
    service = Rewards(
        access,
        approvals or environment_path("SHENBAN_REWARD_APPROVALS_PATH"),
        assets or environment_path("SHENBAN_REWARD_ASSETS_DIR"),
    )

    def snapshot_reply(result: tuple[RewardView, str | None], response: Response) -> ApiReply[RewardView]:
        data, cursor = result
        meta = response_meta(response, access.clock, revision=data.balance_revision)
        meta.next_cursor = cursor
        meta.has_more = cursor is not None
        return ApiReply(data=data, meta=meta)

    @router.get("/children/{child_id}/rewards")
    def read_rewards(
        child_id: UUID,
        request: Request,
        response: Response,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> ApiReply[RewardView]:
        return snapshot_reply(service.read(access.session(request), child_id, cursor, limit), response)

    @router.post("/children/{child_id}/rewards/sync")
    def sync_rewards(child_id: UUID, request: Request, response: Response) -> ApiReply[RewardView]:
        return snapshot_reply(service.settle(access.write(request), child_id), response)

    @router.get("/children/{child_id}/rewards/training/{completion_event_id}")
    def training_reward(
        child_id: UUID, completion_event_id: UUID, request: Request, response: Response
    ) -> ApiReply[TrainingReward]:
        result = service.training(access.session(request), child_id, completion_event_id)
        return ApiReply(data=result, meta=response_meta(response, access.clock))

    @router.post("/children/{child_id}/exchanges", status_code=201)
    def exchange(
        child_id: UUID, body: ExchangeRequest, request: Request, response: Response
    ) -> ApiReply[ExchangeReceipt]:
        session = access.write(request)
        key = operation_id(request, required=True)
        if key is None:
            raise ProductError(422, "VALIDATION_FAILED", "缺少兑换操作编号")
        meta = response_meta(response, access.clock)
        receipt = service.exchange(session, child_id, body, key, meta.request_id)
        meta.revision = receipt.balance_revision
        meta.operation_id = str(key)
        return ApiReply(data=receipt, meta=meta)

    @router.put("/children/{child_id}/outfit")
    def save_outfit(child_id: UUID, body: OutfitUpdate, request: Request, response: Response) -> ApiReply[Outfit]:
        session = access.write(request)
        key = operation_id(request)
        meta = response_meta(response, access.clock)
        result = service.save_outfit(session, child_id, body, key, meta.request_id)
        meta.revision = result.revision
        meta.operation_id = str(key) if key else None
        return ApiReply(data=result, meta=meta)

    @router.post("/children/{child_id}/rewards/celebrations/{celebration_id}")
    def celebrate(
        child_id: UUID, celebration_id: UUID, request: Request, response: Response
    ) -> ApiReply[CelebrationReceipt]:
        session = access.write(request)
        key = operation_id(request)
        result = service.celebrate(session, child_id, celebration_id, key)
        meta = response_meta(response, access.clock)
        meta.operation_id = str(key) if key else None
        return ApiReply(data=result, meta=meta)

    @router.get("/children/{child_id}/rewards/assets/{asset_id}", include_in_schema=False)
    def reward_asset(child_id: UUID, asset_id: Code, request: Request) -> Response:
        content, media_type = service.asset(access.session(request), child_id, asset_id)
        return Response(
            content,
            media_type=media_type,
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return service
