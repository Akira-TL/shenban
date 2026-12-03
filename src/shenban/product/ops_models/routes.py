from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.ops_models.access import (
    Organization,
    Principal,
    gateway,
    invalid,
    require,
    transaction,
    unavailable,
)
from shenban.product.ops_models.contracts import (
    Catalog,
    CatalogQuery,
    CatalogReceipt,
    EvaluationPair,
    Family,
    ModelVersion,
)
from shenban.product.ops_models.research import PROJECT_ROOT, research_versions
from shenban.product.organizations.access import organization_selection
from shenban.product.responses import ApiReply, response_meta

RegistryStatus = Literal["available", "unconfigured", "unavailable"]


def governed_models(principal: Principal, family: Family | None, ids: tuple[UUID, ...]) -> tuple[ModelVersion, ...]:
    transport = None if principal.research_session else gateway()
    if transport is None:
        raise unavailable()
    query = CatalogQuery(org_id=principal.org_id, actor_id=principal.actor_id, family=family, version_ids=ids)
    receipt = transport.post("catalog/models", query, CatalogReceipt, verify=True)
    if receipt.query != query or len({item.version_id for item in receipt.models}) != len(receipt.models):
        raise unavailable()
    if any(
        item.scope != "governed"
        or (family is not None and family != item.family)
        or (ids and item.version_id not in ids)
        for item in receipt.models
    ):
        raise unavailable()
    return receipt.models


def compare(first: ModelVersion, second: ModelVersion) -> tuple[tuple[EvaluationPair, ...], str]:
    if first.family != second.family:
        return (), "两个版本属于不同模型家族"
    if first.scope != second.scope:
        return (), "两个版本的研究或治理使用范围不同"
    pairs = tuple(
        EvaluationPair(
            first_report_id=left.evaluation_report_id, second_report_id=right.evaluation_report_id, split=left.split
        )
        for left in first.evaluations
        for right in second.evaluations
        if left.comparable_key() == right.comparable_key()
    )
    return pairs, "仅比较已匹配的同口径评测" if pairs else "两版没有相同数据、分群、划分与评测口径的证据"


def compare_ids(raw: list[str] | None) -> tuple[UUID, ...]:
    if raw is None:
        return ()
    values = tuple(part.strip() for item in raw for part in item.split(","))
    try:
        if len(values) != 2:
            raise ValueError
        first, second = (UUID(value) for value in values)
        if first == second:
            raise ValueError
    except ValueError:
        raise invalid("compareIds", "请选择两个不同的模型版本") from None
    return first, second


def mount_ops_models(router: APIRouter, access: ProductAccess, *, research_root: Path = PROJECT_ROOT) -> None:
    @router.get("/ops/model-versions")
    def model_versions(
        request: Request,
        response: Response,
        family: Family | None = None,
        selected_ids: Annotated[list[str] | None, Query(alias="compareIds", max_length=2)] = None,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        org_id: Organization = None,
    ) -> ApiReply[Catalog]:
        session = access.session(request)
        action = "ops.models.read"
        with transaction(access.settings) as connection:
            principal = require(connection, access, session, organization_selection(request, org_id), action)
        ids = compare_ids(selected_ids)
        if ids and cursor is not None:
            raise invalid("cursor", "精确比较不使用列表游标")
        research = research_versions(research_root)
        research_state = "available" if research else "unavailable"
        registry: RegistryStatus = "unconfigured"
        governed: tuple[ModelVersion, ...] = ()
        research_ids = {item.version_id for item in research}
        remote_ids = tuple(identifier for identifier in ids if identifier not in research_ids)
        if not principal.research_session and gateway() is not None and (not ids or remote_ids):
            try:
                governed = governed_models(principal, None if ids else family, remote_ids)
                registry = "available"
            except ProductError as error:
                if error.status != 503:
                    raise
                registry = "unavailable"
        with transaction(access.settings) as connection:
            require(connection, access, session, str(principal.org_id), action)
        if research_ids & {item.version_id for item in governed}:
            raise unavailable()
        versions = (*research, *governed)
        meta = response_meta(response, access.clock)
        if ids:
            indexed = {item.version_id: item for item in versions}
            if not all(identifier in indexed for identifier in ids):
                if registry == "unavailable":
                    raise unavailable()
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前机构可访问的指定模型版本")
            first, second = (indexed[identifier] for identifier in ids)
            pairs, reason = compare(first, second)
            data = Catalog(
                versions=(first, second),
                registry_status=registry,
                research_status=research_state,
                total_count=2,
                comparable=bool(pairs),
                comparable_reason=reason,
                evaluation_pairs=pairs,
            )
            return ApiReply(data=data, meta=meta)
        selected = tuple(
            sorted(
                (item for item in versions if family is None or family == item.family),
                key=lambda item: (item.family, item.scope, item.version, item.version_id),
            )
        )
        start = 0
        if cursor is not None:
            start = next((index + 1 for index, item in enumerate(selected) if item.version_id == cursor), 0)
            if not start:
                raise invalid("cursor", "目录已更新，请重新读取第一页")
        items = selected[start : start + limit]
        meta.has_more = start + len(items) < len(selected)
        meta.next_cursor = str(items[-1].version_id) if meta.has_more and items else None
        return ApiReply(
            data=Catalog(
                versions=items, registry_status=registry, research_status=research_state, total_count=len(selected)
            ),
            meta=meta,
        )
