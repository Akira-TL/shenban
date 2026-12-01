import wave
from datetime import timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from PIL import Image

from shenban.product.contents.importer import LocalContentImport
from shenban.product.contents.models import AgeRange, BookPage, ContentType, ContentVersion, ReadingPrompts
from shenban.product.contents.package import ContentPackage, ImportReceipt, LocalAsset, PublishApproval
from shenban.product.identity import provision_identity
from shenban.product.identity.models import LoginRequest, Role
from shenban.product.responses import ApiReply
from tests.product.support import ProductTestCase


class CatalogCase(ProductTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.importer = LocalContentImport(self.settings, lambda: self.now)
        self.reader = self.client()
        self.reader.__enter__()
        self.addCleanup(self.reader.__exit__, None, None, None)
        self.login(self.reader)
        self.author, self.reviewer = uuid4(), uuid4()
        self.delivery = self.root / "仅供测试的合成内容"
        self.delivery.mkdir()
        (self.delivery / "license.txt").write_text("仅供本测试的合成版权记录")
        (self.delivery / "review.txt").write_text("仅供本测试的合成审阅记录")

    def login(self, client: TestClient) -> None:
        account = provision_identity(self.settings, "合成目录读者", (Role.GUARDIAN,), clock=lambda: self.now)
        request = LoginRequest(credential=account.credential)
        self.assertEqual(client.post("/api/v1/session/login", json=request.model_dump()).status_code, 200)

    def media(self, number: int, kind: Literal["image", "audio"]) -> LocalAsset:
        asset_id = uuid4()
        if kind == "image":
            name = f"{asset_id}.png"
            picture = Image.new("RGB", (3, 2), (number, 17, 23))
            picture.save(self.delivery / name)
            return LocalAsset(asset_id=asset_id, mime="image/png", file=name)
        name = f"{asset_id}.wav"
        with wave.open(str(self.delivery / name), "wb") as audio:
            audio.setparams((1, 1, 8000, 0, "NONE", "not compressed"))
            audio.writeframes(bytes((number, 127, 140, 151)) * 40)
        return LocalAsset(asset_id=asset_id, mime="audio/wav", file=name)

    def material(
        self,
        kind: ContentType = "avatar",
        *,
        number: int = 1,
        content_id: UUID | None = None,
        version: int = 1,
        category: str = "测试分类甲",
        locale: str = "zh-CN",
        age_band: str = "批准分组甲",
    ) -> ContentPackage:
        cover = self.media(number, "image")
        return ContentPackage(
            content_id=content_id or uuid4(),
            version_id=UUID(int=number),
            version=version,
            type=kind,
            title=f"仅供测试的资料 {number}",
            category=category,
            locale=locale,
            age_band=age_band,
            age_range=AgeRange(min_years=8, max_years=10),
            created_by=self.author,
            data_origin="synthetic",
            cover_asset_id=cover.asset_id,
            files=(cover,),
        )

    def book(self, number: int, content_id: UUID | None = None, version: int = 1) -> ContentPackage:
        base = self.material("book", number=number, content_id=content_id, version=version, category="动物")
        files = list(base.files)
        pages: list[BookPage] = []
        for i, text in enumerate(("合成书页一打开窗户。", "合成书页二关上窗户。")):
            image, audio = self.media(number + i + 1, "image"), self.media(number + i, "audio")
            pages.append(
                BookPage(
                    page_id=uuid4(),
                    page_index=i,
                    text=f"{text}第{version}版",
                    image_asset_id=image.asset_id,
                    audio_asset_id=audio.asset_id,
                    prompts=ReadingPrompts(
                        read_along="合成跟读提示",
                        question="合成问答提示",
                        expression="合成表达提示",
                        creation="合成创编提示",
                    ),
                )
            )
            files.extend((image, audio))
        return base.model_copy(update={"files": tuple(files), "pages": tuple(pages)})

    def package_path(self, value: ContentPackage) -> Path:
        path = self.delivery / "content.json"
        path.write_text(value.model_dump_json(by_alias=True))
        return path

    def approval(self, receipt: ImportReceipt) -> PublishApproval:
        return PublishApproval(
            version_id=receipt.version_id,
            data_origin="synthetic",
            snapshot_digest=receipt.snapshot_digest,
            reviewed_by=self.reviewer,
            review_status="approved",
            review_ref=uuid4(),
            review_version="合成审阅-2",
            reviewed_at=self.now - timedelta(minutes=1),
            license_ref=uuid4(),
            license_status="granted",
            license_version="合成许可-1",
            valid_from=self.now - timedelta(days=1),
            expires_at=self.now + timedelta(days=1),
            license_document="license.txt",
            review_document="review.txt",
        )

    def approval_path(self, approval: PublishApproval) -> Path:
        path = self.delivery / "approval.json"
        path.write_text(approval.model_dump_json(by_alias=True))
        return path

    def publish(self, package: ContentPackage) -> PublishApproval:
        receipt = self.importer.stage(self.package_path(package))
        decision = self.approval(receipt)
        published = self.importer.publish(self.approval_path(decision))
        self.assertEqual((published.state, published.version_id), ("published", package.version_id))
        return decision

    def catalog(self, **params: str) -> ApiReply[tuple[ContentVersion, ...]]:
        query = {"type": "avatar", "locale": "zh-CN", **params}
        response = self.reader.get("/api/v1/contents", params=query)
        self.assertEqual(response.status_code, 200)
        return ApiReply[tuple[ContentVersion, ...]].model_validate_json(response.content)
