"""Only generated images. Uses the same worker executable as the desktop server."""
import io
import shutil
import uuid
import unittest
from pathlib import Path

from PIL import Image

from server import media


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(__file__).resolve().parent
        self.data = self.base / ("intake-" + uuid.uuid4().hex)
        self.data.mkdir()
        self.addCleanup(self.cleanup)
        (self.data / 'files').mkdir()

    def cleanup(self):
        folder = self.data.resolve()
        self.assertEqual(folder.parent, self.base)
        self.assertRegex(folder.name, r'^intake-[0-9a-f]{32}$')
        shutil.rmtree(folder)

    def pdf(self):
        buf = io.BytesIO()
        pages = [Image.new("RGB", (100 + i, 180), color) for i, color in enumerate(("blue", "white", "red"))]
        pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:])
        buf.seek(0)
        return buf

    def test_worker_and_order(self):
        source = self.pdf()
        pages = media.preview(self.data, source, "三页.pdf", 10)
        self.assertEqual([p["num"] for p in pages], [1, 2, 3])
        pages[-1]["rotation"] = 90
        saved = media.collect(self.data, [pages[2], pages[0]])
        self.assertEqual([p["sourcePage"] for p in saved], [3, 1])
        self.assertEqual(saved[0]["original"], saved[1]["original"])
        self.assertEqual((self.data / saved[0]["original"][5:]).read_bytes(), source.getvalue())
        with Image.open(self.data / saved[0]["image"][5:]) as page:
            self.assertGreater(page.width, page.height)
        media.cleanup(self.data, [pages[0]["token"]])
        self.assertFalse(list((self.data / "staging").iterdir()))

    def test_failed_decodes_leave_no_staged_original(self):
        for raw in (io.BytesIO(b"%PDF-no-pages"), io.BytesIO(b"unknown"), self.pdf()):
            with self.assertRaises(ValueError):
                media.preview(self.data, raw, "异常文件", 1)
            self.assertFalse(list((self.data / "staging").iterdir()))

    def test_preserve_original_and_normalize_transparency(self):
        buf = io.BytesIO()
        Image.new("RGBA", (40, 60), (0, 0, 0, 0)).save(buf, "PNG")
        buf.seek(0)
        pages = media.preview(self.data, buf, "透明.png", 100)
        p, = media.collect(self.data, pages)
        self.assertIn(pages[0]["originalDigest"], p["original"])
        self.assertEqual((self.data / p["original"][5:]).read_bytes(), buf.getvalue())
        with Image.open(self.data / p["image"][5:]) as flat:
            self.assertEqual(flat.getpixel((0,0)), (255,255,255))
