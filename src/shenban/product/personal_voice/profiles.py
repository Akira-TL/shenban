import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from shenban.product.collections import repository as collections
from shenban.product.collections.authority import CollectionScope, scope_for
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.playback.models import PresetVoice
from shenban.product.expression_sessions.playback.render import (
    MandarinPreset,
    PresetRenderer,
    RenderedAudio,
    find_preset,
)
from shenban.product.expression_sessions.repository import transaction
from shenban.product.grants.ownership import GrantOwner, require_owner
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.identity.store import consume_credential
from shenban.product.personal_voice import guardian_verification, store
from shenban.product.personal_voice.authority import active_voice_consent, speaker_evidence
from shenban.product.personal_voice.build import VoiceBuilds, conflict
from shenban.product.personal_voice.gateway import RenderRequest, VoiceGateway, unavailable
from shenban.product.personal_voice.models import (
    PREVIEW_TEXT,
    GuardianProof,
    PersonalVoice,
    SelectVoice,
    ToggleVoice,
    VerifyGuardian,
    VoiceDirectory,
    VoiceReference,
    VoiceSelection,
)
from shenban.product.recovery.ledger import deletion_transaction, remember_voice_disabled


def not_ready(reason: str) -> ProductError:
    return ProductError(409, "VOICE_NOT_READY", reason)


def require_same_voice(original: store.Profile, current: store.Profile | None) -> None:
    if current != original:
        raise not_ready("合成期间声线授权、启停修订或安全回执发生变化，请重新选择。")


