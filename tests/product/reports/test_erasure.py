from dataclasses import dataclass, replace
from datetime import timedelta
from functools import cached_property
from sqlite3 import IntegrityError

from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

from shenban.product.access import ProductAccess
from shenban.product.children.models import ChildView
from shenban.product.database import ProductSettings, connect
from shenban.product.deletion_requests.models import DeletionPreview, DeletionReceipt, ImpactEntry, PreviewRequest
from shenban.product.identity import issue_credential
from shenban.product.identity.models import Role
from shenban.product.notifications.worker import deliver_next_report
from shenban.product.recovery.replay import replay
from shenban.product.reports.models import ReportVersion
from shenban.product.responses import ApiReply
from tests.product.deletion_requests.support import REQUESTS, wait_for_deletion
from tests.product.report_exports.support import ReportExportCase
from tests.product.reports.test_review import install_qualifications
from tests.product.support import ChildFixture, ProductTestCase


@dataclass(frozen=True)
class ReportHistory:
    delivered: ReportVersion
    pending: ReportVersion
    draft: ReportVersion
    draft_receipt: str


class ReportErasureTests(ReportExportCase):
    @cached_property
    def application(self) -> FastAPI:
        self.settings = replace(self.settings, login_attempts_per_minute=10)
        return super().application

    def saved_draft(self, path: str, revision: int, conclusion: str) -> tuple[ReportVersion, str]:
        headers = self.staff.headers(self.org_id)
        reply = self.staff.client.patch(
            f"{path}/draft", json={"expectedRevision": revision, "conclusion": conclusion}, headers=headers
        )
        self.assertEqual(reply.status_code, 200, reply.text)
        return ApiReply[ReportVersion].model_validate_json(reply.content).data, headers["Idempotency-Key"]

    def signed(self, path: str, draft: ReportVersion) -> ReportVersion:
        current = draft
        for actor, action in ((self.staff, "submit"), (self.reviewer, "approve")):
            reply = actor.client.post(
                f"{path}/review",
                json={"version": draft.version, "expectedRevision": current.revision, "action": action},
                headers=actor.headers(self.org_id),
            )
            self.assertEqual(reply.status_code, 200, reply.text)
            current = ApiReply[ReportVersion].model_validate_json(reply.content).data
        reply = self.signer.client.post(
            f"{path}/sign",
            json={
                "version": draft.version,
                "expectedRevision": current.revision,
                "snapshotHash": current.snapshot_hash,
            },
            headers=self.signer.headers(self.org_id),
        )
        self.assertEqual(reply.status_code, 200, reply.text)
        result = ApiReply[ReportVersion].model_validate_json(reply.content).data
        self.assertEqual((result.status, result.report_version_id), ("signed", draft.report_version_id))
        self.assertIsNotNone(result.notification_event_id)
        deliver_next_report(ProductAccess(self.settings, lambda: self.now))
        return result

    def report_history(self, report_id: str) -> ReportHistory:
        path = f"/api/v1/reports/{report_id}"
        draft, _ = self.saved_draft(path, 1, "隔离工程测试中的初版观察")
        delivered = self.signed(path, draft)
        correction, _ = self.saved_draft(path, delivered.revision, "隔离工程测试中的更正观察")
        pending = self.signed(path, correction)
        working, receipt = self.saved_draft(path, pending.revision, "供整档核验的工作草稿")
        self.assertEqual((working.version, working.status), (3, "draft"))
        return ReportHistory(delivered, pending, working, receipt)

    def another_report(self) -> str:
        with connect(self.settings) as conn:
            guardian_id = self._seed_identity(conn, "虚构对照监护人", Role.GUARDIAN)
            child_id, relationship_id = self._seed_family(conn, guardian_id)
        self._control_grants(guardian_id, child_id, relationship_id)
        account = self.login(issue_credential(self.settings, guardian_id, clock=lambda: self.now))
        reply = account.client.get(f"/api/v1/children/{child_id}")
        self.assertEqual(reply.status_code, 200, reply.text)
        child = ApiReply[ChildView].model_validate_json(reply.content).data
        other = ChildFixture(account.client, guardian_id, account.csrf, child)
        configured = self.configure_grant(other, self.staff_actions)
        self.save_grant(other, self.org_id, configured)
        self.save_grant(
            other,
            self.org_id,
            configured.model_copy(
                update={"status": "active", "expected_revision": 1, "confirm_assessment_write": True}
            ),
        )
        self.assessment_id = self.create_task(self.scale, child_id)
        return self._complete_assessment()

    def copy_database(self, source: ProductSettings, name: str) -> ProductSettings:
        directory = self.root / name
        directory.mkdir(mode=0o700)
        copy = replace(source, database_path=directory / "state.sqlite3")
        with connect(source) as original, connect(copy) as destination:
            original.backup(destination)
        return copy

    def local_disposal_store(self) -> ProductSettings:
        local = replace(
            self.copy_database(self.settings, "local-disposal"),
            allow_synthetic_data=True,
            guardian_gateway_url=None,
            guardian_gateway_token=None,
            erasure_ledger_path=self.root / "ledger.sqlite3",
        )
        with connect(local) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE identity_users SET identity_provider='local_research',identity_subject=user_id")
            (invitation_guard,) = conn.execute(
                "SELECT sql FROM sqlite_schema WHERE name='product_member_invitation_immutable'"
            ).fetchone()
            conn.execute("DROP TRIGGER product_member_invitation_immutable")
            for table in (
                "product_children",
                "product_consents",
                "product_organizations",
                "product_member_invitations",
            ):
                conn.execute(f"UPDATE {table} SET data_origin='synthetic' WHERE data_origin='real'")
            conn.execute(invitation_guard)
        return local

    def local_owner(self, client: TestClient) -> ChildFixture:
        actor = self.family.actor_id
        credential = issue_credential(self.settings, actor, clock=lambda: self.now).credential
        login = client.post("/api/v1/session/login", json={"credential": credential})
        self.assertEqual(login.status_code, 200, login.text)
        return ChildFixture(client, actor, login.json()["meta"]["csrfToken"], self.family.child)

    def verify_deletion(self, owner: ChildFixture, scope: PreviewRequest) -> Response:
        credential = issue_credential(self.settings, owner.actor_id, clock=lambda: self.now).credential
        reply: Response = owner.client.post(
            f"{REQUESTS}/verification",
            json={**scope.model_dump(mode="json", by_alias=True), "credential": credential},
            headers=owner.headers(),
        )
        return reply

    def delete_profile(self, owner: ChildFixture, scope: PreviewRequest, verified: Response) -> Response:
        self.assertEqual(verified.status_code, 201, verified.text)
        reply: Response = owner.client.post(
            REQUESTS,
            json={
                **scope.model_dump(mode="json", by_alias=True),
                "reason": "在隔离测试库核对报告整档处置",
                "guardianProofRef": verified.json()["data"]["guardianProofRef"],
            },
            headers=owner.headers(),
        )
        return reply

    def assert_history(self, settings: ProductSettings, history: ReportHistory, *, retained: bool) -> None:
        first, second, draft = history.delivered, history.pending, history.draft
        report_id = str(first.report_id)
        delivered, pending = str(first.notification_event_id), str(second.notification_event_id)
        with connect(settings) as conn:
            versions = conn.execute(
                "SELECT report_version_id,version,status FROM product_report_versions "
                "WHERE report_id=? ORDER BY version",
                (report_id,),
            ).fetchall()
            expected = [
                (str(first.report_version_id), 1, "signed"),
                (str(second.report_version_id), 2, "signed"),
                (str(draft.report_version_id), 3, "draft"),
            ]
            self.assertEqual(versions, expected if retained else [])
            operations = conn.execute(
                "SELECT operation_id FROM product_report_operations WHERE report_id=?", (report_id,)
            ).fetchall()
            self.assertEqual(len(operations), 9 if retained else 0)
            self.assertEqual((history.draft_receipt,) in operations, retained)
            source = conn.execute(
                "SELECT 1 FROM product_assessment_report_drafts WHERE report_draft_id=?", (report_id,)
            ).fetchone()
            self.assertEqual(source is not None, retained)
            outbox = conn.execute(
                "SELECT event_id,resource_id,delivered_at IS NOT NULL FROM product_outbox "
                "WHERE child_id=? AND event_type='report.signed' ORDER BY resource_version",
                (str(first.child_id),),
            ).fetchall()
            self.assertEqual(
                outbox,
                [(delivered, str(first.report_version_id), 1), (pending, str(second.report_version_id), 0)]
                if retained
                else [],
            )
            for table, event in (
                ("product_notifications", delivered),
                ("product_report_notification_retries", pending),
            ):
                saved = conn.execute(f"SELECT event_id FROM {table} WHERE event_id IN (?,?)", (delivered, pending))
                self.assertEqual(saved.fetchall(), [(event,)] if retained else [], table)

    def export_report(self, report: ReportVersion) -> str:
        version_id = str(report.report_version_id)
        reply = self.staff.client.post(
            "/api/v1/exports",
            headers=self.staff.headers(self.org_id),
            json={
                "resourceType": "report_versions",
                "childId": str(report.child_id),
                "filters": {"reportVersionId": version_id},
                "format": "json",
                "purpose": "核对整档处置中的报告附件",
            },
        )
        self.assertEqual(reply.status_code, 202, reply.text)
        export_id = str(reply.json()["data"]["exportId"])
        self.assertEqual(self.process_one(), export_id)
        download = self.staff.client.get(f"/api/v1/exports/{export_id}/download", headers=self.org_headers)
        self.assertEqual(download.status_code, 200, download.text)
        self.assertEqual(download.json()["report"]["reportVersionId"], version_id)
        return export_id

    def assert_export(self, settings: ProductSettings, report: ReportVersion, export_id: str | None) -> None:
        with connect(settings) as conn:
            rows = conn.execute(
                "SELECT export_id,status,json_extract(CAST(payload AS TEXT),'$.report.reportVersionId') "
                "FROM product_report_exports WHERE child_id=?",
                (str(report.child_id),),
            ).fetchall()
        self.assertEqual(rows, [(export_id, "completed", str(report.report_version_id))] if export_id else [])

    def test_signed_report_history_is_removed_live_and_from_old_backups(self) -> None:
        install_qualifications(self)
        with connect(self.settings) as conn:
            conn.execute(
                "CREATE TRIGGER block_correction_notice BEFORE UPDATE OF delivered_at ON product_outbox "
                "WHEN OLD.event_type='report.signed' AND OLD.resource_version=2 "
                "BEGIN SELECT RAISE(ABORT,'controlled delivery failure'); END"
            )
        target = self.report_history(self.report_id)
        self.allow_exports(600)
        target_export = self.export_report(target.delivered)
        retained = self.report_history(self.another_report())
        retained_export = self.export_report(retained.delivered)
        self.assert_history(self.settings, target, retained=True)
        self.assert_history(self.settings, retained, retained=True)
        scope = PreviewRequest(child_id=target.delivered.child_id, resource_types=("child_profile",))
        self.assertEqual(self.verify_deletion(self.family, scope).status_code, 503)

        self.settings = self.local_disposal_store()
        with ProductTestCase.client(self) as client:
            owner = self.local_owner(client)
            preview = client.post(
                f"{REQUESTS}/preview", json=scope.model_dump(mode="json", by_alias=True), headers=owner.headers()
            )
            self.assertEqual(preview.status_code, 200, preview.text)
            inventory = ApiReply[DeletionPreview].model_validate_json(preview.content).data.impact_summary.inventory
            self.assertIn(ImpactEntry(resource="assessment_report_versions", count=3), inventory)
            self.assertEqual([item.count for item in inventory if item.resource == "report_exports"], [1])
            proof = self.verify_deletion(owner, scope)
            with connect(self.settings) as conn:
                conn.execute(
                    "UPDATE product_report_versions SET revision=revision+1,"
                    "snapshot_json=json_set(snapshot_json,'$.revision',revision+1) WHERE report_version_id=?",
                    (str(target.draft.report_version_id),),
                )
            denied = self.delete_profile(owner, scope, proof)
            self.assertEqual(denied.status_code, 403, denied.text)
            self.assertEqual(denied.json()["error"]["code"], "DELETION_PROOF_INVALID")

            proof = self.verify_deletion(owner, scope)
            with connect(self.settings) as conn:
                conn.execute(
                    "UPDATE product_report_exports SET revision=revision+1 WHERE export_id=?",
                    (target_export,),
                )
            denied = self.delete_profile(owner, scope, proof)
            self.assertEqual(denied.status_code, 403, denied.text)
            self.assertEqual(denied.json()["error"]["code"], "DELETION_PROOF_INVALID")

            old = self.copy_database(self.settings, "before-disposal")
            legacy = self.copy_database(self.settings, "before-report-tables")
            with connect(legacy) as conn:
                conn.execute("DELETE FROM product_outbox WHERE event_type='report.signed'")
                conn.execute("DROP TABLE product_report_exports")
                conn.execute("DROP TABLE product_report_operations")
                conn.execute("DROP TABLE product_report_versions")
            residual = self.copy_database(self.settings, "with-report-event-residue")
            with connect(residual) as conn:
                conn.execute(
                    "CREATE TRIGGER retain_report_event BEFORE DELETE ON product_outbox "
                    "WHEN OLD.event_type='report.signed' AND OLD.resource_version=2 "
                    "BEGIN SELECT RAISE(IGNORE); END"
                )

            self.now += timedelta(minutes=1)
            accepted = self.delete_profile(owner, scope, self.verify_deletion(owner, scope))
            self.assertEqual(accepted.status_code, 202, accepted.text)
            job = ApiReply[DeletionReceipt].model_validate_json(accepted.content).data.job
            result = wait_for_deletion(self, owner, job.job_id)
            self.assertEqual(result.status, "succeeded", result.error_code)
            self.assert_history(self.settings, target, retained=False)
            self.assert_history(self.settings, retained, retained=True)
            self.assert_export(self.settings, target.delivered, None)
            self.assert_export(self.settings, retained.delivered, retained_export)

        self.assert_export(old, target.delivered, target_export)
        self.assert_export(old, retained.delivered, retained_export)
        self.assertEqual(replay(old, clock=lambda: self.now), 1)
        self.assert_history(old, target, retained=False)
        self.assert_history(old, retained, retained=True)
        self.assert_export(old, target.delivered, None)
        self.assert_export(old, retained.delivered, retained_export)
        self.assertEqual(replay(old, clock=lambda: self.now), 0)
        self.assertEqual(replay(legacy, clock=lambda: self.now), 1)
        with self.assertRaisesRegex(IntegrityError, "签发事件"):
            replay(residual, clock=lambda: self.now)
        with connect(residual) as conn:
            conn.execute("DROP TRIGGER retain_report_event")
        self.assertEqual(replay(residual, clock=lambda: self.now), 1)
        self.assert_history(residual, target, retained=False)
        self.assert_history(residual, retained, retained=True)
