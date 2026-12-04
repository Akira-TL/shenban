from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from json import dumps
from sqlite3 import Connection
from typing import Literal
from unittest.mock import patch
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from shenban.product.assessment_scales.models import (
    CapabilityRule,
    ScaleAggregation,
    ScaleLicense,
    ScaleManifest,
    ScaleScoring,
    ScaleSnapshot,
)
from shenban.product.assessment_scales.publisher import LocalAssessmentScalePublisher
from shenban.product.assessments.completion import AssessmentCompletionReceipt
from shenban.product.assessments.models import AnswerSaved, Assessment
from shenban.product.children.models import ChildView
from shenban.product.database import connect
from shenban.product.errors import ApiModel
from shenban.product.grants.models import (
    GrantPolicy,
    GrantPolicyQuery,
    GrantRoleRule,
    GrantScope,
    GrantSubject,
    VerifiedGrantPolicy,
)
from shenban.product.grants.policy import GrantAuthority
from shenban.product.identity import issue_credential
from shenban.product.identity.models import MembershipView, Role
from shenban.product.identity.store import secret_digest
from shenban.product.organizations.bootstrap import ADMIN_ACTIONS
from shenban.product.organizations.invitations.models import StoredInvitationEvidence
from shenban.product.organizations.models import BootstrapResult, OrganizationView
from shenban.product.responses import ApiReply
from tests.product.assessment_scales.support import engineering_approval, engineering_scale, write_material
from tests.product.assessments.support import ASSESSMENTS, AssessmentCase
from tests.product.children.test_staff_directory import CHILDREN
from tests.product.support import ChildFixture, ProductTestCase


@dataclass
class _GrantGateway:
    binding: GrantPolicyQuery
    policy: GrantPolicy

    def post[Model: ApiModel](
        self, operation: str, query: ApiModel, model: type[Model], *, verify: bool = False
    ) -> Model:
        assert operation == "grants/context" and verify and isinstance(query, GrantPolicyQuery)
        if query.org_id not in (None, self.binding.org_id) or query != self.binding.model_copy(
            update={"org_id": query.org_id}
        ):
            raise GrantAuthority.denied()
        response = VerifiedGrantPolicy(binding=query, policy=self.policy)
        return model.model_validate_json(response.model_dump_json(by_alias=True), strict=True)


