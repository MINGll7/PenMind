"""Run the real retrieval, confirmation and response validators on synthetic data."""
import json
import shutil
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI

from server import ai, ai_store, inquiry, library


def _page(name, text, *, draft=False):
    return {"title": name, "draft": draft, "personal": "页级绝不外发", "blocks": [{
        "id": uuid.uuid4().hex, "title": "KV Cache", "body": text, "regions": [],
        "personal": "私人想法绝不外发", "transcript": "逐字原稿绝不外发", "tags": ["私人标签"],
        "annotations": [{"kind": "校正", "text": "核对注解专用术语", "refs": []}],
    }]}


def _response(*citations):
    findings = [{"text": "简短结论", "condition": "仅限当前语境",
                 "evidence": [{"number": i, "quote": q} for i, q in citations]}]
    return {"status": "completed", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": json.dumps({"findings": findings})}]}],
        "usage": {"input_tokens": 20, "output_tokens": 30}}


class Inquiry(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parent / ("inquiry-" + uuid.uuid4().hex)
        self.root.mkdir()
        self.addCleanup(self.cleanup)
        self.addCleanup(setattr, library, "_path", library._path)
        self.addCleanup(setattr, ai_store, "_data", getattr(ai_store, "_data", None))
        library.init(self.root)
        ai.init(self.root)
        category = library.manage(dict(kind="category", action="add", name="工作"))
        child = library.manage(dict(kind="category", action="add", name="内部", parentId=category))
        self.category = category
        self.book, ids = library.create_book_with_pages("私有本名", child, [
            _page("私有页名", "缓存可能减少计算。"), _page("第二页", "缓存复用计算。"),
            _page("未入库", "尚未入库的段落", draft=True), _page("删掉的页", "已删除的段落")])
        library.manage(dict(kind="page", id=ids[-1], action="delete"))
        self.first = ids[0]
        self.other, _ = library.create_book_with_pages("另一本", "", [_page("其他页", "缓存不能减少计算。")])
        app = FastAPI()
        inquiry.register(app, threading.RLock())
        methods = {r.path: r.endpoint for r in app.routes}
        self.preview = methods["/api/inquiry/preview"]
        self.send = methods["/api/inquiry/send"]
        self.query = dict(query="KVCache 是什么？", mode="answer", scope="", annotations=False)
        self.post = self.enterContext(patch.object(ai, "_post", side_effect=AssertionError("unexpected provider call")))

    def cleanup(self):
        target = self.root.resolve()
        self.assertEqual(target.parent, Path(__file__).resolve().parent)
        self.assertRegex(target.name, "^inquiry-[a-f0-9]{32}$")
        shutil.rmtree(target)

    def _ready(self, query, *numbers):
        return {**query, "token": self.preview(query)["token"], "selected": list(numbers), "confirmed": True}

    def _allow(self, *quotes):
        self.enterContext(patch.object(ai_store, "request_profile", return_value=(ai.settings(), "test-only")))
        self.post.side_effect = None
        self.post.return_value = _response(*quotes)

    def test_scoped_local_only_excludes_draft_trash_private_fields(self):
        data = self.preview(self.query)
        self.assertFalse(data["hasKey"])
        self.assertEqual(len(data["docs"]), 3)
        self.assertNotIn("绝不外发", str(data))
        self.assertNotIn("私人标签", str(data))
        self.assertNotIn("注解专用", str(data))
        self.assertNotIn("尚未入库", str(data))
        self.assertNotIn("已删除", str(data))
        for scope, count in [(self.category, 2), (self.book, 2), (self.first, 1), (self.other, 1)]:
            self.assertEqual(len(self.preview({**self.query, "scope": scope})["docs"]), count)
        self.assertIn("注解专用", str(self.preview({**self.query, "annotations": True})))
        self.assertEqual(self.preview({**self.query, "query": "不存在的关键词"})["docs"], [])
        with self.assertRaisesRegex(ValueError, "API Key"):
            self.send(self._ready(self.query, 1))
        self.post.assert_not_called()

    def test_send_only_chosen_text_without_metadata_or_external_tools(self):
        q = {**self.query, "scope": self.book}
        self._allow((1, "可能减少计算"))
        req = self._ready(q, 1)
        result = self.send(req)
        self.assertEqual(result["findings"][0]["evidence"][0]["number"], 1)
        body = self.post.call_args.args[2]
        self.assertIs(body["store"], False)
        self.assertNotIn("tools", body)
        self.assertTrue(body["text"]["format"]["strict"])
        self.assertIn("缓存可能减少计算", body["input"])
        for hidden in ("绝不外发", "私有本名", "私有页名", "缓存复用计算", "注解专用", self.first):
            self.assertNotIn(hidden, body["input"])
        self.assertEqual(library.page(self.first)["rev"], 1)
        self.assertEqual(len(ai.usage()["rows"]), 1)
        with self.assertRaisesRegex(ValueError, "失效"):
            self.send(req)
        self.post.assert_called_once()

    def test_changed_scope_question_page_or_model_invalidates_confirmation(self):
        for patch_body in ({"confirmed": False}, {"mode": "conflict"}, {"query": "新问题"},
                           {"selected": [9]}, {"scope": self.first}):
            with self.subTest(patch_body=patch_body), self.assertRaises(ValueError):
                self.send({**self._ready(self.query, 1), **patch_body})
        stale = self._ready(self.query, 1)
        library.save({**library.page(self.first), "personal": "刚刚补记"})
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.send(stale)
        stale = self._ready(self.query, 1)
        ai.configure({"model": "different-model"})
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.send(stale)
        self.post.assert_not_called()

    def test_conflicts_require_verifiable_quotes_in_different_notebooks(self):
        q = {**self.query, "mode": "conflict", "annotations": True}
        with self.assertRaisesRegex(ValueError, "不同手记"):
            self.send(self._ready({**q, "scope": self.book}, 1, 2))
        self._allow((1, "可能减少计算"), (2, "不能减少计算"))
        result = self.send(self._ready(q, 1, 2))
        self.assertEqual(len(result["findings"]), 1)
        self.assertNotIn("注解专用", self.post.call_args.args[2]["input"])
        for ref in [(3, "缓存复用计算"), (2, "凭空捏造的引文"), (1, "可能减少计算"), (2, "KV Cache")]:
            self.post.return_value = _response((1, "可能减少计算"), ref)
            rejected = self.send(self._ready(q, 1, 2))
            self.assertEqual(rejected["findings"], [])
            self.assertIn("未找到", rejected["message"])

    def test_no_supporting_quote_no_answer(self):
        self._allow((1, "完全没有依据的引文"))
        result = self.send(self._ready(self.query, 1))
        self.assertFalse(result["findings"])
        self.assertIn("依据不足", result["message"])

    def test_synthetic_field_labels_do_not_count_as_evidence(self):
        self._allow((1, "标题 · KV"))
        result = self.send(self._ready(self.query, 1))
        self.assertFalse(result["findings"])
        self.assertIn("依据不足", result["message"])
