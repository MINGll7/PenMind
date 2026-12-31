"""Cross-library, integrity, and recovery checks. Only isolated libraries are written."""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import threading
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from server import ai, ai_store, backups, connections, library, media, snapshots
from server.jobs import Jobs


ROOT = Path(__file__).resolve().parents[1]
LEGACY = ROOT.parent / "AI产品经理知识库-手记对照版"
PDF = ROOT.parent.parent.parent / "AI" / "ai产品经理.pdf"


def _modified(path: Path, change) -> io.BytesIO:
    with zipfile.ZipFile(path) as source:
        files = {name: source.read(name) for name in source.namelist()}
    change(files)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dest:
        for name, payload in files.items():
            dest.writestr(name, payload)
    out.seek(0)
    return out


class PortableBackup(unittest.TestCase):
    def setUp(self):
        self.home = ROOT / "tests" / ("backup-" + uuid.uuid4().hex)
        self.home.mkdir()
        self.addCleanup(self._cleanup)
        self.addCleanup(setattr, library, "_path", library._path)
        self.addCleanup(setattr, ai_store, "_data", getattr(ai_store, "_data", None))
        self.data = self._open("source")

    def _cleanup(self):
        destination = self.home.resolve()
        self.assertEqual(destination.parent, (ROOT / "tests").resolve())
        self.assertRegex(destination.name, "^backup-[0-9a-f]{32}$")
        shutil.rmtree(destination)

    def _open(self, name, *, legacy=False):
        data = self.home / name
        library.init(data, LEGACY if legacy else None, PDF if legacy else None)
        connections.init()
        ai.init(data)
        self.jobs = Jobs(data, threading.RLock())
        return data

    def _pages(self):
        image = media._put(self.data, media.jpeg(Image.new("RGB", (120, 90), "blue")), ".jpg")
        pages = []
        for i in range(3):
            pages.append({
                "title": f"页 {i}", "sourcePage": i + 1, "draft": i == 2, "image": "/api/files/" + image,
                "blocks": [{"id": f"b{i}", "title": "知识点", "body": f"KV Cache {i}", "personal": "我的补记",
                            "tags": ["缓存"], "annotations": [], "regions": []}],
            })
        return library.create_book_with_pages("测试手记", "", pages)[1]

    def test_portable_roundtrip_rebuilds_indices_and_keeps_partial_baseline(self):
        a, b, draft = self._pages()
        before = library.page(a)
        partial = {"title": "", "nav": "", "blocks": [{"id": "b0", "body": "采纳的文字"}]}
        current = library.save({**before, "personal": "第二次编辑"}, baseline=partial)
        connections.connect({"pageId": a, "blockId": "b0", "target": b, "targetBlock": "b1", "note": "关联"})
        connections.edit_topic({"pageId": a, "blockId": "b0", "action": "new", "name": "性能"})
        library.manage(dict(kind="page", action="delete", id=draft))
        cfg = ai.configure({"web": False, "prompt": "保留原序"})
        call = ai_store.start_call(cfg, a, "测试")
        ai_store.finish_call(call, cfg, "完成", {"usage": {"input_tokens": 30, "output_tokens": 10}})
        ledger = ai.usage()
        with patch.object(ai, "settings", return_value={**cfg, "hasKey": True}):
            self.jobs.submit({"ids": [a, b], "confirmed": True, "batch": uuid.uuid4().hex,
                              "fingerprint": cfg["fingerprint"]})
        self.jobs.sql("UPDATE jobs SET status='running' WHERE pageId=?", a)
        for sub in ("credentials", "staging", "snapshots", "logs"):
            (self.data / sub).mkdir()
            (self.data / sub / "private.txt").write_text("NOT-FOR-EXPORT", encoding="utf-8")
        media._put(self.data, b"NOT-FOR-EXPORT", ".pdf")
        with ai_store._db() as db:
            private = ai_store._load(db)
            private.update(credential="a" * 32, key="NOT-FOR-EXPORT")
            db.execute("UPDATE profile SET config=?", (json.dumps(private),))
        archive = backups.create(self.data)
        self.assertNotIn(b"NOT-FOR-EXPORT", archive.read_bytes())
        with zipfile.ZipFile(archive) as z:
            self.assertNotIn("credential", z.read("data/model.profile.jsonl").decode())
            self.assertEqual(len([n for n in z.namelist() if n.startswith("files/")]), 1)
        destination = self._open("destination")
        digest = archive.stem.rsplit("-", 1)[1]
        with archive.open("rb") as uploaded:
            backups.restore(destination, uploaded, digest)
        self.assertEqual(library.page(a), current)
        self.assertEqual(library.revision(a, 1), before)
        self.assertEqual(library.baseline(a), partial)
        self.assertEqual(len(library.search("KVCache")), 2)
        self.assertEqual(len(connections.links(b)), 1)
        self.assertEqual(len(library.tree()["topics"]), 1)
        self.assertEqual(library.trash()[0]["id"], draft)
        self.assertFalse(ai.settings()["hasKey"])
        self.assertFalse(ai.settings()["web"])
        self.assertEqual(ai.settings()["prompt"], "保留原序")
        self.assertEqual(ai.usage(), ledger)
        self.assertEqual([j["status"] for j in self.jobs.items()], ["paused", "paused"])
        with self.assertRaises(ValueError):
            self.jobs.action(self.jobs.items()[0]["id"], "resume")
        self.assertTrue(next((destination / "rollback").glob("*.zip")).is_file())

    @unittest.skipUnless((LEGACY / "打开手记.html").is_file(), "本机没有个人手记")
    def test_legacy_into_independently_imported_library(self):
        self._open("source", legacy=True)
        before = library.tree()
        check = library.page("p3")
        check["blocks"][3]["personal"] = "旧库测试补记"
        expected = library.save(check)
        archive = backups.create(self.data)
        dest = self._open("another", legacy=True)
        old_archive = next((dest / "archive").glob("*.zip"))
        with zipfile.ZipFile(old_archive, "a") as z:
            z.comment = b"independent import"
        with archive.open("rb") as upload:
            backups.restore(dest, upload)
        library.init(dest, LEGACY, PDF)
        self.assertEqual(library.tree(), before)
        self.assertEqual(library.page("p3"), expected)
        self.assertEqual([r["blockId"] for r in library.search("KV Cache")], ["p3-4", "p3-6"])
        self.assertEqual(snapshots.digest(old_archive), snapshots.digest(self.data / "archive" / old_archive.name))
        if PDF.is_file():
            self.assertEqual(snapshots.digest(dest / "files" / Path(expected["original"]).name), snapshots.digest(PDF))

    def test_accept_pre_study_backup(self):
        first = self._pages()[0]
        archive = backups.create(self.data)
        def downgrade(files):
            manifest = json.loads(files["manifest.json"])
            manifest["version"] = 1
            del manifest["tables"]["main.study_cards"]
            path = "data/main.study_cards.jsonl"
            del manifest["files"][path], files[path]
            files["manifest.json"] = json.dumps(manifest)
        dest = self._open("v1")
        backups.restore(dest, _modified(archive, downgrade))
        self.assertEqual(library.page(first)["title"], "页 0")
        with library._connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM study_cards").fetchone()[0], 0)

    def test_study_card_is_portable_and_requires_valid_data(self):
        from server import study
        first = self._pages()[0]
        card = study.new_data("哪种缓存？", "KV Cache", "a" * 64)
        with library._connection(True) as db:
            db.execute("INSERT INTO study_cards VALUES(?,?,?,?)", ("card1", first, "b0", json.dumps(card)))
        archive = backups.create(self.data)
        dest = self._open("with-cards")
        with archive.open("rb") as upload:
            backups.restore(dest, upload)
        with library._connection() as db:
            row = db.execute("SELECT * FROM study_cards").fetchone()
            self.assertEqual(row["page"], first)
            self.assertEqual(json.loads(row["data"]), card)
        with self.assertRaises(ValueError):
            backups._validate_row("main.study_cards",dict(row, data="{}"))

    def test_invalid_archives_do_not_modify_active_library(self):
        first = self._pages()[0]
        archive = backups.create(self.data)
        newer = library.save({**library.page(first), "personal": "不要覆盖"})

        def upgrade(files):
            manifest = json.loads(files["manifest.json"])
            manifest["version"] += 1
            files["manifest.json"] = json.dumps(manifest)

        for action in (upgrade, lambda files: files.update({"../../escape": "bad"}),
                       lambda files: files.update({"credentials/key.dpapi": "bad"}),
                       lambda files: files.update({"data/main.revisions.jsonl": b"changed"}),
                       lambda files: files.pop("data/main.nodes.jsonl")):
            with self.subTest(action=action), self.assertRaises(ValueError):
                backups.restore(self.data, _modified(archive, action))
            self.assertEqual(library.page(first), newer)
        with archive.open("rb") as uploaded, self.assertRaisesRegex(ValueError, "SHA-256"):
            backups.restore(self.data, uploaded, "0" * 64)
        self.assertFalse((self.home / "escape").exists())
        self.assertEqual(library.page(first), newer)
        self.assertFalse(list(self.data.glob(".restore-*")))

    def test_invalid_tree_rejected_even_with_self_consistent_manifest(self):
        first = self._pages()[0]
        archive = backups.create(self.data)
        before = library.page(first)

        def change(files):
            key = "data/main.nodes.jsonl"
            records = [json.loads(line) for line in files[key].splitlines()]
            records[0]["parent"] = records[0]["id"]
            files[key] = b"".join(json.dumps(r).encode() + b"\n" for r in records)
            manifest = json.loads(files["manifest.json"])
            manifest["files"][key] = {"size": len(files[key]), "sha256": hashlib.sha256(files[key]).hexdigest()}
            files["manifest.json"] = json.dumps(manifest)

        with self.assertRaisesRegex(ValueError, "层级异常"):
            backups.restore(self.data, _modified(archive, change))
        self.assertEqual(library.page(first), before)
        self.assertEqual(len(library.search("KV Cache")), 2)

    def test_failure_after_staging_rolls_back_all_three_databases_and_assets(self):
        self._pages()
        archive = backups.create(self.data)
        dest = self._open("new")
        original_book = library.manage({"kind": "book", "action": "add", "name": "保留此手记"})
        pid = library.manage({"kind": "page", "action": "add", "name": "本地页", "parentId": original_book})
        ai.configure({"prompt": "恢复失败时必须保留的提示词"})
        original = library.page(pid)
        install = backups._install_assets

        def fail(*args):
            install(*args)
            raise OSError("simulated disk failure")

        with archive.open("rb") as upload, patch.object(backups, "_install_assets", side_effect=fail):
            with self.assertRaises(OSError):
                backups.restore(dest, upload)
        self.assertEqual(library.page(pid), original)
        self.assertEqual(ai.settings()["prompt"], "恢复失败时必须保留的提示词")
        self.assertEqual(self.jobs.items(), [])
        self.assertEqual(list((dest / "files").iterdir()), [])
        rollback = next((dest / "rollback").glob("*.zip"))
        library.save({**original, "personal": "暂时修改"})
        with rollback.open("rb") as upload:
            backups.restore(dest, upload)
        self.assertEqual(library.page(pid), original)
