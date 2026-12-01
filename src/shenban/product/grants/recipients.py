import sqlite3
from datetime import datetime

from shenban.product.database import ProductSettings
from shenban.product.errors import FieldError, ProductError
from shenban.product.grants.models import DataOrigin, GrantSubject, SubjectType
from shenban.product.identity.store import IdentityStore
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member


def recipient(
    connection: sqlite3.Connection,
    settings: ProductSettings,
    identities: IdentityStore,
    subject_type: SubjectType,
    subject_id: str,
    org_id: str | None,
    origin: DataOrigin,
    now: datetime,
) -> GrantSubject:
    if subject_type == "organization":
        if org_id is not None and org_id != subject_id:
            raise ProductError(422, "VALIDATION_FAILED", "机构对象与所选机构必须一致")
        selected_org = subject_id
        identity = None
        member = None
    else:
        try:
            identity = identities.identity(connection, subject_id, now=now)
        except ProductError as error:
            if error.status != 401:
                raise
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前可接收授权的协同对象") from None
        candidates = tuple(
            item
            for item in identity.memberships
            if item.status == "active" and (org_id is None or item.org_id == org_id)
        )
        if not candidates:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前可接收授权的协同对象")
        if len(candidates) != 1:
            raise ProductError(
                422,
                "VALIDATION_FAILED",
                "请明确这位协同人员所属的机构",
                (FieldError(field="orgId", code="REQUIRED", message="请选择本次协同的唯一机构"),),
            )
        member = candidates[0]
        require_activation(connection, read_member(connection, member.org_id, member.membership_id, now), now)
        selected_org = member.org_id
    row = connection.execute(
        "SELECT name, status, data_origin FROM product_organizations WHERE org_id = ?", (selected_org,)
    ).fetchone()
    if row is None or row[1] != "active" or row[2] != origin:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有与当前资料来源一致的有效协同对象")
    if origin == "synthetic" and (
        not settings.allow_synthetic_data or (identity is not None and identity.identity_provider != "local_research")
    ):
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前可接收授权的协同对象")
    return GrantSubject(
        subject_type=subject_type,
        subject_id=subject_id,
        display_name=identity.display_name if identity is not None else str(row[0]),
        org_id=selected_org,
        organization_name=str(row[0]),
        role=member.role if member is not None else None,
        membership_id=member.membership_id if member is not None else None,
        membership_revision=member.revision if member is not None else None,
    )
