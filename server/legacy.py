"""Read-only importer for the original 手记对照版. HTML scripts are never run."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


BOOK = "legacy-book"
CATEGORY = "legacy-category"
ORIGIN = "旧库导入"


def _body(html: str) -> ET.Element:
    # The specific export is balanced HTML except for its void tags and
    # boolean attributes. Only the inert body before the script is parsed.
    text = html[html.index("<body>"):html.index("<script>")]
    text = re.sub(r"<(img|br|input)([^<>]*)>", r"<\1\2/>", text)
    text = re.sub(r" (hidden|data-close)>", r' \1="">', text)
    return ET.fromstring(text + "</body>")


def _link(a: ET.Element, kind: str) -> dict:
    target = a.attrib["href"].removeprefix("#")
    if not re.fullmatch(r"p\d+-\d+", target):
        raise ValueError("旧库关联没有有效的段落目标")
    return {"pageId": target.split("-")[0], "blockId": target,
            "label": a.text, "kind": kind}


def _box(zone: ET.Element) -> dict:
    values = {k: round(float(v) / 100, 10)
              for k, v in re.findall(r"(\w+):([\d.]+)%", zone.attrib["style"])}
    return {key: values[css] for key, css in zip("xywh", ("left", "top", "width", "height"))}


def _markdown(data: str) -> tuple[dict, str]:
    """Keep original Markdown formatting and isolate page-level personal notes."""
    segments = {}
    pattern = r'<a id="s(\d+)"></a>\s*##\s+\d+\s+([^\n]+)\n\n(.*?)(?=\n\n(?:<a id=|续下页|---)|\Z)'
    for number, title, content in re.findall(pattern, data, re.S):
        body, _, note = content.partition("\n\n> ")
        if number in segments:
            raise ValueError("原 Markdown 含有重复的段落编号")
        segments[number] = (title, body.strip(), note.split("\n> ")[0].strip())
    personal = data.partition("## 我的补记")[2].split("[返回索引]")[0].strip()
    return segments, "" if personal == "-" else personal


def _plain(s: str) -> str:
    return re.sub(r"\s+", "", s.replace("**", "").replace(chr(96), ""))


def _block(row, zone, md, filename):
    key = row.attrib["data-k"]
    idx = key.split(".")[1]
    title = row.findtext(".//h3")
    plain = row.find("div[@class='plain']")
    body = plain.text or ""
    for child in plain:
        if child.tag == "br":
            body += "  \n"
        elif child.tag == "strong":
            body += "**" + child.text + "**"
        else:
            raise ValueError(f"旧稿第 {key} 段存在未知格式")
        body += child.tail or ""
    annotations, caption = [], ""
    for note in row.findall("div"):
        if "note" not in note.get("class", "").split():
            continue
        label = note.find("strong")
        text = (label.tail or "").strip()
        refs = [{"title": a.text.removesuffix(" ↗"), "url": a.attrib["href"]}
                for a in note.findall(".//a[@class='source']")]
        caption = label.text + text
        annotations.append({"kind": label.text, "text": text, "refs": refs,
                            "evidence": "旧库来源 · 未复核" if refs else "旧库批注 · 未复核"})
    if md is not None:
        if idx not in md or tuple(map(_plain, md[idx])) != tuple(map(_plain, (title, body, caption))):
            raise ValueError(f"旧稿第 {key} 段 HTML 与 Markdown 内容不同，请核对后再导入")
        body = md[idx][1]
    if title != zone.get("title") or row.get("id") != "p" + key.replace(".", "-"):
        raise ValueError(f"旧稿第 {key} 段原稿区域与标题不匹配")
    return {"id": row.attrib["id"], "title": title, "body": body, "transcript": None,
            "origin": ORIGIN, "annotations": annotations, "regions": [_box(zone)],
            "personal": "", "tags": [], "edited": False,
            "aliases": [key, "#" + row.attrib["id"], f"{filename}#s{idx}"]}


def _asset(directory: Path, data: bytes, suffix: str) -> str:
    target = directory / (hashlib.sha256(data).hexdigest() + suffix)
    if not target.exists() or target.read_bytes() != data:
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
            tmp.write(data)
        os.replace(tmp.name, target)
    return "/api/files/" + target.name


def _pdf(directory: Path, pdf: Path) -> str:
    with pdf.open("rb") as src:
        digest = hashlib.file_digest(src, "sha256").hexdigest()
        target = directory / (digest + ".pdf")
        if not target.exists():
            src.seek(0)
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
                while buf := src.read(1 << 20):
                    tmp.write(buf)
            os.replace(tmp.name, target)
    return "/api/files/" + target.name


def read(data: Path, source: Path, pdf: Path | None):
    """Cross-check the two exports before creating the library's immutable assets."""
    file = source / "打开手记.html" if source.is_dir() else source
    directory = file.parent / "Markdown"
    raw = file.read_bytes()
    html = _body(raw.decode("utf-8-sig"))
    digest = hashlib.sha256(raw).hexdigest()
    toc = {a.attrib["href"][1:]: a.find("span").tail for a in html.findall(".//nav/a")}
    pages, images, originals = [], [], {file.name: raw}
    for n, article in enumerate(html.findall(".//article"), 1):
        label = f"第 {n} 页"
        pid = article.attrib["id"]
        if pid != f"p{n}":
            raise ValueError("旧手记的页码顺序不完整")
        markdown = next(directory.glob(f"{n:02d}-*.md"), None)
        md, personal = None, ""
        if markdown:
            originals[f"Markdown/{markdown.name}"] = mdbytes = markdown.read_bytes()
            md, personal = _markdown(mdbytes.decode("utf-8-sig").replace("\r\n", "\n"))
        img = article.find(".//div[@class='paper']/img")
        photo = directory / "手写原稿" / f"第{n:02d}页.jpg"
        jpeg = photo.read_bytes() if photo.is_file() else b""
        if img is not None and img.get("src", "").startswith("data:image/jpeg;base64,"):
            embedded = base64.b64decode(img.attrib["src"].split(",", 1)[1], validate=True)
            if jpeg and jpeg != embedded:
                raise ValueError(f"旧稿{label}图片有两个不同版本，请核对")
            jpeg = embedded
        if not jpeg.startswith(b"\xff\xd8"):
            raise ValueError(f"未找到旧稿{label}原图")
        images.append(jpeg)
        zones = {z.attrib["data-k"]: z for z in article.findall(".//button[@class='zone']")}
        rows = article.findall(".//section[@class='row']")
        if not rows or len(rows) != len(zones) or (md is not None and len(md) != len(rows)):
            raise ValueError(f"旧稿{label}区域数量与段落数量不符")
        blocks = [_block(row, zones[row.attrib["data-k"]], md, markdown.name if markdown else pid)
                  for row in rows]
        links = [_link(a, cont.text.strip()) for cont in article.findall(".//div[@class='cont']")
                 for a in cont.findall("a")]
        links += [_link(a, "关联手记") for a in article.findall(".//div[@class='also']/a")]
        pages.append({"id": pid, "bookId": BOOK, "title": article.findtext("div/h2"), "nav": toc[pid],
                      "origin": ORIGIN, "personal": personal, "sourcePage": n,
                      "draft": False, "blocks": blocks, "links": links})
    topics = [{"name": s.findtext("h3"), "intro": s.findtext("p"),
               "items": [_link(a, "主题") for a in s.findall("a")]}
              for s in html.findall(".//div[@class='mapcontent']/section")]
    targets = {block["id"] for page in pages for block in page["blocks"]}
    links = [ln for p in pages for ln in p["links"]] + [ln for t in topics for ln in t["items"]]
    if (len(pages), len(targets), len(topics), len(links)) != (15, 84, 7, 109):
        raise ValueError("旧手记与已盘点的 15 页、84 段、7 个主题或 109 条关联不符")
    if any(ln["blockId"] not in targets for ln in links):
        raise ValueError("旧手记中存在无效的关联目标")
    for toc_md in directory.glob("00-*.md"):
        originals["Markdown/" + toc_md.name] = toc_md.read_bytes()
    # Store historical HTML / Markdown outside the served files directory.
    archive = data / "archive"
    archive.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=archive, delete=False) as temp:
        with ZipFile(temp, mode="w", compression=ZIP_DEFLATED) as z:
            for name, payload in originals.items():
                z.writestr(name, payload)
    os.replace(temp.name, archive / f"{digest}.zip")
    files = data / "files"
    original = _pdf(files, pdf) if pdf and pdf.is_file() else ""
    for page, image in zip(pages, images, strict=True):
        page["image"] = _asset(files, image, ".jpg")
        page["original"] = original or page["image"]
    return pages, topics, digest
