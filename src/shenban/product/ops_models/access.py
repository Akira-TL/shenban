import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from os import environ
from typing import Annotated
from uuid import UUID

from fastapi import Header, Request

from shenban.product.access import ProductAccess
from shenban.product.database import ProductSettings, connect
from shenban.product.errors import FieldError, ProductError
from shenban.product.gateway import GatewayTransport
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.organizations.access import organization_selection
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member

Organization = Annotated[UUID | None, Header(alias="X-Organization-ID")]
Operation = Annotated[UUID, Header(alias="Idempotency-Key")]

ROLES = {
    "ops.models.read": (Role.ALGORITHM, Role.REVIEWER, Role.RELEASE_EXECUTOR, Role.SUPPORT),
    "ops.releases.read": (Role.ALGORITHM, Role.REVIEWER, Role.RELEASE_EXECUTOR),
    "ops.releases.submit": (Role.ALGORITHM,),
    "ops.releases.review": (Role.REVIEWER,),
    "ops.releases.execute": (Role.RELEASE_EXECUTOR,),
    "ops.monitoring.read": (Role.SUPPORT, Role.ALGORITHM, Role.REVIEWER, Role.RELEASE_EXECUTOR),
    "ops.alerts.manage": (Role.SUPPORT,),
    "ops.logs.read": (Role.SUPPORT,),
    "ops.logs.export": (Role.SUPPORT,),
}


def unavailable() -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", "运营数据或执行服务目前无法核验", retryable=True)


def denied() -> ProductError:
    return ProductError(403, "GRANT_DENIED", "当前身份和机构没有该运营操作范围")


def invalid(field: str, message: str) -> ProductError:
    return ProductError(
        422, "VALIDATION_FAILED", message, (FieldError(field=field, code="INVALID_FIELD", message=message),)
    )


def key_header(request: Request) -> None:
    if len(request.headers.getlist("idempotency-key")) != 1:
        raise invalid("Idempotency-Key", "请提供唯一的操作编号")


@contextmanager
def transaction(settings: ProductSettings, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    try:
        with connect(settings) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield conn
    except (sqlite3.Error, ValueError, OverflowError):
        raise unavailable() from None


@dataclass(frozen=True)
class Principal:
    org_id: UUID
    actor_id: UUID
    research_session: bool


def require(
    conn: sqlite3.Connection,
    access: ProductAccess,
    session: ActiveSession,
    org_id: str | None,
    action: str,
    *,
    production: bool = False,
) -> Principal:
    now = access.clock()
    identity = access.identities.current_identity(conn, session, now)
    if Role.CHILD in identity.roles:
        raise denied()
    eligible = tuple(
        item
        for item in identity.memberships
        if item.status == "active"
        and item.expires_at > now
        and item.role in ROLES[action]
        and action in item.actions
        and item.org_id in item.resources
        and (org_id is None or item.org_id == org_id)
    )
    if not eligible:
        raise denied()
    if len(eligible) != 1:
        raise invalid("X-Organization-ID", "请明确选择本次操作的机构")
    member = eligible[0]
    record = read_member(conn, member.org_id, member.membership_id, now)
    research = identity.identity_provider == "local_research"
    if (
        record.view.user_id != identity.user_id
        or (record.data_origin == "synthetic") != research
        or (research and (production or not access.settings.allow_synthetic_data))
    ):
        raise denied()
    require_activation(conn, record, now)
    return Principal(UUID(member.org_id), UUID(identity.user_id), research)


def for_request(
    access: ProductAccess, request: Request, org: UUID | None, action: str, *, production: bool = False
) -> Principal:
    session = access.session(request)
    with transaction(access.settings) as conn:
        return require(conn, access, session, organization_selection(request, org), action, production=production)


def gateway() -> GatewayTransport | None:
    url = environ.get("SHENBAN_OPS_GATEWAY_URL")
    token = environ.get("SHENBAN_OPS_GATEWAY_TOKEN")
    if not url or not token:
        return None
    return GatewayTransport(url, token, failure=unavailable, denied=denied)
