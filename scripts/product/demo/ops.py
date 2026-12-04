import argparse
import fcntl
import os
import re
import sqlite3
import stat
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import mkstemp
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from pydantic import AwareDatetime, BaseModel, Field, SecretStr

from shenban.product.access import ProductAccess
from shenban.product.database import ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession, MembershipView, Role
from shenban.product.invitations.keys import InvitationKeys
from shenban.product.ops_models.access import require as require_ops
from shenban.product.organizations.bootstrap import ADMIN_ACTIONS, bootstrap_synthetic_organization
from shenban.product.organizations.fixtures.models import (
    OPS_DEMO_ACTIONS,
    OPS_DEMO_MEMBERSHIP_SECONDS,
    OPS_DEMO_ORGANIZATION,
    SyntheticMemberPolicyRequest,
)
from shenban.product.organizations.fixtures.service import install_synthetic_member_policy, read_synthetic_member_policy
from shenban.product.organizations.invitations.accept import MemberInvitationAcceptor
from shenban.product.organizations.invitations.create import MemberInvitationCreator
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence
from shenban.product.organizations.invitations.models import AcceptInvitation, CreateMemberInvitation
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member
from shenban.product.recovery.ledger import RecoveryError, require_synthetic_store
from shenban.product.report_authority.models import ApprovalModel
from shenban.product.report_authority.policy import load_approval_document

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_RUN = "dec04-showcase"
Names = Literal["admin", "installer", "viewer"]


class DemoAccess(BaseModel):
    data_origin: Literal["synthetic"] = Field(alias="dataOrigin")
    organization_id: UUID = Field(alias="organizationId")
    role_expires_at: AwareDatetime = Field(alias="roleExpiresAt")


class DemoKeys(ApprovalModel):
    gateway: SecretStr
    invitations: SecretStr


class Preparation(ApprovalModel):
    expires_at: AwareDatetime
    admin: UUID | None = None
    installer: UUID | None = None
    viewer: UUID | None = None


def private_path(path: Path, *, directory: bool = False) -> None:
    info = path.lstat()
    allowed = (
        stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700
        if directory
        else stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600
    )
    if not allowed or info.st_uid != os.geteuid() or path.resolve(strict=True) != path:
        raise ValueError("路径须为当前用户的独立私有路径")


def atomic_private(path: Path, value: str) -> None:
    if path.exists() or path.is_symlink():
        private_path(path)
    descriptor, pending = mkstemp(prefix=".ops-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(value + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, path)
    finally:
        Path(pending).unlink(missing_ok=True)


@contextmanager
def preparation_lock(path: Path) -> Iterator[None]:
    flags = os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags, 0o600), "rb+") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
            or info.st_uid != os.geteuid()
        ):
            raise ValueError("准备锁须为当前用户的私有文件")
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def demo_settings(directory: Path, private: Path) -> tuple[ProductSettings, datetime]:
    database, marker = directory / "product.sqlite3", directory / "access.json"
    private_path(database)
    private_path(marker)
    prepared = DemoAccess.model_validate_json(marker.read_bytes())
    if prepared.role_expires_at <= utc_now():
        raise ValueError("现有合成演示机构的有效期已结束")
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        require_synthetic_store(conn)
        if not conn.execute(
            "SELECT 1 FROM product_organizations WHERE org_id=? AND data_origin='synthetic' AND status='active'",
            (str(prepared.organization_id),),
        ).fetchone():
            raise ValueError("演示清单与合成资料库不一致")
    keys_path = private / "keys.json"
    private_path(keys_path)
    key = load_approval_document(keys_path, DemoKeys).invitations.get_secret_value()
    InvitationKeys.decode(key)
    return ProductSettings(
        database_path=database, allow_synthetic_data=True, invitation_signing_key=key
    ), prepared.role_expires_at


