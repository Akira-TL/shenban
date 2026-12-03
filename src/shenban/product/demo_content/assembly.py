import hashlib
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from shenban.product.contents.importer import prepare
from shenban.product.contents.models import (
    AgeRange,
    BookPage,
    CompletionPolicy,
    ContentType,
    PracticeItem,
    ReadingPrompts,
    ScenarioStep,
    WordBlock,
)
from shenban.product.contents.package import ContentPackage, LocalAsset, PublishApproval, Snapshot
from shenban.product.database import utc_now
from shenban.product.demo_content.drafts import (
    BOOK_SOURCE,
    SCENARIO_SOURCE,
    BookDraft,
    SceneDraft,
    read_books,
    read_scenes,
)
from shenban.product.demo_content.lessons import LESSONS, LessonDraft, Theme
from shenban.product.demo_content.media import MediaAssembly, identifier
from shenban.product.errors import ApiModel

DEMO_AUTHOR = identifier("identity/original-demo-materials")
STRUCTURAL_CHECKER = identifier("identity/demo-content-structural-assembly")
AUTHORITY_REFERENCE = "2026-12-03 用户授权项目组决定演示素材与演示用途"


class CatalogEntry(ApiModel):
    key: str
    version_id: UUID
    type: ContentType
    category: str
    package_path: str
    approval_path: str
    page_count: int
    item_count: int
    snapshot_digest: str


class BundleIndex(ApiModel):
    scope: Literal["local_demo"] = "local_demo"
    origin: Literal["synthetic"] = "synthetic"
    version: int = Field(ge=1)
    assembled_at: AwareDatetime
    expires_at: AwareDatetime
    entries: tuple[CatalogEntry, ...]
    illustration_sources: tuple[str, ...]
    playable_wav_count: int
    playable_wav_frames_at_16khz: int


