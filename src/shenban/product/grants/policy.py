import sqlite3
from datetime import timedelta
from uuid import UUID

from shenban.product.database import Clock, ProductSettings
from shenban.product.errors import ProductError
from shenban.product.gateway import GatewayTransport
from shenban.product.grants.models import (
    GrantPolicy,
    GrantPolicyQuery,
    GrantRoleRule,
    GrantScope,
    SubjectType,
    VerifiedGrantPolicy,
)
from shenban.product.grants.ownership import GrantOwner
from shenban.product.grants.recipients import recipient
from shenban.product.identity.models import Role
from shenban.product.identity.store import IdentityStore

SCOPES: tuple[GrantScope, ...] = (
    "report.read",
    "plan.read",
    "plan.write",
    "progress.read",
    "audio.read",
    "assessment.write",
)
READ_SCOPES: tuple[GrantScope, ...] = ("report.read", "plan.read", "progress.read")


def restrict_assessment_scope(policy: GrantPolicy) -> GrantPolicy:
    therapist_allowed = "assessment.write" in policy.scopes and any(
        rule.role == Role.THERAPIST and "assessment.write" in rule.scopes for rule in policy.roles
    )
    scopes = tuple(scope for scope in policy.scopes if scope != "assessment.write" or therapist_allowed)
    roles = tuple(
        rule
        if therapist_allowed and rule.role == Role.THERAPIST
        else GrantRoleRule(role=rule.role, scopes=tuple(scope for scope in rule.scopes if scope != "assessment.write"))
        for rule in policy.roles
    )
    return policy.model_copy(update={"scopes": scopes, "roles": roles})


class GrantAuthority:
    def __init__(self, settings: ProductSettings, clock: Clock) -> None:
        self.settings, self.clock = settings, clock
        self.identities = IdentityStore(settings)

    @staticmethod
    def unavailable() -> ProductError:
        return ProductError(503, "SERVICE_UNAVAILABLE", "逐对象授权政策暂不可核验，请联系服务负责人", retryable=True)

    @staticmethod
    def denied() -> ProductError:
        return ProductError(403, "GRANT_DENIED", "当前对象、范围或用途不在获准的协同范围内")

    def context(
        self,
        connection: sqlite3.Connection,
        owner: GrantOwner,
        subject_type: SubjectType,
        subject_id: str,
        org_id: str | None,
    ) -> GrantPolicy:
        now = self.clock()
        query = GrantPolicyQuery(
            identity_provider=owner.identity.identity_provider,
            identity_subject=owner.identity.identity_subject,
            child_id=UUID(owner.child_id),
            relationship_id=UUID(owner.relationship_id),
            relationship_revision=owner.relationship_revision,
            subject_type=subject_type,
            subject_id=UUID(subject_id),
            org_id=UUID(org_id) if org_id is not None else None,
        )
        synthetic = (
            owner.data_origin == "synthetic"
            and self.settings.allow_synthetic_data
            and owner.identity.identity_provider == "local_research"
        )
        if synthetic:
            subject = recipient(
                connection, self.settings, self.identities, subject_type, subject_id, org_id, "synthetic", now
            )
            policy = GrantPolicy(
                available=True,
                subject=subject,
                data_origin="synthetic",
                policy_version="synthetic-child-grant-policy-20261201-v1",
                valid_until=now + timedelta(minutes=10),
                scopes=SCOPES,
                purposes=("service", "recognition_adaptation", "voice_synthesis", "model_improvement"),
                roles=(
                    GrantRoleRule(role=Role.THERAPIST, scopes=SCOPES),
                    GrantRoleRule(role=Role.TEACHER, scopes=READ_SCOPES),
                    GrantRoleRule(role=Role.COLLABORATOR, scopes=READ_SCOPES),
                ),
            )
        else:
            if owner.data_origin != "real" or owner.identity.identity_provider == "local_research":
                raise self.unavailable()
            verified = GatewayTransport(
                self.settings.guardian_gateway_url,
                self.settings.guardian_gateway_token,
                failure=self.unavailable,
                denied=self.denied,
            ).post("grants/context", query, VerifiedGrantPolicy, verify=True)
            if verified.binding != query:
                raise self.denied()
            policy = restrict_assessment_scope(verified.policy)
            subject = recipient(
                connection, self.settings, self.identities, subject_type, subject_id, org_id, "real", now
            )
            if policy.provisional or not policy.approval_ref or policy.approved_at is None or policy.approved_at > now:
                raise self.unavailable()
        if (
            not policy.available
            or not policy.policy_version
            or not policy.policy_version.strip()
            or policy.data_origin != owner.data_origin
            or policy.subject != subject
            or policy.valid_until is None
            or policy.valid_until <= self.clock()
            or not policy.scopes
            or "service" not in policy.purposes
            or len({item.role for item in policy.roles}) != len(policy.roles)
        ):
            raise self.unavailable()
        current = recipient(
            connection,
            self.settings,
            self.identities,
            subject_type,
            subject_id,
            subject.org_id,
            owner.data_origin,
            self.clock(),
        )
        if current != subject:
            raise self.denied()
        return policy

    def allow(self, policy: GrantPolicy, scopes: tuple[GrantScope, ...], purposes: tuple[str, ...]) -> None:
        allowed = set(policy.scopes)
        if policy.subject.role is not None:
            rule = next((item for item in policy.roles if item.role == policy.subject.role), None)
            allowed &= set(rule.scopes) if rule is not None else set()
        if not set(scopes) <= allowed or not set(purposes) <= set(policy.purposes):
            raise self.denied()
