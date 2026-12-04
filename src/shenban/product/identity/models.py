from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from shenban.product.errors import ApiModel

DEMO_PORTAL_TOKEN_PREFIX = "portal."


class Role(StrEnum):
    CHILD = "child"
    GUARDIAN = "guardian"
    THERAPIST = "therapist"
    COLLABORATOR = "collaborator"
    TEACHER = "teacher"
    ALGORITHM = "algorithm"
    ANNOTATOR = "annotator"
    SUPPORT = "support"
    REVIEWER = "reviewer"
    RELEASE_EXECUTOR = "release_executor"
    ADMIN = "admin"


class MembershipView(ApiModel):
    membership_id: str
    user_id: str
    org_id: str
    role: Role
    resources: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()
    status: Literal["invited", "active", "suspended", "expired"]
    expires_at: datetime
    revision: int = Field(ge=1)


class IdentityView(ApiModel):
    user_id: str
    identity_provider: str = "local_research"
    identity_subject: str
    display_name: Annotated[str, Field(min_length=1, max_length=30)]
    status: Literal["active", "suspended"] = "active"
    verified_at: datetime | None = None
    roles: tuple[Role, ...]
    memberships: tuple[MembershipView, ...] = ()
    guardian_child_ids: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()


class SessionMeta(ApiModel):
    request_id: str
    server_time: datetime
    session_id: str
    session_expires_at: datetime
    csrf_token: str


class IdentityResponse(ApiModel):
    data: IdentityView
    meta: SessionMeta


Credential = Annotated[str, Field(min_length=32, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]


class LoginRequest(ApiModel):
    credential: Credential


class LogoutRequest(ApiModel):
    session_id: Annotated[str, Field(min_length=1, max_length=64)]


@dataclass(frozen=True)
class IssuedCredential:
    user_id: str
    expires_at: datetime
    credential: str = field(repr=False)


@dataclass(frozen=True)
class ActiveSession:
    session_id: str
    expires_at: datetime
    identity: IdentityView
    token: str = field(repr=False)

    @property
    def demo_portal(self) -> bool:
        return self.token.startswith(DEMO_PORTAL_TOKEN_PREFIX)
