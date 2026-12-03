import hashlib
import hmac
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, Self
from uuid import UUID

from pydantic import model_validator

from shenban.product.access import ProductAccess
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import ActiveSession, IdentityView, MembershipView, Role
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member
from shenban.product.report_authority.models import ApprovalModel, Reference, Validity
from shenban.product.report_authority.policy import load_approval_document

Action = Literal[
    "ops.datasets.read",
    "ops.datasets.write",
    "ops.datasets.review",
    "ops.datasets.freeze",
    "ops.datasets.block",
    "ops.training.read",
    "ops.training.create",
    "ops.training.cancel",
    "ops.training.retry",
]

READ_DATASETS = (Role.ANNOTATOR, Role.ALGORITHM, Role.REVIEWER)
OPERATORS = (Role.ANNOTATOR, Role.ALGORITHM)
ALGORITHM = (Role.ALGORITHM,)
ACTION_ROLES: dict[Action, tuple[Role, ...]] = {
    "ops.datasets.read": READ_DATASETS,
    "ops.datasets.write": OPERATORS,
    "ops.datasets.review": (Role.REVIEWER,),
    "ops.datasets.freeze": (Role.REVIEWER,),
    "ops.datasets.block": READ_DATASETS,
    "ops.training.read": (Role.ALGORITHM, Role.SUPPORT, Role.REVIEWER),
    "ops.training.create": ALGORITHM,
    "ops.training.cancel": ALGORITHM,
    "ops.training.retry": ALGORITHM,
}


class ProjectApproval(Validity):
    project_id: Reference
    org_id: Reference
    name: str
    approval_ref: Reference


class ProjectDirectory(ApprovalModel):
    projects: tuple[ProjectApproval, ...]

    @model_validator(mode="after")
    def unique_projects(self) -> Self:
        if len({item.project_id for item in self.projects}) != len(self.projects):
            raise ValueError("项目标识必须唯一")
        return self


class SpeakerBinding(Validity):
    child_id: Reference
    speaker_ref: Reference
    approval_ref: Reference


class SpeakerRegistry(ApprovalModel):
    speakers: tuple[SpeakerBinding, ...]

    @model_validator(mode="after")
    def consistent_identity(self) -> Self:
        if len({item.child_id for item in self.speakers}) != len(self.speakers):
            raise ValueError("同一儿童档案应有唯一核验后的说话者标识")
        return self


class ProjectView(ApiModel):
    project_id: UUID
    org_id: UUID
    name: str
    actions: tuple[Action, ...]


@dataclass(frozen=True)
class ProjectScope:
    approval: ProjectApproval
    identity: IdentityView
    membership: MembershipView


def unavailable(message: str = "运营项目审批配置暂不可用") -> ProductError:
    return ProductError(503, "OPS_EVIDENCE_UNAVAILABLE", message, retryable=True)


def environment_path(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value) if value else None


class ProjectAuthority:
    def __init__(self, access: ProductAccess, path: Path | None = None) -> None:
        self.access = access
        self.path = path or environment_path("SHENBAN_OPS_PROJECTS_PATH")

    def directory(self) -> ProjectDirectory:
        if self.path is None:
            raise unavailable()
        try:
            return load_approval_document(self.path, ProjectDirectory)
        except (OSError, ValueError):
            raise unavailable() from None

    def member(
        self, conn: sqlite3.Connection, identity: IdentityView, project: ProjectApproval, now: datetime
    ) -> MembershipView | None:
        if (
            identity.identity_provider in ("local_research", "child_workspace", "synthetic_child_workspace")
            or identity.verified_at is None
            or identity.verified_at > now
            or Role.CHILD in identity.roles
        ):
            return None
        member = next(
            (
                item
                for item in identity.memberships
                if item.org_id == str(project.org_id)
                and item.status == "active"
                and item.expires_at > now
                and str(project.project_id) in item.resources
            ),
            None,
        )
        if member is None:
            return None
        try:
            persisted = read_member(conn, member.org_id, member.membership_id, now)
            require_activation(conn, persisted, now)
        except ProductError as error:
            if error.status in (403, 404, 409):
                return None
            raise
        return member if persisted.data_origin == "real" else None

    def projects(self, conn: sqlite3.Connection, session: ActiveSession) -> tuple[ProjectView, ...]:
        now = self.access.clock()
        identity = self.access.identities.current_identity(conn, session, now)
        views: list[ProjectView] = []
        for approval in self.directory().projects:
            if not approval.valid_at(now):
                continue
            member = self.member(conn, identity, approval, now)
            if member is None:
                continue
            actions = tuple(
                action for action, roles in ACTION_ROLES.items() if member.role in roles and action in member.actions
            )
            if actions:
                views.append(
                    ProjectView(
                        project_id=approval.project_id,
                        org_id=approval.org_id,
                        name=approval.name,
                        actions=actions,
                    )
                )
        return tuple(views)

    def require(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        project_id: UUID,
        action: Action,
    ) -> ProjectScope:
        now = self.access.clock()
        identity = self.access.identities.current_identity(conn, session, now)
        return self.require_identity(conn, identity, project_id, action, now)

    def require_identity(
        self, conn: sqlite3.Connection, identity: IdentityView, project_id: UUID, action: Action, now: datetime
    ) -> ProjectScope:
        approval = next(
            (item for item in self.directory().projects if item.project_id == project_id and item.valid_at(now)), None
        )
        if approval is None:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前可用的运营项目")
        member = self.member(conn, identity, approval, now)
        if member is None or member.role not in ACTION_ROLES[action] or action not in member.actions:
            raise ProductError(403, "GRANT_DENIED", "当前账号没有这个项目的操作权限")
        return ProjectScope(approval, identity, member)


class SpeakerAuthority:
    def __init__(self, path: Path | None = None, key: bytes | None = None) -> None:
        self.path = path or environment_path("SHENBAN_OPS_SPEAKERS_PATH")
        configured = os.environ.get("SHENBAN_OPS_SPEAKER_KEY", "")
        self.key = (
            key
            if key is not None
            else bytes.fromhex(configured)
            if re.fullmatch(r"[0-9a-fA-F]{64}", configured)
            else None
        )

    def registry(self, conn: sqlite3.Connection, *, bind: bool = False) -> SpeakerRegistry:
        if self.path is None or self.key is None or len(self.key) != 32:
            raise unavailable("说话者身份隔离证据或密钥未配置")
        guard = hmac.new(self.key, b"shenban:ops-datasets:speaker-key", hashlib.sha256).hexdigest()
        stored = conn.execute("SELECT key_guard FROM ops_dataset_speaker_policy WHERE singleton=1").fetchone()
        if stored is not None and not hmac.compare_digest(stored[0], guard):
            raise unavailable("说话者隔离密钥已变更，需要核对既有划分证据")
        try:
            registry = load_approval_document(self.path, SpeakerRegistry)
        except (OSError, ValueError):
            raise unavailable("说话者身份隔离证据暂不可核对") from None
        if bind and stored is None:
            conn.execute("INSERT INTO ops_dataset_speaker_policy VALUES (1,?)", (guard,))
        return registry

    def key_for(self, binding: SpeakerBinding) -> str:
        if self.key is None:
            raise unavailable("说话者隔离密钥未配置")
        return hmac.new(self.key, binding.speaker_ref.bytes, hashlib.sha256).hexdigest()
