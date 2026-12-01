import os
import re
import secrets
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field

from shenban.product.children.models import ChildProfile, CreateChildRequest, PrepareConsentRequest
from shenban.product.children.onboarding.fixtures import issue_synthetic_permission
from shenban.product.children.onboarding.service import RegistrationService
from shenban.product.database import ProductSettings, connect, utc_now
from shenban.product.errors import ApiModel
from shenban.product.families.invitations.models import FamilyInvitationPolicy, FamilyOwnerBinding, FamilyRoleRule
from shenban.product.families.invitations.ownership import require_family_owner
from shenban.product.families.invitations.schema import initialize as initialize_invitations
from shenban.product.identity import issue_credential, provision_identity
from shenban.product.identity.models import Role

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "outputs/family-demo"
HOST = "127.0.0.1"
RECIPIENT_NAME = "合成共同监护人"
REVOCATION_REASON = "合成流程撤回"
PROOFS = """
CREATE TABLE demo_family_proofs (
    invitation_id TEXT PRIMARY KEY REFERENCES product_family_invitations(invitation_id),
    binding_json TEXT NOT NULL,
    proof_digest TEXT NOT NULL UNIQUE,
    verification_ref TEXT NOT NULL UNIQUE,
    issued_at REAL NOT NULL,
    valid_until REAL NOT NULL
)
"""


class Manifest(ApiModel):
    owner: FamilyOwnerBinding
    recipient_id: UUID
    policy: FamilyInvitationPolicy
    http_port: int
    gateway_port: int
    data_origin: Literal["synthetic"] = "synthetic"

    @property
    def contact(self) -> str:
        return f"local_research:{self.recipient_id}"


class Keys(ApiModel):
    gateway: Annotated[str, Field(repr=False)]
    invitations: Annotated[str, Field(repr=False)]


class LocalSettings(ProductSettings):
    @property
    def cookie_name(self) -> str:
        return f"shenban_family_demo_{self.database_path.parent.name}"


def instance_path(name: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,24}", name):
        raise ValueError("实例名只允许小写字母、数字和连字符，最多25位")
    path = BASE / name
    if path.resolve() != path or (path / "private").resolve() != path / "private":
        raise ValueError("演示目录必须在项目输出路径内")
    return path


