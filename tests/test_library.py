"""Regression coverage for the local library; no provider credentials or network used."""
from __future__ import annotations

import hashlib
import shutil
import sqlite3
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from server import library as lib


ROOT = Path(__file__).resolve().parents[1]
EXPORT = ROOT.parent / "AI产品经理知识库-手记对照版"
PDF = ROOT.parent.parent.parent / "AI" / "ai产品经理.pdf"


def fixture_page(key: str) -> dict:
    return {
        "id": key, "title": "Harness 页 " + key, "sourcePage": 1,
        "image": "/api/files/" + "a"*64 + ".jpg", "draft": True,
        "blocks": [{
            "id": key + "-b", "title": "注意力", "body": "复用 KV Cache",
            "transcript": "A/B 和 Ｃ＋＋ 以及 cache_control",
            "personal": "对照首字", "tags": ["复习"],
            "regions": [{"x": .05, "y": .25, "w": .875, "h": .1}],
            "annotations": [{"kind": "校正", "text": "区分生成与命中", "refs": []}],
        }],
    }


def manage(kind, action, key=None, **args):
    return lib.manage({"kind": kind, "action": action, "id": key, **args})


class LibraryTest(unittest.TestCase):
    def setUp(self):
        self.previous = lib._path
        self.data = ROOT / "tests" / ("library-" + uuid4().hex)
        self.addCleanup(self.cleanup)
        lib.init(self.data)

    def cleanup(self):
        lib._path = self.previous
        target = self.data.resolve()
        self.assertEqual(target.parent, (ROOT / "tests").resolve())
        self.assertRegex(target.name, r"^library-[0-9a-f]{32}$")
        if target.is_dir():
            shutil.rmtree(target)

    @unittest.skipUnless((EXPORT / "打开手记.html").is_file(), "个人旧库未随代码分发")
    def test_real_legacy_export_is_exact_and_idempotent(self):
        before = (EXPORT / "打开手记.html").read_bytes()
        lib.init(self.data, EXPORT, PDF)
        tree = lib.tree()
        self.assertEqual(len(tree["categories"]), 1)
        self.assertEqual(len(tree["books"]), 1)
        pages = [lib.page(p["id"]) for p in tree["books"][0]["pages"]]
        self.assertEqual([len(p["blocks"]) for p in pages], [9,8,7,6,8,4,5,4,4,5,4,5,7,4,4])
        self.assertEqual(sum(p["nav"] != p["title"] for p in pages), 14)
        self.assertEqual(sum(bool(p["personal"]) for p in pages), 0)
        self.assertEqual(tree["books"][0]["pages"][2]["nav"], "上下文与 KV Cache")
        blocks = [b for p in pages for b in p["blocks"]]
        self.assertEqual(len({b["id"] for b in blocks}), 84)
        self.assertEqual(sum(r["w"] == 1 for b in blocks for r in b["regions"]), 78)
        self.assertTrue(all(len(b["regions"]) == 1 and b["transcript"] is None for b in blocks))
        self.assertEqual(pages[2]["blocks"][3]["regions"], [{"x": 0, "y": .3262, "w": 1, "h": .1756}])
        self.assertLess(pages[9]["blocks"][3]["regions"][0]["x"], pages[9]["blocks"][4]["regions"][0]["x"])
        self.assertIn(chr(96) + "<|im_start|>" + chr(96), pages[0]["blocks"][5]["body"])
        self.assertEqual(sum(b["body"].count("  \n") for b in blocks), 81)
        self.assertEqual(sum(b["body"].count("**") for b in blocks), 62)
        notes = [a for b in blocks for a in b["annotations"]]
        self.assertEqual(Counter(a["kind"] for a in notes), {"补充":39,"校正":23,"细化":13,"出处":1})
        refs = [r["url"] for a in notes for r in a["refs"]]
        self.assertEqual((len(refs), len(set(refs))), (76, 36))
        self.assertEqual(sum(bool(a["refs"]) for a in notes), 61)
        self.assertEqual(len(tree["topics"]), 7)
        route = [ln["blockId"] for t in tree["topics"] for ln in t["items"]]
        self.assertEqual((len(route), len(set(route)), route.count("p3-6")), (56,55,2))
        links = [ln for p in pages for ln in p["links"]]
        self.assertEqual(Counter(ln["kind"] for ln in links), {"接上页":4,"续下页":4,"关联手记":45})
        self.assertEqual(pages[4]["links"][0]["blockId"], "p4-4")
        for p in pages:
            path = self.data / "files" / Path(p["image"]).name
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), path.stem)
            photo = EXPORT / "Markdown" / "手写原稿" / f"第{p['sourcePage']:02d}页.jpg"
            if photo.exists():
                self.assertEqual(path.read_bytes(), photo.read_bytes())
        if PDF.is_file():
            stored = self.data / "files" / Path(pages[0]["original"]).name
            self.assertEqual(stored.stat().st_size, PDF.stat().st_size)
            with PDF.open("rb") as f:
                self.assertEqual(hashlib.file_digest(f, "sha256").hexdigest(), stored.stem)
        archive = next((self.data / "archive").glob("*.zip"))
        with ZipFile(archive) as z:
            self.assertEqual(z.read("打开手记.html"), before)
        for query in ("KV Cache", "kv cache", "KVCache", "ＫＶＣａｃｈｅ"):
            results = lib.search(query)
            self.assertEqual([r["blockId"] for r in results], ["p3-4","p3-6"])
            self.assertEqual([r["field"] for r in results], ["标题", "正文"])
        pages[2]["blocks"][3]["personal"] = "只属于我的备注"
        lib.save(pages[2])
        lib.init(self.data, EXPORT, PDF)
        self.assertEqual(len(lib.tree()["books"][0]["pages"]), 15)
        self.assertEqual(lib.page("p3")["blocks"][3]["personal"], "只属于我的备注")
        self.assertEqual(lib.baseline("p3")["blocks"][3]["personal"], "")
        self.assertEqual((EXPORT / "打开手记.html").read_bytes(), before)

    def test_three_pages_restart_publish_and_search(self):
        cat = manage("category", "add", name="学习")
        sub = manage("category", "add", name="技术", parentId=cat)
        book, ids = lib.create_book_with_pages("Harness", sub, [fixture_page(x) for x in "abc"])
        self.assertEqual(ids, list("abc"))
        self.assertEqual(lib.search("KV Cache"), [])
        self.assertEqual(len(lib.search("KV Cache", "draft")), 3)
        for key in "acb":
            p = lib.page(key)
            p["draft"] = False
            lib.save(p)
        p = lib.page("a")
        p["blocks"][0].update(title="注意力改字", personal="跨会话补记", body="KVCache 第一次校改")
        expected = lib.save(p)
        lib.init(self.data)
        self.assertEqual(lib.page("a"), expected)
        self.assertEqual([pg["id"] for pg in lib.tree()["books"][0]["pages"]], ids)
        self.assertTrue(lib.page("a")["blocks"][0]["edited"])
        for scope in ("",cat,sub,book):
            self.assertEqual([h["pageId"] for h in lib.search("kv Cache", scope)], ids)
        self.assertEqual(len(lib.search("跨会话补记")), 1)
        for q, field in [("改字","标题"),("复习","标签"),("命中","批注"),("C++","识别稿"),
                         ("cache_control","识别稿"),("A/B","识别稿"),("会话","我的补记")]:
            self.assertEqual(lib.search(q)[0]["field"], field)
        self.assertEqual(lib.search('") OR ("*'), [])
        self.assertEqual(lib.search("%"), [])
        lib.create_pages(book, [fixture_page("d")])
        self.assertEqual(len(lib.tree()["books"][0]["pages"]), 4)
        self.assertEqual(len(lib.search("KV Cache")), 3)
        self.assertEqual(len(lib.search("KV Cache", "draft")), 1)
        manage("page", "delete", "a")
        self.assertEqual(lib.search("跨会话补记"), [])
        manage("page", "restore", "a")
        self.assertEqual(lib.search("跨会话补记")[0]["pageId"], "a")

    def test_atomic_book_append_and_candidate(self):
        broken = fixture_page("b")
        broken["blocks"][0]["regions"][0]["x"] = .8
        with self.assertRaises(ValueError):
            lib.create_book_with_pages("新书", "", [fixture_page("a"), broken])
        self.assertEqual(lib.tree()["books"], [])
        book, _ = lib.create_book_with_pages("新书", "", [fixture_page("a")])
        with self.assertRaises(ValueError):
            lib.create_pages(book, [fixture_page("c"), broken])
        self.assertEqual(len(lib.tree()["books"][0]["pages"]), 1)
        p = lib.page("a")
        candidate = {key: p[key] for key in ("blocks","title","nav")}
        lib.save(p, actor="AI 初稿", baseline=candidate)
        self.assertEqual(lib.baseline("a"), candidate)
        self.assertEqual(lib.history("a")[0]["actor"], "AI 初稿")
        with self.assertRaises(lib.Conflict):
            lib.save(p, baseline={"blocks": []})
        p = lib.page("a")
        p["blocks"][0]["title"] = "不应入库"
        with self.assertRaises(ValueError):
            lib.save(p, actor="确认解析", baseline={"blocks": None})
        self.assertEqual(lib.page("a")["rev"], 2)
        self.assertEqual(lib.baseline("a"), candidate)
        self.assertEqual(lib.search("不应入库", "draft"), [])
        self.assertNotEqual(lib.revision("a", 1)["blocks"][0]["title"], "不应入库")

    def test_publish_all_latest_drafts_or_none(self):
        _, ids = lib.create_book_with_pages("新笔记", "", [fixture_page(x) for x in "abc"])
        p = lib.page("b")
        p["blocks"][0].update(title="我的标题", personal="我的新补记")
        saved = lib.save(p)
        with self.assertRaises(ValueError):
            lib.publish(["a","b","missing"])
        self.assertTrue(all(lib.page(i)["draft"] for i in ids))
        self.assertEqual(lib.page("b"), saved)
        lib.publish(ids + ["b"])
        lib.publish(ids)
        self.assertFalse(any(lib.page(i)["draft"] for i in ids))
        self.assertEqual(lib.page("b")["blocks"], saved["blocks"])
        self.assertEqual(lib.page("b")["rev"], saved["rev"] + 1)
        self.assertEqual(lib.search("我的新补记")[0]["pageId"], "b")
        self.assertEqual(lib.search("KV Cache","draft"), [])

    def test_racing_saves_and_immutable_origin(self):
        lib.create_book_with_pages("竞态", "", [fixture_page("a")])
        initial = lib.page("a")
        def commit(word):
            p = deepcopy(initial)
            p.update(personal=word, image="/api/files/evil.jpg", sourcePage=100)
            try:
                return lib.save(p)["personal"]
            except lib.Conflict:
                return None
        with ThreadPoolExecutor(2) as executor:
            results = list(executor.map(commit, ("窗口一","窗口二")))
        self.assertEqual(results.count(None), 1)
        current = lib.page("a")
        self.assertIn(current["personal"], results)
        self.assertEqual(current["image"], initial["image"])
        self.assertEqual(current["sourcePage"], initial["sourcePage"])
        self.assertEqual(len(lib.history("a")), 2)
        self.assertEqual(lib.revision("a", 1), initial)

    def test_invalid_metadata_does_not_replace_searchable_text(self):
        lib.create_book_with_pages("校对", "", [fixture_page("a")])
        original = lib.page("a")
        for url in ("javascript:alert(1)", "file:///x", "https://user:pass@example.org/"):
            p = deepcopy(original)
            p["blocks"][0]["annotations"][0]["refs"] = [{"title":"不应索引", "url":url}]
            with self.assertRaises(ValueError):
                lib.save(p)
        with self.assertRaises(ValueError):
            lib.save({**original, "blocks": original["blocks"] * 2})
        self.assertEqual(lib.page("a"), original)
        self.assertEqual(lib.search("不应索引","draft"), [])
        self.assertEqual(len(lib.search("复习","draft")), 1)

    def test_tree_move_reorder_delete_and_restore(self):
        a = manage("category","add",name="课程")
        b = manage("category","add",name="其他")
        child = manage("category","add",name="未完成",parentId=a)
        with self.assertRaises(ValueError):
            manage("category","move",a,parentId=child)
        with self.assertRaises(ValueError):
            manage("category","rename",a,name="其他")
        manage("category","down",a)
        roots = [c["id"] for c in lib.tree()["categories"] if c["parentId"] == ""]
        self.assertEqual(roots, [b,a])
        book, _ = lib.create_book_with_pages("草稿", child, [fixture_page("p")])
        manage("book","rename",book,name="手记")
        manage("category","move",child,parentId=b)
        self.assertEqual(lib.tree()["books"][0]["name"], "手记")
        manage("page","delete","p")
        manage("category","delete",b)
        self.assertCountEqual([t["id"] for t in lib.trash()], ["p", b])
        self.assertEqual(lib.tree()["books"], [])
        with self.assertRaises(ValueError):
            manage("page","restore","p")
        manage("category","restore",b)
        self.assertEqual(lib.tree()["books"][0]["pages"], [])
        manage("page","restore","p")
        self.assertEqual(lib.page("p")["bookId"], book)
        manage("category","delete",child,keepChildren=True)
        self.assertEqual(lib.tree()["books"][0]["categoryId"], b)
        manage("book","move",book,parentId="")
        self.assertEqual(lib.tree()["books"][0]["categoryId"], "")
        with sqlite3.connect(self.data / "library.db") as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        db.close()


if __name__ == "__main__":
    unittest.main()