class BundleAssembly:
    def __init__(self, project: Path, bundle: Path, scratch: Path, version: int, expires_at: datetime) -> None:
        self.project, self.bundle, self.scratch, self.version, self.expires_at = (
            project,
            bundle,
            scratch,
            version,
            expires_at,
        )
        self.media = MediaAssembly(project, bundle, scratch, version)
        self.book_illustrations: set[str] = set()
        self.proof = bundle / "evidence"
        self.proof.mkdir()

    def _id(self, key: str, tag: str) -> UUID:
        return identifier(f"content/{key}/v{self.version}/{tag}")

    def _package(
        self,
        key: str,
        category: str,
        title: str,
        kind: ContentType,
        files: tuple[LocalAsset, ...],
        *,
        cover: UUID | None = None,
        pages: tuple[BookPage, ...] = (),
        items: tuple[PracticeItem | ScenarioStep, ...] = (),
    ) -> ContentPackage:
        policy = None
        if items:
            policy = CompletionPolicy(
                completion_policy_id=self._id(key, "completion"),
                required_item_ids=(),
                skippable_item_ids=tuple(item.item_id for item in items),
                evidence="processed_recording",
                condition="演示使用。至少一项练习取得对应题目的处理成功录音。允许跳过，完成记录只反映实际练习提交。",
            )
        return ContentPackage(
            content_id=identifier(f"content/{key}"),
            version_id=self._id(key, "version"),
            version=self.version,
            type=kind,
            title=f"{title}（演示）",
            category=category,
            locale="zh-CN",
            age_band="演示",
            age_range=AgeRange(min_years=1, max_years=17),
            created_by=DEMO_AUTHOR,
            data_origin="synthetic",
            cover_asset_id=cover,
            completion_policy=policy,
            pages=pages,
            items=items,
            files=files,
        )

    def _book(self, draft: BookDraft) -> ContentPackage:
        root = Path("books") / draft.key / "art"
        cover = self.media.illustration(root / "cover")
        assets, pages = [cover], []
        for page in draft.pages:
            illustration = self.media.illustration(root / f"page-{page.number:02d}")
            narration = self.media.narration(draft.key, page.number)
            assets.extend((illustration, narration))
            pages.append(
                BookPage(
                    page_id=self._id(draft.key, f"page/{page.number}"),
                    page_index=page.number - 1,
                    text=page.body,
                    image_asset_id=illustration.asset_id,
                    audio_asset_id=narration.asset_id,
                    prompts=ReadingPrompts(
                        read_along=page.read_along,
                        question=page.discussion,
                        expression=f"讲一讲「{page.title}」这一页。可以说一个词，也可以指一指画面。",
                        creation=draft.creation
                        if page.number == 8
                        else f"从「{page.title}」这一页出发，画下或说说你想接着发生的事。",
                    ),
                )
            )
        return self._package(
            draft.key, draft.category, draft.title, "book", tuple(assets), cover=cover.asset_id, pages=tuple(pages)
        )

    def _scene(self, draft: SceneDraft) -> ContentPackage:
        cover = self.media.illustration(Path("scenarios") / draft.key / "scene")
        assets, steps = [cover], []
        for step in draft.steps:
            audio = self.media.speak(Path("scenarios") / draft.key / f"question-{step.number:02d}.wav", step.prompt)
            assets.append(audio)
            steps.append(
                ScenarioStep(
                    kind="scenario",
                    item_id=self._id(draft.key, f"step/{step.number}"),
                    prompt=step.prompt,
                    reference_expressions=step.references,
                    accepted_response_rule=step.response_rule,
                    allow_skip=True,
                    image_asset_id=cover.asset_id,
                    audio_asset_id=audio.asset_id,
                )
            )
        return self._package(
            draft.key, draft.key, draft.title, "scenario", tuple(assets), cover=cover.asset_id, items=tuple(steps)
        )

    def _lesson(self, draft: LessonDraft, cards: dict[Theme, LocalAsset]) -> ContentPackage:
        assets, items = [], []
        for index, item in enumerate(draft.items, 1):
            card = cards[item.theme]
            audio = self.media.speak(Path("training/audio") / draft.key / f"{index:02d}.wav", item.speech)
            assets.extend((card, audio))
            items.append(
                PracticeItem(
                    kind=draft.kind,
                    item_id=self._id(draft.key, f"item/{index}"),
                    text=item.text,
                    pinyin=item.pinyin,
                    phonemes=item.phonemes,
                    mouth_hint=item.hint,
                    image_asset_id=card.asset_id,
                    audio_asset_id=audio.asset_id,
                    word_blocks=tuple(
                        WordBlock(block_id=self._id(draft.key, f"item/{index}/block/{slot}"), text=block)
                        for slot, block in enumerate(item.blocks, 1)
                    ),
                    accepted_expressions=item.alternatives,
                )
            )
        return self._package(draft.key, draft.category, draft.title, draft.kind, tuple(assets), items=tuple(items))

    def _reviews(self, key: str, snapshot: Snapshot, digest: str) -> tuple[str, str]:
        license_name = f"evidence/{key}-demo-permission.md"
        review_name = f"evidence/{key}-structure.md"
        source = (
            str(BOOK_SOURCE)
            if snapshot.type == "book"
            else str(SCENARIO_SOURCE)
            if snapshot.type == "scenario"
            else ("src/shenban/product/demo_content/lessons.py")
        )
        audio = (
            "复用该版绘本独立逐页的 eSpeak NG 普通话合成 WAV。"
            if snapshot.pages
            else ("使用本机 eSpeak NG 普通话预设声音逐项合成，FFmpeg 转为 16 kHz、16 位、单声道 PCM WAV。")
        )
        record = f"内容 {snapshot.title}，版本 {snapshot.version}，版本号 `{snapshot.version_id}`。\n\n内容摘要 `{digest}`。\n"
        (self.bundle / license_name).write_text(
            f"# 演示使用授权\n\n{record}\n授权依据为{AUTHORITY_REFERENCE}。开放范围限本机合成资料演示库与演示展示。"
            f"本装配包的调用期限截止至 {self.expires_at.isoformat()}。\n\n"
            f"文字来自 `{source}` 的项目原创演示文稿。插画来自父任务交付的 ImageGen 演示素材。{audio}\n\n"
            "正式产品使用、对外发行、语音工具及生成媒体的完整使用许可仍由原议题确认。\n",
            encoding="utf-8",
        )
        (self.bundle / review_name).write_text(
            f"# 演示目录结构核对\n\n{record}\n核对主体为声伴演示装配程序，主体标识 `{STRUCTURAL_CHECKER}`。"
            f"本版本使用合成目录通用字段保存演示上架核对结果。核对所用权限为{AUTHORITY_REFERENCE}。\n\n"
            f"目录准备函数已解析 {len(snapshot.pages)} 页、{len(snapshot.items)} 个练习或情景步骤及 "
            f"{len(snapshot.assets)} 个登记资产，已核对绑定、媒体解码和版本摘要。{audio}\n\n"
            "年龄范围字段仅供演示界面中的目录筛选。正式适龄、图文音逐项审阅、专业独立签署及科学插画校对待完成。"
            "练习完成按实际录音处理证据和已提交记录显示。\n",
            encoding="utf-8",
        )
        return license_name, review_name

    def _finish(self, key: str, package: ContentPackage) -> CatalogEntry:
        package_path = f"{key}.package.json"
        approval_path = f"{key}.approval.json"
        manifest = self.bundle / package_path
        manifest.write_text(package.model_dump_json(by_alias=True, indent=2) + "\n", encoding="utf-8")
        with TemporaryDirectory(dir=self.scratch, prefix="catalog-") as directory:
            snapshot = prepare(manifest, Path(directory))
        if snapshot.type == "book":
            illustrations = [asset.sha256 for asset in snapshot.assets if asset.mime.startswith("image/")]
            if len(set(illustrations)) != len(snapshot.pages) + 1 or self.book_illustrations.intersection(
                illustrations
            ):
                raise ValueError(f"绘本封面和逐页插画须各自独立：{key}")
            self.book_illustrations.update(illustrations)
        if snapshot.type == "scenario":
            assets = {asset.asset_id: asset.sha256 for asset in snapshot.assets}
            if len({assets[item.audio_asset_id] for item in snapshot.items}) != len(snapshot.items):
                raise ValueError(f"情景各步须有独立的实际提问语音：{key}")
        digest = hashlib.sha256(snapshot.model_dump_json(by_alias=True).encode()).hexdigest()
        license_name, review_name = self._reviews(key, snapshot, digest)
        now = utc_now()
        approval = PublishApproval(
            version_id=snapshot.version_id,
            data_origin="synthetic",
            snapshot_digest=digest,
            license_ref=self._id(key, "demo-permission"),
            license_version="demo-purpose-v1",
            license_status="granted",
            valid_from=now,
            expires_at=self.expires_at,
            review_ref=self._id(key, "structure"),
            review_version="demo-structure-v1",
            reviewed_by=STRUCTURAL_CHECKER,
            reviewed_at=now,
            review_status="approved",
            license_document=license_name,
            review_document=review_name,
        )
        (self.bundle / approval_path).write_text(
            approval.model_dump_json(by_alias=True, indent=2) + "\n", encoding="utf-8"
        )
        return CatalogEntry(
            key=key,
            version_id=snapshot.version_id,
            type=snapshot.type,
            category=snapshot.category,
            package_path=package_path,
            approval_path=approval_path,
            page_count=len(snapshot.pages),
            item_count=len(snapshot.items),
            snapshot_digest=digest,
        )

    def assemble(self) -> BundleIndex:
        books, scenes = read_books(self.project), read_scenes(self.project)
        themes: tuple[Theme, ...] = ("water", "rest", "help")
        cards = {theme: self.media.illustration(Path("training") / theme) for theme in themes}
        entries = [self._finish(book.key, self._book(book)) for book in books]
        entries.extend(self._finish(scene.key, self._scene(scene)) for scene in scenes)
        entries.extend(self._finish(lesson.key, self._lesson(lesson, cards)) for lesson in LESSONS)
        return BundleIndex(
            version=self.version,
            assembled_at=utc_now(),
            expires_at=self.expires_at,
            entries=tuple(entries),
            illustration_sources=tuple(path.as_posix() for path in sorted(set(self.media.art_sources))),
            playable_wav_count=sum(entry.page_count + entry.item_count for entry in entries),
            playable_wav_frames_at_16khz=self.media.audio_frames,
        )


def assemble_demo(project: Path, output: Path, version: int, days: int) -> BundleIndex:
    root = project.resolve() / "outputs"
    path = output.absolute()
    if not path.resolve().is_relative_to(root) or path.resolve() == root or path.exists() or path.is_symlink():
        raise ValueError("演示交付需要项目 outputs 下的全新目录")
    if version < 1 or not 1 <= days <= 30:
        raise ValueError("请选择正整数版本及 1 至 30 天的演示窗口")
    target = path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent, prefix=".demo-content-") as workspace:
        work = Path(workspace)
        bundle, scratch = work / "bundle", work / "scratch"
        bundle.mkdir()
        scratch.mkdir()
        index = BundleAssembly(project.resolve(), bundle, scratch, version, utc_now() + timedelta(days=days)).assemble()
        (bundle / "bundle.json").write_text(index.model_dump_json(by_alias=True, indent=2) + "\n", encoding="utf-8")
        if target.exists() or target.is_symlink():
            raise FileExistsError("演示目录正在被其他操作使用")
        bundle.rename(target)
    return index
