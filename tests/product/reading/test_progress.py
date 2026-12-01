from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

from httpx import Response

from shenban.product.child_workspace.routes import ChildWorkspaceReply
from shenban.product.children.models import ConsentView
from shenban.product.contents.models import ContentDetail
from shenban.product.contents.package import Withdrawal
from shenban.product.database import connect
from shenban.product.identity.models import IdentityResponse
from shenban.product.reading.models import DraftEdit, ProgressWrite, ReadingProgress, ShelfBook
from shenban.product.responses import ApiReply
from tests.product.contents.support import CatalogCase
from tests.product.support import ChildFixture


class ReadingProgressTests(CatalogCase):
    def setUp(self) -> None:
        super().setUp()
        self.owner = self.registered_child()
        self.book_one = self.book(81)
        self.approval_one = self.publish(self.book_one)

    def url(self, version: UUID, owner: ChildFixture | None = None) -> str:
        return f"/api/v1/children/{(owner or self.owner).child.child_id}/reading-progress/{version}"

    def save(self, body: ProgressWrite, key: str | None = None, version: UUID | None = None) -> Response:
        response: object = self.owner.client.put(
            self.url(version or self.book_one.version_id),
            json=body.model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(key),
        )
        assert isinstance(response, Response)
        return response

    def books(self, child: ChildFixture | None = None) -> tuple[ShelfBook, ...]:
        owner = child or self.owner
        response = owner.client.get(f"/api/v1/children/{owner.child.child_id}/bookshelf")
        self.assertEqual(response.status_code, 200)
        return ApiReply[tuple[ShelfBook, ...]].model_validate_json(response.content).data

    def test_first_read_has_no_saved_progress_or_shelf_write(self) -> None:
        result = self.owner.client.get(self.url(self.book_one.version_id))
        self.assertEqual(result.status_code, 200)
        reply = ApiReply[ReadingProgress].model_validate_json(result.content)
        self.assertEqual((reply.data.revision, reply.data.page_index, reply.meta.revision), (0, 0, 0))
        self.assertIsNone(reply.data.created_at)
        self.assertEqual(self.books(), ())

    def test_page_and_tool_drafts_survive_navigation_versions_and_fresh_app(self) -> None:
        key = str(uuid4())
        pages = self.book_one.pages
        for n, (index, tool, text) in enumerate(
            ((0, "question", "回答甲"), (0, "creation", "原版创编"), (1, "expression", "第二页"))
        ):
            edit = DraftEdit.model_validate({"pageId": pages[index].page_id, "tool": tool, "text": text})
            body = ProgressWrite(page_index=index, expected_revision=n, tool_draft=edit)
            result = self.save(body, key if n == 0 else None)
            self.assertEqual(result.status_code, 200)
            reply = ApiReply[ReadingProgress].model_validate_json(result.content)
            self.assertEqual(reply.meta.revision, n + 1)
            if n == 0:
                replay = ApiReply[ReadingProgress].model_validate_json(self.save(body, key).content)
                self.assertEqual(replay.data, reply.data)
                self.assertEqual(replay.meta.operation_id, key)
        new = self.book(82, self.book_one.content_id, 2)
        self.publish(new)
        virgin = ApiReply[ReadingProgress].model_validate_json(self.owner.client.get(self.url(new.version_id)).content)
        self.assertEqual((virgin.data.revision, virgin.data.tool_draft), (0, None))
        clear = DraftEdit(page_id=pages[0].page_id, tool="question", text="")
        self.assertEqual(self.save(ProgressWrite(page_index=0, expected_revision=3, tool_draft=clear)).status_code, 200)
        with self.client() as reopened:
            reopened.cookies.update(self.owner.client.cookies)
            saved = ApiReply[ReadingProgress].model_validate_json(
                reopened.get(self.url(self.book_one.version_id)).content
            )
        self.assertEqual((saved.data.page_index, saved.data.revision), (0, 4))
        assert saved.data.tool_draft is not None
        self.assertEqual(
            [(i.page_index, i.tool, i.text) for i in saved.data.tool_draft.entries],
            [(0, "creation", "原版创编"), (1, "expression", "第二页")],
        )
        (entry,) = self.books()
        self.assertEqual(
            (entry.book_version_id, entry.page_index, entry.status), (self.book_one.version_id, 0, "available")
        )
        with connect(self.settings) as conn:
            audit = conn.execute("SELECT diff FROM product_audit_events WHERE action='reading.saved'").fetchall()
        self.assertEqual(len(audit), 4)
        self.assertTrue(all("原版创编" not in row[0] and "回答甲" not in row[0] for row in audit))

    def test_page_bounds_concurrent_expected_revision_and_key_conflicts(self) -> None:
        self.assertEqual(self.save(ProgressWrite(page_index=2, expected_revision=0)).status_code, 422)
        wrong = DraftEdit(page_id=self.book_one.pages[1].page_id, tool="question", text="页标识错配")
        self.assertEqual(self.save(ProgressWrite(page_index=0, expected_revision=0, tool_draft=wrong)).status_code, 422)
        url = self.url(self.book_one.version_id)
        valid = ProgressWrite(page_index=0, expected_revision=0)
        self.assertEqual(self.owner.client.put(url, json=valid.model_dump(by_alias=True)).status_code, 403)
        for invalid in (-1, True):
            self.assertEqual(
                self.owner.client.put(
                    url, json={"pageIndex": invalid, "expectedRevision": 0}, headers=self.owner.headers()
                ).status_code,
                422,
            )
        self.assertEqual(self.books(), ())
        keys = (str(uuid4()), str(uuid4()))
        with ThreadPoolExecutor(max_workers=2) as executor:
            writes = list(executor.map(lambda k: self.save(valid, k), keys))
        self.assertEqual(sorted(r.status_code for r in writes), [200, 409])
        key = next(k for k, r in zip(keys, writes, strict=True) if r.status_code == 200)
        self.assertEqual(self.save(ProgressWrite(page_index=1, expected_revision=1), key).status_code, 409)
        self.assertEqual(self.save(ProgressWrite(page_index=1, expected_revision=1)).status_code, 200)
        self.assertEqual(self.save(valid, key).status_code, 409)

    def test_unavailable_books_preserve_shelf_history_without_substituting_a_new_version(self) -> None:
        self.assertEqual(self.save(ProgressWrite(page_index=1, expected_revision=0)).status_code, 200)
        other = self.book(82, self.book_one.content_id, 2)
        self.publish(other)
        self.assertEqual(
            self.save(ProgressWrite(page_index=0, expected_revision=0), version=other.version_id).status_code, 200
        )
        self.importer.withdraw(
            Withdrawal(version_id=self.book_one.version_id, withdrawn_by=self.reviewer, reason="合成撤架")
        )
        self.assertEqual(self.owner.client.get(self.url(self.book_one.version_id)).status_code, 410)
        self.assertEqual(self.save(ProgressWrite(page_index=0, expected_revision=1)).status_code, 410)
        path = f"/api/v1/children/{self.owner.child.child_id}/bookshelf"
        first = ApiReply[tuple[ShelfBook, ...]].model_validate_json(
            self.owner.client.get(path, params={"limit": 1}).content
        )
        self.assertTrue(first.meta.has_more)
        self.assertEqual(first.data[0].book_version_id, other.version_id)
        cursor = first.meta.next_cursor
        assert cursor is not None
        final = ApiReply[tuple[ShelfBook, ...]].model_validate_json(
            self.owner.client.get(path, params={"cursor": cursor}).content
        )
        (last,) = final.data
        self.assertEqual(
            (last.book_version_id, last.status, last.title, last.cover_asset_id),
            (self.book_one.version_id, "unavailable", None, None),
        )
        self.assertFalse(final.meta.has_more)
        self.assertIsNone(final.meta.next_cursor)
        self.assertIn("下架", last.reason or "")
        avatar = self.material(number=95)
        self.publish(avatar)
        self.assertEqual(self.owner.client.get(self.url(avatar.version_id)).status_code, 404)

    def test_foreign_family_and_withdrawn_service_cannot_read_write_or_replay(self) -> None:
        key = str(uuid4())
        initial = ProgressWrite(page_index=0, expected_revision=0)
        self.assertEqual(self.save(initial, key).status_code, 200)
        path = self.url(self.book_one.version_id)
        other = self.registered_child()
        self.assertEqual(other.client.get(path).status_code, 404)
        self.assertEqual(
            other.client.put(path, json=initial.model_dump(by_alias=True), headers=other.headers()).status_code, 404
        )
        self.assertEqual(self.books(other), ())
        base = f"/api/v1/children/{self.owner.child.child_id}"
        facts = ApiReply[tuple[ConsentView, ...]].model_validate_json(self.owner.client.get(f"{base}/consents").content)
        service = next(c for c in facts.data if c.purpose == "service")
        revoke = self.owner.client.post(
            f"/api/v1/consents/{service.consent_id}/revoke",
            headers=self.owner.headers(),
            json={"expectedRevision": service.revision, "reason": "合成撤回"},
        )
        self.assertEqual(revoke.status_code, 200)
        self.assertEqual(self.owner.client.get(path).status_code, 403)
        self.assertEqual(self.save(initial, key).status_code, 403)
        self.assertEqual(self.owner.client.get(f"{base}/bookshelf").status_code, 403)

    def test_activated_child_shares_own_progress_and_cannot_select_another_child(self) -> None:
        foreign = self.registered_child()
        self.assertEqual(self.save(ProgressWrite(page_index=1, expected_revision=0)).status_code, 200)
        client = self.owner.client
        activated = client.post(
            "/api/v1/session/child",
            json={"childId": self.owner.child.child_id, "confirmed": True},
            headers=self.owner.headers(),
        )
        self.assertEqual(activated.status_code, 200)
        now = ChildWorkspaceReply.model_validate_json(activated.content)
        actor = IdentityResponse.model_validate_json(client.get("/api/v1/me").content).data.user_id
        progress = ApiReply[ReadingProgress].model_validate_json(client.get(self.url(self.book_one.version_id)).content)
        self.assertEqual((progress.data.page_index, str(progress.data.actor_id)), (1, actor))
        self.assertNotEqual(actor, self.owner.actor_id)
        headers = {"X-CSRF-Token": now.meta.csrf_token, "Idempotency-Key": str(uuid4())}
        write = client.put(
            self.url(self.book_one.version_id), json={"expectedRevision": 1, "pageIndex": 0}, headers=headers
        )
        self.assertEqual(write.status_code, 200)
        self.assertEqual(self.books()[0].page_index, 0)
        self.assertEqual(client.get(self.url(self.book_one.version_id, foreign)).status_code, 403)
        self.assertEqual(client.get(f"/api/v1/children/{foreign.child.child_id}/bookshelf").status_code, 403)

    def test_missing_page_audio_blocks_saving_and_repair_restores_exact_progress(self) -> None:
        key = str(uuid4())
        body = ProgressWrite(page_index=1, expected_revision=0)
        self.assertEqual(self.save(body, key).status_code, 200)
        url = self.url(self.book_one.version_id)
        response = self.owner.client.get(f"/api/v1/contents/{self.book_one.version_id}")
        book = ApiReply[ContentDetail].model_validate_json(response.content).data
        audio = next(ref for ref in book.asset_refs if ref.asset_id == book.pages[1].audio_asset_id)
        (self.root / "content-media" / audio.sha256).unlink()
        self.assertEqual(self.owner.client.get(url).status_code, 503)
        self.assertEqual(self.save(body, key).status_code, 503)
        self.assertEqual(self.books()[0].status, "unavailable")
        self.importer.stage(self.package_path(self.book_one))
        original = ApiReply[ReadingProgress].model_validate_json(self.owner.client.get(url).content).data
        self.assertEqual((original.page_index, original.revision), (1, 1))
