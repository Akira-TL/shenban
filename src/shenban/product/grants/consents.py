import sqlite3
from datetime import datetime

from shenban.product.children.models import ConsentPurpose
from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin, GrantConfiguration, PurposeConsent


def current_consents(
    connection: sqlite3.Connection,
    guardian_id: str,
    child_id: str,
    origin: DataOrigin,
    now: datetime,
) -> tuple[PurposeConsent, ...]:
    rows = connection.execute(
        "SELECT p.purpose, p.consent_id, p.policy_version FROM product_consent_current selected "
        "JOIN product_consents p ON p.consent_id = selected.consent_id AND p.child_id = selected.child_id "
        "AND p.guardian_id = selected.guardian_id AND p.purpose = selected.purpose "
        "WHERE selected.guardian_id = ? AND selected.child_id = ? AND p.data_origin = ? "
        "AND p.granted_at <= ? AND p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at > ?)",
        (guardian_id, child_id, origin, now.timestamp(), now.timestamp()),
    ).fetchall()
    return tuple(PurposeConsent(purpose=row[0], consent_id=row[1], policy_version=row[2]) for row in rows)


def bind_consents(
    available: tuple[PurposeConsent, ...],
    purposes: tuple[ConsentPurpose, ...],
    service_id: str,
) -> tuple[PurposeConsent, ...]:
    selected = tuple(item for item in available if item.purpose in purposes)
    service = next((item for item in selected if item.purpose == "service"), None)
    if service is None or service.consent_id != service_id:
        raise ProductError(403, "GRANT_DENIED", "这位儿童的基础服务同意已变更或失效，请重新确认")
    if {item.purpose for item in selected} != set(purposes):
        raise ProductError(403, "GRANT_DENIED", "所选用途尚未取得这位儿童的独立有效同意")
    return tuple(sorted(selected, key=lambda item: item.purpose))


def effective_purposes(
    configuration: GrantConfiguration | None,
    current: tuple[PurposeConsent, ...],
) -> tuple[ConsentPurpose, ...]:
    if configuration is None:
        return ()
    valid = tuple(item.purpose for item in configuration.purpose_consents if item in current)
    return valid if "service" in valid else ()
