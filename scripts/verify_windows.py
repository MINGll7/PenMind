"""Smoke test run by package_windows.py with the extracted interpreter and a disposable profile."""
import io
import os
from pathlib import Path
import subprocess
import sys
import time
import tkinter
import zipfile

import run  # Adds the packaged .deps directory.
import httpx
from PIL import Image


ROOT = Path.cwd()
PROFILE = ROOT.parent / "profile"
MARKER = run.DEFAULT / "service.port"


def start():
    subprocess.run([os.environ["ComSpec"], "/d", "/c", "启动笔记性.cmd", "--no-browser",
                    "--port", "0"], check=True, timeout=10)
    for _ in range(200):
        if MARKER.exists():
            port = MARKER.read_text().strip()
            if port.isdigit():
                url = f"http://127.0.0.1:{int(port)}"
                try:
                    if httpx.get(url + "/health", trust_env=False, timeout=1).json()["app"] == "PenMind":
                        return url
                except httpx.TransportError:
                    pass
        time.sleep(.1)
    raise TimeoutError("免安装包启动失败")


def check_library(client):
    assert client.get("/api/tree").json()["books"] == []
    assert Path(client.get("/api/storage").json()["path"]) == run.DEFAULT
    assert "/assets/" in client.get("/").raise_for_status().text
    assert client.get("/api/settings").is_success
    items = []
    for fmt in ("PNG", "PDF"):
        stream = io.BytesIO()
        Image.new("RGB", (80, 120), "white").save(stream, fmt)
        response = client.post("/api/preview", files={"file": ("验收." + fmt, stream.getvalue())})
        items.extend(response.raise_for_status().json())
    assert len(items) == 2
    result = client.post("/api/commit", json={"items": items, "name": "测试手记"}).raise_for_status()
    assert len(result.json()["ids"]) == 2
    backup = client.post("/api/backup").raise_for_status()
    with zipfile.ZipFile(io.BytesIO(backup.content)) as archive:
        assert archive.testzip() is None


def main():
    if (run.ROOT != ROOT / "app" or run.DEFAULT != PROFILE / "PenMind/library"
            or PROFILE.exists() or any(not Path(p).is_relative_to(ROOT) for p in sys.path)):
        raise RuntimeError("打包验收只能在隔离环境中运行")
    assert Path(tkinter.Tcl().eval("info library")).is_relative_to(ROOT)
    headers = {"X-PenMind": "desktop"}
    for initial in (True, False):
        with httpx.Client(base_url=start(), headers=headers, trust_env=False, timeout=25) as client:
            try:
                if initial:
                    check_library(client)
                else:
                    books = client.get("/api/tree").json()["books"]
                    assert len(books) == 1 and len(books[0]["pages"]) == 2
            finally:
                client.post("/api/quit").raise_for_status()
        for _ in range(100):
            if not MARKER.exists():
                break
            time.sleep(.1)
        assert not MARKER.exists(), "本地服务未正常退出"
        time.sleep(.5)
    print("免安装包验收通过 · 启动、空库、页面、图片与 PDF 导入、备份、退出和重启")


if __name__ == "__main__":
    main()
