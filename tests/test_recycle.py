"""Exercise permanent deletion only inside fresh, synthetic local libraries."""
import json
import shutil
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from server import ai, ai_store, backups, connections, library, media, recycle, snapshots, study
from server.jobs import Jobs


def _page(title, image="", original="", *, draft=False):
    return dict(title=title, draft=draft, image=image, original=original, blocks=[{
        "id": "block", "title": title, "body": title + "的段落", "personal": "",
        "tags": [], "annotations": [], "regions": [],
    }])


def _trash(pid, kind="page"):
    library.manage(dict(kind=kind, action="delete", id=pid))


def _one(pid):
    return {"all": False, "ids": [pid]}


def _all():
    return {"all": True, "ids": [r["id"] for r in library.trash()]}


class Recycle(unittest.TestCase):
    def setUp(self):
        self.home = Path(__file__).resolve().parent / ("recycle-" + uuid.uuid4().hex)
        self.home.mkdir()
        self.addCleanup(self._cleanup)
        self.addCleanup(setattr, library, "_path", library._path)
        self.addCleanup(setattr, ai_store, "_data", getattr(ai_store, "_data", None))
        self.enterContext(patch.object(ai, "_post", side_effect=AssertionError("no network")))
        self._open("library")

    def _cleanup(self):
        folder = self.home.resolve()
        self.assertEqual(folder.parent, Path(__file__).resolve().parent)
        self.assertRegex(folder.name, r"^recycle-[0-9a-f]{32}$")
        shutil.rmtree(folder)

    def _open(self, name):
        self.data = self.home / name
        library.init(self.data)
        connections.init()
        ai.init(self.data)
        self.jobs = Jobs(self.data, threading.RLock())  # Never start the worker loop.

    def _jpeg(self, color):
        raw = media.jpeg(Image.new("RGB", (80, 60), color))
        return "/api/files/" + media._put(self.data, raw, ".jpg")

    def _file(self, url):
        return media.asset(self.data, Path(url).name)

    def _queue(self, *ids):
        cfg = {**ai.settings(), "hasKey": True}
        with patch.object(ai, "settings", return_value=cfg):
            self.jobs.submit(dict(ids=list(ids), fingerprint=cfg["fingerprint"],
                                  confirmed=True, batch=uuid.uuid4().hex))

    def _confirmed(self, body, **expected):
        plan = recycle.preview(self.data, body)
        for key, value in expected.items():
            self.assertEqual(plan[key], value, key)
        self.assertTrue(plan["token"])
        return {**body, "token": plan["token"], "confirmed": True}

    def _purge(self, body, **expected):
        recycle.purge(self.data, self._confirmed(body, **expected))

    def _restore_zip(self, archive, name):
        self._open(name)
        with archive.open("rb") as stream:
            backups.restore(self.data, stream, snapshots.digest(archive))

    def test_delete_cleans_index_cards_links_pending_jobs_and_anonymizes_meter(self):
        book, (a, b) = library.create_book_with_pages("手记", "", [
            _page("消失的内容"), _page("保留的内容")])
        kept = library.page(b)
        library.save({**library.page(a), "personal": "另一版"})
        connections.connect(dict(pageId=b, blockId="block", target=a, targetBlock="block"))
        topic = connections.edit_topic(dict(action="new", name="串读", pageId=a, blockId="block"))
        connections.edit_topic(dict(action="add", topicId=topic, pageId=b, blockId="block"))
        cfg = ai.settings()
        for pid in (a, b):
            card = study.new_data("哪页", "复习", "a" * 64)
            with library._connection(True) as db:
                db.execute("INSERT INTO study_cards VALUES(?,?,?,?)", (pid, pid, "block", json.dumps(card)))
            call = ai_store.start_call(cfg, pid, "本机测试")
            ai_store.finish_call(call, cfg, "完成", {"usage": {"input_tokens": 20, "output_tokens": 5}})
        before = ai.usage()["rows"]
        self._queue(a, b)
        self.jobs.sql("UPDATE jobs SET status='review',candidate=? WHERE pageId=?",
                      json.dumps({"title": "未采用结果", "blocks": []}), a)
        _trash(a)
        self._purge(_one(a), pages=1, revisions=2, cards=1, jobs=1, files=0)
        self.assertEqual(library.trash(), [])
        self.assertEqual(library.page(b), kept)
        self.assertEqual(library.tree()["books"][0]["id"], book)
        self.assertEqual([r["pageId"] for r in self.jobs.items()], [b])
        self.assertEqual(connections.links(b), [])
        self.assertEqual(library.search("消失的内容"), [])
        self.assertEqual(library.search("保留的内容")[0]["pageId"], b)
        with library._connection() as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            for table, col in (("nodes", "id"), ("pages", "id"), ("revisions", "page"),
                               ("documents", "page"), ("study_cards", "page")):
                self.assertIsNone(db.execute(f"SELECT 1 FROM {table} WHERE {col}=?", (a,)).fetchone(), table)
            self.assertEqual(db.execute("SELECT page FROM study_cards").fetchone()[0], b)
            self.assertIsNone(db.execute("SELECT 1 FROM search_index WHERE search_index MATCH ?",
                                         ("消失的内容",)).fetchone())
            raw = db.execute("SELECT data FROM topics WHERE id=?", (topic,)).fetchone()[0]
            self.assertEqual([item["pageId"] for item in json.loads(raw)["items"]], [b])
        self.assertEqual(ai.usage()["rows"], [{**r, "page_id": "" if r["page_id"] == a else b} for r in before])
        self._restore_zip(backups.create(self.data), "after-delete")
        self.assertEqual(library.page(b), kept)
        self.assertEqual([r["pageId"] for r in self.jobs.items()], [b])
        self.assertEqual(library.trash(), [])

    def test_shared_original_and_unrelated_assets_survive_only_unique_image_removed(self):
        external = self.home / "source.pdf"
        raw = b"%PDF-1.7 synthetic source"
        external.write_bytes(raw)
        pdf = "/api/files/" + media._put(self.data, raw, ".pdf")
        red, blue, unrelated = [self._jpeg(c) for c in ("red", "blue", "white")]
        _, (a, b) = library.create_book_with_pages("共用原稿", "", [
            _page("第一页", red, pdf), _page("第二页", blue, pdf, draft=True)])
        prior = backups.create(self.data)
        digest = snapshots.digest(prior)
        _trash(a)
        self._purge(_one(a), pages=1, files=1, retained=1)
        self.assertFalse(self._file(red).exists())
        self.assertEqual(self._file(pdf).read_bytes(), raw)
        self.assertTrue(self._file(blue).is_file())
        self.assertTrue(self._file(unrelated).is_file())
        self.assertEqual(library.page(b)["original"], pdf)
        self.assertEqual(external.read_bytes(), raw)
        self.assertEqual(snapshots.digest(prior), digest)
        self._restore_zip(prior, "before-delete")
        self.assertEqual(library.page(a)["image"], red)
        self.assertTrue(self._file(red).is_file())

    def test_duplicate_image_held_by_another_trashed_group_then_released_once(self):
        image = self._jpeg("green")
        _, (a, b) = library.create_book_with_pages("重复原稿", "", [
            _page("一", image, image), _page("二", image, image)])
        _trash(a)
        _trash(b)
        self._purge(_one(a), files=0, retained=1)
        self.assertTrue(self._file(image).is_file())
        self._purge(_one(b), files=1, retained=0)
        self.assertFalse(self._file(image).exists())

    def test_restore_point_protects_old_assets_without_pinning_later_uploads(self):
        image = self._jpeg("orange")
        book, (old,) = library.create_book_with_pages("快照", "", [_page("原页", image, image)])
        sid = snapshots.create(self.data, "先前的恢复点")
        new = self._jpeg("pink")
        library.create_pages(book, [_page("新增页", new, new)])
        _trash(book, "book")
        self._purge(_one(book), pages=2, files=1, retained=1)
        self.assertEqual(library.tree()["books"], [])
        self.assertTrue(self._file(image).is_file())
        self.assertFalse(library.references_file(Path(image).name))
        self.assertFalse(self._file(new).exists())
        snapshots.restore(self.data, sid)
        self.assertTrue(library.references_file(Path(image).name))
        self.assertEqual(library.page(old)["image"], image)
        self.assertEqual(len(library.tree()["books"][0]["pages"]), 1)

    def test_purging_an_import_drops_original_bundle_from_future_backups(self):
        book, (first, other) = library.create_book_with_pages("导入记录", "", [_page("一"), _page("二")])
        with library._connection(True) as db:
            db.execute("INSERT INTO imports VALUES('legacy',?,?)", ('a'*64, library._now()))
            db.execute("UPDATE revisions SET actor='旧库导入'")
        page = library.page(other)
        library.save({**page,"links":[dict(pageId=first,blockId="block",label="一")]})
        _trash(first)
        self._purge(_one(first))
        self.assertEqual(library.page(other)["links"], [])
        # No archive exists in this test. An attempted reimport would fail.
        library.init(self.data, self.home)
        self._restore_zip(backups.create(self.data), "after-import-removal")
        self.assertEqual(library.page(other)["bookId"], book)
        self.assertEqual(library.page(other)["links"], [])
        self.assertEqual(len(library.tree()["books"][0]["pages"]), 1)

    def test_independent_child_cannot_be_silently_removed_or_orphaned(self):
        cat = library.manage(dict(action="add", kind="category", name="上级"))
        book, (a, b) = library.create_book_with_pages("手记", cat, [_page("一"), _page("二")])
        _trash(a)
        _trash(cat, "category")
        self.assertCountEqual(_all()["ids"], [a, cat])
        for body in (_one(cat), _one(book), _one(b), dict(ids=[a, cat], all=False),
                     dict(ids=[cat], all=True), dict(ids=[], all=True)):
            with self.subTest(body=body), self.assertRaises(ValueError):
                recycle.preview(self.data, body)
        self._purge(_one(a), pages=1)
        self.assertEqual(_all()["ids"], [cat])
        self._restore_zip(backups.create(self.data), "partial")
        library.manage(dict(action="restore", kind="category", id=cat))
        self.assertEqual([p["id"] for p in library.tree()["books"][0]["pages"]], [b])

    def test_clear_requires_current_complete_list_and_preserves_active_pages(self):
        book, (a, _) = library.create_book_with_pages("父节点", "", [_page("甲"), _page("乙")])
        _, (b, kept) = library.create_book_with_pages("其他", "", [_page("丙"), _page("丁")])
        _trash(a)
        _trash(book, "book")
        stale = self._confirmed(_all(), pages=2)
        _trash(b)
        with self.assertRaises(ValueError):
            recycle.purge(self.data, stale)
        self.assertCountEqual(_all()["ids"], [a, book, b])
        self._purge(_all(), pages=3)
        self.assertEqual(library.trash(), [])
        self.assertEqual(library.page(kept)["title"], "丁")
        self._restore_zip(backups.create(self.data), "cleared")
        self.assertEqual(library.page(kept)["title"], "丁")

    def test_confirmation_bound_to_target_and_previewed_revision(self):
        _, (a, b) = library.create_book_with_pages("手记", "", [_page("一"), _page("二")])
        with self.assertRaises(ValueError):
            recycle.preview(self.data, _one(a))
        _trash(a)
        _trash(b)
        for change in ({"confirmed": False}, {"token": "unknown"}, {"ids": [b]}):
            request = self._confirmed(_one(a))
            with self.subTest(change=change), self.assertRaises(ValueError):
                recycle.purge(self.data, {**request, **change})
        stale = self._confirmed(_one(a))
        library.manage(dict(kind="page", id=a, action="restore"))
        library.save({**library.page(a), "personal": "另一窗口新增"})
        _trash(a)
        with self.assertRaises(ValueError):
            recycle.purge(self.data, stale)
        self.assertCountEqual(_all()["ids"], [a, b])
        library.manage(dict(kind="page", id=a, action="restore"))
        self.assertEqual(library.page(a)["personal"], "另一窗口新增")

    def test_running_job_vetoes_purge_without_touching_rows_or_asset(self):
        image = self._jpeg("navy")
        _, (a,) = library.create_book_with_pages("手记", "", [_page("解析中", image)])
        self._queue(a)
        _trash(a)
        request = self._confirmed(_one(a), jobs=1)
        self.jobs.sql("UPDATE jobs SET status='running' WHERE pageId=?", a)
        with self.assertRaises(ValueError):
            recycle.purge(self.data, request)
        with self.assertRaises(ValueError):
            self._purge(_one(a))
        self.assertEqual(_all()["ids"], [a])
        self.assertTrue(self._file(image).is_file())
        self.assertEqual(self.jobs.items()[0]["status"], "running")
        self.jobs.sql("UPDATE jobs SET status='cancelled' WHERE pageId=?", a)
        self._purge(_one(a), jobs=1)
        self.assertEqual(self.jobs.items(), [])


if __name__ == "__main__":
    unittest.main()
