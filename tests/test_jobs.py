"""Offline integration tests for the scheduler, SQLite revisions, and image crops.

Every test owns a new empty library and synthetic page images. No API key, network
transport, user PDF, or legacy import is used.
"""
from __future__ import annotations

import io
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from server import ai, library, media
from server.jobs import Jobs


def candidate(text="KV Cache 初稿"):
    return {
        "title": "第一个标题", "nav": "短标题", "warnings": [],
        "blocks": [{
            "id": uuid.uuid4().hex, "title": "缓存", "body": text, "transcript": "转写文本",
            "regions": [{"x": .25, "y": .1, "w": .5, "h": .6}],
            "personal": "", "tags": [], "origin": "ai", "annotations": [],
        }],
    }


class OfflineJobs(unittest.TestCase):
    def setUp(self):
        self.root = Path.cwd() / (".jobs-test-" + uuid.uuid4().hex)
        self.root.mkdir()
        self.addCleanup(self._clean_scratch)
        self.original = library._path
        self.addCleanup(setattr, library, "_path", self.original)
        library.init(self.root)
        pages = []
        for n in (1, 2, 3):
            # White canvas with a blue centre to verify a real byte-level crop.
            with Image.new("RGB", (320, 200), "white") as img:
                img.paste((0, 0, 180 + n), (80, 50, 240, 150))
                name = media._put(self.root, media.jpeg(img), ".jpg")
            pages.append({"title": f"测试页 {n}", "sourcePage": n, "image": "/api/files/" + name})
        self.book, self.ids = library.create_book_with_pages("离线测试", "", pages)
        self.pid = self.ids[0]
        self.cfg = dict(hasKey=True, fingerprint="approved", endpoint="https://example.invalid/v1",
                        model="synthetic", web=True, concurrency=1)
        self.enterContext(patch.object(ai, "settings", return_value=self.cfg))
        self.model = self.enterContext(patch.object(ai, "parse", side_effect=lambda *_: candidate()))
        self.queue = Jobs(self.root, threading.RLock())
        self.release = threading.Event()
        self.addCleanup(self._stop_workers)

    def _clean_scratch(self):
        self.assertEqual(self.root.parent, Path.cwd())
        self.assertTrue(self.root.name.startswith(".jobs-test-"))
        for item in (self.root / "files").glob("*.jpg"):
            item.unlink()
        if (self.root / "files").is_dir():
            (self.root / "files").rmdir()
        for db in ("jobs.db", "library.db"):
            for suffix in ("", "-shm", "-wal", "-journal"):
                (self.root / (db + suffix)).unlink(missing_ok=True)
        self.root.rmdir()

    def _stop_workers(self):
        self.release.set()
        self.queue.stop.set()
        self.queue.signal.set()
        if hasattr(self.queue, "scheduler"):
            self.queue.scheduler.join(5)
            self.assertFalse(self.queue.scheduler.is_alive())
        for worker in self.queue.workers:
            worker.join(5)
            self.assertFalse(worker.is_alive())

    def _request(self, **extra):
        return {"ids": [self.pid], "confirmed": True, "fingerprint": "approved",
                "batch": uuid.uuid4().hex, **extra}

    def _submit(self, **extra):
        batch = self.queue.submit(self._request(**extra))
        return next(job["id"] for job in self.queue.items() if job["batch"] == batch)

    def _wait(self, job_id, status):
        deadline = time.monotonic() + 5
        while True:
            item = next(job for job in self.queue.items() if job["id"] == job_id)
            if item["status"] == status:
                return item
            if time.monotonic() >= deadline:
                self.fail(f"Expected {status}, got {item}")
            time.sleep(.02)

    def _hold_running_request(self):
        reached = threading.Event()

        def pending(image, pid, source_page, fingerprint, progress):
            progress("校验中")
            reached.set()
            if not self.release.wait(5):
                raise RuntimeError("test barrier timeout")
            return candidate()

        self.model.side_effect = pending
        jid = self._submit()
        self.queue.start()
        self.assertTrue(reached.wait(5))
        self.assertEqual(self._wait(jid, "running")["message"], "校验中")
        return jid

    def test_requires_explicit_current_consent_and_key(self):
        for bad in ({"confirmed": False}, {"fingerprint": "previous-config"},
                    {"images": ["/api/files/different-image.jpg"]}):
            with self.assertRaises(ValueError):
                self._submit(**bad)
        self.cfg["hasKey"] = False
        with self.assertRaises(ValueError):
            self._submit()
        self.assertEqual(self.queue.items(), [])
        self.model.assert_not_called()

    def test_first_parse_only_stages_draft_and_duplicate_submit_is_idempotent(self):
        request = self._request(ids=[self.pid, self.pid])
        self.assertEqual(self.queue.submit(request), self.queue.submit(request))
        self.assertEqual(len(self.queue.items()), 1)
        with self.assertRaises(ValueError):
            self._submit()
        jid = self.queue.items()[0]["id"]
        self.queue.start()
        self._wait(jid, "done")
        self.model.assert_called_once()
        self.assertEqual(self.model.call_args.args[1:4], (self.pid, 1, "approved"))
        page = library.page(self.pid)
        self.assertTrue(page["draft"])
        self.assertEqual((page["origin"], page["rev"]), ("ai", 2))
        self.assertEqual(page["blocks"], library.baseline(self.pid)["blocks"])
        self.assertEqual(library.revision(self.pid, 1)["blocks"], [])
        self.assertEqual(library.search("KVCache"), [])
        library.save({**page, "draft": False})
        self.assertEqual(library.search("KVCache")[0]["pageId"], self.pid)

    def test_edited_page_goes_to_review_and_reject_preserves_edits(self):
        current = library.page(self.pid)
        current.update(candidate("我的校对"), personal="页级补记", draft=False)
        current["blocks"][0].update(personal="个人理解", tags=["保留"])
        before = library.save(current)
        jid = self._submit()
        self.queue.start()
        self._wait(jid, "review")
        self.assertEqual(self.queue.review(jid)["candidate"]["blocks"][0]["body"], "KV Cache 初稿")
        self.assertEqual(library.page(self.pid), before)
        self.queue.action(jid, "reject")
        self._wait(jid, "rejected")
        self.assertEqual(library.page(self.pid), before)
        self.assertIsNone(library.baseline(self.pid))
        with self.assertRaises(ValueError):
            self.queue.review(jid)

    def test_edit_during_request_requires_review_then_optimistic_conflict(self):
        jid = self._hold_running_request()
        during = library.save({**library.page(self.pid), "personal": "识别期间刚写的补记"})
        self.release.set()
        self._wait(jid, "review")
        self.assertEqual(library.page(self.pid), during)
        review = self.queue.review(jid)
        current = library.save({**during, "personal": "另一窗口再次改动"})
        merged = {**during, **review["candidate"]}
        with self.assertRaises(library.Conflict):
            self.queue.apply(jid, {"page": merged, "baseline": review["candidate"]})
        self.assertEqual(library.page(self.pid), current)
        self.assertIsNone(library.baseline(self.pid))
        self._wait(jid, "review")
        saved = self.queue.apply(jid, {"page": {**current, **review["candidate"]},
                                       "baseline": review["candidate"]})
        self.assertEqual(saved["personal"], current["personal"])
        self.assertEqual(library.baseline(self.pid), review["candidate"])
        self._wait(jid, "done")
        with self.assertRaises(ValueError):
            self.queue.apply(jid, {"page": saved})

    def test_crop_sends_only_selected_pixels_and_remaps_regions(self):
        crop = dict(x=.25, y=.25, w=.5, h=.5)
        with self.assertRaises(ValueError):
            self._submit(ids=self.ids, box=crop)
        jid = self._submit(box=crop)
        self.queue.start()
        self._wait(jid, "review")
        with Image.open(io.BytesIO(self.model.call_args.args[0])) as sent:
            self.assertEqual(sent.size, (160, 100))
            self.assertLess(sent.getpixel((0, 0))[0], 30)
        data = self.queue.review(jid)
        self.assertEqual(data["box"], crop)
        region = data["candidate"]["blocks"][0]["regions"][0]
        for axis, expected in dict(x=.375, y=.30, w=.25, h=.3).items():
            self.assertAlmostEqual(region[axis], expected)
        self.assertEqual(library.page(self.pid)["blocks"], [])

    def test_cancel_queued_and_inflight_ignores_late_response(self):
        queued = self._submit(ids=[self.ids[1]])
        self.queue.action(queued, "cancel")
        running = self._hold_running_request()
        self.queue.action(running, "cancel")
        self.release.set()
        self._stop_workers()
        self.assertEqual(self.model.call_count, 1)
        for jid in (queued, running):
            self._wait(jid, "cancelled")
            with self.assertRaises(ValueError):
                self.queue.review(jid)
        for pid in self.ids:
            self.assertEqual(library.page(pid)["rev"], 1)
            self.assertIsNone(library.baseline(pid))

    def test_retry_middle_page_only_after_restart_preserves_order(self):
        called = []

        def parse(image, pid, source, *_):
            called.append(source)
            if source == 2 and called.count(2) == 1:
                raise ValueError("单页异常")
            return candidate(f"成功第 {source} 页")

        self.model.side_effect = parse
        self._submit(ids=self.ids)
        jobs = {j["pageId"]: j["id"] for j in self.queue.items()}
        self.queue.start()
        first, middle, last = self.ids
        self._wait(jobs[first], "done")
        self._wait(jobs[middle], "failed")
        self._wait(jobs[last], "done")
        edited = library.save({**library.page(first), "personal": "重启前的校对"})
        self._stop_workers()
        library.init(self.root)
        self.queue = Jobs(self.root, threading.RLock())
        retry = self._submit(ids=[middle], retry=jobs[middle])
        self.queue.start()
        self._wait(retry, "done")
        self._wait(jobs[middle], "retried")
        self.assertEqual(called, [1, 2, 3, 2])
        self.assertEqual(library.page(first), edited)
        self.assertEqual(library.page(middle)["blocks"][0]["body"], "成功第 2 页")
        self.assertEqual([p["id"] for p in library.tree()["books"][0]["pages"]], self.ids)

    def test_restart_does_not_reissue_possible_billable_request(self):
        waiting = self._submit()
        sent = self._submit(ids=[self.ids[1]])
        # Persist the last state observable before an interrupted request.
        self.queue.sql("UPDATE jobs SET status='running' WHERE id=?", sent)
        self.queue = Jobs(self.root, threading.RLock())
        self._wait(waiting, "paused")
        self._wait(sent, "unknown")
        self.cfg["fingerprint"] = "changed-after-restart"
        with self.assertRaises(ValueError):
            self.queue.action(waiting, "resume")
        self.cfg["fingerprint"] = "approved"
        self.queue.action(waiting, "resume")
        self.queue.start()
        self._wait(waiting, "done")
        self._wait(sent, "unknown")
        self.model.assert_called_once()

    def test_auth_failure_pauses_rest_of_batch_and_timeout_never_retries_automatically(self):
        self.model.side_effect = [ValueError("认证失败 (401)"), ValueError("连接中断，结果未知")]
        self._submit(ids=self.ids)
        jobs = {j["pageId"]: j["id"] for j in self.queue.items()}
        self.queue.start()
        first, second, last = (jobs[p] for p in self.ids)
        self._wait(first, "failed")
        self._wait(second, "paused")
        self._wait(last, "paused")
        self.assertEqual(self.model.call_count, 1)
        self.queue.action(second, "resume")
        self._wait(second, "unknown")
        self._stop_workers()
        self.assertEqual(self.model.call_count, 2)
        for pid in self.ids:
            self.assertEqual(library.page(pid)["rev"], 1)


if __name__ == "__main__":
    unittest.main()