class Accounts:
    def __init__(self, access: ProductAccess, path: Path, deadline: datetime) -> None:
        self.access, self.path = access, path
        now = access.clock()
        if path.exists() or path.is_symlink():
            private_path(path)
            self.state = load_approval_document(path, Preparation)
        else:
            self.state = Preparation(
                expires_at=min(deadline, now + timedelta(seconds=OPS_DEMO_MEMBERSHIP_SECONDS)),
            )
            self.save()
        if not now < self.state.expires_at <= deadline:
            raise ValueError("原演示运营准备已过期或与当前演示截止时间不一致")

    def save(self) -> None:
        atomic_private(self.path, self.state.model_dump_json(by_alias=True))

    def actor(self, slot: Names, role: Role, name: str) -> str:
        existing = getattr(self.state, slot)
        if existing is None:
            issued = self.access.identities.provision(name, (role,), self.access.clock())
            self.state = self.state.model_copy(update={slot: UUID(issued.user_id)})
            self.save()
            return issued.user_id
        with connect(self.access.settings) as conn:
            identity = self.access.identities.identity(conn, str(existing), now=self.access.clock())
        if identity.identity_provider != "local_research" or identity.roles != (role,) or identity.display_name != name:
            raise ValueError("准备清单中的运营演示身份已变化")
        return identity.user_id


@contextmanager
def temporary_session(access: ProductAccess, user_id: str) -> Iterator[ActiveSession]:
    issued = access.identities.issue(user_id, access.clock())
    session = access.identities.exchange(issued.credential, access.clock())
    try:
        yield session
    finally:
        access.identities.revoke(session, access.clock())


def membership(
    access: ProductAccess,
    actor: str,
    org_id: str,
    role: Role,
    actions: tuple[str, ...],
    *,
    accepted: bool = False,
) -> MembershipView | None:
    with connect(access.settings) as conn:
        now = access.clock()
        identity = access.identities.identity(conn, actor, now=now)
        if len(identity.memberships) > 1 or any(item.org_id != org_id for item in identity.memberships):
            raise ValueError("运营演示账号只能属于专用演示机构")
        if not identity.memberships:
            return None
        member = identity.memberships[0]
        record = read_member(conn, org_id, member.membership_id, now)
        if (
            identity.identity_provider != "local_research"
            or record.data_origin != "synthetic"
            or member.status != "active"
            or member.role != role
            or member.resources != (org_id,)
            or set(member.actions) != set(actions)
            or (accepted and record.activation_kind != "accepted_invitation")
        ):
            raise ValueError("现有演示成员的状态、角色或范围已变化")
        require_activation(conn, record, now)
        return member


def invited_member(
    access: ProductAccess,
    admin: ActiveSession,
    actor: str,
    org_id: str,
    role: Literal["admin", "support"],
    name: str,
    actions: tuple[str, ...],
    expires_at: datetime,
) -> MembershipView:
    member = membership(access, actor, org_id, Role(role), actions, accepted=True)
    if member is not None:
        return member
    invitation = (
        MemberInvitationCreator(access)
        .create(
            admin,
            org_id,
            CreateMemberInvitation(
                invitee_contact=f"local_research:{actor}",
                name=name,
                role=role,
                resource_ids=(UUID(org_id),),
                actions=actions,
                expires_at=expires_at,
            ),
            str(uuid4()),
            str(uuid4()),
        )
        .result
    )
    evidence = issue_synthetic_invitation_evidence(
        access.settings,
        actor,
        invitation.invitation_id,
        clock=access.clock,
    )
    token = InvitationKeys(access.settings, data_origin="synthetic").token(invitation.invitation_id)
    with temporary_session(access, actor) as recipient:
        accepted = MemberInvitationAcceptor(access).accept(
            recipient,
            invitation.invitation_id,
            AcceptInvitation(token=token, identity_proof_ref=evidence.identity_proof_ref),
            str(uuid4()),
            str(uuid4()),
        )
    member = membership(access, actor, org_id, Role(role), actions, accepted=True)
    if member is None or (accepted.accepted_by, accepted.target_id, accepted.membership_id, accepted.data_origin) != (
        actor,
        org_id,
        member.membership_id,
        "synthetic",
    ):
        raise ValueError("接受回执与专用演示成员不一致")
    return member


