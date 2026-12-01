import sqlite3
from datetime import UTC, datetime

from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.identity.store import secret_digest
from shenban.product.organizations.fixtures.models import (
    SyntheticMemberPolicyRequest,
    SyntheticPolicyInstallation,
    SyntheticPolicySnapshot,
    fixture_policy,
)
from shenban.product.organizations.fixtures.schema import SCHEMA
from shenban.product.organizations.invitations.models import MemberPolicy


def initialize_fixture_schema(settings: ProductSettings) -> None:
    with connect(settings) as connection:
        connection.executescript(SCHEMA)


def unavailable() -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", "合成机构政策历史暂时无法核对，请联系维护人员")


def snapshot_from_row(row: sqlite3.Row) -> SyntheticPolicySnapshot:
    try:
        request = SyntheticMemberPolicyRequest.model_validate_json(row["request_json"])
        policy = MemberPolicy.model_validate_json(row["policy_json"])
        installation = SyntheticPolicyInstallation(
            actor_id=row["actor_id"],
            org_id=row["org_id"],
            operation_id=row["operation_id"],
            revision=row["revision"],
            policy_version=row["policy_version"],
            installed_at=datetime.fromtimestamp(row["created_at"], UTC),
        )
        if (
            request.actor_id != installation.actor_id
            or request.org_id != installation.org_id
            or request.operation_id != installation.operation_id
            or request.expected_revision + 1 != installation.revision
            or policy != fixture_policy(request)
            or policy.policy_version != installation.policy_version
            or row["organization_origin"] != "synthetic"
            or secret_digest(request.model_dump_json(by_alias=True)) != row["request_digest"]
        ):
            raise unavailable()
        return SyntheticPolicySnapshot(installation=installation, request=request, policy=policy)
    except (ValueError, TypeError, OverflowError, OSError):
        raise unavailable() from None


def history_snapshot(connection: sqlite3.Connection, org_id: str, revision: int) -> SyntheticPolicySnapshot | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT h.*, o.data_origin AS organization_origin FROM product_synthetic_member_policy_history h "
        "JOIN product_organizations o ON o.org_id = h.org_id WHERE h.org_id = ? AND h.revision = ?",
        (org_id, revision),
    ).fetchone()
    return snapshot_from_row(row) if row is not None else None


def current_snapshot(connection: sqlite3.Connection, org_id: str) -> SyntheticPolicySnapshot | None:
    row = connection.execute(
        "SELECT c.revision, (SELECT MAX(h.revision) FROM product_synthetic_member_policy_history h "
        "WHERE h.org_id = c.org_id) FROM product_synthetic_member_policy_current c WHERE c.org_id = ?",
        (org_id,),
    ).fetchone()
    if row is None:
        exists = connection.execute(
            "SELECT 1 FROM product_synthetic_member_policy_history WHERE org_id = ? LIMIT 1", (org_id,)
        ).fetchone()
        if exists is not None:
            raise unavailable()
        return None
    if row[0] != row[1]:
        raise unavailable()
    snapshot = history_snapshot(connection, org_id, int(row[0]))
    if snapshot is None:
        raise unavailable()
    return snapshot


def operation_snapshot(connection: sqlite3.Connection, operation_id: str) -> SyntheticPolicySnapshot | None:
    row = connection.execute(
        "SELECT org_id, revision FROM product_synthetic_member_policy_history WHERE operation_id = ?", (operation_id,)
    ).fetchone()
    return history_snapshot(connection, str(row[0]), int(row[1])) if row is not None else None


def current_fixture_policy(settings: ProductSettings, org_id: str) -> MemberPolicy | None:
    try:
        with connect(settings) as connection:
            connection.execute("BEGIN")
            snapshot = current_snapshot(connection, org_id)
            return snapshot.policy if snapshot is not None else None
    except sqlite3.Error:
        raise unavailable() from None
