"""Study cards use their own isolated source pages and a controllable local clock."""
import asyncio
from datetime import date, timedelta
from pathlib import Path
import shutil
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from server import library, study


def block(key, body, **extra):
    return {"id":key, "title":"测试段 " + key, "body":body, "personal":"",
            "tags":[], "regions":[], "annotations":[], **extra}


class StudyTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, library, "_path", library._path)
        self.data = Path(__file__).resolve().parent / ("study-" + uuid4().hex)
        self.addCleanup(self.cleanup)
        library.init(self.data)
        self.app = FastAPI()
        study.register(self.app, threading.RLock())
        self.day = date(2026, 12, 30)
        clock = patch.object(study,"today",side_effect=lambda:self.day)
        clock.start()
        self.addCleanup(clock.stop)
        library.create_book_with_pages("临时册","",[
            {"id":"p","draft":False,"blocks":[
                block("key","读取缓存可利用 **KV Cache** 复用已有结果。"),
                block("flow","识别 → 校对 → 入库"),
                block("crit","一定成功",annotations=[{"kind":"校正","text":"条件不满足时会失败。","refs":[]}]),
                block("unsure","字迹 [待确认]"),
                block("warn","存疑内容",warnings=["看不清"]),
                block("blank","") ]},
            {"id":"p2","draft":True,"blocks":[block("key","未入库草稿")]}])

    def cleanup(self):
        target = self.data.resolve()
        self.assertEqual(target.parent, Path(__file__).resolve().parent)
        self.assertRegex(target.name, r"^study-[0-9a-f]{32}$")
        if target.is_dir():
            shutil.rmtree(target)

    def add_card(self):
        suggestion = study.overview("p")["suggestions"][0]
        self.create = {**suggestion, "action":"add", "page":"p"}
        self.cid = study.change(self.create)
        return self.card()

    def card(self):
        return study.overview()["cards"][0]

    def act(self, action, **extra):
        study.change({"action":action, "id":self.cid, "rev":self.card()["rev"], **extra})
        return self.card()

    def test_preview_and_explicit_save_via_local_routes(self):
        asyncio.run(self.check_routes())

    async def check_routes(self):
        async with AsyncClient(transport=ASGITransport(app=self.app),base_url="http://test") as c:
            view = (await c.get("/api/study?page=p")).json()
            self.assertEqual(view["cards"], [])
            self.assertEqual((await c.get("/api/study?page=p2")).json()["suggestions"], [])
            cloze, flow, correction = view["suggestions"]
            self.assertNotIn("KV Cache", cloze["question"])
            self.assertIn("KV Cache", cloze["answer"])
            self.assertIn("顺序", flow["question"])
            self.assertIn("条件不满足", correction["answer"])
            self.assertIn("一定成功", correction["answer"])
            response = await c.post("/api/study",json={**cloze,"page":"p","action":"add","answer":"我的修改"})
            self.assertEqual(response.status_code, 200)
            saved, = (await c.get("/api/study")).json()["cards"]
            self.assertTrue(saved["ready"])
            self.assertEqual(saved["answer"],"我的修改")
            self.assertNotIn("我的修改",library.page("p")["blocks"][0]["body"])

    def test_interval_clocks_revision_conflicts_and_new_session(self):
        card = self.add_card()
        due = self.act("good")
        self.assertEqual(due["due"],"2027-01-02")
        self.assertEqual(due["interval"],card["intervals"]["good"])
        self.assertFalse(due["ready"])
        with self.assertRaises(library.Conflict):
            self.act("pause",rev=card["rev"])
        with self.assertRaises(ValueError):
            self.act("again")
        self.day += timedelta(days=3)
        library.init(self.data)
        study.init()
        self.assertTrue(self.card()["ready"])
        self.assertEqual(self.act("easy")["interval"],9)
        self.assertEqual(len(self.card()["history"]),2)

    def test_minimum_three_days_skip_pause_and_reset(self):
        self.add_card()
        self.assertFalse(self.act("pause")["ready"])
        with self.assertRaises(ValueError):
            self.act("again")
        self.assertTrue(self.act("resume")["ready"])
        self.assertEqual(self.act("skip")["recent"],0)
        self.day += timedelta(days=1)
        self.assertFalse(self.act("again")["enough"])
        self.day += timedelta(days=1)
        self.assertFalse(self.act("hard")["weak"])
        self.day += timedelta(days=2)
        third = self.act("good")
        self.assertTrue(third["weak"])
        self.assertEqual((third["recent"],third["missed"]),(3,2))
        self.day += timedelta(days=third["interval"])
        self.assertFalse(self.act("good")["weak"])
        new = self.act("reset")
        self.assertTrue(new["ready"])
        self.assertFalse(new["enough"])
        self.assertEqual(new["recent"],0)
        self.assertEqual(len(new["history"]),6)

    def test_source_removal_recovery_and_update_require_recheck(self):
        old = self.add_card()
        library.manage({"id":"p","kind":"page","action":"delete"})
        self.assertEqual(study.overview()["cards"],[])
        library.manage({"id":"p","kind":"page","action":"restore"})
        self.assertTrue(self.card()["ready"])
        p = library.page("p")
        p["blocks"][0]["body"]="笔记已修订"
        library.save(p)
        self.assertTrue(self.card()["changed"])
        self.assertFalse(self.card()["ready"])
        with self.assertRaises(ValueError):
            self.act("hard")
        with self.assertRaises(library.Conflict):
            self.act("edit",source=old["source"],question="核对",answer="修订")
        fresh = self.act("edit",source=self.card()["current"],question="核对",answer="修订")
        self.assertTrue(fresh["ready"])
        self.assertFalse(fresh["changed"])
        p = library.page("p")
        p["blocks"].pop(0)
        library.save(p)
        self.assertEqual(study.overview()["cards"],[])

    def test_invalid_or_duplicate_cards_and_bad_backup_rows(self):
        self.add_card()
        for bad in [{},{"page":"p2"},{"question":" "},{"source":"a"*64},{"block":"missing"}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                study.change({**self.create,**bad})
        base = study.new_data("有效问题","参考答案","a"*64)
        for bad in [{"paused":1},{"history":[{"action":"guess"}]},{"due":"20261230"},
                    {"due":"2026-02-29"},{"interval":366},{"source":"bad"},{"rev":0},{"extra":True}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                study.validate({**base,**bad})
        self.assertEqual(len(study.overview()["cards"]),1)

    def test_change_question_preserves_history_without_reusing_past_scores(self):
        card = self.add_card()
        self.act("hard")
        self.act("pause")
        edited = self.act("edit", source=card["source"], question="改写的问题", answer=card["answer"])
        self.assertTrue(edited["paused"])
        self.assertEqual([e["action"] for e in edited["history"]], ["hard", "reset"])
        self.assertEqual(edited["recent"], 0)
        self.assertTrue(self.act("resume")["ready"])
