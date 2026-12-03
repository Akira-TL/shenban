import argparse
import fcntl
import os
import sqlite3
import sys
from pathlib import Path
from stat import S_ISREG
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from access import MANIFEST_NAME, load_access, temporary_session

from shenban.product.access import ProductAccess
from shenban.product.children.models import (
    ChildProfile,
    ChildView,
    ConsentPurpose,
    CreateChildRequest,
    PrepareConsentRequest,
    profile_digest,
)
from shenban.product.children.onboarding.fixtures import issue_synthetic_permission
from shenban.product.children.onboarding.service import Preparation, RegistrationService
from shenban.product.consents.current import effective_consents
from shenban.product.database import connect
from shenban.product.demo_content.publish import demo_database
from shenban.product.errors import ApiModel, ProductError
from shenban.product.grants.ownership import require_owner
from shenban.product.identity.models import ActiveSession
from shenban.product.recovery.ledger import RecoveryError

RUN = "dec04-showcase"
PROFILE = ChildProfile(nickname="合成小禾", age_years=7)
OPTIONAL_PURPOSES: tuple[ConsentPurpose, ...] = ("model_improvement", "recognition_adaptation", "voice_synthesis")


class RegistrationResult(ApiModel):
    first_child_id: str
    child_id: str
    nickname: str
    operation_id: UUID
    service_consent_id: str
    active_purposes: tuple[ConsentPurpose, ...]


def operation_for(
    registration: RegistrationService, guardian: str, first_child: str
) -> tuple[UUID, Preparation | None]:
    scope = f"urn:shenban:synthetic-demo:{RUN}:second-child:v1:{guardian}:{first_child}"
    operation = uuid5(NAMESPACE_URL, scope)
    while (previous := registration.preparation(guardian, str(operation))) is not None:
        if (
            previous.operation_id != str(operation)
            or previous.data_origin != "synthetic"
            or previous.profile_digest != profile_digest(PROFILE)
            or previous.model_improvement
            or (previous.child_id is None) != (previous.completion_hash is None)
        ):
            raise ValueError("已有第二儿童登记材料与本次合成资料不一致。")
        if previous.child_id is not None or previous.expires_at > registration.clock():
            return operation, previous
        operation = uuid5(operation, "expired-before-creation")
    return operation, None


def verify_primary_child(registration: RegistrationService, session: ActiveSession, child_id: str) -> None:
    with connect(registration.settings) as connection:
        owner = require_owner(
            connection, registration.settings, registration.identities, session, child_id, registration.clock()
        )
    if owner.data_origin != "synthetic":
        raise ValueError("登记入口只接受现有合成儿童的主监护人。")


def register_second(
    registration: RegistrationService, session: ActiveSession, first_child_id: str
) -> RegistrationResult:
    guardian = session.identity.user_id
    verify_primary_child(registration, session, first_child_id)
    first = registration.children.get(guardian, first_child_id)
    operation, previous = operation_for(registration, guardian, first.child_id)
    if previous is None or previous.child_id is None:
        with connect(registration.settings) as connection:
            another = connection.execute(
                "SELECT 1 FROM product_children WHERE owner_family_id=? AND child_id<>? LIMIT 1",
                (first.owner_family_id, first.child_id),
            ).fetchone()
        if another is not None:
            raise ValueError("该家庭已有其他儿童记录，请先核对现有档案与登记回执。")

    key = str(operation)
    if previous is None:
        permit = issue_synthetic_permission(registration.settings, guardian, PROFILE, clock=registration.clock)
        preparation = registration.prepare(
            session,
            PrepareConsentRequest(
                operation_id=operation,
                profile=PROFILE,
                verification_ref=permit.verification_ref,
                policy_version=permit.policy_version,
                service=True,
                model_improvement=False,
            ),
            key,
        )
        consent_id, verification_ref = preparation.consent_id, permit.verification_ref
    else:
        consent_id, verification_ref = previous.consent_id, previous.verification_ref

    child = registration.create(
        session,
        CreateChildRequest(
            nickname=PROFILE.nickname,
            age_years=PROFILE.age_years,
            verification_ref=verification_ref,
            consent_id=consent_id,
        ),
        key,
        str(uuid4()),
    )
    return read_result(registration, session, first, child, operation)


def read_result(
    registration: RegistrationService, session: ActiveSession, first: ChildView, child: ChildView, operation: UUID
) -> RegistrationResult:
    if child.child_id == first.child_id or child.owner_family_id != first.owner_family_id:
        raise ValueError("登记回执中的儿童或家庭与当前合成实例不一致。")
    verify_primary_child(registration, session, child.child_id)
    guardian, now = session.identity.user_id, registration.clock()
    with connect(registration.settings) as connection:
        connection.execute("BEGIN")
        service = effective_consents(connection, guardian, "service", now, child_id=child.child_id)
        optional = any(
            effective_consents(connection, guardian, purpose, now, child_id=child.child_id)
            for purpose in OPTIONAL_PURPOSES
        )
    if len(service) != 1 or optional:
        raise ValueError("第二儿童当前的用途同意已变化，请在家庭与授权页面核对。")
    return RegistrationResult(
        first_child_id=first.child_id,
        child_id=child.child_id,
        nickname=child.nickname,
        operation_id=operation,
        service_consent_id=service[0].consent_id,
        active_purposes=("service",),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="为 dec04-showcase 登记第二个虚构儿童")
    parser.add_argument("--synthetic-only", action="store_true", required=True)
    parser.add_argument("--run", choices=(RUN,), required=True)
    args = parser.parse_args()
    try:
        root = Path(__file__).resolve().parents[3]
        directory = root / "outputs/family-demo" / RUN
        if directory.resolve(strict=True) != directory:
            raise ValueError("登记须使用项目内已有的私有演示实例目录。")
        path = directory / MANIFEST_NAME
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        with os.fdopen(os.open(path, flags), "rb") as guard:
            info = os.fstat(guard.fileno())
            if not S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError("登记须使用当前用户独占的私有授权清单。")
            fcntl.flock(guard, fcntl.LOCK_EX)
            instance, manifest = load_access(args.run)
            demo_database(root, instance.settings.database_path)
            access = ProductAccess(instance.settings)
            registration = RegistrationService(instance.settings, access.clock)
            credential = access.identities.issue(str(manifest.guardian_id), access.clock())
            with temporary_session(access, credential.credential) as session:
                result = register_second(registration, session, str(manifest.child_id))
        print(result.model_dump_json(by_alias=True, indent=2))
        return 0
    except ProductError as error:
        print(f"{error.code} {error.message}", file=sys.stderr)
    except (ValueError, RecoveryError) as error:
        print(str(error), file=sys.stderr)
    except (OSError, sqlite3.Error):
        print("无法读取或登记第二儿童，请核对私有演示实例。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