def prepare_viewer(private: Path, access: ProductAccess, deadline: datetime) -> str:
    operation_scope = f"shenban:{private.parent.name}:ops"
    settings = access.settings
    accounts = Accounts(access, private / "ops-preparation.json", deadline)
    expires = accounts.state.expires_at
    bootstrap = accounts.actor("admin", Role.ADMIN, "合成运营初始化管理员")
    organization = bootstrap_synthetic_organization(
        settings,
        OPS_DEMO_ORGANIZATION,
        bootstrap,
        expires,
        uuid5(NAMESPACE_URL, f"{operation_scope}:bootstrap-v1"),
        clock=access.clock,
    ).organization
    org_id = organization.org_id
    if (
        organization.data_origin != "synthetic"
        or membership(access, bootstrap, org_id, Role.ADMIN, ADMIN_ACTIONS) is None
    ):
        raise ValueError("专用合成运营机构无法核对")
    installer_name, viewer_name = "合成运营政策管理员", "合成模型目录查看员"
    installer = accounts.actor("installer", Role.ADMIN, installer_name)
    viewer = accounts.actor("viewer", Role.SUPPORT, viewer_name)
    with temporary_session(access, bootstrap) as admin:
        invited_member(access, admin, installer, org_id, "admin", installer_name, ADMIN_ACTIONS, expires)
        installed = install_synthetic_member_policy(
            settings,
            SyntheticMemberPolicyRequest(
                actor_id=UUID(installer),
                org_id=UUID(org_id),
                operation_id=uuid5(NAMESPACE_URL, f"{operation_scope}:readonly-policy-v1"),
                expected_revision=0,
                enabled=True,
                readonly_operations=True,
            ),
            clock=access.clock,
        )
        if read_synthetic_member_policy(settings, UUID(installer), UUID(org_id), clock=access.clock) != installed:
            raise ValueError("当前合成运营政策已变化")
        invited_member(access, admin, viewer, org_id, "support", viewer_name, OPS_DEMO_ACTIONS, expires)
    with temporary_session(access, viewer) as session, connect(settings) as conn:
        for action in OPS_DEMO_ACTIONS:
            principal = require_ops(conn, access, session, org_id, action)
            if not principal.research_session or str(principal.actor_id) != viewer:
                raise ValueError("当前账号无法进入本机研究只读范围")
    return viewer


def prepare(private: Path, settings: ProductSettings, deadline: datetime) -> Path:
    access = ProductAccess(settings)
    viewer = prepare_viewer(private, access, deadline)
    output = private / "ops.credential"
    issued = access.identities.issue(viewer, access.clock())
    atomic_private(output, issued.credential)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(prog="bash scripts/product/demo/ops.sh", allow_abbrev=False)
    parser.add_argument("--synthetic-only", action="store_true", required=True)
    parser.add_argument("--run", default=DEFAULT_RUN, help="已准备的私有合成演示实例名（默认 %(default)s）")
    args = parser.parse_args()
    if re.fullmatch(r"[a-z][a-z0-9-]{0,31}", args.run) is None:
        parser.error("实例名须以小写字母开头，最多 32 位，仅允许小写字母、数字和连字符。")
    instance = ROOT / "outputs/family-demo" / args.run
    private = instance / "private"
    try:
        private_path(instance, directory=True)
        private_path(private, directory=True)
        with preparation_lock(private / "ops-preparation.lock"):
            settings, deadline = demo_settings(instance, private)
            output = prepare(private, settings, deadline)
    except ProductError as error:
        print(f"合成运营准备未完成，错误代码 {error.code}。", file=sys.stderr)
        return 1
    except (OSError, ValueError, RecoveryError, sqlite3.Error):
        print(f"合成运营准备未完成，请核对 {args.run} 的私有路径、有效期或当前成员政策。", file=sys.stderr)
        return 1
    print(f"一次性运营凭证私有文件 {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
