import os
import sqlite3
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import UUID, uuid4

from pydantic import ValidationError

from shenban.product.assessment_scales.catalog import AssessmentScales
from shenban.product.assessment_scales.models import (
    AssessmentType,
    ScaleApproval,
    ScaleOption,
    ScaleSnapshot,
    ScaleWithdrawal,
    ScaleWithdrawalReceipt,
)
from shenban.product.assessment_scales.publisher import LocalAssessmentScalePublisher
from shenban.product.database import ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin
from tests.product.assessment_scales.support import (
    engineering_approval,
    engineering_scale,
    publish_demo_scales,
    write_material,
)


class AssessmentScaleTests(TestCase):
    def setUp(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.settings = ProductSettings(database_path=self.directory / "product.sqlite3", allow_synthetic_data=True)
        self.now = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)

    def test_catalog_only_offers_approved_versions_for_the_childs_origin_age_and_type(self) -> None:
        catalog = AssessmentScales(self.settings)
        with connect(self.settings) as conn:
            self.assertEqual(catalog.available(conn, origin="real", age_years=7, now=self.now), ())
            self.assertEqual(catalog.available(conn, origin="synthetic", age_years=7, now=self.now), ())

        articulation, expression, reassessment = publish_demo_scales(
            self.settings, self.directory, now=self.now, types=("articulation", "expression_social", "reassessment")
        )
        cases: tuple[tuple[UUID, AssessmentType, DataOrigin, int, datetime], ...] = (
            (uuid4(), "articulation", "synthetic", 7, self.now),
            (articulation.scale_version_id, "expression_social", "synthetic", 7, self.now),
            (articulation.scale_version_id, "articulation", "real", 7, self.now),
            (articulation.scale_version_id, "articulation", "synthetic", 3, self.now),
            (articulation.scale_version_id, "articulation", "synthetic", 13, self.now),
            (articulation.scale_version_id, "articulation", "synthetic", 7, self.now - timedelta(seconds=1)),
        )
        with connect(self.settings) as conn:
            conn.row_factory = sqlite3.Row
            for version_id, assessment_type, origin, age_years, now in cases:
                with self.subTest(assessment_type=assessment_type, origin=origin, age_years=age_years, now=now):
                    with self.assertRaises(ProductError) as failure:
                        catalog.require(
                            conn,
                            version_id,
                            assessment_type=assessment_type,
                            origin=origin,
                            age_years=age_years,
                            now=now,
                        )
                    self.assertEqual((failure.exception.status, failure.exception.code), (404, "RESOURCE_NOT_FOUND"))
            for age_years in (4, 12):
                options = catalog.available(conn, origin="synthetic", age_years=age_years, now=self.now)
                self.assertEqual(
                    {(option.type, option.kind, option.question_count) for option in options},
                    {
                        ("articulation", "demonstration", 2),
                        ("expression_social", "demonstration", 3),
                        ("reassessment", "demonstration", 1),
                    },
                )
            for snapshot in (articulation, expression, reassessment):
                actual = catalog.require(
                    conn,
                    snapshot.scale_version_id,
                    assessment_type=snapshot.type,
                    origin="synthetic",
                    age_years=7,
                    now=self.now,
                )
                self.assertEqual(actual, snapshot)
                self.assertEqual(
                    set(actual.questions[0].model_dump(by_alias=True)), {"questionId", "prompt", "target", "required"}
                )
            self.assertEqual(catalog.available(conn, origin="synthetic", age_years=13, now=self.now), ())
            self.assertEqual(catalog.available(conn, origin="real", age_years=7, now=self.now), ())

        production = AssessmentScales(replace(self.settings, allow_synthetic_data=False))
        with connect(self.settings) as conn, self.assertRaises(ProductError) as failure:
            self.assertEqual(production.available(conn, origin="synthetic", age_years=7, now=self.now), ())
            production.require(
                conn,
                articulation.scale_version_id,
                assessment_type="articulation",
                origin="synthetic",
                age_years=7,
                now=self.now,
            )
        self.assertEqual(failure.exception.status, 404)

    def test_import_requires_matched_independent_active_approval(self) -> None:
        publisher = LocalAssessmentScalePublisher(self.settings, lambda: self.now)
        scale = engineering_scale("articulation")
        approval = engineering_approval(scale, self.now)
        edited = scale.model_copy(update={"source": "另一项素材来源"})
        with self.assertRaises(ProductError) as failure:
            publisher.publish(*write_material(self.directory, edited, approval))
        self.assertEqual(failure.exception.status, 409)

        invalid_approvals = (
            approval.model_copy(update={"reviewed_by": scale.created_by}),
            approval.model_copy(update={"review_status": "pending"}),
            approval.model_copy(update={"expires_at": None}),
        )
        for invalid in invalid_approvals:
            with self.assertRaises(ValidationError):
                publisher.publish(*write_material(self.directory, scale, invalid))

        with self.assertRaises(ValueError):
            publisher.publish(
                *write_material(self.directory, scale, engineering_approval(scale, self.now + timedelta(days=1)))
            )
        with self.assertRaises(ProductError) as expired:
            publisher.publish(
                *write_material(self.directory, scale, approval.model_copy(update={"expires_at": self.now}))
            )
        self.assertEqual(expired.exception.status, 410)

        files = write_material(self.directory, scale, approval)
        production = LocalAssessmentScalePublisher(replace(self.settings, allow_synthetic_data=False), lambda: self.now)
        with self.assertRaises(ProductError) as forbidden:
            production.publish(*files)
        self.assertEqual(forbidden.exception.status, 403)

        for invalid_scale in (
            scale.model_copy(update={"data_origin": "real"}),
            scale.model_copy(
                update={
                    "data_origin": "real",
                    "snapshot": scale.snapshot.model_copy(update={"kind": "professional"}),
                    "license": scale.license.model_copy(update={"scope": "professional_assessment"}),
                }
            ),
            scale.model_copy(
                update={"snapshot": scale.snapshot.model_copy(update={"questions": (scale.snapshot.questions[0],) * 2})}
            ),
        ):
            with self.assertRaises(ValidationError):
                publisher.publish(*write_material(self.directory, invalid_scale, approval))

        catalog = AssessmentScales(self.settings)
        with connect(self.settings) as conn, self.assertRaises(ProductError) as missing:
            self.assertEqual(catalog.available(conn, origin="synthetic", age_years=7, now=self.now), ())
            catalog.require(
                conn,
                scale.snapshot.scale_version_id,
                assessment_type="articulation",
                origin="synthetic",
                age_years=7,
                now=self.now,
            )
        self.assertEqual(missing.exception.status, 404)

    def test_new_revision_and_retry_never_replace_a_frozen_version(self) -> None:
        publisher = LocalAssessmentScalePublisher(self.settings, lambda: self.now)
        scale = engineering_scale("articulation")
        approval = engineering_approval(scale, self.now)
        files = write_material(self.directory, scale, approval)
        original = publisher.publish(*files)
        self.assertEqual(publisher.publish(*files), original)
        extended = approval.model_copy(update={"expires_at": approval.expires_at + timedelta(days=1)})
        with self.assertRaises(ProductError) as replaced_approval:
            publisher.publish(*write_material(self.directory, scale, extended))
        self.assertEqual(replaced_approval.exception.status, 409)

        for changes in ({"title": "不同题集"}, {"scale_version_id": uuid4()}):
            changed = scale.model_copy(update={"snapshot": scale.snapshot.model_copy(update=changes)})
            with self.assertRaises(ProductError) as failure:
                publisher.publish(*write_material(self.directory, changed, engineering_approval(changed, self.now)))
            self.assertEqual(failure.exception.status, 409)

        newer_scale = engineering_scale("articulation", version=2)
        newer = publisher.publish(
            *write_material(self.directory, newer_scale, engineering_approval(newer_scale, self.now))
        )
        catalog = AssessmentScales(self.settings)
        with connect(self.settings) as conn:
            self.assertEqual(
                catalog.available(conn, origin="synthetic", age_years=7, now=self.now),
                (newer.option(), original.option()),
            )
            version_id = str(original.scale_version_id)
            for statement in (
                "UPDATE assessment_scale_versions SET version=7 WHERE version_id=?",
                "DELETE FROM assessment_scale_versions WHERE version_id=?",
                "INSERT OR REPLACE INTO assessment_scale_versions "
                "SELECT * FROM assessment_scale_versions WHERE version_id=?",
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(statement, (version_id,))
            self.assertEqual(
                ScaleApproval.model_validate_json(publisher.approval_document(original.scale_version_id)), approval
            )

    def test_expiry_and_withdrawal_hide_questions_but_keep_prior_sqlite_snapshots(self) -> None:
        with connect(self.settings) as conn:
            conn.execute("CREATE TABLE prior_tasks (version_id TEXT PRIMARY KEY, snapshot TEXT NOT NULL)")
        catalog = AssessmentScales(self.settings)
        published = publish_demo_scales(self.settings, self.directory, now=self.now)
        with connect(self.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            for item in published:
                bound = catalog.require(
                    conn,
                    item.scale_version_id,
                    assessment_type=item.type,
                    origin="synthetic",
                    age_years=7,
                    now=self.now,
                )
                conn.execute(
                    "INSERT INTO prior_tasks VALUES (?,?)", (str(bound.scale_version_id), bound.model_dump_json())
                )
                self.assertTrue(conn.in_transaction)

        removed, expiring = published
        publisher = LocalAssessmentScalePublisher(self.settings, lambda: self.now)
        request = ScaleWithdrawal(scale_version_id=removed.scale_version_id, withdrawn_by=uuid4(), reason="停止演示")
        receipt = publisher.withdraw(request)
        self.assertEqual(publisher.withdraw(request), receipt)
        with self.assertRaises(ProductError) as conflict:
            publisher.withdraw(request.model_copy(update={"reason": "替换撤下记录"}))
        self.assertEqual(conflict.exception.status, 409)
        scale = engineering_scale(removed.type)
        with self.assertRaises(ProductError) as republish:
            publisher.publish(*write_material(self.directory, scale, engineering_approval(scale, self.now)))
        self.assertEqual(republish.exception.status, 409)

        with connect(self.settings) as conn:
            self.assertEqual(
                catalog.available(conn, origin="synthetic", age_years=7, now=self.now), (expiring.option(),)
            )
            at_expiry = self.now + timedelta(days=7)
            self.assertEqual(catalog.available(conn, origin="synthetic", age_years=7, now=at_expiry), ())
            for item, now in ((removed, self.now), (expiring, at_expiry)):
                with self.assertRaises(ProductError) as unusable:
                    catalog.require(
                        conn, item.scale_version_id, assessment_type=item.type, origin="synthetic", age_years=7, now=now
                    )
                self.assertEqual((unusable.exception.status, unusable.exception.code), (410, "RESOURCE_EXPIRED"))
                row = conn.execute(
                    "SELECT snapshot FROM prior_tasks WHERE version_id=?", (str(item.scale_version_id),)
                ).fetchone()
                self.assertEqual(ScaleSnapshot.model_validate_json(row[0]), item)

            with self.assertRaises(ProductError) as excluded:
                catalog.require(
                    conn,
                    removed.scale_version_id,
                    assessment_type="reassessment",
                    origin="synthetic",
                    age_years=7,
                    now=self.now,
                )
            self.assertEqual(excluded.exception.status, 404)

    def test_local_cli_imports_and_reads_its_persisted_approval(self) -> None:
        now = utc_now()
        scale = engineering_scale("expression_social")
        approval = engineering_approval(scale, now)
        files = write_material(self.directory, scale, approval)
        self.assertIn('"reviewStatus"', self._cli("schema", "approval"))
        option = ScaleOption.model_validate_json(self._cli("publish", *(str(file) for file in files)))
        self.assertEqual(option, scale.snapshot.option())
        catalog = AssessmentScales(self.settings)
        with connect(self.settings) as conn:
            self.assertEqual(catalog.available(conn, origin="synthetic", age_years=7, now=utc_now()), (option,))
        document = self._cli("evidence", str(option.scale_version_id))
        self.assertEqual(ScaleApproval.model_validate_json(document), approval)
        operator = uuid4()
        withdrawal = self._cli("withdraw", str(option.scale_version_id), "--by", str(operator), "--reason", "结束测试")
        self.assertEqual(ScaleWithdrawalReceipt.model_validate_json(withdrawal).withdrawn_by, operator)
        with connect(self.settings) as conn:
            self.assertEqual(catalog.available(conn, origin="synthetic", age_years=7, now=utc_now()), ())

    def _cli(self, *arguments: str) -> str:
        result = subprocess.run(
            (sys.executable, "-m", "shenban.product.assessment_scales", *arguments),
            env={
                **os.environ,
                "SHENBAN_PRODUCT_DATABASE": str(self.settings.database_path),
                "SHENBAN_ALLOW_SYNTHETIC_DATA": "1",
            },
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout
