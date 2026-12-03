import argparse
import os
import shutil
import sqlite3
import subprocess
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from datetime import datetime, timedelta
from pathlib import Path
from stat import S_ISREG
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime

from capture import (
    CAPTURE_PURPOSES,
    MAX_HOURS,
    issue_assessment_capture_approval,
    issue_capture_approval,
    open_demo_assessment,
)
from shenban.product.access import ProductAccess
from shenban.product.consents.issuance.cli import main as issue_consent_evidence
from shenban.product.database import connect, utc_now
from shenban.product.errors import ApiModel, ProductError
from shenban.product.grants.consents import current_consents
from shenban.product.grants.models import GrantScope, SaveGrant
from shenban.product.grants.service import GrantService
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.invitations.keys import InvitationKeys
from shenban.product.organization_groups.models import SaveGroup
from shenban.product.organization_groups.service import OrganizationGroups
from shenban.product.organizations.bootstrap import ADMIN_ACTIONS, bootstrap_synthetic_organization
from shenban.product.organizations.fixtures.models import ReadAction, SyntheticMemberPolicyRequest
from shenban.product.organizations.fixtures.service import install_synthetic_member_policy
from shenban.product.organizations.invitations.accept import MemberInvitationAcceptor
from shenban.product.organizations.invitations.create import MemberInvitationCreator
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence
from shenban.product.organizations.invitations.models import AcceptInvitation, CreateMemberInvitation, MemberRole
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member
from shenban.product.recording_uploads.models import AssessmentRecordingRef
from tests.product.family_demo.workspace import BASE, Instance, instance_path, prepare, read_private, write_private

READ_ACTIONS: tuple[ReadAction, ...] = ("plan.read", "progress.read", "report.read")
THERAPIST_ACTIONS: tuple[GrantScope, ...] = (*READ_ACTIONS, "plan.write", "assessment.write")
ACCESS_ROLES = ("guardian", "therapist", "collaborator")
OPTIONAL_PURPOSES = ("recognition_adaptation", "model_improvement", "voice_synthesis")
MANIFEST_NAME = "access.json"
ASSESSMENT_CAPTURE_RUN = "dec04-showcase"


class AccessManifest(ApiModel):
    guardian_id: UUID
    therapist_id: UUID
    collaborator_id: UUID
    child_id: UUID
    organization_id: UUID
    group_id: UUID
    service_consent_id: UUID
    organization_grant_id: UUID
    organization_policy_version: str
    role_expires_at: AwareDatetime
    data_origin: Literal["synthetic"] = "synthetic"

    def user(self, name: str) -> UUID:
        if name == "guardian":
            return self.guardian_id
        if name == "therapist":
            return self.therapist_id
        if name == "collaborator":
            return self.collaborator_id
        raise ValueError("账号角色不属于此演示")


@contextmanager
def temporary_session(access: ProductAccess, credential: str) -> Iterator[ActiveSession]:
    session = access.identities.exchange(credential, access.clock())
    try:
        yield session
    finally:
        access.identities.revoke(session, access.clock())


def add_member(
    access: ProductAccess,
    administrator: ActiveSession,
    organization: UUID,
    resource: UUID,
    role: MemberRole,
    name: str,
    actions: tuple[str, ...],
    expires_at: datetime,
) -> UUID:
    issued = access.identities.provision(name, (Role(role),), access.clock())
    invitation = (
        MemberInvitationCreator(access)
        .create(
            administrator,
            str(organization),
            CreateMemberInvitation(
                invitee_contact=f"local_research:{issued.user_id}",
                name=name,
                role=role,
                resource_ids=(resource,),
                actions=actions,
                expires_at=expires_at,
            ),
            str(uuid4()),
            str(uuid4()),
        )
        .result
    )
    evidence = issue_synthetic_invitation_evidence(
        access.settings, issued.user_id, invitation.invitation_id, clock=access.clock
    )
    token = InvitationKeys(access.settings, data_origin="synthetic").token(invitation.invitation_id)
    with temporary_session(access, issued.credential) as recipient:
        MemberInvitationAcceptor(access).accept(
            recipient,
            invitation.invitation_id,
            AcceptInvitation(token=token, identity_proof_ref=evidence.identity_proof_ref),
            str(uuid4()),
            str(uuid4()),
        )
    return UUID(issued.user_id)


