from collections.abc import Callable
from typing import Literal, Self
from uuid import UUID

from pydantic import model_validator

from shenban.product.contents.models import (
    Digest,
    Material,
    Mime,
    Origin,
    Reason,
    Rights,
    ScenarioStep,
    StoredAsset,
)
from shenban.product.errors import ApiModel


class LocalAsset(ApiModel):
    asset_id: UUID
    mime: Mime
    file: str


class ContentPackage(Material):
    files: tuple[LocalAsset, ...]


class Snapshot(Material):
    assets: tuple[StoredAsset, ...]

    @model_validator(mode="after")
    def check_bindings(self) -> Self:
        media = {asset.asset_id: asset for asset in self.assets}
        if len(media) != len(self.assets) or not media:
            raise ValueError("资产清单为空或标识重复")
        used: set[UUID] = set()

        def bind(asset_id: UUID, kind: str) -> str:
            asset = media.get(asset_id)
            if asset is None or not asset.mime.startswith(kind + "/"):
                raise ValueError(f"当前版本缺少匹配的{kind}资产 {asset_id}")
            used.add(asset_id)
            return asset.sha256

        if self.cover_asset_id is not None:
            bind(self.cover_asset_id, "image")
        if self.type == "book":
            if self.cover_asset_id is None or not self.pages or self.items:
                raise ValueError("绘本需要封面和逐页内容")
        elif self.pages:
            raise ValueError("只有绘本可以提供书页")
        if self.type in ("phoneme", "word", "sentence", "scenario"):
            if not self.items or any(item.kind != self.type for item in self.items):
                raise ValueError("题目或情景步骤须与内容类型一致")
        elif self.items:
            raise ValueError("该内容类型不接受练习题或情景步骤")
        if self.type in ("avatar", "outfit", "badge") and self.cover_asset_id is None:
            raise ValueError("视觉资源需要绑定展示图片")
        self.check_pages(bind)
        self.check_items(bind)
        if media.keys() != used:
            raise ValueError("存在未绑定到当前内容的资产")
        self.check_completion()
        return self

    def check_pages(self, bind: Callable[[UUID, str], str]) -> None:
        if len({page.page_id for page in self.pages}) != len(self.pages):
            raise ValueError("书页标识重复")
        images: set[str] = set()
        voices: set[str] = set()
        for index, page in enumerate(self.pages):
            if page.page_index != index:
                raise ValueError("页码必须从零连续排列")
            images.add(bind(page.image_asset_id, "image"))
            voices.add(bind(page.audio_asset_id, "audio"))
        if len(images) != len(self.pages) or len(voices) != len(self.pages):
            raise ValueError("不同书页需要各自独立的插画与配音")

    def check_items(self, bind: Callable[[UUID, str], str]) -> None:
        if len({item.item_id for item in self.items}) != len(self.items):
            raise ValueError("同一版本中题目或情景步骤标识重复")
        pronunciations: dict[str, tuple[str, tuple[str, ...]]] = {}
        word_images: dict[str, str] = {}
        for item in self.items:
            audio = bind(item.audio_asset_id, "audio")
            if isinstance(item, ScenarioStep):
                if item.image_asset_id is not None:
                    bind(item.image_asset_id, "image")
                continue
            target = (item.pinyin, item.phonemes)
            if pronunciations.setdefault(audio, target) != target:
                raise ValueError("不同发音目标不能复用相同示范音")
            for demo in item.syllable_demos:
                if bind(demo.asset_id, "audio") == audio:
                    raise ValueError("音节示范须使用单独审核的音节音频")
            image = bind(item.image_asset_id, "image")
            if item.kind == "word" and word_images.setdefault(image, item.text) != item.text:
                raise ValueError("不同词语不能复用相同词卡图片")
            if item.mouth_image_asset_id is not None:
                bind(item.mouth_image_asset_id, "image")

    def check_completion(self) -> None:
        policy = self.completion_policy
        if self.type in ("phoneme", "word", "sentence") and policy is None:
            raise ValueError("练习课程缺少该版本的完成规则")
        if policy is not None:
            units = {page.page_id for page in self.pages} if self.type == "book" else {i.item_id for i in self.items}
            covered = policy.required_item_ids + policy.skippable_item_ids
            if len(set(covered)) != len(covered) or set(covered) != units or not units:
                raise ValueError("完成规则须引用本版本题目或书页，逐项区分必练与允许跳过")
            if self.type == "scenario" and any(
                step.allow_skip != (step.item_id in policy.skippable_item_ids)
                for step in self.items
                if isinstance(step, ScenarioStep)
            ):
                raise ValueError("情景步骤的跳过规则与本版本完成条件不一致")


class PublishApproval(Rights):
    version_id: UUID
    data_origin: Origin
    snapshot_digest: Digest
    reviewed_by: UUID
    review_status: Literal["approved"]
    license_status: Literal["granted"]
    license_document: str
    review_document: str

    @model_validator(mode="after")
    def valid_period(self) -> Self:
        if self.expires_at is not None and self.expires_at <= self.valid_from:
            raise ValueError("授权截止时间必须晚于开始时间")
        return self


class Withdrawal(ApiModel):
    version_id: UUID
    withdrawn_by: UUID
    reason: Reason


class ImportReceipt(ApiModel):
    version_id: UUID
    data_origin: Origin
    snapshot_digest: Digest
    state: Literal["staged", "published", "withdrawn"]
