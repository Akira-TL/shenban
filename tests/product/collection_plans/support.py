import unittest
import wave
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import UUID, uuid4

from PIL import Image

from shenban.product.collections.plans.catalog import CollectionPlanCatalog
from shenban.product.collections.plans.models import (
    CollectionPlanApproval,
    CollectionPlanItem,
    CollectionPlanManifest,
    EstimatedMinutes,
    PlanKind,
)
from shenban.product.contents.importer import LocalContentImport
from shenban.product.contents.models import AgeRange, CompletionPolicy, PracticeItem, WordBlock
from shenban.product.contents.package import ContentPackage, LocalAsset, PublishApproval
from shenban.product.database import ProductSettings
from shenban.product.identity.models import Role
from shenban.product.identity.store import IdentityStore


@dataclass(frozen=True)
class SyntheticContent:
    version_id: UUID
    item: PracticeItem
    approval_path: Path
    audio_path: Path

    def reference(self) -> CollectionPlanItem:
        category = "syllable" if self.item.kind == "phoneme" else self.item.kind
        return CollectionPlanItem(item_id=self.item.item_id, content_version_id=self.version_id, category=category)


class SyntheticPlanCase(unittest.TestCase):
    def setUp(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.settings = ProductSettings(database_path=self.root / "state.sqlite3", allow_synthetic_data=True)
        self.now = datetime(2026, 12, 2, 8, tzinfo=UTC)
        self.content = LocalContentImport(self.settings, self.clock)
        self.catalog = CollectionPlanCatalog(self.settings, self.clock)
        identities = IdentityStore(self.settings)
        self.author, self.reviewer = uuid4(), uuid4()
        credential = identities.provision("采集计划合成读者", (Role.GUARDIAN,), self.now)
        self.session = identities.exchange(credential.credential, self.now)

    def clock(self) -> datetime:
        return self.now

    def material(
        self,
        kind: Literal["phoneme", "word", "sentence"] = "word",
        *,
        publish: bool = True,
        locale: str = "zh-CN",
        category: str | None = None,
        expires_at: datetime | None = None,
    ) -> SyntheticContent:
        version_id = uuid4()
        delivery = self.root / str(version_id)
        delivery.mkdir()
        image = LocalAsset(asset_id=uuid4(), mime="image/png", file="synthetic.png")
        audio = LocalAsset(asset_id=uuid4(), mime="audio/wav", file="synthetic.wav")
        Image.new("RGB", (3, 2), (9, 12, 23)).save(delivery / image.file)
        audio_path = delivery / audio.file
        with wave.open(str(audio_path), "wb") as target:
            target.setparams((1, 1, 8000, 0, "NONE", "not compressed"))
            target.writeframes(bytes((120, 127, 140, 151)) * 40)
        item = PracticeItem(
            kind=kind,
            item_id=uuid4(),
            text="合成测试题目",
            pinyin="hé chéng",
            phonemes=("h", "e"),
            mouth_hint="合成测试口型说明",
            image_asset_id=image.asset_id,
            audio_asset_id=audio.asset_id,
            word_blocks=(WordBlock(block_id=uuid4(), text="合成"),) if kind == "sentence" else (),
        )
        package = ContentPackage(
            content_id=uuid4(),
            version_id=version_id,
            version=1,
            type=kind,
            title="合成课程",
            category=category or ("音节" if kind == "phoneme" else "合成测试分类"),
            locale=locale,
            age_band="合成适龄分组",
            age_range=AgeRange(min_years=6, max_years=9),
            created_by=self.author,
            data_origin="synthetic",
            completion_policy=CompletionPolicy(
                completion_policy_id=uuid4(),
                required_item_ids=(item.item_id,),
                skippable_item_ids=(),
                condition="合成测试完成条件",
            ),
            items=(item,),
            files=(image, audio),
        )
        package_path = delivery / "package.json"
        package_path.write_text(package.model_dump_json(by_alias=True), encoding="utf-8")
        staged = self.content.stage(package_path)
        (delivery / "license.txt").write_text("合成测试版权文书", encoding="utf-8")
        (delivery / "review.txt").write_text("合成测试内容审阅文书", encoding="utf-8")
        approval = PublishApproval(
            version_id=version_id,
            data_origin="synthetic",
            snapshot_digest=staged.snapshot_digest,
            reviewed_by=self.reviewer,
            review_status="approved",
            review_ref=uuid4(),
            review_version="合成内容审核版本",
            reviewed_at=self.now - timedelta(minutes=1),
            license_ref=uuid4(),
            license_version="合成版权版本",
            license_status="granted",
            valid_from=self.now - timedelta(days=1),
            expires_at=expires_at,
            license_document="license.txt",
            review_document="review.txt",
        )
        approval_path = delivery / "approval.json"
        approval_path.write_text(approval.model_dump_json(by_alias=True), encoding="utf-8")
        if publish:
            self.content.publish(approval_path)
        return SyntheticContent(version_id, item, approval_path, audio_path)

    def plan(self, *items: CollectionPlanItem, kind: PlanKind = "recognition") -> CollectionPlanManifest:
        return CollectionPlanManifest(
            collection_plan_id=uuid4(),
            collection_plan_version_id=uuid4(),
            version=1,
            kind=kind,
            data_origin="synthetic",
            locale="zh-cn",
            age_range=AgeRange(min_years=7, max_years=8),
            title="合成采集计划",
            estimated_minutes=EstimatedMinutes(min=3, max=6),
            items=items,
            quality_policy_ref=uuid4(),
            quality_policy_version="合成质量政策版本",
            device_notes="仅用于合成测试的设备说明",
            created_by=self.author,
        )

    def approval(self, plan: CollectionPlanManifest, *, expires_at: datetime | None = None) -> CollectionPlanApproval:
        return CollectionPlanApproval(
            plan=plan,
            review_ref=uuid4(),
            review_version="合成采集计划审核版本",
            reviewed_by=self.reviewer,
            reviewed_at=self.now - timedelta(minutes=1),
            review_status="approved",
            expires_at=expires_at,
        )

    def files(self, plan: CollectionPlanManifest, approval: CollectionPlanApproval) -> tuple[Path, Path]:
        manifest_path = self.root / "plan.json"
        approval_path = self.root / "plan-approval.json"
        manifest_path.write_text(plan.model_dump_json(by_alias=True), encoding="utf-8")
        approval_path.write_text(approval.model_dump_json(by_alias=True), encoding="utf-8")
        return manifest_path, approval_path
