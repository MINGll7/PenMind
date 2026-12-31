"""Removal and shared-attachment checks using only synthetic SQLite libraries."""
import json
import shutil
import stat
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from server import ai, ai_store, connections, library, media, recycle, snapshots
from server.jobs import Jobs


class SnapshotRemoval(unittest.TestCase):
    def setUp(self):
        self.home = Path(__file__).resolve().parent / ("recovery-" + uuid4().hex)
        self.data = self.home / "library"
        self.addCleanup(self.cleanup)
        self.addCleanup(setattr, library, "_path", library._path)
        self.addCleanup(setattr, ai_store, "_data", getattr(ai_store, "_data", None))
        library.init(self.data)
        connections.init()
        ai.init(self.data)
        Jobs(self.data, threading.RLock())  # Initialize an idle local queue only.
        self.asset = self._file(b"synthetic image", ".jpg")
        self.original = self._file(b"synthetic common original", ".pdf")
        self.book, (self.pid,) = library.create_book_with_pages("测试", "", [{
            "title": "第一页", "draft": False, "image": self._url(self.asset),
            "original": self._url(self.original),
        }])

    def cleanup(self):
        target = self.home.resolve()
        self.assertEqual(target.parent, Path(__file__).resolve().parent)
        self.assertRegex(target.name, "^recovery-[0-9a-f]{32}$")
        if target.is_dir():
            shutil.rmtree(target)

    def _file(self, payload, extension):
        return media.asset(self.data, media._put(self.data, payload, extension))

    @staticmethod
    def _url(asset):
        return "/api/files/" + asset.name

    def _manifest(self, sid):
        return self.data / "snapshots" / sid / "manifest.json"

    def _purge(self):
        library.manage(dict(action="delete", kind="page", id=self.pid))
        req = {"ids": [self.pid], "all": False}
        token = recycle.preview(self.data, req)["token"]
        recycle.purge(self.data, dict(req, confirmed=True, token=token))

    def test_new_manifest_does_not_repin_unrelated_files_or_deleted_material(self):
        unrelated = self._file(b"orphan", ".png")
        external = self.home / "source.pdf"
        external.write_bytes(self.original.read_bytes())
        bundle = self.data / "archive" / ("a" * 64 + ".zip")
        bundle.parent.mkdir()
        bundle.write_bytes(b"legacy copy")
        sid = snapshots.create(self.data, "删除前")
        manifest = self._manifest(sid)
        info, = snapshots.points(self.data)
        self.assertEqual(info["bytes"], sum(p.stat().st_size for p in manifest.parent.iterdir()))
        self.assertCountEqual(json.loads(manifest.read_text("utf8"))["assets"],
                              ["files/" + f.name for f in (self.asset, self.original)])
        self._purge()
        newer = snapshots.create(self.data)
        self.assertEqual(json.loads(self._manifest(newer).read_text("utf8"))["assets"], [])
        self.assertEqual(snapshots.remove(self.data, sid), {"removedFiles": 2, "failedFiles": 0})
        self.assertFalse(self.asset.exists())
        self.assertFalse(self.original.exists())
        self.assertEqual(external.read_bytes(), b"synthetic common original")
        self.assertEqual(bundle.read_bytes(), b"legacy copy")
        self.assertEqual(unrelated.read_bytes(), b"orphan")
        snapshots.restore(self.data, newer)
        self.assertEqual(library.tree()["books"][0]["pages"], [])

    def test_last_point_can_be_removed_and_current_library_remains_usable(self):
        sid = snapshots.create(self.data)
        self.assertEqual(snapshots.remove(self.data, sid), {"removedFiles": 0, "failedFiles": 0})
        self.assertEqual(snapshots.points(self.data), [])
        self.assertEqual(library.page(self.pid)["image"], self._url(self.asset))
        self.assertTrue(self.asset.is_file() and self.original.is_file())
        with self.assertRaises(ValueError):
            snapshots.remove(self.data, sid)

    def test_older_windows_manifest_protects_every_listed_file_until_removed(self):
        sid = snapshots.create(self.data)
        self._purge()
        other = snapshots.create(self.data)
        old = self._manifest(other)
        record = json.loads(old.read_text("utf8"))
        # Legacy points listed everything on disk, even files absent from their DB.
        record["assets"] = ["files\\" + self.original.name]
        old.write_text(json.dumps(record), "utf8")
        self.assertEqual(snapshots.remove(self.data, sid)["removedFiles"], 1)
        self.assertTrue(self.original.is_file())
        self.assertFalse(self.asset.exists())
        snapshots.restore(self.data, other)
        self.assertEqual(snapshots.remove(self.data, other)["removedFiles"], 1)
        self.assertFalse(self.original.exists())

    def test_other_point_with_shared_page_is_restorable(self):
        first = snapshots.create(self.data)
        edited = library.save({**library.page(self.pid), "personal": "校对后的原文"})
        second = snapshots.create(self.data)
        self._purge()
        self.assertEqual(snapshots.remove(self.data, first)["removedFiles"], 0)
        snapshots.restore(self.data, second)
        self.assertEqual(library.page(self.pid), edited)
        self.assertTrue(self.asset.is_file() and self.original.is_file())

    def test_trashed_draft_and_prior_revision_hold_their_originals(self):
        # Simulate a historical revision whose original differs from today's.
        replacement = self._file(b"replacement", ".png")
        updated = {**library.page(self.pid), "draft": True, "rev": 2, "original": self._url(replacement)}
        with library._connection(True) as db:
            library._write(db, updated, "旧格式迁移")
        library.manage(dict(action="delete", kind="page", id=self.pid))
        sid = snapshots.create(self.data)
        self.assertEqual(len(json.loads(self._manifest(sid).read_text("utf8"))["assets"]), 3)
        self.assertEqual(snapshots.remove(self.data, sid)["removedFiles"], 0)
        self.assertTrue(all(path.is_file() for path in (self.asset, self.original, replacement)))
        library.manage(dict(action="restore", kind="page", id=self.pid))
        self.assertEqual(library.revision(self.pid, 1)["original"], self._url(self.original))

    def test_refuses_traversal_unexpected_members_and_tampered_database(self):
        sid = snapshots.create(self.data)
        for malformed in ("", None, [],
                          "../" + sid, sid + "/jobs.db", "2035-13-41_00-22-11_abcdef"):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                snapshots.remove(self.data, malformed)
        manifest = self._manifest(sid)
        before = json.loads(manifest.read_text("utf8"))
        for entry in ("files/../library.db", str(self.original), "archive/" + "a" * 64 + ".zip"):
            manifest.write_text(json.dumps({**before, "assets": [entry]}), "utf8")
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                snapshots.remove(self.data, sid)
        manifest.write_text(json.dumps(before), "utf8")
        extra = manifest.parent / "unrelated.txt"
        extra.write_text("keep", "utf8")
        with self.assertRaises(ValueError):
            snapshots.remove(self.data, sid)
        self.assertEqual(extra.read_text("utf8"), "keep")
        extra.unlink()
        with (manifest.parent / "jobs.db").open("ab") as f:
            f.write(b"corrupt")
        with self.assertRaises(ValueError):
            snapshots.remove(self.data, sid)
        self.assertTrue(manifest.is_file())

    def test_junction_or_reparse_point_aborts_before_any_removal(self):
        sid = snapshots.create(self.data)
        self._purge()
        manifest = self._manifest(sid)
        lstat = Path.lstat
        for unsafe in (manifest.parent.parent, manifest.parent, manifest, self.asset.parent, self.asset):
            def redirected(path):
                if path == unsafe:
                    return SimpleNamespace(st_mode=lstat(path).st_mode,
                                           st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                return lstat(path)
            with self.subTest(path=unsafe), patch.object(Path, "lstat", redirected), self.assertRaises(ValueError):
                snapshots.remove(self.data, sid)
        self.assertTrue(manifest.is_file() and self.asset.is_file() and self.original.is_file())

    def test_locked_point_is_retained_and_locked_attachment_is_reported(self):
        sid = snapshots.create(self.data)
        self._purge()
        unlink = Path.unlink

        def locked(path, *args, **kwargs):
            if path.name == "library.db" or path == self.original:
                raise PermissionError("locked")
            return unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", locked), self.assertRaises(ValueError):
            snapshots.remove(self.data, sid)
        self.assertEqual([p["id"] for p in snapshots.points(self.data)], [sid])
        self.assertTrue(self.original.exists() and self.asset.exists())

        def locked_original(path, *args, **kwargs):
            if path == self.original:
                raise PermissionError("locked")
            return unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", locked_original):
            self.assertEqual(snapshots.remove(self.data, sid), {"removedFiles": 1, "failedFiles": 1})
        self.assertEqual(snapshots.points(self.data), [])
        self.assertTrue(self.original.is_file())
        self.assertFalse(self.asset.exists())


if __name__ == "__main__":
    unittest.main()
