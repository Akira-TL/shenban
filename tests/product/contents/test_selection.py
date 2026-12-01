from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from shenban.product.contents.models import ContentDetail
from shenban.product.contents.package import Withdrawal
from shenban.product.errors import ErrorResponse
from shenban.product.responses import ApiReply
from tests.product.contents.support import CatalogCase


class ContentSelectionTests(CatalogCase):
    def test_filters_and_cursor_keep_time_ties_stable_after_new_publication(self) -> None:
        a, b, c = (self.material(number=n) for n in (10, 20, 30))
        for package in (
            a,
            b,
            c,
            self.material(number=40, category="分类乙"),
            self.material(number=50, locale="en"),
            self.material(number=60, age_band="分组乙"),
            self.material("badge", number=70),
        ):
            self.publish(package)
        selection = {"category": "测试分类甲", "ageBand": "批准分组甲", "locale": "ZH-cn", "limit": "1"}
        first = self.catalog(**selection)
        self.assertEqual(tuple(x.version_id for x in first.data), (c.version_id,))
        self.assertTrue(first.meta.has_more)
        token = first.meta.next_cursor
        assert token is not None
        self.publish(self.material(number=25))
        second = self.catalog(**selection, cursor=token)
        self.assertEqual(tuple(x.version_id for x in second.data), (b.version_id,))
        token2 = second.meta.next_cursor
        assert token2 is not None
        self.assertNotEqual(token, token2)
        last = self.catalog(**selection, cursor=token2)
        self.assertEqual(tuple(x.version_id for x in last.data), (a.version_id,))
        self.assertFalse(last.meta.has_more)
        self.assertIsNone(last.meta.next_cursor)
        self.assertEqual(self.catalog(category="没有此分类").data, ())
        for changed in (
            {"category": "分类乙"},
            {"ageBand": "分组乙"},
            {"type": "badge"},
            {"locale": "en"},
            {"cursor": "bad!"},
        ):
            query = {"type": "avatar", **selection, "cursor": token, **changed}
            self.assertEqual(self.reader.get("/api/v1/contents", params=query).status_code, 422)
        with self.client() as other:
            self.login(other)
            self.assertEqual(
                other.get("/api/v1/contents", params={"type": "avatar", **selection, "cursor": token}).status_code, 422
            )
        self.assertEqual(self.reader.get("/api/v1/contents?type=book&type=avatar&locale=en").status_code, 422)
        self.assertEqual(self.reader.get("/api/v1/contents?type=avatar&locale=en&limit=101").status_code, 422)

    def test_read_pinned_book_after_replacement_and_stop_exact_version_on_withdrawal(self) -> None:
        old = self.book(1)
        approval = self.publish(old)
        latest = self.book(2, old.content_id, 2)
        staged = self.importer.stage(self.package_path(latest))
        old_url = f"/api/v1/contents/{old.version_id}"
        new_url = f"/api/v1/contents/{latest.version_id}"
        self.assertEqual(self.reader.get(new_url).status_code, 404)
        self.assertEqual(tuple(x.version_id for x in self.catalog(type="book").data), (old.version_id,))
        current = self.importer.publish(self.approval_path(self.approval(staged)))
        self.assertEqual(tuple(x.version_id for x in self.catalog(type="book").data), (current.version_id,))
        response = self.reader.get(old_url)
        self.assertEqual(response.status_code, 200)
        detail = ApiReply[ContentDetail].model_validate_json(response.content)
        self.assertEqual((detail.data.version, detail.meta.revision, detail.data.page_count), (1, 1, 2))
        self.assertEqual((detail.data.license_ref, detail.data.review_ref), (approval.license_ref, approval.review_ref))
        self.assertEqual((detail.data.review_version, detail.data.license_version), ("合成审阅-2", "合成许可-1"))
        self.assertEqual(
            [p.text for p in detail.data.pages], ["合成书页一打开窗户。第1版", "合成书页二关上窗户。第1版"]
        )
        for page in detail.data.pages:
            for asset_id in (page.image_asset_id, page.audio_asset_id):
                ref = next(a for a in detail.data.asset_refs if a.asset_id == asset_id)
                expected = next(f for f in old.files if f.asset_id == asset_id)
                asset = self.reader.get(ref.url)
                self.assertEqual(asset.status_code, 200)
                self.assertEqual(asset.headers["content-type"], expected.mime)
                self.assertEqual(asset.content, (self.delivery / expected.file).read_bytes())
                self.assertEqual(ref.version_id, old.version_id)
                self.assertEqual(self.reader.get(f"{new_url}/assets/{asset_id}").status_code, 404)
        with self.client() as anonymous:
            self.assertEqual(anonymous.get(old_url).status_code, 401)
            self.assertEqual(anonymous.get(detail.data.asset_refs[0].url).status_code, 401)
        removal = Withdrawal(version_id=latest.version_id, withdrawn_by=self.reviewer, reason="合成下架原因")
        self.assertEqual(self.importer.withdraw(removal), self.importer.withdraw(removal))
        self.assertEqual(self.catalog(type="book").data, ())
        self.assertEqual(self.reader.get(old_url).status_code, 200)
        gone = self.reader.get(new_url)
        self.assertEqual(gone.status_code, 410)
        self.assertIn("下架", ErrorResponse.model_validate_json(gone.content).error.message)
        self.assertEqual(self.reader.get(f"{new_url}/assets/{latest.files[0].asset_id}").status_code, 410)
        self.assertEqual(self.reader.get(f"/api/v1/contents/{uuid4()}").status_code, 404)

    def test_exclusive_expiry_and_closed_synthetic_mode_block_detail_and_bytes(self) -> None:
        value = self.material()
        approval = self.publish(value)
        end = approval.expires_at
        assert end is not None
        self.now = end - timedelta(microseconds=1)
        with self.client() as current:
            self.login(current)
            path = f"/api/v1/contents/{value.version_id}"
            media = f"{path}/assets/{value.files[0].asset_id}"
            self.assertEqual(current.get(path).status_code, 200)
            self.assertEqual(current.get(media).status_code, 200)
            self.now = end
            self.assertEqual(current.get(path).status_code, 410)
            self.assertEqual(current.get(media).status_code, 410)
            result = current.get("/api/v1/contents?type=avatar&locale=zh-CN")
            self.assertEqual(ApiReply[tuple[()]].model_validate_json(result.content).data, ())
        self.settings = replace(self.settings, allow_synthetic_data=False)
        with self.client() as closed:
            self.login(closed)
            self.assertEqual(closed.get(path).status_code, 404)
            self.assertEqual(closed.get(media).status_code, 404)
            result = closed.get("/api/v1/contents?type=avatar&locale=zh-CN")
            self.assertEqual(ApiReply[tuple[()]].model_validate_json(result.content).data, ())

    def test_missing_and_changed_bytes_are_reported_without_asset_fallback(self) -> None:
        book = self.book(4)
        self.publish(book)
        path = f"/api/v1/contents/{book.version_id}"
        detail = ApiReply[ContentDetail].model_validate_json(self.reader.get(path).content).data
        image_id = detail.pages[0].image_asset_id
        ref = next(a for a in detail.asset_refs if a.asset_id == image_id)
        blob = self.root / "content-media" / ref.sha256
        original = blob.read_bytes()
        blob.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                (summary,) = self.catalog(type="book").data
                self.assertFalse(summary.available)
                self.assertEqual(summary.unavailable_asset_ids, (image_id,))
                self.assertEqual(self.reader.get(path).status_code, 503)
                self.assertEqual(self.reader.get(ref.url).status_code, 503)
            if attempt == 0:
                blob.unlink()
        repaired = self.importer.stage(self.package_path(book))
        self.assertEqual(repaired.state, "published")
        self.assertEqual(self.reader.get(path).status_code, 200)
        self.assertEqual(self.reader.get(ref.url).content, original)
