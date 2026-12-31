"""ASGI integration checks for moving a synthetic library between private folders."""
import asyncio
import json
import shutil
import sqlite3
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from PIL import Image

from server import ai, ai_store, library, location, main, media


PORT = 49870
ORIGIN = f"http://127.0.0.1:{PORT}"


def scalar(path, sql):
    # Inspect the two independent copies without changing the active library.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(sql).fetchone()[0]


class LocationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = Path(__file__).resolve().parent / ("locations-" + uuid4().hex)
        self.home.mkdir()
        self.addCleanup(self.cleanup)
        self.addCleanup(setattr, library, "_path", library._path)
        self.addCleanup(setattr, ai_store, "_data", getattr(ai_store, "_data", None))
        self.enterContext(patch.object(ai, "_post", side_effect=AssertionError("no external requests")))
        self.initial = self.home / "library"
        self.target = self.home / "我的 新库"
        self.restart()
        with Image.new("RGB", (96, 64), "lightgreen") as image:
            self.jpeg = media.jpeg(image)
        name = media._put(self.initial, self.jpeg, ".jpg")
        self.url = "/api/files/" + name
        self.asset = Path("files") / name
        library.create_book_with_pages("测试册", "", [
            dict(id="demo", title="手写页", personal="最初的补记", image=self.url, original=self.url)])
        self.initial_page = library.page("demo")

    def cleanup(self):
        path = self.home.resolve()
        self.assertEqual(path.parent, Path(__file__).resolve().parent)
        self.assertRegex(path.name, r"^locations-[0-9a-f]{32}$")
        shutil.rmtree(path)

    def restart(self):
        # Always pass the original default. Resolving the saved pointer is app behavior.
        self.app = main.build(self.initial, port=PORT, legacy=None, pdf=None)

    async def request(self, endpoint, body=None):
        # ASGITransport does not start the lifespan scheduler. Queued work stays queued.
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url=ORIGIN,
                                     headers={"Origin": ORIGIN, "X-PenMind": "desktop"}) as client:
            if body is None:
                return await client.get(endpoint)
            return await client.post(endpoint, json=body)

    async def api(self, endpoint, body=None):
        response = await self.request("/api/" + endpoint, body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def move(self, **change):
        return dict(source=str(self.initial), path=str(self.target), confirmed=True) | change

    async def refuse(self, body, active=None):
        response = await self.request("/api/storage/move", body)
        self.assertIn(response.status_code, (400, 409, 422, 423), response.text)
        await self.active(active or self.initial)

    async def active(self, expected):
        self.assertEqual(location.current(self.initial), expected)
        self.assertEqual(Path((await self.api("storage"))["path"]), expected)
        self.assertEqual(library._path, expected / "library.db")
        self.assertEqual(ai_store._data, expected)
        self.assertEqual(self.app.state.jobs.data, expected)
        self.assertEqual(self.app.state.jobs.db, expected / "jobs.db")

    async def enqueue(self):
        cfg = dict(ai.settings(), hasKey=True)
        with patch.object(ai, "settings", return_value=cfg):
            await self.api("jobs", dict(confirmed=True, ids=["demo"], batch=uuid4().hex,
                                        fingerprint=cfg["fingerprint"]))
        job, = await self.api("jobs")
        self.assertEqual(job["status"], "queued")
        return job["id"]

    async def test_hot_switch_all_stores_then_restart_keeps_old_copy_independent(self):
        await self.active(self.initial)
        cfg = await self.api("settings")
        extra = [Path("archive") / ("a" * 64 + ".zip"), Path("rollback") / "copy.zip",
                 Path("credentials") / ("b" * 32 + ".dpapi")]
        for relative in extra:
            file = self.initial / relative
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(b"synthetic data only")
        points = (await self.api("storage"))["points"]
        moved = await self.api("storage/move", self.move())
        self.assertEqual(Path(moved["path"]), self.target)
        self.assertGreater(moved["bytes"], len(self.jpeg))
        self.assertEqual(moved["points"], points)
        await self.active(self.target)
        self.assertEqual(await self.api("page/demo"), self.initial_page)
        for folder in (self.initial, self.target):
            self.assertEqual((folder / self.asset).read_bytes(), self.jpeg)
            for relative in extra:
                self.assertEqual((folder / relative).read_bytes(), b"synthetic data only")
        self.assertEqual((await self.request(self.url)).content, self.jpeg)

        saved = await self.api("save", dict(self.initial_page, personal="只写入新库"))
        changed = await self.api("settings", dict(cfg, prompt=cfg["prompt"] + "\n新的提示词"))
        jid = await self.enqueue()
        await self.api("job/" + jid, {"action": "cancel"})
        self.restart()
        await self.active(self.target)
        self.assertEqual(await self.api("page/demo"), saved)
        self.assertEqual((await self.api("settings"))["prompt"], changed["prompt"])
        job, = await self.api("jobs")
        self.assertEqual((job["id"], job["status"]), (jid, "cancelled"))
        self.assertEqual(scalar(self.initial / "library.db", "SELECT rev FROM pages"), 1)
        self.assertEqual(scalar(self.initial / "jobs.db", "SELECT count(*) FROM jobs"), 0)
        profile = scalar(self.initial / "model.db", "SELECT config FROM profile")
        self.assertEqual(json.loads(profile)["prompt"], cfg["prompt"])

    async def test_empty_destination_and_pre_move_snapshot_remains_restorable(self):
        self.target.mkdir()
        first, = (await self.api("storage"))["points"]
        points = (await self.api("snapshot", {}))["points"]
        created, = [p for p in points if p != first]
        edited = await self.api("save", dict(self.initial_page, personal="创建恢复点后"))
        await self.api("storage/move", self.move())
        await self.api("snapshot", {"id": created["id"]})
        self.assertEqual(await self.api("page/demo"), self.initial_page)
        self.assertEqual(scalar(self.initial / "library.db", "SELECT rev FROM pages"), edited["rev"])
        self.assertEqual((await self.request(self.url)).content, self.jpeg)

    async def test_reject_occupied_file_same_and_nested_destinations(self):
        self.target.mkdir()
        protected = self.target / "不能覆盖.txt"
        protected.write_bytes(b"keep this file")
        for destination in (self.target, protected, self.initial, self.initial / "child", self.home):
            with self.subTest(destination=destination):
                await self.refuse(self.move(path=str(destination)))
                self.assertEqual(protected.read_bytes(), b"keep this file")
                self.assertEqual(list(self.target.iterdir()), [protected])
                self.assertEqual(await self.api("page/demo"), self.initial_page)

    async def test_confirmation_and_old_tab_protection(self):
        await self.refuse(self.move(confirmed=False))
        await self.refuse(self.move(source=str(self.home / "other")))
        await self.api("storage/move", self.move())
        await self.refuse(self.move(path=str(self.home / "third")), self.target)

    async def test_missing_original_aborts_copy_and_allows_retry_after_repair(self):
        asset = self.initial / self.asset
        asset.unlink()
        await self.refuse(self.move())
        self.assertEqual(await self.api("page/demo"), self.initial_page)
        asset.write_bytes(self.jpeg)
        await self.api("storage/move", self.move())
        await self.active(self.target)

    async def test_missing_custom_database_does_not_resurrect_old_or_empty_library(self):
        await self.api("storage/move", self.move())
        missing = self.target / "model.db"
        missing.unlink()
        with self.assertRaises(ValueError):
            location.current(self.initial)
        with self.assertRaises(ValueError):
            self.restart()
        self.assertFalse(missing.exists())
        self.assertEqual(scalar(self.initial / "library.db", "SELECT count(*) FROM pages"), 1)

    async def test_pending_and_still_active_workers_block_move(self):
        jid = await self.enqueue()
        await self.refuse(self.move())
        await self.api("job/" + jid, {"action": "cancel"})
        # A cancelled job may still be finishing a request in its worker.
        with patch.object(self.app.state.jobs, "workers", {threading.current_thread()}):
            await self.refuse(self.move())
        await self.api("storage/move", self.move())
        await self.active(self.target)

    async def test_model_probe_and_move_exclude_concurrent_writes_in_both_directions(self):
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()
        remember = location.remember

        def hold(*args):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise AssertionError("request barrier timed out")
            return remember(*args) if args else {"message": "offline"}

        # A probe can still write its usage record after leaving the library lock.
        with patch.object(ai, "test", side_effect=hold):
            probe = asyncio.create_task(self.api("test", {}))
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                blocked = await self.request("/api/storage/move", self.move())
                self.assertEqual(blocked.status_code, 409)
            finally:
                release.set()
                await probe
        started.clear()
        release.clear()
        with patch.object(location, "remember", side_effect=hold):
            move = asyncio.create_task(self.api("storage/move", self.move()))
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                edit = dict(self.initial_page, personal="另一窗口")
                blocked = await self.request("/api/save", edit)
                self.assertEqual(blocked.status_code, 409)
            finally:
                release.set()
                await move
        await self.active(self.target)
        self.assertEqual(await self.api("page/demo"), self.initial_page)
        self.assertEqual((await self.api("save", edit))["personal"], "另一窗口")

    async def test_pointer_write_failure_rolls_back_to_previous_custom_location(self):
        await self.api("storage/move", self.move())
        destination = self.home / "第三处"
        with patch.object(location, "remember", side_effect=OSError("write failed")) as remember:
            resp = await self.request("/api/storage/move",
                                      self.move(source=str(self.target), path=str(destination)))
            self.assertIn(resp.status_code, (400, 409, 507), resp.text)
            remember.assert_called()
        await self.active(self.target)
        saved = await self.api("save", dict(self.initial_page, personal="失败后仍可编辑"))
        self.restart()
        await self.active(self.target)
        self.assertEqual(await self.api("page/demo"), saved)
        self.assertEqual(scalar(self.initial / "library.db", "SELECT rev FROM pages"), 1)

    async def test_delete_final_point_is_intentional_across_restarts(self):
        point, = (await self.api("storage"))["points"]
        req = {"id": point["id"], "confirmed": False}
        refused = await self.request("/api/snapshot/delete", req)
        self.assertIn(refused.status_code, (400, 409, 422))
        self.assertEqual((await self.api("storage"))["points"], [point])
        await self.api("snapshot/delete", {**req, "confirmed": True})
        self.assertEqual((await self.api("storage"))["points"], [])
        self.restart()
        self.assertEqual((await self.api("storage"))["points"], [])
        self.assertEqual(await self.api("page/demo"), self.initial_page)
        self.assertEqual((await self.request(self.url)).content, self.jpeg)

    async def test_launcher_lock_and_marker_follow_only_a_successful_move(self):
        lease = location.ServiceLease(self.initial)
        self.addCleanup(lease.close)
        lease.marker.write_text(str(PORT))
        self.app = main.build(self.initial, port=PORT, legacy=None, pdf=None, lease=lease)
        self.target.mkdir()
        with patch.object(location, "remember", side_effect=OSError("write failed")):
            await self.refuse(self.move())
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertEqual(lease.marker, self.initial / "service.port")
        self.assertEqual(lease.marker.read_text(), str(PORT))
        await self.api("storage/move", self.move())
        self.assertFalse((self.initial / "service.port").exists())
        self.assertEqual(lease.marker, self.target / "service.port")
        self.assertEqual(lease.marker.read_text(), str(PORT))
        self.assertEqual(location.current(self.initial), self.target)
        for endpoint in ("snapshot", "snapshot/delete"):
            stale = await self.request("/api/" + endpoint, {"source":str(self.initial),"confirmed":True})
            self.assertEqual(stale.status_code, 409)


if __name__ == "__main__":
    unittest.main()
