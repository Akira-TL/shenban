import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import uuid4

from shenban.product.contents.models import CompletionPolicy, ContentDetail, PracticeItem, ScenarioStep, WordBlock
from shenban.product.contents.package import ImportReceipt
from shenban.product.errors import ProductError
from shenban.product.responses import ApiReply
from tests.product.contents.support import CatalogCase


class ContentImportTests(CatalogCase):
    def test_distinct_word_targets_cannot_share_the_same_demonstration(self) -> None:
        base = self.material("word")
        pictures = (self.media(17, "image"), self.media(23, "image"))
        demo = self.media(89, "audio")
        items = tuple(
            PracticeItem(
                kind="word",
                item_id=uuid4(),
                text=word,
                pinyin=pinyin,
                phonemes=(pinyin,),
                mouth_hint="合成提示",
                audio_asset_id=demo.asset_id,
                image_asset_id=pic.asset_id,
            )
            for word, pinyin, pic in (("甲", "jiǎ", pictures[0]), ("乙", "yǐ", pictures[1]))
        )
        policy = CompletionPolicy(
            completion_policy_id=uuid4(),
            required_item_ids=tuple(item.item_id for item in items),
            skippable_item_ids=(),
            condition="合成测试规则",
        )
        value = base.model_copy(
            update={"files": (*base.files, *pictures, demo), "items": items, "completion_policy": policy}
        )
        with self.assertRaisesRegex(ValueError, "示范音"):
            self.importer.stage(self.package_path(value))
        second_demo = self.media(90, "audio")
        second = items[1].model_copy(
            update={"audio_asset_id": second_demo.asset_id, "image_asset_id": pictures[0].asset_id}
        )
        same_picture = value.model_copy(
            update={"items": (items[0], second), "files": (*base.files, pictures[0], demo, second_demo)}
        )
        with self.assertRaisesRegex(ValueError, "词卡图片"):
            self.importer.stage(self.package_path(same_picture))
        self.assertEqual(self.catalog(type="word").data, ())

    def test_publishing_needs_bound_review_license_and_both_documents(self) -> None:
        book = self.book(3)
        package_path = self.package_path(book)
        imported = self.importer.stage(package_path)
        self.assertEqual(imported, self.importer.stage(package_path))
        approval = self.approval(imported)
        for invalid in (
            approval.model_copy(update={"snapshot_digest": "0" * 64}),
            approval.model_copy(update={"data_origin": "real"}),
            approval.model_copy(update={"reviewed_at": self.now + timedelta(microseconds=1)}),
            approval.model_copy(update={"reviewed_by": book.created_by}),
            approval.model_copy(update={"valid_from": self.now + timedelta(seconds=1)}),
            approval.model_copy(update={"license_document": "missing.txt"}),
            approval.model_copy(update={"review_document": "missing.txt"}),
            approval.model_copy(update={"review_status": "pending"}),
            approval.model_copy(update={"license_status": "pending"}),
        ):
            with self.assertRaises((ValueError, ProductError, FileNotFoundError)):
                self.importer.publish(self.approval_path(invalid))
            self.assertEqual(self.catalog(type="book").data, ())
            self.assertEqual(self.reader.get(f"/api/v1/contents/{book.version_id}").status_code, 404)
        published = self.importer.publish(self.approval_path(approval))
        self.assertEqual(published, self.importer.publish(self.approval_path(approval)))
        (self.delivery / "license.txt").write_text("不同的合成文书")
        with self.assertRaises(ProductError) as different:
            self.importer.publish(self.approval_path(approval))
        self.assertEqual(different.exception.status, 409)
        self.assertEqual(tuple(x.version_id for x in self.catalog(type="book").data), (book.version_id,))

    def test_incomplete_packages_and_reused_version_or_asset_cannot_replace_original(self) -> None:
        old = self.book(5)
        self.publish(old)
        new = self.book(6, old.content_id, 2)
        missing = new.files[1].model_copy(update={"file": "unavailable.png"})
        wrong = new.pages[1].model_copy(update={"image_asset_id": old.pages[1].image_asset_id})
        duplicate = new.pages[1].model_copy(update={"image_asset_id": new.pages[0].image_asset_id})
        incorrect_mime = new.files[1].model_copy(update={"mime": "audio/wav"})
        for invalid in (
            new.model_copy(update={"pages": (new.pages[0], wrong)}),
            new.model_copy(update={"files": (new.files[0], missing, *new.files[2:])}),
            new.model_copy(update={"pages": (new.pages[0], duplicate)}),
            new.model_copy(update={"files": (new.files[0], incorrect_mime, *new.files[2:])}),
        ):
            with self.assertRaises((ValueError, FileNotFoundError)):
                self.importer.stage(self.package_path(invalid))
        changed = old.model_copy(update={"title": "不能覆盖的标题"})
        changed_asset = new.files[0].model_copy(update={"asset_id": old.files[0].asset_id})
        cross = new.model_copy(update={"files": (changed_asset, *new.files[1:]), "cover_asset_id": old.cover_asset_id})
        for invalid in (changed, cross):
            with self.assertRaises(ProductError) as error:
                self.importer.stage(self.package_path(invalid))
            self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.importer.stage(self.package_path(new)).state, "staged")
        (summary,) = self.catalog(type="book").data
        self.assertEqual((summary.version_id, summary.title), (old.version_id, old.title))

    def test_practice_and_scenario_keep_their_own_text_media_and_completion_rules(self) -> None:
        kinds: tuple[Literal["phoneme", "word", "sentence", "scenario"], ...] = (
            "phoneme",
            "word",
            "sentence",
            "scenario",
        )
        for i, kind in enumerate(kinds, 1):
            with self.subTest(kind=kind):
                base = self.material(kind, number=i)
                audio = self.media(81 + i, "audio")
                item_id = uuid4()
                blocks = (WordBlock(block_id=uuid4(), text="测试"), WordBlock(block_id=uuid4(), text="句子"))
                if kind == "scenario":
                    item: PracticeItem | ScenarioStep = ScenarioStep(
                        kind="scenario",
                        item_id=item_id,
                        prompt="合成情景的问题",
                        reference_expressions=("合成表达甲", "合成表达乙"),
                        accepted_response_rule="允许自由表达或拒绝",
                        allow_skip=True,
                        audio_asset_id=audio.asset_id,
                    )
                    policy = None
                else:
                    item = PracticeItem(
                        kind=kind,
                        item_id=item_id,
                        text="合成题目",
                        pinyin="hé chéng",
                        phonemes=("h", "é"),
                        mouth_hint="合成口型说明",
                        audio_asset_id=audio.asset_id,
                        image_asset_id=base.files[0].asset_id,
                        word_blocks=blocks if kind == "sentence" else (),
                        accepted_expressions=("合成的句子",) if kind == "sentence" else (),
                    )
                    policy = CompletionPolicy(
                        completion_policy_id=uuid4(),
                        required_item_ids=(item_id,),
                        skippable_item_ids=(),
                        condition="仅供测试的已完成题目标识",
                    )
                content = base.model_copy(
                    update={
                        "items": (item,),
                        "files": (*base.files, audio),
                        "completion_policy": policy,
                    }
                )
                self.publish(content)
                response = self.reader.get(f"/api/v1/contents/{content.version_id}")
                self.assertEqual(response.status_code, 200)
                detail = ApiReply[ContentDetail].model_validate_json(response.content).data
                (actual,) = detail.items
                self.assertEqual(actual.item_id, item_id)
                self.assertEqual(detail.completion_policy, policy)
                self.assertEqual(actual.audio_asset_id, audio.asset_id)
                if isinstance(actual, PracticeItem):
                    self.assertEqual(
                        (actual.pinyin, actual.phonemes, actual.mouth_hint), ("hé chéng", ("h", "é"), "合成口型说明")
                    )
                    if actual.kind == "sentence":
                        self.assertEqual([b.text for b in actual.word_blocks], ["测试", "句子"])
                else:
                    self.assertEqual(actual.reference_expressions, ("合成表达甲", "合成表达乙"))
                    self.assertEqual(actual.accepted_response_rule, "允许自由表达或拒绝")
                    self.assertTrue(actual.allow_skip)

    def test_local_cli_persists_across_processes_and_another_app_instance(self) -> None:
        script = Path(__file__).resolve().parents[3] / "scripts/product/content-catalog.sh"
        env = {
            **os.environ,
            "SHENBAN_PRODUCT_DATABASE": str(self.settings.database_path),
            "SHENBAN_ALLOW_SYNTHETIC_DATA": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }

        def cli(*args: str) -> ImportReceipt:
            process = subprocess.run([str(script), *args], capture_output=True, env=env, timeout=30, check=False)
            self.assertEqual(process.returncode, 0, process.stderr.decode())
            return ImportReceipt.model_validate_json(process.stdout)

        self.now = datetime.now(UTC)
        book = self.book(9)
        entry = cli("import", str(self.package_path(book)))
        self.assertEqual(entry.state, "staged")
        granted = cli("publish", str(self.approval_path(self.approval(entry))))
        self.assertEqual((granted.state, granted.snapshot_digest), ("published", entry.snapshot_digest))
        expected = (self.delivery / book.files[0].file).read_bytes()
        for file in book.files:
            (self.delivery / file.file).unlink()
        with self.client() as restored:
            self.login(restored)
            path = f"/api/v1/contents/{book.version_id}"
            result = ApiReply[ContentDetail].model_validate_json(restored.get(path).content).data
            ref = next(r for r in result.asset_refs if r.asset_id == book.cover_asset_id)
            self.assertEqual(restored.get(ref.url).content, expected)
            gone = cli("withdraw", str(book.version_id), "--by", str(self.reviewer), "--reason", "合成撤架")
            self.assertEqual(gone.state, "withdrawn")
            self.assertEqual(restored.get(ref.url).status_code, 410)
