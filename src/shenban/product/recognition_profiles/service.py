import sqlite3
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from shenban.asr.personal.inference import PersonalInferenceTarget
from shenban.product.adaptation.policy import approved_policy
from shenban.product.child_workspace.access import ActivityAuthority, guardian_authority, principal_child
from shenban.product.collections.authority import CollectionScope, age_for, scope_for
from shenban.product.collections.samples.service import Samples
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.repository import transaction
from shenban.product.grants.access import ChildResource, GrantAccess
from shenban.product.grants.consents import bind_consents, current_consents
from shenban.product.grants.models import PurposeConsent
from shenban.product.identity.models import ActiveSession
from shenban.product.recognition_profiles import artifacts, repository, versions
from shenban.product.recognition_profiles.models import (
    ProfileStatus,
    ProfileSummary,
    RecognitionProfile,
    SetProfileActive,
)
from shenban.product.recognition_profiles.repository import Activation, ProfileRecord


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "当前儿童没有可核对的个人识别档案。")


@dataclass(frozen=True)
class SelectedProfile:
    inference: PersonalInferenceTarget
    activation_changes: int


class Profiles:
    def __init__(self, samples: Samples, *, inference_enabled: bool) -> None:
        self.samples = samples
        self.access = samples.access
        self.inference_enabled = inference_enabled
        self.grants = GrantAccess(self.access.settings, self.access.clock)
        with connect(self.access.settings) as connection:
            connection.executescript(repository.SCHEMA)

    @staticmethod
    def bindings(scope: CollectionScope, record: ProfileRecord) -> tuple[PurposeConsent, ...]:
        workspace, frozen = scope.workspace, record.frozen.authority
        activity = workspace.activity
        current = bind_consents(scope.consents, ("service", "recognition_adaptation"), workspace.consent_id)
        if (
            (activity.child_id, activity.family_id, activity.primary_guardian_id, activity.data_origin)
            != (frozen.child_id, frozen.family_id, frozen.guardian_id, frozen.data_origin)
            or workspace.relationship_id != frozen.relationship_id
            or workspace.relationship_revision != frozen.relationship_revision
            or workspace.consent_revision != frozen.service_revision
            or current != frozen.consent_bindings
        ):
            raise ProductError(403, "GRANT_DENIED", "这项档案原先使用的有效授权已变化。")
        return current

    def eligible(
        self, connection: sqlite3.Connection, scope: CollectionScope, record: ProfileRecord, now: datetime
    ) -> PersonalInferenceTarget:
        self.bindings(scope, record)
        if not self.inference_enabled:
            raise ProductError(503, "PROFILE_ENGINE_UNAVAILABLE", "此环境的个人识别推理尚不可用。")
        policy = record.frozen.policy
        owner = self.access.identities.identity(connection, scope.workspace.activity.primary_guardian_id, now=now)
        plan = self.samples.plans.require_for_identity(
            owner, policy.plan_version_id, "recognition", policy.data_origin, scope.age_years, connection=connection
        )
        self.samples.policies.require(connection, plan, now)
        if approved_policy(plan, now) != policy:
            raise ProductError(409, "PROFILE_POLICY_CHANGED", "这个档案对应的适配策略已变更。")
        return artifacts.target(self.access.settings, record)

    def effective(
        self, connection: sqlite3.Connection, scope: CollectionScope, record: ProfileRecord | None, now: datetime
    ) -> bool:
        if record is None:
            return False
        try:
            self.eligible(connection, scope, record, now)
        except ProductError:
            return False
        return True

    @staticmethod
    def summary(record: ProfileRecord, status: ProfileStatus, active: bool, revision: int) -> ProfileSummary:
        candidate = record.candidate
        return ProfileSummary(
            profile_id=candidate.profile_id,
            child_id=candidate.child_id,
            version=record.version,
            model_version_id=record.model_version,
            status=status,
            active=active,
            revision=revision,
        )

    def current(
        self, connection: sqlite3.Connection, scope: CollectionScope, child: UUID, now: datetime
    ) -> RecognitionProfile | None:
        latest = repository.profile(connection, child)
        if latest is None:
            return None
        state = repository.activation(connection, child)
        candidate = latest.candidate
        reason = None
        eligible = False
        authorized = True
        try:
            self.bindings(scope, latest)
        except ProductError as error:
            authorized, reason = False, error.message
        if authorized:
            try:
                self.eligible(connection, scope, latest, now)
            except ProductError as error:
                reason = error.message
            else:
                eligible = True

        selected: ProfileRecord | None = None
        if state.active_id == candidate.profile_id and eligible:
            selected = latest
        elif state.active_id is not None and state.active_id != candidate.profile_id:
            older = repository.profile(connection, child, state.active_id)
            if self.effective(connection, scope, older, now):
                selected = older

        status: ProfileStatus = "ready"
        if not authorized:
            status = "revoked"
        elif state.disabled_id == candidate.profile_id:
            status = "disabled"
        view = self.summary(latest, status, selected == latest, versions.maximum(connection, child) + state.changes)
        return RecognitionProfile(
            **view.model_dump(),
            source_sample_ids=tuple(sample.audio.sample_id for sample in latest.frozen.samples) if authorized else (),
            verified_at=latest.verified_at,
            consent_id=candidate.consent_id,
            active_version=selected.version if selected is not None else None,
            can_enable=eligible and selected != latest,
            unavailable_reason=reason,
        )

    def organization_scope(
        self, connection: sqlite3.Connection, session: ActiveSession, child: UUID, org: UUID, now: datetime
    ) -> CollectionScope:
        row = connection.execute(
            "SELECT c.data_origin, f.primary_guardian_id FROM product_children c "
            "JOIN product_families f ON c.owner_family_id=f.family_id WHERE c.child_id=?",
            (str(child),),
        ).fetchone()
        if row is None:
            raise missing()
        origin, guardian = row
        permit = self.grants.require(
            connection,
            session,
            ChildResource(str(child), str(child), origin, True),
            "progress.read",
            "recognition_adaptation",
            str(org),
        )
        if permit.org_id != str(org):
            raise self.grants.denied()
        identity = self.access.identities.identity(connection, guardian, now=now)
        owner = guardian_authority(connection, self.access.settings, identity, str(child), permit.actor_id, now)
        return CollectionScope(owner, age_for(connection, owner.activity, now), permit.consent_bindings)

    def read(self, session: ActiveSession, child: UUID, org: UUID | None) -> RecognitionProfile | ProfileSummary | None:
        with transaction(self.access.settings) as connection:
            now = self.access.clock()
            scope = (
                self.organization_scope(connection, session, child, org, now)
                if org is not None
                else scope_for(connection, self.access, session, child, now)
            )
            actor = scope.workspace.activity.actor_id
            view = self.current(connection, scope, child, now)
            if view is None:
                return None
            if org is None and principal_child(connection, actor) is None:
                return view
            if view.status == "revoked":
                raise self.grants.denied()
            if view.active_version is not None and not view.active:
                selected = repository.activation(connection, child).active_id
                current = repository.profile(connection, child, selected) if selected is not None else None
                if current is None or current.version != view.active_version:
                    raise missing()
                return self.summary(current, "ready", True, view.revision)
            return ProfileSummary.model_validate(view.model_dump(include=set(ProfileSummary.model_fields)))

    def update(
        self, session: ActiveSession, child: UUID, body: SetProfileActive, key: UUID, request_id: str
    ) -> RecognitionProfile:
        with transaction(self.access.settings, write=True) as connection:
            now = self.access.clock()
            scope = scope_for(connection, self.access, session, child, now)
            activity = scope.workspace.activity
            if activity.actor_id != activity.primary_guardian_id:
                raise self.grants.denied()
            latest = repository.profile(connection, child)
            if latest is None:
                raise missing()
            state = repository.activation(connection, child)
            revision = versions.maximum(connection, child) + state.changes
            repeated = repository.previous(
                connection, activity.actor_id, key, child, body.expected_revision, body.active
            )
            if not repeated:
                if revision != body.expected_revision:
                    raise ProductError(
                        409, "REVISION_CONFLICT", "档案版本已更新，请重新读取。", current_revision=revision
                    )
                changed = self.change(connection, scope, latest, state, body.active, now)
                if changed is not None:
                    repository.change(
                        connection, changed, activity.actor_id, body.active, revision + 1, now, request_id
                    )
                repository.remember(connection, activity.actor_id, key, child, body.expected_revision, body.active)
            view = self.current(connection, scope, child, now)
            if view is None:
                raise missing()
            return view

    def change(
        self,
        connection: sqlite3.Connection,
        scope: CollectionScope,
        latest: ProfileRecord,
        state: Activation,
        active: bool,
        now: datetime,
    ) -> ProfileRecord | None:
        if active:
            self.eligible(connection, scope, latest, now)
            return latest if state.active_id != latest.candidate.profile_id else None
        if state.active_id is None:
            return None
        selected = repository.profile(connection, latest.candidate.child_id, state.active_id)
        return selected if selected is not None else latest

    def for_expression(
        self, connection: sqlite3.Connection, workspace: ActivityAuthority, now: datetime
    ) -> SelectedProfile | None:
        activity = workspace.activity
        child = UUID(activity.child_id)
        state = repository.activation(connection, child)
        if state.active_id is None:
            return None
        candidate = repository.profile(connection, child, state.active_id)
        if candidate is None:
            return None
        consents = current_consents(
            connection, activity.primary_guardian_id, activity.child_id, activity.data_origin, now
        )
        scope = CollectionScope(workspace, age_for(connection, activity, now), consents)
        try:
            return SelectedProfile(self.eligible(connection, scope, candidate, now), state.changes)
        except ProductError:
            return None
