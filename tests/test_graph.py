"""Projection of a disposable library. Never inspect or modify an active database."""
import json
import shutil
import unittest
from collections import Counter
from pathlib import Path
from uuid import uuid4

from server import connections, graph, library


LEGACY = Path(__file__).resolve().parents[2] / "AI产品经理知识库-手记对照版"


def page(key, *, draft=False):
    return dict(id=key, title="页 " + key, draft=draft, blocks=[
        dict(id="same", title="段 " + key, body="正文 " + key, personal="私人补记",
             tags=["ＡＩ", "ai", " Ai "], regions=[], annotations=[])])


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.parent = Path(__file__).resolve().parent
        self.data = self.parent / ("graph-" + uuid4().hex)
        self.addCleanup(setattr, library, "_path", library._path)
        self.addCleanup(self.cleanup)
        library.init(self.data)
        connections.init()

    def cleanup(self):
        target = self.data.resolve()
        self.assertEqual(target.parent, self.parent)
        self.assertRegex(target.name, r"^graph-[0-9a-f]{32}$")
        if target.is_dir():
            shutil.rmtree(target)

    def linked(self):
        a = page("a")
        a["links"] = [dict(pageId=pid, blockId="same", label="旧名", kind="关联手记")
                      for pid in ("c", "draft", "missing")]
        library.create_book_with_pages("第一册", "", [a, page("draft", draft=True), page("b")])
        book, _ = library.create_book_with_pages("第二册", "", [page("c")])
        connections.connect(dict(pageId="a", blockId="same", target="c", targetBlock="same",
                                 note="两处对照"))
        tid = connections.edit_topic(dict(action="new", name="学习路线", pageId="c", blockId="same"))
        connections.edit_topic(dict(action="add", topicId=tid, pageId="a", blockId="same"))
        return book

    def test_empty_and_unpublished_book_are_absent(self):
        self.assertEqual(graph.snapshot(), {"nodes": [], "edges": []})
        library.create_book_with_pages("仅有草稿", "", [page("x", draft=True)])
        self.assertEqual(graph.snapshot(), {"nodes": [], "edges": []})
        library.publish(["x"])
        self.assertEqual([n["kind"] for n in graph.snapshot()["nodes"]], ["book", "page", "block", "tag"])

    def test_order_ids_tag_normalization_and_private_fields(self):
        self.linked()
        data = graph.snapshot()
        nodes, edges = data["nodes"], data["edges"]
        for term in ("draft", "missing", "旧名", "私人补记"):
            self.assertNotIn(term, json.dumps(data, ensure_ascii=False))
        self.assertEqual(Counter(n["kind"] for n in nodes), dict(book=2, page=3, block=3, topic=1, tag=1))
        self.assertEqual(Counter(e["kind"] for e in edges),
                         dict(contains=6, tag=3, route=2, reference=1, manual=1))
        self.assertEqual([n["pageNo"] for n in nodes if n["kind"] == "page"], [1, 3, 1])
        self.assertEqual([(e["order"], nodes[e["target"]]["pageId"]) for e in edges
                          if e["kind"] == "route"], [(1, "c"), (2, "a")])
        manual, = [e for e in edges if e["kind"] == "manual"]
        self.assertEqual(manual["note"], "两处对照")
        self.assertEqual([nodes[manual[k]]["title"] for k in ("source", "target")], ["段 a", "段 c"])
        ref, = [e for e in edges if e["kind"] == "reference"]
        self.assertEqual([nodes[ref[k]]["title"] for k in ("source", "target")], ["页 a", "段 c"])

    def test_revision_trash_and_restore_hide_dangling_edges(self):
        book = self.linked()
        original = library.page("c")
        original["blocks"][0].update(title="订正后", body="新内容")
        saved = library.save(original)
        before = graph.snapshot()
        self.assertIn("订正后", str(before))
        self.assertNotIn("正文 c", str(before))
        cut = library.save({**saved, "blocks": []})
        after = graph.snapshot()
        self.assertNotIn("两处对照", str(after))
        self.assertNotIn("订正后", str(after))
        self.assertNotIn("reference", [e["kind"] for e in after["edges"]])
        self.assertEqual([e["order"] for e in after["edges"] if e["kind"] == "route"], [1])
        library.save({**saved, "rev": cut["rev"]}, actor="恢复版本")
        self.assertEqual(graph.snapshot(), before)
        library.manage(dict(action="delete", kind="book", id=book))
        hidden = graph.snapshot()
        self.assertNotIn("第二册", str(hidden))
        self.assertNotIn("两处对照", str(hidden))
        library.manage(dict(action="restore", kind="book", id=book))
        self.assertEqual(graph.snapshot(), before)

    @unittest.skipUnless((LEGACY / "打开手记.html").is_file(), "未找到旧稿")
    def test_legacy_all_109_link_destinations(self):
        library.init(self.data, LEGACY)
        data = graph.snapshot()
        nodes, edges = data["nodes"], data["edges"]
        self.assertEqual(Counter(n["kind"] for n in nodes), dict(book=1, page=15, block=84, topic=7))
        self.assertEqual(Counter(e["kind"] for e in edges),
                         dict(contains=99, route=56, reference=45, continuation=8))
        linked = [nodes[e["target"]] for e in edges if e["kind"] != "contains"]
        self.assertTrue(all(n["kind"] == "block" and n["located"] for n in linked))
        self.assertEqual(sum(nodes[e["target"]]["blockId"] == "p3-6" for e in edges
                             if e["kind"] == "route"), 2)


if __name__ == "__main__":
    unittest.main()
