"""Cross-reference and rollback tests. Each case owns an empty disposable database."""
import hashlib
import shutil
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from server import connections, library, snapshots


def page(key, *, draft=False):
    # Deliberately repeat a block ID across pages. References must use both IDs.
    return {"id": key, "title": "第 " + key + " 页", "draft": draft,
            "blocks": [{"id": "same", "title": key + " 的段落", "body": "顺稿内容",
                        "personal": "", "tags": [], "regions": [], "annotations": []}]}


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.parent = Path(__file__).resolve().parent
        self.data = self.parent / ("connections-" + uuid4().hex)
        self.addCleanup(setattr, library, "_path", library._path)
        self.addCleanup(self.cleanup)
        library.init(self.data)
        connections.init()
        self.first, _ = library.create_book_with_pages("甲册", "", [page("a"), page("b")])
        self.second, _ = library.create_book_with_pages("乙册", "", [page("c"), page("d", draft=True)])
        self.edge = {"pageId": "a", "blockId": "same", "target": "c", "targetBlock": "same",
                     "note": "对照两次学习"}

    def cleanup(self):
        target = self.data.resolve()
        self.assertEqual(target.parent, self.parent)
        self.assertRegex(target.name, r"^connections-[0-9a-f]{32}$")
        if target.is_dir():
            shutil.rmtree(target)

    def topic(self, action, pid="a", **opts):
        return connections.edit_topic({"action": action, "pageId": pid, "blockId": "same", **opts})

    def route(self, topic_id):
        topic = next(t for t in library.tree()["topics"] if t["id"] == topic_id)
        return [item["pageId"] for item in topic["items"]]

    def test_same_edge_at_both_ends_and_removal_only_from_endpoint(self):
        forward, = connections.connect(self.edge)
        reverse, = connections.links("c")
        self.assertEqual(forward["edge"], reverse["edge"])
        self.assertEqual((forward["pageId"], reverse["pageId"]), ("c", "a"))
        self.assertNotEqual(forward["reverse"], reverse["reverse"])
        self.assertEqual(reverse["localBlock"], self.edge["targetBlock"])
        self.assertEqual(reverse["note"], self.edge["note"])
        with self.assertRaises(ValueError):
            connections.connect({**self.edge, "pageId": "c", "target": "a"})
        connections.connect({"pageId": "b", "remove": forward["edge"]})
        self.assertEqual(connections.links("a"), [forward])
        connections.connect({"pageId": "c", "remove": forward["edge"]})
        self.assertEqual(connections.links("a"), [])
        self.assertEqual(connections.links("c"), [])

    def test_draft_missing_target_and_same_page_rejected_before_insert(self):
        for change in ({"pageId": "d"}, {"target": "d"}, {"target": "a"},
                       {"blockId": "missing"}, {"targetBlock": "missing"}, {"target": "missing"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                connections.connect({**self.edge, **change})
        self.assertEqual(connections.links("a"), [])
        with self.assertRaises(ValueError):
            self.topic("new", "d", name="尚未入库")
        self.assertEqual(library.tree()["topics"], [])
        library.publish(["d"])
        link, = connections.connect({"pageId": "a", "target": "d"})
        self.assertEqual(link["blockId"], "")
        self.assertEqual(link["pageId"], "d")

    def test_references_survive_reorder_move_trash_and_reopen(self):
        link, = connections.connect(self.edge)
        tid = self.topic("new", name="跟随原段")
        self.topic("add", "c", topicId=tid)
        library.manage(dict(kind="page", action="move", id="c", parentId=self.first))
        library.manage(dict(kind="page", action="up", id="c"))
        library.manage(dict(kind="page", action="rename", id="c", name="更新后的页名"))
        library.init(self.data)
        connections.init()
        updated, = connections.links("a")
        self.assertEqual(updated["edge"], link["edge"])
        self.assertIn("甲册 / 更新后的页名", updated["label"])
        self.assertEqual(library.tree()["topics"][0]["items"][1]["label"],updated["label"])
        self.assertEqual(self.route(tid), ["a","c"])
        library.manage(dict(kind="page", action="delete", id="c"))
        self.assertEqual(self.route(tid), ["a"])
        self.assertEqual(connections.links("a")[0]["pageId"], "")
        library.manage(dict(kind="page", action="restore", id="c"))
        self.assertEqual(self.route(tid), ["a","c"])
        self.assertEqual(connections.links("a"), [updated])
        old = library.page("c")
        changed = library.save({**old, "blocks": []})
        self.assertEqual(self.route(tid), ["a"])
        self.assertEqual(connections.links("a")[0]["pageId"], "")
        library.save({**old, "rev": changed["rev"]}, actor="恢复版本")
        self.assertEqual(self.route(tid), ["a","c"])
        self.assertEqual(connections.links("a"), [updated])

    def test_route_crud_boundaries_and_shared_sections_are_independent(self):
        before = library.page("a")
        one = self.topic("new", name="第一条")
        two = self.topic("new", name="第二条")
        with self.assertRaises(ValueError):
            self.topic("new", name="第一条")
        with self.assertRaises(ValueError):
            self.topic("rename", topicId=two, name="第一条")
        for pid in ("b", "c"):
            self.topic("add", pid, topicId=one)
        self.assertEqual(self.route(one), ["a","b","c"])
        for pid in ("a", "d", "missing"):
            with self.subTest(pid=pid), self.assertRaises(ValueError):
                self.topic("add", pid, topicId=one)
        self.topic("up", "a", topicId=one)
        self.topic("down", "c", topicId=one)
        self.assertEqual(self.route(one), ["a","b","c"])
        self.topic("up", "c", topicId=one)
        self.assertEqual(self.route(one), ["a","c","b"])
        self.topic("down", "a", topicId=one)
        self.assertEqual(self.route(one), ["c","a","b"])
        self.topic("rename", topicId=one, name="新标题", intro="读完第一段再看另一册")
        updated = next(t for t in library.tree()["topics"] if t["id"] == one)
        self.assertEqual(updated["name"], "新标题")
        self.assertEqual(updated["intro"], "读完第一段再看另一册")
        self.topic("remove", "a", topicId=one)
        self.assertEqual(self.route(one), ["c","b"])
        with self.assertRaises(ValueError):
            self.topic("remove", "a", topicId=one)
        self.topic("delete", topicId=one)
        self.assertEqual([t["id"] for t in library.tree()["topics"]], [two])
        self.assertEqual(self.route(two), ["a"])
        self.assertEqual(library.page("a"), before)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.parent = Path(__file__).resolve().parent
        self.data = self.parent / ("snapshot-" + uuid4().hex)
        self.addCleanup(setattr, library, "_path", library._path)
        self.addCleanup(self.cleanup)
        library.init(self.data)
        connections.init()
        self.asset_bytes = b"synthetic page for snapshot tests"
        self.asset = self.data / "files" / (hashlib.sha256(self.asset_bytes).hexdigest()+".jpg")
        self.asset.write_bytes(self.asset_bytes)
        library.create_book_with_pages("书", "", [
            {**page("a"), "image": "/api/files/" + self.asset.name}, page("b")])
        self.topic_id = connections.edit_topic(dict(action="new", name="原有路线", pageId="a", blockId="same"))
        self.edge, = connections.connect({"pageId":"a", "target":"b", "note":"原关联"})
        with closing(sqlite3.connect(self.data / "jobs.db")) as db, db:
            db.execute("CREATE TABLE test_job(status TEXT)")
            db.execute("INSERT INTO test_job VALUES('review')")
        self.sid = snapshots.create(self.data, "测试恢复点")
        self.before = library.page("a")
        self.after = library.save({**self.before, "personal": "仅存在新版本的补记"})
        connections.edit_topic(dict(action="delete", topicId=self.topic_id))
        connections.connect(dict(pageId="a", remove=self.edge["edge"]))
        with closing(sqlite3.connect(self.data / "jobs.db")) as db, db:
            db.execute("UPDATE test_job SET status='done'")

    def cleanup(self):
        target = self.data.resolve()
        self.assertEqual(target.parent, self.parent)
        self.assertRegex(target.name, r"^snapshot-[0-9a-f]{32}$")
        if target.is_dir():
            shutil.rmtree(target)

    def job_status(self):
        with closing(sqlite3.connect(self.data / "jobs.db")) as db:
            return db.execute("SELECT status FROM test_job").fetchone()[0]

    def assert_latest(self):
        self.assertEqual(library.page("a"), self.after)
        self.assertEqual(library.tree()["topics"], [])
        self.assertEqual(connections.links("a"), [])
        self.assertEqual(library.search("新版本的补记")[0]["pageId"], "a")
        self.assertEqual(self.job_status(), "done")

    def test_restore_preserves_previous_database_as_reversible_checkpoint(self):
        snapshots.restore(self.data, self.sid)
        self.assertEqual(library.page("a"), self.before)
        self.assertEqual(library.tree()["topics"][0]["id"], self.topic_id)
        self.assertEqual(connections.links("a"), [self.edge])
        self.assertEqual(library.search("新版本的补记"), [])
        self.assertEqual(self.job_status(), "review")
        rollback, = [p for p in snapshots.points(self.data) if p["id"] != self.sid]
        snapshots.restore(self.data, rollback["id"])
        self.assert_latest()

    def test_bad_snapshot_id_database_hash_and_missing_or_corrupt_image_leave_both_databases_intact(self):
        with self.assertRaises(ValueError):
            snapshots.restore(self.data, "../" + self.sid)
        self.asset.unlink()
        with self.assertRaises(ValueError):
            snapshots.restore(self.data, self.sid)
        self.asset.write_bytes(b"modified source")
        with self.assertRaises(ValueError):
            snapshots.restore(self.data, self.sid)
        self.asset.write_bytes(self.asset_bytes)
        with (self.data / "snapshots" / self.sid / "jobs.db").open("ab") as f:
            f.write(b"damaged copy")
        with self.assertRaises(ValueError):
            snapshots.restore(self.data, self.sid)
        self.assertEqual([p["id"] for p in snapshots.points(self.data)], [self.sid])
        self.assert_latest()

    def test_second_database_failure_rolls_first_one_back(self):
        copy = snapshots.copy_db
        second = self.data / "snapshots" / self.sid / "jobs.db"

        def fault(source, destination):
            if source == second:
                # The first copy has succeeded; test recovery from a partially applied pair.
                self.assertEqual(library.page("a"), self.before)
                raise OSError("injected restore error")
            return copy(source, destination)

        with patch.object(snapshots, "copy_db", side_effect=fault):
            with self.assertRaisesRegex(OSError, "injected restore error"):
                snapshots.restore(self.data, self.sid)
        self.assert_latest()


if __name__ == "__main__":
    unittest.main()