def write_private(path: Path, value: str) -> None:
    descriptor, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(value + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def read_private(path: Path) -> bytes:
    if path.resolve() != path or not path.is_file() or path.stat().st_mode & 0o077:
        raise ValueError("私有文件路径或权限不符合本机实例约束")
    return path.read_bytes()


def settings_for(directory: Path, keys: Keys, gateway_port: int) -> LocalSettings:
    return LocalSettings(
        database_path=directory / "product.sqlite3",
        secure_cookie=False,
        allow_synthetic_data=True,
        guardian_gateway_url=f"https://{HOST}:{gateway_port}",
        guardian_gateway_token=keys.gateway,
        invitation_signing_key=keys.invitations,
    )


@dataclass(frozen=True)
class Instance:
    directory: Path
    manifest: Manifest
    settings: LocalSettings

    @classmethod
    def load(cls, name: str) -> "Instance":
        directory = instance_path(name)
        manifest = Manifest.model_validate_json(read_private(directory / "manifest.json"), strict=True)
        keys = Keys.model_validate_json(read_private(directory / "private/keys.json"), strict=True)
        settings = settings_for(directory, keys, manifest.gateway_port)
        validate_ports(manifest.http_port, manifest.gateway_port)
        if (
            not settings.database_path.is_file()
            or settings.database_path.resolve() != settings.database_path
            or directory.stat().st_mode & 0o077
            or manifest.owner.data_origin != "synthetic"
            or manifest.owner.identity_provider != "local_research"
            or manifest.owner.identity_subject != str(manifest.owner.inviter_id)
            or manifest.recipient_id == manifest.owner.inviter_id
            or manifest.policy != local_policy(manifest.policy.valid_until)
        ):
            raise ValueError("实例未绑定本机合成资料")
        return cls(directory, manifest, settings)

    def credential(self, role: Literal["owner", "recipient"]) -> Path:
        user = self.manifest.owner.inviter_id if role == "owner" else self.manifest.recipient_id
        issued = issue_credential(self.settings, str(user))
        path = self.directory / "private" / f"{role}.credential"
        write_private(path, issued.credential)
        return path


def validate_ports(http: int, gateway: int) -> None:
    if http == gateway or any(value == 8765 or not 1024 <= value <= 65535 for value in (http, gateway)):
        raise ValueError("须选择两个不同的独立本机端口")


def local_policy(until: datetime | None) -> FamilyInvitationPolicy:
    if until is None:
        raise ValueError("合成政策须有确定的截止时间")
    return FamilyInvitationPolicy(
        available=True,
        data_origin="synthetic",
        policy_version="synthetic-family-demo-v1",
        provisional=True,
        valid_until=until,
        rules=(FamilyRoleRule(role="co_guardian", actions=("child.read",), maximum_duration_seconds=7 * 86400),),
    )


def seed_owner(settings: LocalSettings) -> FamilyOwnerBinding:
    registration = RegistrationService(settings)
    issued = provision_identity(settings, "合成主监护人", (Role.GUARDIAN,))
    session = registration.identities.exchange(issued.credential, utc_now())
    profile = ChildProfile(nickname="合成小星", age_years=6)
    try:
        permit = issue_synthetic_permission(settings, issued.user_id, profile)
        body = PrepareConsentRequest(
            operation_id=uuid4(),
            profile=profile,
            verification_ref=permit.verification_ref,
            policy_version=permit.policy_version,
            service=True,
            model_improvement=False,
        )
        key = str(body.operation_id)
        prepared = registration.prepare(session, body, key)
        child = registration.create(
            session,
            CreateChildRequest(
                nickname=profile.nickname,
                age_years=profile.age_years,
                verification_ref=permit.verification_ref,
                consent_id=prepared.consent_id,
            ),
            key,
            str(uuid4()),
        )
        with connect(settings) as connection:
            return require_family_owner(
                connection, settings, registration.identities, session, child.child_id, utc_now()
            ).binding
    finally:
        registration.identities.revoke(session, utc_now())


def prepare(name: str, http_port: int, gateway_port: int) -> Instance:
    target = instance_path(name)
    validate_ports(http_port, gateway_port)
    if target.exists():
        raise FileExistsError("实例已存在")
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BASE, prefix=".prepare-") as temp:
        directory = Path(temp)
        private = directory / "private"
        private.mkdir(mode=0o700)
        keys = Keys(gateway=secrets.token_urlsafe(32), invitations=secrets.token_hex(32))
        settings = settings_for(directory, keys, gateway_port)
        owner = seed_owner(settings)
        recipient = provision_identity(settings, RECIPIENT_NAME, (Role.GUARDIAN,))
        manifest = Manifest(
            owner=owner,
            recipient_id=UUID(recipient.user_id),
            http_port=http_port,
            gateway_port=gateway_port,
            policy=local_policy(utc_now() + timedelta(days=30)),
        )
        initialize_invitations(settings)
        with connect(settings) as connection:
            connection.execute(PROOFS)
        write_private(directory / "manifest.json", manifest.model_dump_json(by_alias=True, indent=2))
        write_private(private / "keys.json", keys.model_dump_json())
        write_private(private / "recipient.credential", recipient.credential)
        Instance(directory, manifest, settings).credential("owner")
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-noenc",
                "-days",
                "30",
                "-subj",
                "/CN=synthetic-family-demo",
                "-addext",
                f"subjectAltName=IP:{HOST}",
                "-addext",
                "basicConstraints=critical,CA:FALSE",
                "-addext",
                "extendedKeyUsage=serverAuth",
                "-keyout",
                str(private / "gateway.key"),
                "-out",
                str(private / "gateway.crt"),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        directory.rename(target)
    return Instance.load(name)
