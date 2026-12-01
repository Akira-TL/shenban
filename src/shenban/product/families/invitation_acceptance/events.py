import sqlite3
from datetime import datetime
from uuid import uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.families.invitation_acceptance.models import FamilyAcceptanceEvent, FamilyInvitationAccepted


def record_events(
    connection: sqlite3.Connection, receipt: FamilyInvitationAccepted, request_id: str, now: datetime
) -> None:
    changes = (
        (
            "family_invitation",
            receipt.invitation_id,
            "family_invitation.accepted",
            receipt.invitation_revision,
            ("status", "acceptedBy", "relationshipId"),
        ),
        (
            "guardian_relationship",
            receipt.relationship_id,
            "guardian_relationship.verified",
            receipt.relationship_revision,
            ("guardianId", "childId", "role", "status", "actions", "policyVersion", "policyDigest"),
        ),
    )
    for resource_type, resource_id, action, revision, fields in changes:
        connection.execute(
            "INSERT INTO product_audit_events "
            "(audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, diff, purpose, "
            "request_id, server_time, result) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, NULL, ?, ?, 'success')",
            (
                str(uuid4()),
                receipt.accepted_by,
                receipt.child_id,
                resource_type,
                resource_id,
                action,
                AuditDiff(fields=fields, revision=revision).model_dump_json(by_alias=True),
                request_id,
                now.timestamp(),
            ),
        )
        event = FamilyAcceptanceEvent(
            invitation_id=receipt.invitation_id,
            relationship_id=receipt.relationship_id,
            child_id=receipt.child_id,
            family_id=receipt.family_id,
            accepted_by=receipt.accepted_by,
            revision=revision,
        )
        connection.execute(
            "INSERT INTO product_outbox "
            "(event_id, event_type, resource_id, child_id, resource_version, occurred_at, payload_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                str(uuid4()),
                action,
                resource_id,
                receipt.child_id,
                revision,
                now.timestamp(),
                event.model_dump_json(by_alias=True),
            ),
        )
