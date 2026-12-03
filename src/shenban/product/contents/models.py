import unicodedata
from datetime import UTC, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, BeforeValidator, Field, StrictBool, StrictInt, model_validator

from shenban.product.errors import ApiModel


def normalized(value: object) -> object:
    if isinstance(value, str):
        value = unicodedata.normalize("NFC", value.strip())
        if "\x00" in value:
            raise ValueError("文本不能含空字符")
    return value


Label = Annotated[str, Field(min_length=1, max_length=128), BeforeValidator(normalized)]
Text = Annotated[str, Field(min_length=1, max_length=16000), BeforeValidator(normalized)]
Locale = Annotated[str, Field(max_length=63, pattern=r"^[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8})*$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Positive = Annotated[StrictInt, Field(gt=0, le=2**63 - 1)]
Reason = Annotated[str, Field(min_length=1, max_length=2000), BeforeValidator(normalized)]


def timestamp_input(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and "T" in value:
        return datetime.fromisoformat(value)
    raise ValueError("时间须包含日期、时刻和时区")


Instant = Annotated[AwareDatetime, BeforeValidator(timestamp_input), AfterValidator(lambda t: t.astimezone(UTC))]
ContentType = Literal["phoneme", "word", "sentence", "book", "scenario", "avatar", "outfit", "badge"]
Origin = Literal["real", "synthetic"]
Mime = Literal["image/png", "image/jpeg", "image/webp", "audio/wav"]


class AgeRange(ApiModel):
    min_years: Annotated[StrictInt, Field(ge=0)]
    max_years: Annotated[StrictInt, Field(ge=0)]

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.max_years < self.min_years:
            raise ValueError("适用年龄上限早于下限")
        return self


class ReadingPrompts(ApiModel):
    read_along: Text
    question: Text
    expression: Text
    creation: Text


class BookPage(ApiModel):
    page_id: UUID
    page_index: Annotated[StrictInt, Field(ge=0)]
    text: Text
    image_asset_id: UUID
    audio_asset_id: UUID
    prompts: ReadingPrompts


class WordBlock(ApiModel):
    block_id: UUID
    text: Label


class SyllableDemo(ApiModel):
    target_id: UUID
    asset_id: UUID


class PracticeItem(ApiModel):
    kind: Literal["phoneme", "word", "sentence"]
    item_id: UUID
    text: Text
    pinyin: Text
    phonemes: Annotated[tuple[Label, ...], Field(min_length=1)]
    mouth_hint: Text
    audio_asset_id: UUID
    image_asset_id: UUID
    mouth_image_asset_id: UUID | None = None
    word_blocks: tuple[WordBlock, ...] = ()
    accepted_expressions: tuple[Text, ...] = ()
    syllable_demos: Annotated[tuple[SyllableDemo, ...], Field(max_length=30)] = Field(
        default=(), exclude_if=lambda demos: not demos
    )

    @model_validator(mode="after")
    def sentence_blocks(self) -> Self:
        ids = tuple(block.block_id for block in self.word_blocks)
        if len(set(ids)) != len(ids) or (self.kind == "sentence") != bool(ids):
            raise ValueError("句子必须提供本题唯一标识的词块实例，其他题型不接受词块")
        return self

    @model_validator(mode="after")
    def syllable_targets(self) -> Self:
        if len({demo.target_id for demo in self.syllable_demos}) != len(self.syllable_demos):
            raise ValueError("同一题目的音节示范必须逐目标唯一绑定")
        if self.syllable_demos and self.kind == "sentence":
            raise ValueError("当前音节示范绑定只适用于发音或词语练习")
        return self


class ScenarioStep(ApiModel):
    kind: Literal["scenario"]
    item_id: UUID
    prompt: Text
    reference_expressions: Annotated[tuple[Text, ...], Field(min_length=1)]
    accepted_response_rule: Text
    allow_skip: StrictBool
    audio_asset_id: UUID
    image_asset_id: UUID | None = None


Item = Annotated[PracticeItem | ScenarioStep, Field(discriminator="kind")]


class CompletionPolicy(ApiModel):
    completion_policy_id: UUID
    required_item_ids: tuple[UUID, ...]
    skippable_item_ids: tuple[UUID, ...]
    condition: Text
    evidence: Literal["validated_attempt", "processed_recording"] | None = Field(
        default=None, exclude_if=lambda evidence: evidence is None
    )


class VersionFields(ApiModel):
    content_id: UUID
    version_id: UUID
    version: Positive
    type: ContentType
    title: Label
    category: Label
    locale: Locale
    age_band: Label
    age_range: AgeRange
    created_by: UUID
    data_origin: Origin
    cover_asset_id: UUID | None = None
    completion_policy: CompletionPolicy | None = None


class Material(VersionFields):
    pages: tuple[BookPage, ...] = ()
    items: tuple[Item, ...] = ()


class StoredAsset(ApiModel):
    asset_id: UUID
    mime: Mime
    byte_size: Positive
    sha256: Digest


class AssetRef(StoredAsset):
    version_id: UUID
    url: str


class Rights(ApiModel):
    license_ref: UUID
    license_version: Label
    valid_from: Instant
    expires_at: Instant | None
    review_ref: UUID
    review_version: Label
    reviewed_at: Instant


class ContentVersion(VersionFields, Rights):
    review_status: Literal["approved"]
    assets: tuple[UUID, ...]
    created_at: AwareDatetime
    updated_at: AwareDatetime
    published_at: AwareDatetime
    page_count: int
    item_count: int
    available: bool
    unavailable_asset_ids: tuple[UUID, ...]


class ContentDetail(ContentVersion):
    pages: tuple[BookPage, ...]
    items: tuple[Item, ...]
    asset_refs: tuple[AssetRef, ...]