def grant_child(
    instance: Instance, access: ProductAccess, organization: UUID, expires_at: datetime
) -> tuple[UUID, UUID]:
    owner = instance.manifest.owner
    with connect(access.settings) as conn:
        consents = current_consents(conn, str(owner.inviter_id), str(owner.child_id), "synthetic", access.clock())
    if len(consents) != 1 or consents[0].purpose != "service":
        raise ValueError("演示基线只允许已建立的必要服务同意")
    consent_id = UUID(consents[0].consent_id)
    configuration = SaveGrant(
        subject_type="organization",
        scopes=THERAPIST_ACTIONS,
        purposes=("service",),
        consent_id=consent_id,
        expires_at=expires_at,
        status="configured",
        expected_revision=0,
        org_id=organization,
    )
    grants = GrantService(access.settings, access.clock)
    owner_file = instance.directory / "private/owner.credential"
    with temporary_session(access, read_private(owner_file).decode().strip()) as guardian:
        configured = grants.save(
            guardian, str(owner.child_id), str(organization), configuration, str(uuid4()), str(uuid4())
        ).result
        activation = SaveGrant.model_validate(
            {
                **configuration.model_dump(),
                "status": "active",
                "expected_revision": configured.revision,
                "confirm_plan_write": True,
                "confirm_assessment_write": True,
            }
        )
        granted = grants.save(
            guardian, str(owner.child_id), str(organization), activation, str(uuid4()), str(uuid4())
        ).result
    if granted.effective_status != "active" or granted.effective_purposes != ("service",):
        raise ValueError("本次必要服务授权未生效")
    return consent_id, UUID(granted.grant_id)


def seed(instance: Instance) -> AccessManifest:
    access = ProductAccess(instance.settings, utc_now)
    owner = instance.manifest.owner
    policy_expiry = instance.manifest.policy.valid_until
    if policy_expiry is None:
        raise ValueError("须使用有明确截止时间的合成实例")
    expires_at = min(policy_expiry, access.clock() + timedelta(days=2))
    admin = access.identities.provision("合成机构初始化管理员", (Role.ADMIN,), access.clock())
    organization = UUID(
        bootstrap_synthetic_organization(
            access.settings, "合成协同演示机构", admin.user_id, expires_at, uuid4(), clock=access.clock
        ).organization.org_id
    )
    consent_id, grant_id = grant_child(instance, access, organization, expires_at)
    group_id = uuid4()
    groups = OrganizationGroups(access)
    with temporary_session(access, admin.credential) as administrator:
        groups.save(
            administrator,
            str(organization),
            group_id,
            SaveGroup(name="合成演示班", childIds=(owner.child_id,), expectedRevision=0),
            str(uuid4()),
            str(uuid4()),
        )
        installer = add_member(
            access,
            administrator,
            organization,
            organization,
            "admin",
            "合成政策管理员",
            ADMIN_ACTIONS,
            expires_at,
        )
        policy = install_synthetic_member_policy(
            access.settings,
            SyntheticMemberPolicyRequest(
                actor_id=installer,
                org_id=organization,
                operation_id=uuid4(),
                expected_revision=0,
                enabled=True,
                therapist_actions=THERAPIST_ACTIONS,
                collaborator_actions=READ_ACTIONS,
            ),
            clock=access.clock,
        )
        therapist = add_member(
            access, administrator, organization, group_id, "therapist", "合成康复师", THERAPIST_ACTIONS, expires_at
        )
        collaborator = add_member(
            access, administrator, organization, group_id, "collaborator", "合成协同人员", READ_ACTIONS, expires_at
        )
    return AccessManifest(
        guardian_id=owner.inviter_id,
        therapist_id=therapist,
        collaborator_id=collaborator,
        child_id=owner.child_id,
        organization_id=organization,
        group_id=group_id,
        service_consent_id=consent_id,
        organization_grant_id=grant_id,
        organization_policy_version=policy.installation.policy_version,
        role_expires_at=expires_at,
    )


