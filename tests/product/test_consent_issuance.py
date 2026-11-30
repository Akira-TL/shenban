from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

from shenban.product.children.models import ChildProfile, ChildView, CreateChildRequest, PrepareConsentRequest
from shenban.product.children.onboarding.fixtures import issue_synthetic_permission
from shenban.product.consents.issuance.models import ConsentPolicy, ConsentPolicySnapshot
from shenban.product.consents.issuance.service import issue_synthetic_consent_permission
from shenban.product.database import connect
from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role

from .support import ChildFixture, ProductTestCase


class ConsentIssuanceTests(ProductTestCase):
    def additional_child(self, fixture: ChildFixture) -> ChildView:
        profile = ChildProfile(nickname="另一位虚构儿童", age_years=6)
        permission = issue_synthetic_permission(self.settings, fixture.actor_id, profile, clock=lambda: self.now)
        operation_id = uuid4()
        body = PrepareConsentRequest(
            operation_id=operation_id,
            profile=profile,
            verification_ref=permission.verification_ref,
            policy_version=permission.policy_version,
            service=True,
        )
        headers = fixture.headers(str(operation_id))
        prepared = fixture.client.post(
            "/api/v1/onboarding/consents", json=body.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(prepared.status_code, 201)
        child = CreateChildRequest(
            nickname=profile.nickname,
            age_years=profile.age_years,
            verification_ref=permission.verification_ref,
            consent_id=prepared.json()["data"]["consentId"],
        )
        response = fixture.client.post(
            "/api/v1/children", json=child.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(response.status_code, 201)
        return ChildView.model_validate(response.json()["data"])

    def test_professional_role_cannot_read_or_add_guardian_consents(self) -> None:
        fixture = self.registered_child()
        issued = provision_identity(self.settings, "专业身份用途隔离", (Role.THERAPIST,), clock=lambda: self.now)
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        own = fixture.client.get(path).json()["data"][0]
        permission = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "model_improvement", clock=lambda: self.now
        )
        with self.client() as professional:
            login = professional.post("/api/v1/session/login", json={"credential": issued.credential})
            self.assertEqual(login.status_code, 200)
            self.assertEqual(
                professional.get(f"{path}/context", params={"purpose": "model_improvement"}).status_code, 403
            )
            self.assertEqual(professional.get(f"/api/v1/consents/{own['consentId']}/policy").status_code, 403)
            response = professional.post(
                path,
                json={
                    "purpose": "model_improvement",
                    "policyVersion": permission.policy_version,
                    "evidenceRef": permission.evidence_ref,
                },
                headers={"X-CSRF-Token": login.json()["meta"]["csrfToken"], "Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(response.status_code, 403)

    def test_expired_or_invalid_evidence_and_unknown_fields_do_not_create_consent(self) -> None:
        fixture = self.registered_child()
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        permission = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "model_improvement", clock=lambda: self.now
        )
        body = {
            "purpose": "model_improvement",
            "policyVersion": permission.policy_version,
            "evidenceRef": permission.evidence_ref,
        }
        for patch in (
            {"evidenceRef": ""},
            {"evidenceRef": "x" * 257},
            {"purpose": "unknown"},
            {"expiresAt": "2026-12-02T08:00:00"},
            {"guardianId": fixture.actor_id},
        ):
            with self.subTest(fields=tuple(patch)):
                self.assertEqual(
                    fixture.client.post(path, json={**body, **patch}, headers=fixture.headers()).status_code, 422
                )
        self.assertEqual(fixture.client.post(path, json=body, headers={"X-CSRF-Token": fixture.csrf}).status_code, 422)
        with self.client() as anonymous:
            self.assertEqual(anonymous.get(f"{path}/context", params={"purpose": "model_improvement"}).status_code, 401)
            self.assertEqual(anonymous.post(path, json=body, headers=fixture.headers()).status_code, 401)
        self.now += timedelta(minutes=31)
        self.assertEqual(fixture.client.post(path, json=body, headers=fixture.headers()).status_code, 403)
        context = fixture.client.get(f"{path}/context", params={"purpose": "model_improvement"}).json()["data"]
        self.assertIsNone(context["currentConsent"])
        self.assertEqual(context["currentRevision"], 0)

    def test_evidence_cannot_be_reused_with_a_new_key_and_archived_children_cannot_add_purpose(self) -> None:
        fixture = self.registered_child()
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        permission = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "model_improvement", clock=lambda: self.now
        )
        body = {
            "purpose": "model_improvement",
            "policyVersion": permission.policy_version,
            "evidenceRef": permission.evidence_ref,
        }
        headers = fixture.headers()
        created = fixture.client.post(path, json=body, headers=headers)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(fixture.client.post(path, json=body, headers=fixture.headers()).status_code, 403)
        pending = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "recognition_adaptation", clock=lambda: self.now
        )
        archived = fixture.client.post(
            f"/api/v1/children/{fixture.child.child_id}/archive",
            json={"reason": "关闭活动列表", "expectedRevision": 1},
            headers=fixture.headers(),
        )
        self.assertEqual(archived.status_code, 200)
        result = fixture.client.post(
            path,
            json={
                "purpose": "recognition_adaptation",
                "policyVersion": pending.policy_version,
                "evidenceRef": pending.evidence_ref,
            },
            headers=fixture.headers(),
        )
        self.assertEqual(result.status_code, 404)
        self.assertEqual(fixture.client.post(path, json=body, headers=headers).status_code, 201)
        operation_id = created.json()["meta"]["operationId"]
        self.assertEqual(
            fixture.client.get(
                f"/api/v1/consent-operations/{operation_id}", params={"childId": fixture.child.child_id}
            ).status_code,
            200,
        )

    def test_different_policy_content_cannot_replace_an_existing_immutable_version(self) -> None:
        fixture = self.registered_child()
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        permission = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "model_improvement", clock=lambda: self.now
        )
        body = {
            "purpose": "model_improvement",
            "policyVersion": permission.policy_version,
            "evidenceRef": permission.evidence_ref,
        }
        first = fixture.client.post(path, json=body, headers=fixture.headers())
        self.assertEqual(first.status_code, 201)
        consent_id = first.json()["data"]["consentId"]
        snapshot = ConsentPolicySnapshot.model_validate(
            fixture.client.get(f"/api/v1/consents/{consent_id}/policy").json()["data"]
        )
        historical = ConsentPolicy.model_validate(snapshot.model_dump(exclude={"consent_id", "child_id"}))
        historical = historical.model_copy(
            update={"documents": (historical.documents[0].model_copy(update={"text": "预升级版本的已记录正文"}),)}
        )
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_consent_policy_snapshots SET policy_json = ? WHERE consent_id = ?",
                (historical.model_dump_json(by_alias=True), consent_id),
            )
        fresh = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "model_improvement", clock=lambda: self.now
        )
        result = fixture.client.post(path, json={**body, "evidenceRef": fresh.evidence_ref}, headers=fixture.headers())
        self.assertEqual(result.status_code, 409)
        actual = fixture.client.get(f"{path}/context", params={"purpose": "model_improvement"}).json()["data"]
        self.assertEqual(actual["currentConsent"]["consentId"], consent_id)
        self.assertEqual(actual["currentRevision"], 1)
        retained = fixture.client.get(f"/api/v1/consents/{consent_id}/policy").json()["data"]
        self.assertEqual(retained["documents"][0]["text"], "预升级版本的已记录正文")

    def test_retry_and_recovery_are_scoped_to_actor_and_child(self) -> None:
        fixture = self.registered_child()
        second = self.additional_child(fixture)
        other = self.registered_child()
        headers = fixture.headers()
        operation_id = headers["Idempotency-Key"]
        created_ids: list[str] = []
        for child_id in (fixture.child.child_id, second.child_id):
            permission = issue_synthetic_consent_permission(
                self.settings, fixture.actor_id, child_id, "model_improvement", clock=lambda: self.now
            )
            body = {
                "purpose": "model_improvement",
                "policyVersion": permission.policy_version,
                "evidenceRef": permission.evidence_ref,
            }
            path = f"/api/v1/children/{child_id}/consents"
            first = fixture.client.post(path, json=body, headers=headers)
            self.assertEqual(first.status_code, 201)
            replay = fixture.client.post(path, json=body, headers=headers)
            self.assertEqual(replay.json()["data"], first.json()["data"])
            changed = fixture.client.post(
                path, json={**body, "expiresAt": (self.now + timedelta(days=1)).isoformat()}, headers=headers
            )
            self.assertEqual(changed.status_code, 409)
            created_ids.append(first.json()["data"]["consentId"])
            operation_path = f"/api/v1/consent-operations/{operation_id}"
            with self.client() as restored:
                restored.cookies.update(fixture.client.cookies)
                result = restored.get(operation_path, params={"childId": child_id})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()["data"]["result"]["consentId"], first.json()["data"]["consentId"])
            self.assertEqual(other.client.get(operation_path, params={"childId": child_id}).status_code, 404)
            self.assertEqual(other.client.get(f"/api/v1/consents/{created_ids[-1]}/policy").status_code, 404)
        self.assertNotEqual(created_ids[0], created_ids[1])
        self.assertEqual(fixture.client.get(f"/api/v1/consent-operations/{operation_id}").status_code, 422)

    def test_duplicate_concurrent_confirmations_return_one_committed_consent(self) -> None:
        fixture = self.registered_child()
        permission = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "model_improvement", clock=lambda: self.now
        )
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        body = {
            "purpose": "model_improvement",
            "policyVersion": permission.policy_version,
            "evidenceRef": permission.evidence_ref,
        }
        headers = fixture.headers()

        def submit(_: int) -> tuple[int, str]:
            result = fixture.client.post(path, json=body, headers=headers)
            return result.status_code, result.json().get("data", {}).get("consentId", "")

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(submit, range(4)))
        self.assertEqual([status for status, _ in results], [201, 201, 201, 201])
        self.assertEqual(len({identifier for _, identifier in results}), 1)
        context = fixture.client.get(f"{path}/context", params={"purpose": "model_improvement"}).json()["data"]
        self.assertEqual(context["currentRevision"], 1)

    def test_guardian_can_add_an_independent_optional_consent_without_changing_service(self) -> None:
        fixture = self.registered_child()
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        service = fixture.client.get(path).json()["data"][0]
        context = fixture.client.get(f"{path}/context", params={"purpose": "model_improvement"})
        self.assertEqual(context.status_code, 200)
        self.assertTrue(context.json()["data"]["available"])
        self.assertEqual(context.json()["data"]["dataOrigin"], "synthetic")
        self.assertIsNone(context.json()["data"]["currentConsent"])
        self.assertEqual(context.json()["data"]["currentRevision"], 0)

        permission = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "model_improvement", clock=lambda: self.now
        )
        created = fixture.client.post(
            path,
            json={
                "purpose": "model_improvement",
                "policyVersion": context.json()["data"]["policyVersion"],
                "evidenceRef": permission.evidence_ref,
            },
            headers=fixture.headers(),
        )
        self.assertEqual(created.status_code, 201)
        result = created.json()["data"]
        self.assertEqual(result["childId"], fixture.child.child_id)
        self.assertEqual(result["guardianId"], fixture.actor_id)
        self.assertEqual(result["purpose"], "model_improvement")
        self.assertEqual(result["dataOrigin"], "synthetic")
        self.assertEqual(result["revision"], 1)
        document = fixture.client.get(f"/api/v1/consents/{result['consentId']}/policy")
        self.assertEqual(document.status_code, 200)
        self.assertEqual(document.json()["data"]["consentId"], result["consentId"])
        self.assertEqual(document.json()["data"]["childId"], fixture.child.child_id)
        current = fixture.client.get(f"{path}/context", params={"purpose": "model_improvement"})
        self.assertEqual(current.json()["data"]["currentConsent"]["consentId"], result["consentId"])
        self.assertEqual(current.json()["data"]["currentRevision"], 1)
        unchanged = next(value for value in fixture.client.get(path).json()["data"] if value["purpose"] == "service")
        self.assertEqual(unchanged, service)

    def test_renewal_preserves_old_policy_and_revoking_new_consent_never_restores_the_old_one(self) -> None:
        fixture = self.registered_child()
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        old = fixture.client.get(path).json()["data"][0]
        old_policy = fixture.client.get(f"/api/v1/consents/{old['consentId']}/policy")
        self.assertEqual(old_policy.status_code, 200)
        context = fixture.client.get(f"{path}/context", params={"purpose": "service"}).json()["data"]
        self.assertNotEqual(old_policy.json()["data"]["policyVersion"], context["policyVersion"])
        permission = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "service", clock=lambda: self.now
        )
        body = {
            "purpose": "service",
            "policyVersion": permission.policy_version,
            "evidenceRef": permission.evidence_ref,
        }
        headers = fixture.headers()
        response = fixture.client.post(path, json=body, headers=headers)
        self.assertEqual(response.status_code, 201)
        fresh = response.json()["data"]
        self.assertNotEqual(fresh["consentId"], old["consentId"])
        current = fixture.client.get(path).json()["data"]
        self.assertEqual([value["consentId"] for value in current], [fresh["consentId"]])
        history = fixture.client.get(path, params={"includeHistory": "true"}).json()["data"]
        self.assertEqual({value["consentId"] for value in history}, {old["consentId"], fresh["consentId"]})
        self.assertEqual(
            fixture.client.get(f"/api/v1/consents/{old['consentId']}/policy").json()["data"], old_policy.json()["data"]
        )
        withdrawn = fixture.client.post(
            f"/api/v1/consents/{fresh['consentId']}/revoke",
            json={"reason": "撤回当前版本", "expectedRevision": 1},
            headers=fixture.headers(),
        )
        self.assertEqual(withdrawn.status_code, 200)
        replay = fixture.client.post(path, json=body, headers=headers)
        self.assertEqual(replay.status_code, 201)
        self.assertEqual(replay.json()["data"]["consentId"], fresh["consentId"])
        actual = fixture.client.get(f"{path}/context", params={"purpose": "service"}).json()["data"]
        self.assertIsNotNone(actual["currentConsent"]["revokedAt"])
        self.assertEqual(
            fixture.client.get(f"/api/v1/children/{fixture.child.child_id}").json()["data"]["capabilities"], []
        )

    def test_permission_cannot_be_moved_to_another_child_or_purpose(self) -> None:
        fixture = self.registered_child()
        other = self.additional_child(fixture)
        permission = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "model_improvement", clock=lambda: self.now
        )
        body = {
            "purpose": "model_improvement",
            "policyVersion": permission.policy_version,
            "evidenceRef": permission.evidence_ref,
        }
        denied = fixture.client.post(
            f"/api/v1/children/{other.child_id}/consents", json=body, headers=fixture.headers()
        )
        self.assertEqual(denied.status_code, 403)
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        wrong = fixture.client.get(f"{path}/context", params={"purpose": "recognition_adaptation"}).json()["data"]
        denied = fixture.client.post(
            path,
            json={**body, "purpose": "recognition_adaptation", "policyVersion": wrong["policyVersion"]},
            headers=fixture.headers(),
        )
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(fixture.client.post(path, json=body, headers=fixture.headers()).status_code, 201)
        self.assertIsNone(
            fixture.client.get(
                f"/api/v1/children/{other.child_id}/consents/context", params={"purpose": "model_improvement"}
            ).json()["data"]["currentConsent"]
        )

    def test_revocation_invalidates_earlier_unsubmitted_evidence_and_fresh_evidence_is_required(self) -> None:
        fixture = self.registered_child()
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        old = fixture.client.get(path).json()["data"][0]
        pending = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "service", clock=lambda: self.now
        )
        response = fixture.client.post(
            f"/api/v1/consents/{old['consentId']}/revoke",
            json={"reason": "撤回后不沿用旧确认", "expectedRevision": 1},
            headers=fixture.headers(),
        )
        self.assertEqual(response.status_code, 200)
        body = {"purpose": "service", "policyVersion": pending.policy_version, "evidenceRef": pending.evidence_ref}
        self.assertEqual(fixture.client.post(path, json=body, headers=fixture.headers()).status_code, 403)
        self.assertEqual(
            fixture.client.get(f"/api/v1/children/{fixture.child.child_id}").json()["data"]["capabilities"], []
        )
        fresh = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "service", clock=lambda: self.now
        )
        self.assertEqual(
            fixture.client.post(
                path, json={**body, "evidenceRef": fresh.evidence_ref}, headers=fixture.headers()
            ).status_code,
            201,
        )
        self.assertIn(
            "expression.text",
            fixture.client.get(f"/api/v1/children/{fixture.child.child_id}").json()["data"]["capabilities"],
        )

    def test_voice_synthesis_requires_independent_speaker_evidence(self) -> None:
        fixture = self.registered_child()
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        guardian_only = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "voice_synthesis", clock=lambda: self.now
        )
        body = {
            "purpose": "voice_synthesis",
            "policyVersion": guardian_only.policy_version,
            "evidenceRef": guardian_only.evidence_ref,
        }
        self.assertEqual(fixture.client.post(path, json=body, headers=fixture.headers()).status_code, 403)
        complete = issue_synthetic_consent_permission(
            self.settings,
            fixture.actor_id,
            fixture.child.child_id,
            "voice_synthesis",
            include_speaker_consent=True,
            clock=lambda: self.now,
        )
        result = fixture.client.post(
            path, json={**body, "evidenceRef": complete.evidence_ref}, headers=fixture.headers()
        )
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json()["data"]["purpose"], "voice_synthesis")
        self.assertNotIn(
            "expression.audio",
            fixture.client.get(f"/api/v1/children/{fixture.child.child_id}").json()["data"]["capabilities"],
        )

    def test_expiry_is_bound_to_evidence_and_expiration_does_not_select_older_service(self) -> None:
        fixture = self.registered_child()
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        expires_at = self.now + timedelta(hours=1)
        permission = issue_synthetic_consent_permission(
            self.settings,
            fixture.actor_id,
            fixture.child.child_id,
            "service",
            expires_at=expires_at,
            clock=lambda: self.now,
        )
        body = {
            "purpose": "service",
            "policyVersion": permission.policy_version,
            "evidenceRef": permission.evidence_ref,
        }
        self.assertEqual(fixture.client.post(path, json=body, headers=fixture.headers()).status_code, 403)
        created = fixture.client.post(
            path, json={**body, "expiresAt": expires_at.isoformat()}, headers=fixture.headers()
        )
        self.assertEqual(created.status_code, 201)
        self.now = expires_at
        self.assertEqual(
            fixture.client.get(f"/api/v1/children/{fixture.child.child_id}").json()["data"]["capabilities"], []
        )