class ReportCase(AssessmentCase):
    identity_provider = "shenban-report-http-fixture"
    staff_actions: tuple[GrantScope, ...] = ("report.read", "assessment.write")
    org_name = "报告接口虚构机构"
    initial_time: datetime | None = None

    @staticmethod
    def identity_subject(user_id: str) -> str:
        return f"report-http-fixture:{user_id}"

    def setUp(self) -> None:
        ProductTestCase.setUp(self)
        if self.initial_time is not None:
            self.now = self.initial_time
        self.approvals_path = self.root / "report-approvals.json"
        self.settings = replace(
            self.settings,
            allow_synthetic_data=False,
            guardian_gateway_url="https://report-fixture.invalid",
            guardian_gateway_token="report-fixture-only",
            report_approvals_path=self.approvals_path,
        )
        self.org_id = str(uuid4())
        self.org_headers = {"X-Organization-ID": self.org_id}
        _ = self.application
        with connect(self.settings) as conn:
            guardian_id = self._seed_identity(conn, "虚构监护人", Role.GUARDIAN)
            admin_id = self._seed_identity(conn, "虚构机构管理员", Role.ADMIN)
            administrator = self._seed_organization(conn, admin_id)
            staff = self._seed_therapist(conn, administrator, "虚构报告作者")
            reviewer = self._seed_therapist(conn, administrator, "虚构报告复核人")
            signer = self._seed_therapist(conn, administrator, "虚构报告签发人")
            child_id, relationship_id = self._seed_family(conn, guardian_id)

        self._control_grants(guardian_id, child_id, relationship_id)
        guardian = self.login(issue_credential(self.settings, guardian_id, clock=lambda: self.now))
        child = guardian.client.get(f"{CHILDREN}/{child_id}")
        self.assertEqual(child.status_code, 200, child.text)
        family_child = ApiReply[ChildView].model_validate_json(child.content).data
        self.family = ChildFixture(guardian.client, guardian_id, guardian.csrf, family_child)
        self.admin = self.login(issue_credential(self.settings, admin_id, clock=lambda: self.now))
        self.staff = self.login(issue_credential(self.settings, staff.user_id, clock=lambda: self.now))
        self.reviewer = self.login(issue_credential(self.settings, reviewer.user_id, clock=lambda: self.now))
        self.signer = self.login(issue_credential(self.settings, signer.user_id, clock=lambda: self.now))
        self.membership_id = staff.membership_id
        self.reviewer_membership_id = reviewer.membership_id
        self.signer_membership_id = signer.membership_id

        configured = self.configure_grant(self.family, self.staff_actions)
        self.save_grant(self.family, self.org_id, configured)
        self.grant = configured.model_copy(
            update={"status": "active", "expected_revision": 1, "confirm_assessment_write": True}
        )
        self.save_grant(self.family, self.org_id, self.grant)
        self.scale = self._publish_scale()
        self.assessment_id = self.create_task(self.scale)
        self.report_id = self._complete_assessment()

    def _seed_identity(self, conn: Connection, name: str, role: Role) -> str:
        user_id = str(uuid4())
        conn.execute(
            "INSERT INTO identity_users (user_id, display_name, status, created_at, identity_provider, "
            "identity_subject, verified_at) VALUES (?, ?, 'active', ?, ?, ?, ?)",
            (
                user_id,
                name,
                self.now.timestamp(),
                self.identity_provider,
                self.identity_subject(user_id),
                (self.now - timedelta(seconds=1)).timestamp(),
            ),
        )
        conn.execute("INSERT INTO identity_roles (user_id, role) VALUES (?, ?)", (user_id, role.value))
        return user_id

    def _seed_family(self, conn: Connection, guardian_id: str) -> tuple[str, str]:
        family_id, child_id, relationship_id, consent_id = (str(uuid4()) for _ in range(4))
        now = self.now.timestamp()
        conn.execute(
            "INSERT INTO product_families (family_id, primary_guardian_id, timezone, created_at) VALUES (?, ?, ?, ?)",
            (family_id, guardian_id, "Asia/Shanghai", now),
        )
        conn.execute(
            "INSERT INTO product_children (child_id, owner_family_id, nickname, age_years, gender, status, revision, "
            "created_at, updated_at, created_by, data_origin) "
            "VALUES (?, ?, ?, 6, 'undisclosed', 'active', 1, ?, ?, ?, 'real')",
            (child_id, family_id, "报告虚构儿童", now, now, guardian_id),
        )
        conn.execute(
            "INSERT INTO guardian_children (relationship_id, guardian_id, child_id, role, status, verification_ref, "
            "verified_at, revision, created_at, updated_at, created_by) "
            "VALUES (?, ?, ?, 'primary', 'verified', ?, ?, 1, ?, ?, ?)",
            (
                relationship_id,
                guardian_id,
                child_id,
                f"report-fixture-guardian:{relationship_id}",
                now,
                now,
                now,
                guardian_id,
            ),
        )
        conn.execute(
            "INSERT INTO product_consents (consent_id, child_id, guardian_id, purpose, policy_version, evidence_ref, "
            "granted_at, revision, created_at, updated_at, created_by, data_origin) "
            "VALUES (?, ?, ?, 'service', 'report-fixture-consent-v1', ?, ?, 1, ?, ?, ?, 'real')",
            (consent_id, child_id, guardian_id, f"report-fixture-consent:{consent_id}", now, now, now, guardian_id),
        )
        conn.execute(
            "INSERT INTO product_consent_current (guardian_id, child_id, purpose, consent_id, revision, created_at, "
            "updated_at) VALUES (?, ?, 'service', ?, 1, ?, ?)",
            (guardian_id, child_id, consent_id, now, now),
        )
        return child_id, relationship_id

    def _membership(self, user_id: str, role: Role, actions: tuple[str, ...]) -> MembershipView:
        return MembershipView(
            membership_id=str(uuid4()),
            user_id=user_id,
            org_id=self.org_id,
            role=role,
            resources=(self.org_id,),
            actions=actions,
            status="active",
            expires_at=self.now + timedelta(days=1),
            revision=1,
        )

    def _insert_membership(
        self,
        conn: Connection,
        member: MembershipView,
        creator_id: str,
        kind: Literal["initial_admin", "accepted_invitation"],
        reference: UUID,
    ) -> None:
        now = self.now.timestamp()
        conn.execute(
            "INSERT INTO product_memberships (membership_id, user_id, org_id, role, resources_json, actions_json, "
            "status, expires_at, revision, created_at, updated_at, created_by, activated_at, activation_kind, "
            "activation_ref) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, 1, ?, ?, ?, ?, ?, ?)",
            (
                member.membership_id,
                member.user_id,
                member.org_id,
                member.role.value,
                dumps(member.resources),
                dumps(member.actions),
                member.expires_at.timestamp(),
                now,
                now,
                creator_id,
                now,
                kind,
                str(reference),
            ),
        )

    def _seed_organization(self, conn: Connection, admin_id: str) -> MembershipView:
        now = self.now.timestamp()
        organization = OrganizationView(
            org_id=self.org_id,
            name=self.org_name,
            status="active",
            data_origin="real",
            revision=1,
            created_at=self.now,
            updated_at=self.now,
            created_by=admin_id,
        )
        conn.execute(
            "INSERT INTO product_organizations (org_id, name, status, data_origin, revision, created_at, updated_at, "
            "created_by) VALUES (?, ?, 'active', 'real', 1, ?, ?, ?)",
            (self.org_id, self.org_name, now, now, admin_id),
        )
        member = self._membership(admin_id, Role.ADMIN, ADMIN_ACTIONS)
        operation_id = uuid4()
        self._insert_membership(conn, member, admin_id, "initial_admin", operation_id)
        bootstrap = BootstrapResult(operation_id=operation_id, organization=organization, membership=member)
        conn.execute(
            "INSERT INTO product_organization_bootstraps (actor_id, operation_id, request_digest, result_json, "
            "created_at) VALUES (?, ?, ?, ?, ?)",
            (admin_id, str(operation_id), secret_digest(str(operation_id)), bootstrap.model_dump_json(), now),
        )
        return member

    def _seed_therapist(self, conn: Connection, administrator: MembershipView, name: str) -> MembershipView:
        user_id = self._seed_identity(conn, name, Role.SUPPORT)
        member = self._membership(user_id, Role.THERAPIST, self.staff_actions)
        invitation_id = uuid4()
        self._insert_membership(conn, member, administrator.user_id, "accepted_invitation", invitation_id)
        subject = self.identity_subject(user_id)
        evidence = StoredInvitationEvidence(
            identity_provider=self.identity_provider,
            identity_subject=subject,
            invitation_id=invitation_id,
            org_id=UUID(self.org_id),
            invitation_revision=1,
            invitee_identity_hash=secret_digest(subject),
            recipient_ref=f"report-fixture-recipient:{user_id}",
            policy_version="report-fixture-members-v1",
            policy_digest=secret_digest("report-fixture-members-v1"),
            proof_digest=secret_digest(str(invitation_id)),
            user_id=user_id,
            data_origin="real",
            identity_matched=True,
            verification_ref=f"report-fixture-member:{invitation_id}",
            verified_at=self.now - timedelta(minutes=1),
            valid_until=self.now + timedelta(minutes=5),
        )
        now = self.now.timestamp()
        conn.execute(
            "INSERT INTO product_member_invitations (invitation_id, org_id, inviter_id, inviter_provider, "
            "inviter_subject, inviter_membership_id, inviter_membership_revision, invitee_identity_hash, "
            "recipient_ref, name, role, resources_json, actions_json, expires_at, member_expires_at, status, revision, "
            "policy_version, policy_digest, token_digest, accepted_by, membership_id, accepted_at, data_origin, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'therapist', ?, ?, ?, ?, 'accepted', 2, "
            "?, ?, ?, ?, ?, ?, 'real', ?, ?)",
            (
                str(invitation_id),
                self.org_id,
                administrator.user_id,
                self.identity_provider,
                self.identity_subject(administrator.user_id),
                administrator.membership_id,
                administrator.revision,
                evidence.invitee_identity_hash,
                evidence.recipient_ref,
                name,
                dumps(member.resources),
                dumps(member.actions),
                (self.now + timedelta(hours=1)).timestamp(),
                member.expires_at.timestamp(),
                evidence.policy_version,
                evidence.policy_digest,
                secret_digest(f"report-fixture-token:{invitation_id}"),
                user_id,
                member.membership_id,
                now,
                now,
                now,
            ),
        )
        conn.execute(
            "INSERT INTO product_invitation_acceptance_evidence (invitation_id, user_id, proof_digest, evidence_json, "
            "accepted_at) VALUES (?, ?, ?, ?, ?)",
            (str(invitation_id), user_id, evidence.proof_digest, evidence.model_dump_json(), now),
        )
        return member

    def _control_grants(self, guardian_id: str, child_id: str, relationship_id: str) -> None:
        org_id = UUID(self.org_id)
        binding = GrantPolicyQuery(
            identity_provider=self.identity_provider,
            identity_subject=self.identity_subject(guardian_id),
            child_id=UUID(child_id),
            relationship_id=UUID(relationship_id),
            relationship_revision=1,
            subject_type="organization",
            subject_id=org_id,
            org_id=org_id,
        )
        policy = GrantPolicy(
            available=True,
            data_origin="real",
            policy_version="report-fixture-grant-v1",
            provisional=False,
            approval_ref="report-fixture-grant-approval",
            approved_at=self.now - timedelta(minutes=1),
            valid_until=self.now + timedelta(days=1),
            scopes=self.staff_actions,
            purposes=("service",),
            subject=GrantSubject(
                subject_type="organization",
                subject_id=self.org_id,
                display_name=self.org_name,
                org_id=self.org_id,
                organization_name=self.org_name,
            ),
            roles=(GrantRoleRule(role=Role.THERAPIST, scopes=self.staff_actions),),
        )
        self.grant_gateway = _GrantGateway(binding, policy)
        self.enterContext(patch("shenban.product.grants.policy.GatewayTransport", return_value=self.grant_gateway))

    def _capability_rules(self, snapshot: ScaleSnapshot) -> tuple[CapabilityRule, ...]:
        return ()

    def _publish_scale(self) -> ScaleSnapshot:
        demonstration = engineering_scale("articulation")
        scale_id = uuid5(NAMESPACE_URL, "shenban:report-http-fixture:scale")
        snapshot = demonstration.snapshot.model_copy(
            update={
                "scale_id": scale_id,
                "scale_version_id": uuid5(scale_id, "version:1"),
                "title": "报告接口虚构量表",
                "kind": "professional",
                "questions": tuple(
                    question.model_copy(update={"question_id": uuid5(scale_id, str(question.question_id))})
                    for question in demonstration.snapshot.questions
                ),
            }
        )
        scale = ScaleManifest(
            snapshot=snapshot,
            data_origin="real",
            age_range=demonstration.age_range,
            source="报告接口虚构工程测试",
            license=ScaleLicense(
                license_ref="report-http-fixture-license",
                rights_holder="声伴工程测试素材",
                scope="professional_assessment",
                terms="许可仅覆盖隔离工程测试。",
            ),
            created_by=demonstration.created_by,
            scoring=ScaleScoring(
                min_score=0,
                max_score=3,
                instructions="录入预设工程分数。",
                missing_answer_policy="两题均须给分。",
                minimum_sample_count=2,
                interpretation_limits="仅用于核对程序计算及来源追踪。",
                aggregation=ScaleAggregation(method="mean", missing_optional="reject"),
                capabilities=self._capability_rules(snapshot),
            ),
        )
        approval = engineering_approval(scale, self.now)
        publisher = LocalAssessmentScalePublisher(self.settings, lambda: self.now)
        return publisher.publish(*write_material(self.root, scale, approval))

    def _complete_assessment(self) -> str:
        path = f"{ASSESSMENTS}/{self.assessment_id}"
        started = self.staff.client.post(
            f"{path}/transition",
            json={"action": "start", "expectedRevision": 1},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(started.status_code, 200, started.text)
        revision = ApiReply[Assessment].model_validate_json(started.content).data.revision
        for question, score in zip(self.scale.questions, (1, 2), strict=True):
            saved = self.staff.client.put(
                f"{path}/answers/{question.question_id}",
                json={"score": score, "advance": True, "expectedRevision": revision},
                headers=self.staff.headers(self.org_id),
            )
            self.assertEqual(saved.status_code, 200, saved.text)
            revision = ApiReply[AnswerSaved].model_validate_json(saved.content).data.assessment_revision
        finished = self.staff.client.post(
            f"{path}/complete",
            json={"expectedRevision": revision},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(finished.status_code, 200, finished.text)
        report_id = ApiReply[AssessmentCompletionReceipt].model_validate_json(finished.content).data.report_draft_id
        assert report_id is not None, finished.text
        return str(report_id)
