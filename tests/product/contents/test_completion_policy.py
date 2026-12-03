from uuid import UUID, uuid4

from pydantic import ValidationError

from shenban.product.contents.models import AgeRange, CompletionPolicy, ContentDetail, ScenarioStep
from shenban.product.contents.package import ContentPackage
from shenban.product.errors import ProductError
from shenban.product.responses import ApiReply
from tests.product.contents.support import CatalogCase


class CompletionPolicyTests(CatalogCase):
    def scenario(self) -> ContentPackage:
        audio = self.media(83, "audio").model_copy(update={"asset_id": UUID(int=4)})
        step = ScenarioStep(
            kind="scenario",
            item_id=UUID(int=5),
            prompt="你想说什么？",
            reference_expressions=("我想喝水。",),
            accepted_response_rule="表达饮水需求",
            allow_skip=False,
            audio_asset_id=audio.asset_id,
        )
        return ContentPackage(
            content_id=UUID(int=1),
            version_id=UUID(int=2),
            version=1,
            type="scenario",
            title="合成情景练习",
            category="测试情景",
            locale="zh-CN",
            age_band="测试分组",
            age_range=AgeRange(min_years=8, max_years=10),
            created_by=UUID(int=3),
            data_origin="synthetic",
            items=(step,),
            files=(audio,),
            completion_policy=CompletionPolicy(
                completion_policy_id=UUID(int=6),
                required_item_ids=(step.item_id,),
                skippable_item_ids=(),
                condition="完成必练步骤",
            ),
        )

    def test_legacy_policy_keeps_snapshot_digest_and_approval_on_reimport(self) -> None:
        package = self.scenario()
        path = self.package_path(package)
        staged = self.importer.stage(path)
        self.assertEqual(staged.snapshot_digest, "a387910e81f4e76a6d8b7eab4f09e8ed365c25c6f70abdc37fd7b970638a29c9")
        approval_path = self.approval_path(self.approval(staged))
        published = self.importer.publish(approval_path)
        self.assertEqual(published.state, "published")

        reply = self.reader.get(f"/api/v1/contents/{package.version_id}")
        self.assertEqual(reply.status_code, 200)
        self.assertNotIn('"evidence"', reply.text)
        policy = ApiReply[ContentDetail].model_validate_json(reply.content).data.completion_policy
        assert policy is not None
        self.assertIsNone(policy.evidence)

        self.assertEqual(self.importer.stage(path), published)
        manifest = package.model_dump_json(by_alias=True)
        path.write_text(manifest.replace('"completionPolicy":{', '"completionPolicy":{"evidence":null,', 1))
        self.assertEqual(self.importer.stage(path), published)
        self.assertEqual(self.importer.publish(approval_path), published)

    def test_evidence_requires_a_new_version_and_matching_approval(self) -> None:
        package = self.scenario()
        approval = self.publish(package)
        policy = package.completion_policy
        assert policy is not None
        with self.assertRaisesRegex(ValidationError, "literal_error"):
            CompletionPolicy.model_validate({**policy.model_dump(), "evidence": "unscored"})
        for evidence in ("validated_attempt", "processed_recording"):
            with self.subTest(evidence=evidence):
                configured = CompletionPolicy.model_validate({**policy.model_dump(), "evidence": evidence})
                changed = package.model_copy(update={"completion_policy": configured})
                with self.assertRaises(ProductError) as overwrite:
                    self.importer.stage(self.package_path(changed))
                self.assertEqual(overwrite.exception.status, 409)

                replacement = changed.model_copy(update={"version_id": uuid4(), "version": package.version + 1})
                staged = self.importer.stage(self.package_path(replacement))
                self.assertEqual(staged.state, "staged")
                previous_digest = approval.model_copy(update={"version_id": replacement.version_id})
                with self.assertRaises(ProductError) as wrong_approval:
                    self.importer.publish(self.approval_path(previous_digest))
                self.assertEqual(wrong_approval.exception.status, 409)
                (current,) = self.catalog(type="scenario").data
                self.assertEqual(current.version_id, package.version_id)

                approval = self.approval(staged)
                published = self.importer.publish(self.approval_path(approval))
                self.assertEqual(published.state, "published")
                (current,) = self.catalog(type="scenario").data
                self.assertEqual(current.version_id, replacement.version_id)
                self.assertEqual(current.completion_policy, configured)
                package = replacement
