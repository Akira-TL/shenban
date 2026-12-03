from dataclasses import replace
from datetime import date, timedelta
from functools import cached_property

from fastapi import FastAPI

from shenban.product.database import connect
from shenban.product.grants.models import GrantScope
from shenban.product.identity import issue_credential
from shenban.product.identity.models import Role
from shenban.product.overview.models import ChildOverview
from shenban.product.recovery.ledger import stage_restore
from shenban.product.reports.models import ReportVersion
from shenban.product.responses import ApiReply
from tests.product.reports.support import ReportCase
from tests.product.reports.test_review import install_qualifications


class ReportOverviewTests(ReportCase):
    staff_actions: tuple[GrantScope, ...] = (*ReportCase.staff_actions, "progress.read")

    @cached_property
    def application(self) -> FastAPI:
        self.settings = replace(self.settings, erasure_ledger_path=self.root / "erasure.sqlite3")
        return super().application

    @property
    def child_path(self) -> str:
        return f"/api/v1/children/{self.family.child.child_id}"

    def overview(self, *, organization: bool = False, day: date | None = None) -> ChildOverview:
        client = self.staff.client if organization else self.family.client
        params = {"start": day.isoformat(), "end": day.isoformat()} if day is not None else None
        response = client.get(
            f"{self.child_path}/overview", params=params, headers=self.org_headers if organization else None
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("虚构专业结论", response.text)
        return ApiReply[ChildOverview].model_validate_json(response.content).data

    def draft(self, conclusion: str, revision: int = 1) -> ReportVersion:
        response = self.staff.client.patch(
            f"/api/v1/reports/{self.report_id}/draft",
            json={"conclusion": conclusion, "expectedRevision": revision},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[ReportVersion].model_validate_json(response.content).data

    def sign(self, draft: ReportVersion) -> ReportVersion:
        path = f"/api/v1/reports/{self.report_id}"
        revision = draft.revision
        for action, actor in (("submit", self.staff), ("approve", self.reviewer)):
            response = actor.client.post(
                f"{path}/review",
                json={"version": draft.version, "expectedRevision": revision, "action": action},
                headers=actor.headers(self.org_id),
            )
            self.assertEqual(response.status_code, 200, response.text)
            draft = ApiReply[ReportVersion].model_validate_json(response.content).data
            revision = draft.revision
        signed = self.signer.client.post(
            f"{path}/sign",
            json={"version": draft.version, "expectedRevision": revision, "snapshotHash": draft.snapshot_hash},
            headers=self.signer.headers(self.org_id),
        )
        self.assertEqual(signed.status_code, 200, signed.text)
        return ApiReply[ReportVersion].model_validate_json(signed.content).data

    def test_selects_latest_signed_revision_in_requested_period(self) -> None:
        draft = self.draft("虚构专业结论：首次签发")
        pending = self.overview()
        self.assertEqual((pending.report_status, pending.recent_report_id), ("unavailable", None))
        install_qualifications(self)
        first = self.sign(draft)
        correction = self.draft("虚构专业结论：更正后签发", first.revision)
        self.assertEqual(self.overview().recent_report_id, first.report_version_id)
        latest = self.sign(correction)
        self.assertEqual(latest.version, 2)
        self.assertEqual(latest.signed_at, first.signed_at)
        self.assertNotEqual(latest.report_version_id, latest.report_id)

        data = self.overview()
        self.assertEqual((data.report_status, data.recent_report_id), ("available", latest.report_version_id))
        for day in (latest.period.start, latest.period.end):
            self.assertEqual(self.overview(day=day).recent_report_id, latest.report_version_id)
        for day in (latest.period.start - timedelta(days=1), latest.period.end + timedelta(days=1)):
            outside = self.overview(day=day)
            self.assertEqual((outside.report_status, outside.recent_report_id), ("unavailable", None))

        exact = self.family.client.get(f"/api/v1/report-versions/{data.recent_report_id}")
        self.assertEqual(exact.status_code, 200, exact.text)
        snapshot = ApiReply[ReportVersion].model_validate_json(exact.content).data
        self.assertEqual(snapshot, latest.model_copy(update={"actions": ()}))

        with connect(self.settings) as conn:
            other_guardian_id = self._seed_identity(conn, "虚构对照监护人", Role.GUARDIAN)
            other_child_id, _ = self._seed_family(conn, other_guardian_id)
        self.now += timedelta(minutes=1)
        other = self.login(issue_credential(self.settings, other_guardian_id, clock=lambda: self.now))
        response = other.client.get(f"/api/v1/children/{other_child_id}/overview")
        self.assertEqual(response.status_code, 200, response.text)
        other_child = ApiReply[ChildOverview].model_validate_json(response.content).data
        self.assertEqual(str(other_child.child_id), other_child_id)
        self.assertEqual((other_child.report_status, other_child.recent_report_id), ("unavailable", None))
        denied = other.client.get(f"{self.child_path}/overview")
        self.assertEqual(denied.status_code, 404, denied.text)
        self.assertNotIn("data", denied.json())

    def test_progress_scope_keeps_metrics_after_report_scope_is_removed(self) -> None:
        install_qualifications(self)
        signed = self.sign(self.draft("虚构专业结论：机构读取范围"))
        before = self.overview(organization=True)
        self.assertEqual(before.recent_report_id, signed.report_version_id)

        progress = self.configure_grant(self.family, ("progress.read",))
        self.save_grant(self.family, self.org_id, progress.model_copy(update={"expected_revision": 2}))
        self.save_grant(
            self.family, self.org_id, progress.model_copy(update={"status": "active", "expected_revision": 3})
        )
        blocked = self.staff.client.get(f"/api/v1/report-versions/{signed.report_version_id}", headers=self.org_headers)
        self.assertEqual(blocked.status_code, 403, blocked.text)
        after = self.overview(organization=True)
        self.assertEqual((after.report_status, after.recent_report_id), ("unavailable", None))
        self.assertEqual(after.metrics, before.metrics)
        self.assertEqual(self.overview().recent_report_id, signed.report_version_id)

    def test_pending_erasure_restore_hides_report_reference(self) -> None:
        install_qualifications(self)
        signed = self.sign(self.draft("虚构专业结论：删除清单重放"))
        before = self.overview()
        self.assertEqual(before.recent_report_id, signed.report_version_id)

        with connect(self.settings) as conn:
            stage_restore(conn)

        exact = self.family.client.get(f"/api/v1/report-versions/{signed.report_version_id}")
        self.assertEqual(exact.status_code, 503, exact.text)
        after = self.overview()
        self.assertEqual((after.report_status, after.recent_report_id), ("unavailable", None))
        self.assertEqual(after.metrics, before.metrics)