def prepare_access(name: str, port: int) -> Path:
    target = instance_path(name)
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.mkdir(mode=0o700)
    staging = None
    try:
        family_port = 18766 if port != 18766 else 18767
        staging = prepare(f"access-{uuid4().hex[:16]}", port, family_port)
        manifest = seed(staging)
        write_private(staging.directory / MANIFEST_NAME, manifest.model_dump_json(by_alias=True, indent=2))
        for role in ("owner", "recipient"):
            (staging.directory / "private" / f"{role}.credential").unlink()
        staging.directory.rename(target)
    except BaseException:
        if staging is not None and staging.directory.exists():
            shutil.rmtree(staging.directory)
        with suppress(OSError):
            target.rmdir()
        raise
    return target / MANIFEST_NAME


def load_access(name: str) -> tuple[Instance, AccessManifest]:
    instance = Instance.load(name)
    database = instance.settings.database_path
    status = database.stat()
    if not S_ISREG(status.st_mode) or status.st_nlink != 1 or status.st_uid != os.getuid() or status.st_mode & 0o077:
        raise ValueError("数据库须为当前用户独占的本机演示库文件")
    manifest = AccessManifest.model_validate_json(read_private(instance.directory / MANIFEST_NAME), strict=True)
    if (
        manifest.guardian_id != instance.manifest.owner.inviter_id
        or manifest.child_id != instance.manifest.owner.child_id
        or len({manifest.guardian_id, manifest.therapist_id, manifest.collaborator_id}) != 3
    ):
        raise ValueError("授权清单与合成实例不一致")
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as connection:
        child = connection.execute(
            "SELECT data_origin FROM product_children WHERE child_id=?", (str(manifest.child_id),)
        ).fetchone()
        real = connection.execute("SELECT 1 FROM product_children WHERE data_origin<>'synthetic' LIMIT 1").fetchone()
        if child != ("synthetic",) or real is not None:
            raise ValueError("此演示只能读取虚构儿童独立实例")
    return instance, manifest


def issue_access_credential(instance: Instance, manifest: AccessManifest, role: str) -> Path:
    access = ProductAccess(instance.settings, utc_now)
    actor = str(manifest.user(role))
    now = access.clock()
    with connect(access.settings) as connection:
        identity = access.identities.identity(connection, actor, now=now)
        if identity.identity_provider != "local_research" or Role(role) not in identity.roles:
            raise ValueError("账号与合成演示角色不匹配")
        if role != "guardian":
            org, group = str(manifest.organization_id), str(manifest.group_id)
            member = next((item for item in identity.memberships if item.org_id == org), None)
            if member is None or member.role != Role(role) or member.resources != (group,) or member.status != "active":
                raise ValueError("当前账号已没有该演示班组的成员资格")
            require_activation(connection, read_member(connection, org, member.membership_id, now), now)
    issued = access.identities.issue(actor, now)
    path = instance.directory / "private" / f"{role}.credential"
    write_private(path, issued.credential)
    return path


def prepare_demo_assessment(instance: Instance, manifest: AccessManifest, hours: int) -> None:
    access = ProductAccess(instance.settings, utc_now)
    credential = access.identities.issue(str(manifest.therapist_id), access.clock())
    with temporary_session(access, credential.credential) as session:
        reference = open_demo_assessment(access, session, manifest.organization_id, manifest.child_id)
    print(f"已开始合成观察任务 {reference.assessment_id}，当前题目 {reference.question_id}。")
    permit, expires = issue_assessment_capture_approval(
        instance.settings,
        therapist_id=manifest.therapist_id,
        guardian_id=manifest.guardian_id,
        child_id=manifest.child_id,
        group_id=manifest.group_id,
        reference=reference,
        hours=hours,
    )
    print(f"录音许可 {permit}，有效和保留截止 {expires.isoformat()}。")


