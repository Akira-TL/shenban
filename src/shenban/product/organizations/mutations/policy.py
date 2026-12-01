import sqlite3
from datetime import datetime

from shenban.product.errors import FieldError, ProductError
from shenban.product.organizations.invitations.models import StoredInvitationEvidence
from shenban.product.organizations.models import BootstrapResult
from shenban.product.organizations.mutations.models import MemberPermissions, MemberRecord, MutationPlan, PatchMember


def require_activation(connection: sqlite3.Connection, target: MemberRecord, now: datetime) -> None:
    activated = target.activated_at
    if (
        target.user_status != "active"
        or target.organization_status != "active"
        or target.stored_status not in ("active", "suspended")
        or target.view.expires_at <= now
        or activated is None
        or activated > now
        or not target.activation_ref
        or not target.activation_ref.strip()
    ):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "成员须已验证接受且资格仍有效，不能通过修改绕过验证")
    member = target.view
    valid = False
    if target.activation_kind == "initial_admin":
        row = connection.execute(
            "SELECT result_json FROM product_organization_bootstraps WHERE actor_id = ? AND operation_id = ?",
            (member.user_id, target.activation_ref),
        ).fetchone()
        if row is not None:
            original = BootstrapResult.model_validate_json(row[0])
            valid = (
                original.organization.org_id == member.org_id
                and original.organization.data_origin == target.data_origin
                and original.membership.membership_id == member.membership_id
                and original.membership.user_id == member.user_id
                and original.membership.org_id == member.org_id
            )
    elif target.activation_kind == "accepted_invitation":
        row = connection.execute(
            "SELECT i.accepted_at, e.evidence_json, e.proof_digest, i.policy_version, i.policy_digest, "
            "i.invitee_identity_hash, i.recipient_ref FROM product_member_invitations i "
            "JOIN product_invitation_acceptance_evidence e ON e.invitation_id = i.invitation_id "
            "WHERE i.invitation_id = ? AND i.org_id = ? AND i.membership_id = ? AND i.accepted_by = ? "
            "AND i.status = 'accepted' AND i.data_origin = ? AND e.user_id = ? AND e.accepted_at = i.accepted_at",
            (
                target.activation_ref,
                member.org_id,
                member.membership_id,
                member.user_id,
                target.data_origin,
                member.user_id,
            ),
        ).fetchone()
        if row is not None:
            evidence = StoredInvitationEvidence.model_validate_json(row[1])
            valid = (
                row[0] == activated.timestamp()
                and evidence.identity_matched
                and bool(evidence.verification_ref.strip())
                and evidence.verified_at <= activated < evidence.valid_until
                and evidence.identity_provider == target.identity_provider
                and evidence.identity_subject == target.identity_subject
                and evidence.user_id == member.user_id
                and str(evidence.org_id) == member.org_id
                and str(evidence.invitation_id) == target.activation_ref
                and evidence.data_origin == target.data_origin
                and evidence.proof_digest == row[2]
                and evidence.policy_version == row[3]
                and evidence.policy_digest == row[4]
                and evidence.invitee_identity_hash == row[5]
                and evidence.recipient_ref == row[6]
            )
    if not valid:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "成员启用来源无法核验，请联系管理员重新核对资格")


def plan_mutation(target: MemberRecord, body: PatchMember, actor_id: str, now: datetime) -> MutationPlan:
    before = MemberPermissions.from_member(target.view)
    if before.revision != body.expected_revision:
        raise ProductError(
            409, "REVISION_CONFLICT", "成员版本已有变化，请保留草稿并重新读取", current_revision=before.revision
        )
    after = MemberPermissions(
        role=body.role if body.role is not None else before.role,
        resource_ids=body.resource_ids if body.resource_ids is not None else before.resource_ids,
        actions=body.actions if body.actions is not None else before.actions,
        expires_at=body.expires_at if body.expires_at is not None else before.expires_at,
        status=body.status if body.status is not None else before.status,
        revision=before.revision + 1,
    )
    if after.expires_at <= now:
        raise ProductError(
            422,
            "VALIDATION_FAILED",
            "成员有效期必须晚于当前时刻",
            (FieldError(field="expiresAt", code="INVALID_FIELD", message="请核对成员有效期"),),
        )
    reduced_assignment = (
        after.role == before.role
        and set(after.resource_ids) <= set(before.resource_ids)
        and set(after.actions) <= set(before.actions)
        and after.expires_at <= before.expires_at
    )
    if target.view.user_id == actor_id and not reduced_assignment:
        raise ProductError(403, "GRANT_DENIED", "不能扩大自身角色、资源、动作或有效期")
    fields = tuple(
        field
        for field, changed in (
            ("role", before.role != after.role),
            ("resources", set(before.resource_ids) != set(after.resource_ids)),
            ("actions", set(before.actions) != set(after.actions)),
            ("expiresAt", before.expires_at != after.expires_at),
            ("status", before.status != after.status),
        )
        if changed
    )
    if not fields:
        raise ProductError(422, "VALIDATION_FAILED", "请提供至少一项实际权限或状态变更")
    reduction = reduced_assignment and (
        after.status == before.status or (before.status == "active" and after.status == "suspended")
    )
    return MutationPlan(before=before, after=after, fields=fields, reduction=reduction)