class VoiceProfiles:
    def __init__(self, builds: VoiceBuilds) -> None:
        self.builds = builds
        self.access = builds.access
        self.renderer = PresetRenderer(
            self.access.settings.database_path.parent, formal_executable=self.access.settings.formal_preset_espeak_ng
        )
        with connect(self.access.settings) as connection:
            connection.executescript(store.SCHEMA)

    def presets_available(self, scope: CollectionScope) -> bool:
        return self.renderer.available(self.access.settings.allow_synthetic_data, scope.workspace.activity.data_origin)

    def _require_preset(self, scope: CollectionScope, preset: MandarinPreset, version: UUID) -> None:
        if preset.version_id != version or not self.presets_available(scope):
            raise not_ready("普通话预设的这个版本当前不可用。")

    def status(
        self,
        connection: sqlite3.Connection,
        scope: CollectionScope,
        profile: store.Profile,
        gateway: VoiceGateway | None,
        now: datetime,
    ) -> PersonalVoice:
        voice = profile.voice
        source = profile.inputs.authority
        workspace = scope.workspace
        try:
            if profile.revocation != "active":
                raise ProductError(403, "CONSENT_REVOKED", "这条声线的合成用途已撤回或到期。")
            speaker_evidence(connection, workspace, voice.consent_id, now)
        except ProductError:
            return voice.model_copy(
                update={
                    "status": "revoked",
                    "enabled": False,
                    "source_sample_ids": (),
                    "safety_report_id": None,
                    "disabled_reason": "合成用途或源录音授权已撤回、失效或发生变更。",
                }
            )
        if (
            workspace.relationship_id != source.relationship_id
            or workspace.relationship_revision != source.relationship_revision
            or workspace.activity.family_id != source.family_id
            or workspace.consent_revision != source.service_revision
            or workspace.consent_id
            not in {item.consent_id for item in source.consent_bindings if item.purpose == "service"}
        ):
            return voice.model_copy(
                update={"status": "unavailable", "disabled_reason": "原声线对应的儿童归属或必要服务同意已变更。"}
            )
        reason = None
        if gateway is None or not gateway.active(now) or gateway.approval != profile.inputs.approval:
            reason = "声线执行服务或原批准配置暂不可用。"
        elif profile.safety.expires_at <= now:
            reason = "声线安全验证已到期。"
        elif any(self.removed_source(connection, sample.recording_id) for sample in profile.inputs.samples):
            reason = "声线使用的样本已进入删除处置。"
        elif profile.inputs.reuses:
            try:
                if any(
                    not self.builds.reuses.still_authorized(connection, scope, reader, now)
                    for reader in profile.inputs.reuses
                ):
                    reason = "声线所用的复用录音或原用途同意已失效。"
            except ProductError as error:
                if error.status != 503:
                    raise
                reason = "暂时无法核对声线所用的复用录音。"
        if reason:
            return voice.model_copy(update={"status": "unavailable", "disabled_reason": reason})
        if not voice.enabled:
            return voice.model_copy(update={"disabled_reason": "需经监护人核验后启用。"})
        return voice

    @staticmethod
    def removed_source(connection: sqlite3.Connection, recording: UUID) -> bool:
        exists = connection.execute(
            "SELECT 1 FROM product_recordings r WHERE r.recording_id=? AND r.status='ready' "
            "AND NOT EXISTS (SELECT 1 FROM product_data_deletion_recordings d WHERE d.recording_id=r.recording_id)",
            (str(recording),),
        ).fetchone()
        return exists is None

    def collection_option(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        scope: CollectionScope,
        consent: UUID | None,
        gateway: VoiceGateway | None,
        now: datetime,
    ) -> tuple[UUID | None, str | None]:
        workspace = scope.workspace
        origin = workspace.activity.data_origin
        if consent is None:
            return None, "请先由儿童本人及监护人单独确认个人声线合成用途。"
        approved_service = gateway is not None and gateway.active(now) and gateway.approval.data_origin == origin
        try:
            speaker_evidence(connection, workspace, consent, now)
            if gateway is not None and approved_service:
                version_id = gateway.approval.plan_version_id
            elif origin == "synthetic" and self.access.settings.allow_synthetic_data:
                draft = collections.find(connection, scope, now, draft_kind="voice")
                plans = self.builds.reuses.plans(connection, session, scope, now)
                if draft is not None:
                    version_id = draft.collection_plan_version_id
                elif plans:
                    version_id = plans[0].collection_plan_version_id
                else:
                    return None, "当前录制需要明确的获准采集计划。"
            else:
                return None, unavailable().message
            plan = self.builds.samples.plans.require(
                session, version_id, "voice", origin, scope.age_years, connection=connection
            )
            policy = self.builds.samples.policies.require(connection, plan, now)
            if gateway is not None and approved_service:
                self.builds.plan_policy(connection, plan, gateway, now)
            context = self.builds.samples.uploads.context_in(
                connection, session, workspace.activity.child_id, "voice_synthesis"
            )
        except ProductError as error:
            return None, error.message
        if not context.available or context.fixture_only:
            return None, context.reason or "当前缺少适用于个人声线的录音采集许可。"
        if context.sample_rate != policy.sample_rate:
            return None, "当前录音服务无法提供获准采集计划要求的采样率。"
        return plan.collection_plan_version_id, None

    @staticmethod
    def selection(connection: sqlite3.Connection, child: UUID) -> tuple[UUID | None, UUID | None, int]:
        selected = connection.execute(
            "SELECT voice_id,version_id,revision FROM product_voice_selections WHERE child_id=?", (str(child),)
        ).fetchone()
        return (UUID(selected[0]), UUID(selected[1]), selected[2]) if selected is not None else (None, None, 0)

    def directory(self, session: ActiveSession, child: UUID) -> VoiceDirectory:
        gateway = VoiceGateway.configured()
        with transaction(self.access.settings) as connection:
            now = self.access.clock()
            scope = scope_for(connection, self.access, session, child, now)
            consent = active_voice_consent(connection, scope.workspace, now)
            actor = self.access.identities.current_identity(connection, session, now)
            manage = Role.GUARDIAN in actor.roles and actor.user_id == scope.workspace.activity.primary_guardian_id
            collection_plan, reason = self.collection_option(connection, session, scope, consent, gateway, now)
            selection, version, revision = self.selection(connection, child)
            voices: list[PersonalVoice | PresetVoice] = []
            rows = connection.execute(
                "SELECT voice_id FROM product_voice_profiles WHERE child_id=? ORDER BY version DESC",
                (str(child),),
            )
            for (identifier,) in rows:
                found = store.profile(connection, UUID(identifier))
                if found is not None:
                    voices.append(self.status(connection, scope, found, gateway, now))
            voices.extend(self.renderer.catalog(self.presets_available(scope)))
            return VoiceDirectory(
                child_id=child,
                consent_id=consent,
                can_manage=manage,
                voices=tuple(voices),
                collection_plan_version_id=collection_plan,
                collection_available=reason is None,
                collection_unavailable_reason=reason,
                selected_voice_id=selection,
                selected_voice_version=version,
                revision=revision,
                selection_available=any(
                    voice.voice_id == selection
                    and voice.version_id == version
                    and voice.status == "ready"
                    and voice.enabled
                    for voice in voices
                ),
            )

    def require_voice(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        child: UUID,
        reference: VoiceReference,
        gateway: VoiceGateway | None,
    ) -> store.Profile | None:
        now = self.access.clock()
        scope = scope_for(connection, self.access, session, child, now)
        preset = find_preset(reference.voice_id)
        if preset is not None:
            self._require_preset(scope, preset, reference.voice_version)
            return None
        found = store.profile(connection, reference.voice_id)
        if found is None or found.voice.child_id != child:
            raise store.missing()
        voice = self.status(connection, scope, found, gateway, now)
        if voice.version_id != reference.voice_version or voice.status != "ready" or not voice.enabled:
            raise not_ready(voice.disabled_reason or "所选声线版本已变更。")
        return found

    def select(self, session: ActiveSession, child: UUID, body: SelectVoice, request_id: str) -> VoiceSelection:
        gateway = None if find_preset(body.voice_id) is not None else VoiceGateway.configured()
        with transaction(self.access.settings, write=True) as connection:
            self.require_voice(connection, session, child, body, gateway)
            previous, version, revision = self.selection(connection, child)
            if revision != body.expected_revision:
                raise conflict(revision)
            now = self.access.clock()
            if (previous, version) != (body.voice_id, body.voice_version):
                revision += 1
                connection.execute(
                    "INSERT INTO product_voice_selections VALUES (?,?,?,?,?) ON CONFLICT(child_id) DO UPDATE SET "
                    "voice_id=excluded.voice_id,version_id=excluded.version_id,revision=excluded.revision,"
                    "updated_at=excluded.updated_at",
                    (str(child), str(body.voice_id), str(body.voice_version), revision, now.timestamp()),
                )
                store.audit(
                    connection,
                    session.identity.user_id,
                    child,
                    "voice_selection",
                    body.voice_id,
                    "voice.selected",
                    ("voiceId", "voiceVersion"),
                    revision,
                    request_id,
                    now,
                )
            return VoiceSelection(voice_id=body.voice_id, voice_version=body.voice_version, revision=revision)

    def guardian(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        identifier: UUID,
        revision: int,
        enabled: bool,
        gateway: VoiceGateway | None,
        now: datetime,
    ) -> tuple[store.Profile, GrantOwner]:
        found = store.profile(connection, identifier)
        if found is None:
            raise store.missing()
        child = found.voice.child_id
        owner = require_owner(connection, self.access.settings, self.access.identities, session, str(child), now)
        if found.voice.revision != revision:
            raise conflict(found.voice.revision)
        if enabled:
            scope = scope_for(connection, self.access, session, child, now)
            voice = self.status(connection, scope, found, gateway, now)
            if voice.status != "ready":
                raise not_ready(voice.disabled_reason or "当前个人声线未就绪。")
        return found, owner

    def verify(self, session: ActiveSession, identifier: UUID, body: VerifyGuardian) -> GuardianProof:
        gateway = VoiceGateway.configured()
        with transaction(self.access.settings) as connection:
            now = self.access.clock()
            found, owner = self.guardian(
                connection, session, identifier, body.expected_revision, body.enabled, gateway, now
            )
            binding = guardian_verification.binding_for(self.access, session, owner, found.voice, body.enabled, now)

        evidence = None
        if binding is not None:
            evidence = guardian_verification.verify(self.access, binding, body.credential)
            gateway = VoiceGateway.configured()

        with transaction(self.access.settings, write=True) as connection:
            now = self.access.clock()
            found, owner = self.guardian(
                connection, session, identifier, body.expected_revision, body.enabled, gateway, now
            )
            current = guardian_verification.binding_for(self.access, session, owner, found.voice, body.enabled, now)
            if current != binding:
                raise guardian_verification.denied()
            actor = owner.identity.user_id
            ttl = timedelta(seconds=self.access.settings.credential_ttl_seconds)
            expires = min(session.expires_at, now + ttl)
            if evidence is not None:
                expires = min(expires, evidence.expires_at, evidence.verified_at + ttl)
                if not evidence.verified_at <= now < expires:
                    raise guardian_verification.denied()
                if not store.remember_guardian_evidence(connection, evidence.evidence_ref, evidence.expires_at, now):
                    raise ProductError(403, "GUARDIAN_VERIFICATION_DENIED", "监护二次验证回执已使用，请重新核验。")
            elif consume_credential(connection, body.credential.get_secret_value(), now, user_id=actor) != actor:
                raise ProductError(403, "GUARDIAN_VERIFICATION_DENIED", "监护人身份凭证无效、已使用或已到期。")
            proof = uuid4()
            connection.execute("DELETE FROM product_voice_guardian_proofs WHERE expires_at<=?", (now.timestamp(),))
            connection.execute(
                "INSERT INTO product_voice_guardian_proofs VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    guardian_verification.proof_digest(proof, current),
                    str(identifier),
                    actor,
                    session.session_id,
                    owner.relationship_id,
                    owner.relationship_revision,
                    body.expected_revision,
                    int(body.enabled),
                    expires.timestamp(),
                ),
            )
            return GuardianProof(guardian_proof_ref=proof, expires_at=expires)

    def toggle(self, session: ActiveSession, identifier: UUID, body: ToggleVoice, request_id: str) -> PersonalVoice:
        gateway = VoiceGateway.configured()
        with deletion_transaction(self.access.settings, unavailable_message="暂时无法保存声线启停") as connection:
            now = self.access.clock()
            found, owner = self.guardian(
                connection, session, identifier, body.expected_revision, body.enabled, gateway, now
            )
            actor = owner.identity.user_id
            binding = guardian_verification.binding_for(self.access, session, owner, found.voice, body.enabled, now)
            consumed = connection.execute(
                "DELETE FROM product_voice_guardian_proofs WHERE proof_digest=? AND voice_id=? AND actor_id=? "
                "AND session_id=? AND relationship_id=? AND relationship_revision=? AND revision=? AND enabled=? "
                "AND expires_at>? RETURNING 1",
                (
                    guardian_verification.proof_digest(body.guardian_proof_ref, binding),
                    str(identifier),
                    actor,
                    session.session_id,
                    owner.relationship_id,
                    owner.relationship_revision,
                    body.expected_revision,
                    int(body.enabled),
                    now.timestamp(),
                ),
            ).fetchone()
            if consumed is None:
                raise ProductError(403, "GUARDIAN_VERIFICATION_DENIED", "声线启停确认已到期或与这次操作不一致。")
            voice = found.voice
            if voice.enabled != body.enabled:
                revision = voice.revision + 1
                connection.execute(
                    "UPDATE product_voice_profiles SET enabled=?,revision=?,updated_at=? WHERE voice_id=?",
                    (int(body.enabled), revision, now.timestamp(), str(identifier)),
                )
                action = "voice.enabled" if body.enabled else "voice.disabled"
                store.audit(
                    connection,
                    actor,
                    voice.child_id,
                    "voice_profile",
                    identifier,
                    action,
                    ("enabled",),
                    revision,
                    request_id,
                    now,
                )
                if not body.enabled:
                    remember_voice_disabled(connection, identifier, revision)
            changed = store.profile(connection, identifier)
            if changed is None:
                raise store.missing()
            try:
                scope = scope_for(connection, self.access, session, voice.child_id, now)
            except ProductError:
                if body.enabled:
                    raise
                return changed.voice.model_copy(
                    update={
                        "enabled": False,
                        "status": "unavailable",
                        "source_sample_ids": (),
                        "safety_report_id": None,
                        "disabled_reason": "声线已停用，当前必要服务同意不可用。",
                    }
                )
            return self.status(connection, scope, changed, gateway, now)

    def preview(self, session: ActiveSession, child: UUID, reference: VoiceReference) -> RenderedAudio:
        preset = find_preset(reference.voice_id)
        if preset is not None:

            def authorize_preset(selected: MandarinPreset) -> str:
                with transaction(self.access.settings) as connection:
                    scope = scope_for(connection, self.access, session, child, self.access.clock())
                    self._require_preset(scope, selected, reference.voice_version)
                    return scope.workspace.activity.data_origin

            origin = authorize_preset(preset)
            result = self.renderer.render(PREVIEW_TEXT, preset, origin=origin)
            if authorize_preset(preset) != origin:
                raise not_ready("普通话预设的当前资料来源已变化，请重新试听。")
            return result

        gateway = VoiceGateway.configured()

        def authorize() -> store.Profile | None:
            current_gateway = VoiceGateway.configured()
            with transaction(self.access.settings) as connection:
                return self.require_voice(connection, session, child, reference, current_gateway)

        found = authorize()
        if found is None or gateway is None or gateway.approval != found.inputs.approval:
            raise unavailable()
        return self.render_personal(gateway, found, reference, uuid4(), PREVIEW_TEXT, authorize)

    @staticmethod
    def render_personal(
        gateway: VoiceGateway,
        profile: store.Profile,
        reference: VoiceReference,
        request_id: UUID,
        text: str,
        authorize: Callable[[], store.Profile | None],
        *,
        expression: UUID | None = None,
        confirmed_revision: int | None = None,
    ) -> RenderedAudio:
        def verify() -> None:
            require_same_voice(profile, authorize())

        if (profile.voice.voice_id, profile.voice.version_id) != (reference.voice_id, reference.voice_version):
            raise not_ready("所选声线版本已变更，请重新选择。")

        return gateway.render(
            RenderRequest(
                job_id=profile.job,
                approval_ref=gateway.approval.approval_ref,
                model_ref=profile.safety.model_ref,
                request_id=request_id,
                text=text,
                usage="preview" if expression is None else "confirmed_expression",
                expression_id=expression,
                confirmed_revision=confirmed_revision,
            ),
            verify,
        )