def main() -> int:
    parser = argparse.ArgumentParser(description="准备专用合成账号、机构班组与可撤回授权")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("prepare-access")
    setup.add_argument("--run", required=True)
    setup.add_argument("--synthetic-only", action="store_true", required=True)
    setup.add_argument("--port", type=int, default=18785)
    credential = commands.add_parser("access-credential")
    credential.add_argument("--run", required=True)
    credential.add_argument("role", choices=ACCESS_ROLES)
    evidence = commands.add_parser("purpose-evidence")
    evidence.add_argument("--run", required=True)
    evidence.add_argument("purpose", choices=OPTIONAL_PURPOSES)
    evidence.add_argument("--include-speaker-consent", action="store_true")
    capture = commands.add_parser("approve-capture")
    capture.add_argument("--run", required=True)
    capture.add_argument("--synthetic-only", action="store_true", required=True)
    capture.add_argument("--purpose", choices=CAPTURE_PURPOSES, required=True)
    capture.add_argument("--hours", type=int, choices=range(1, MAX_HOURS + 1), default=MAX_HOURS)
    capture.add_argument("--assessment-id", type=UUID, help="康复师主动录音的进行中评估标识")
    capture.add_argument("--question-id", type=UUID, help="该评估的当前题目标识")
    demo_assessment = commands.add_parser("prepare-assessment-recording")
    demo_assessment.add_argument("--run", choices=(ASSESSMENT_CAPTURE_RUN,), required=True)
    demo_assessment.add_argument("--synthetic-only", action="store_true", required=True)
    demo_assessment.add_argument("--hours", type=int, choices=range(1, MAX_HOURS + 1), default=MAX_HOURS)
    start = commands.add_parser("start-access")
    start.add_argument("--run", required=True)
    start.add_argument("--device-config", type=Path)
    start.add_argument("--scanner-socket", type=Path)
    start.add_argument("--https-origin")
    args = parser.parse_args()
    if args.command == "approve-capture":
        if (args.assessment_id is None) != (args.question_id is None):
            capture.error("评估标识和当前题目标识须同时提供")
        if args.assessment_id is not None and (args.run != ASSESSMENT_CAPTURE_RUN or args.purpose != "service"):
            capture.error(f"康复师主动录音仅支持 {ASSESSMENT_CAPTURE_RUN} 的必要服务用途")
    try:
        if args.command == "prepare-access":
            path = prepare_access(args.run, args.port)
            print(f"合成演示授权已备妥。私有清单 {path}")
            return 0
        instance, manifest = load_access(args.run)
        if args.command == "access-credential":
            path = issue_access_credential(instance, manifest, args.role)
            print(f"一次性凭证私有文件 {path}")
        elif args.command == "approve-capture":
            if args.assessment_id is None:
                permit_id, until = issue_capture_approval(
                    instance.settings, manifest.guardian_id, manifest.child_id, args.purpose, args.hours
                )
            else:
                permit_id, until = issue_assessment_capture_approval(
                    instance.settings,
                    therapist_id=manifest.therapist_id,
                    guardian_id=manifest.guardian_id,
                    child_id=manifest.child_id,
                    group_id=manifest.group_id,
                    reference=AssessmentRecordingRef(
                        org_id=manifest.organization_id,
                        assessment_id=args.assessment_id,
                        question_id=args.question_id,
                    ),
                    hours=args.hours,
                )
            print(f"合成录音许可 {permit_id}，用途 {args.purpose}，有效和保留截止 {until.isoformat()}。")
        elif args.command == "prepare-assessment-recording":
            prepare_demo_assessment(instance, manifest, args.hours)
        elif args.command == "start-access":
            from access_server import start_access

            start_access(
                instance, args.device_config, scanner_socket=args.scanner_socket, https_origin=args.https_origin
            )
        else:
            if args.include_speaker_consent and args.purpose != "voice_synthesis":
                raise ValueError("本人同意选项仅适用于个人声线演示用途")
            output = instance.directory / "private" / f"purpose-{args.purpose}-{uuid4()}.json"
            flags = [
                "--synthetic-only",
                "--user-id",
                str(manifest.guardian_id),
                "--child-id",
                str(manifest.child_id),
                "--purpose",
                args.purpose,
                "--output",
                str(output),
            ]
            if args.include_speaker_consent:
                flags.append("--include-speaker-consent")
            return issue_consent_evidence(flags, settings=instance.settings)
        return 0
    except ProductError as error:
        print(f"演示操作未完成，{error.code}。{error.message}")
        return 1
    except (ValueError, OSError, RuntimeError, sqlite3.Error, subprocess.SubprocessError):
        print("演示操作未完成，请核对实例、有效期、私有文件权限、本机端口或扫描套接字。")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
