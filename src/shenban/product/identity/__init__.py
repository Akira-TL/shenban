from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.identity.models import IssuedCredential, Role
from shenban.product.identity.store import IdentityStore


def provision_identity(
    settings: ProductSettings,
    display_name: str,
    roles: tuple[Role, ...],
    *,
    clock: Clock = utc_now,
) -> IssuedCredential:
    return IdentityStore(settings).provision(display_name, roles, clock())


def issue_credential(settings: ProductSettings, user_id: str, *, clock: Clock = utc_now) -> IssuedCredential:
    return IdentityStore(settings).issue(user_id, clock())
