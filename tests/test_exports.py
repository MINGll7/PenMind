"""All exports are generated in memory against independent scratch libraries."""
import base64
import hashlib
import io
import shutil
import unittest
from html.parser import HTMLParser
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from server import connections, exports, library


ROOT = Path(__file__).resolve().parents[1]
LEGACY = ROOT.parent / "AI产品经理知识库-手记对照版"


class Document(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def select(self, kind):
        return [attrs for tag, attrs in self.tags if tag == kind]


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.data = ROOT / "tests" / ("exports-" + uuid4().hex)
        self.addCleanup(setattr, library, "_path", library._path)
        self.addCleanup(self.cleanup)
        library.init(self.data)
        self.image = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a+jMAAAAASUVORK5CYII=")
        filename = hashlib.sha256(self.image).hexdigest() + ".png"
        self.path = self.data / "files" / filename
        self.path.write_bytes(self.image)
        self.bad = '</title><script>alert(1)</script><img onerror="run()">' \
                   '![x](https://example.invalid/img) [x](javascript:alert(1))'
        block = dict(id="block", title=self.bad, body="**重点**\n" + self.bad,
                     warnings=["疑字"], tags=["示例"], transcript="转写 A → B", marks=["原稿红笔"],
                     annotations=[{"kind": "校正", "text": "范围有限", "evidence": "待核实",
                                   "refs": [{"title": "资料", "url": "https://example.org?q=1&index=2"}]}],
                     regions=[{"x": .2, "y": .3, "w": .6, "h": .4}], personal="段落补记")
        page = dict(id="safe", title="../../页" + self.bad, nav="短标题",
                    image="/api/files/" + filename, blocks=[block], personal="整页补记", draft=True)
        self.book, _ = library.create_book_with_pages(self.bad, "", [page])
        library.create_book_with_pages("其他手记", "", [{"title": "不得导出这条内容"}])

    def cleanup(self):
        target = self.data.resolve()
        self.assertEqual(target.parent, (ROOT / "tests").resolve())
        self.assertRegex(target.name, r"^exports-[0-9a-f]{32}$")
        if target.is_dir():
            shutil.rmtree(target)

    def test_self_contained_html_has_only_trusted_code(self):
        text = exports.render(self.data, self.book, "html").decode("utf8")
        dom = Document(text)
        self.assertEqual(len(dom.select("script")), 1)
        self.assertNotIn("src", dom.select("script")[0])
        assert_script = text.split("<script>", 1)[1].split("</script>", 1)[0].encode()
        digest = base64.b64encode(hashlib.sha256(assert_script).digest()).decode()
        self.assertIn(f"script-src 'sha256-{digest}'", text)
        self.assertFalse(any(key.startswith("on") for _, attrs in dom.tags for key in attrs))
        self.assertEqual(len(dom.select("img")), 1)
        self.assertIn("data:image/png;base64,", dom.select("img")[0]["src"])
        external = [a["href"] for a in dom.select("a") if not a["href"].startswith("#")]
        self.assertEqual(external, ["https://example.org?q=1&index=2"])
        self.assertNotIn("不得导出这条内容", text)
        self.assertNotIn("/api/files/", text)
        self.assertIn("left:20.00000%;top:30.00000%", text)
        for phrase in ("草稿", "重点", "范围有限", "整页补记", "段落补记", "疑字", "原稿红笔", "转写 A → B",
                       "@media print", "beforeprint", "afterprint", "打印全部 / 保存为 PDF"):
            self.assertIn(phrase, text)

    def test_markdown_has_fixed_paths_and_escapes_active_payloads(self):
        result = exports.render(self.data, self.book, "markdown")
        with ZipFile(io.BytesIO(result)) as z:
            self.assertEqual(set(z.namelist()), {"README.md","pages/01.md","images/01.png"})
            self.assertEqual(z.read("images/01.png"), self.image)
            md = z.read("pages/01.md").decode()
            index = z.read("README.md").decode()
            self.assertIn("pages/01.md#p1", index)
            self.assertIn('<a id="s1"></a>', md)
            self.assertIn("[资料](https://example.org?q=1&index=2)", md)
            self.assertIn("../images/01.png", md)
            for phrase in ("草稿", "**重点**", "校正", "待核实", "整页补记", "段落补记", "疑字",
                           "原稿红笔", "转写 A → B", "0.2 / 0.3 / 0.6 / 0.4"):
                self.assertIn(phrase, md)
            for payload in ("<script>", "<img", "![x]", "](javascript:", "不得导出这条内容"):
                self.assertNotIn(payload, index + md)

    def test_missing_or_tampered_asset_fails_closed(self):
        self.path.write_bytes(b"incorrect digest")
        with self.assertRaises(ValueError):
            exports.render(self.data, self.book, "html")
        self.path.unlink()
        with self.assertRaises(ValueError):
            exports.render(self.data, self.book, "markdown")
        with self.assertRaises(ValueError):
            exports._image(self.data, {"image": "/api/files/../../library.db"})
        with self.assertRaises(ValueError):
            exports.render(self.data, self.book, "pdf")
        with self.assertRaises(ValueError):
            exports.render(self.data, "unknown", "html")

    def test_manual_link_respects_notebook_boundary(self):
        connections.init()
        library.publish(["safe"])
        target = library.create_pages(self.book, [{"title":"第二页","draft":False}])[0]
        _, other = library.create_book_with_pages("其他手记", "", [{"title":"禁止跨书","draft":False}])
        connections.connect({"pageId":"safe","blockId":"block","target":target,"note":"同册关联"})
        connections.connect({"pageId":"safe","blockId":"block","target":other[0],"note":"跨书说明"})
        text = exports.render(self.data, self.book, "html").decode()
        self.assertEqual(text.count("同册关联"), 2)
        self.assertNotIn("跨书说明", text)
        self.assertNotIn("禁止跨书", text)
        with ZipFile(io.BytesIO(exports.render(self.data, self.book, "markdown"))) as z:
            self.assertIn("02.md#p2", z.read("pages/01.md").decode())
            self.assertIn("01.md#s1", z.read("pages/02.md").decode())

    @unittest.skipUnless((LEGACY / "打开手记.html").is_file(), "个人旧库未随代码分发")
    def test_actual_export_keeps_links_sources_and_anchors(self):
        library.init(self.data, LEGACY)
        text = exports.render(self.data, "legacy-book", "html").decode()
        dom = Document(text)
        self.assertEqual(len(dom.select("article")), 15)
        self.assertEqual(len(dom.select("img")), 15)
        self.assertEqual(len(dom.select("section")), 84)
        self.assertEqual(len([a for a in dom.select("a") if a.get("class") == "area"]), 84)
        self.assertEqual(len([a for a in dom.select("a") if a.get("class") == "ref"]), 76)
        ids = {attrs["id"] for _,attrs in dom.tags if "id" in attrs}
        for a in dom.select("a"):
            if a["href"].startswith("#"):
                self.assertIn(a["href"][1:], ids)
        self.assertIn("top:32.62000%;", text)
        self.assertIn("KV Cache", text)
        self.assertIn("性能与流式体验", text)
        self.assertNotIn("不得导出这条内容", text)
        result = exports.render(self.data, "legacy-book", "markdown")
        with ZipFile(io.BytesIO(result)) as z:
            self.assertEqual(len(z.namelist()), 31)
            self.assertIn("pages/03.md#s4", z.read("README.md").decode())
            self.assertIn("04.md#s4", z.read("pages/05.md").decode())
            self.assertEqual(z.read("images/03.jpg"), (LEGACY / "Markdown/手写原稿/第03页.jpg").read_bytes())


if __name__ == "__main__":
    unittest.main()
