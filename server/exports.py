"""Portable, read-only exports for a single notebook. No provider calls or remote assets."""
from __future__ import annotations

import base64
import hashlib
import io
import re
from html import escape
from pathlib import Path
from urllib.parse import quote, urlsplit
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED

from . import library


def _image(data, page):
    if not page["image"]:
        return None
    match = re.fullmatch(r"/api/files/([0-9a-f]{64}\.(jpg|png))", page["image"])
    if not match:
        raise ValueError("原稿文件地址不正确，未导出")
    files = (data / "files").resolve()
    path = files / match[1]
    if path.is_symlink() or path.resolve().parent != files or not path.is_file():
        raise ValueError("未找到本机原稿，请检查手记后再导出")
    payload = path.read_bytes()
    if (hashlib.sha256(payload).hexdigest() != path.stem
            or not payload.startswith(b"\xff\xd8" if match[2] == "jpg" else b"\x89PNG\r\n\x1a\n")):
        raise ValueError("原稿图片未通过完整性检查")
    return match[2], payload


def _source(url):
    """Only explicit HTTP(S) citations can be links. Text in a page never creates a URL."""
    try:
        u = urlsplit(url)
        if (u.scheme in ("http", "https") and u.hostname and not u.username
                and not u.password and not re.search(r'[\x00-\x20\\<>"\[\]]', url)):
            return quote(url, safe="/:?#&=;!%$+,._~-")
    except ValueError:
        pass
    return ""


def _metadata(block):
    origin = {"ai": "烂笔头"}.get(block.get("origin"), block.get("origin", ""))
    items = [origin] if origin else []
    if block.get("edited"):
        items.append("我改过")
    if not block["regions"]:
        items.append("未定位")
    return items + ["#" + t for t in block["tags"]] + block.get("marks", [])


def _title(page):
    return ("[草稿] " if page["draft"] else "") + page["title"]


def _info(page):
    author = "烂笔头" if page["origin"] == "ai" else page["origin"]
    return f"原稿第 {page['sourcePage']} 页 · {author} · 版本 {page['rev']}"


def _target(link, locations):
    return locations.get((link["pageId"], link["blockId"]))


def _md(value, *, one_line=False):
    # Markdown is opened by other applications, potentially with unsafe HTML and
    # URL schemes enabled. Keep lists, emphasis and code, neutralize raw tags,
    # image/link syntax and Obsidian transclusions in user-controlled strings.
    safe = escape(str(value), quote=False)
    safe = safe.replace("\\", "&#92;").replace("[", "&#91;").replace("]", "&#93;")
    safe = safe.replace("&#91;待确认&#93;", "【待确认】")
    # Preserve message-boundary notation inside code spans. Its delimiter cannot be an HTML tag.
    safe = re.sub(r"&lt;(\|[A-Za-z0-9_]+\|)&gt;", r"<\1>", safe)
    return " ".join(safe.split()) if one_line else safe


def _md_route(link, locations, prefix=""):
    target = _target(link, locations)
    if not target:
        return ""
    page, index = target
    anchor = f"s{index}" if index else f"p{page}"
    return f"[{_md(link['label'], one_line=True)}]({prefix}{page:02d}.md#{anchor})"


def _md_page(number, page, image, locations):
    result = [
        f'<a id="p{number}"></a>', f"# {number:02d}　{_md(_title(page), one_line=True)}",
        "[返回目录](../README.md)　·　" + _md(_info(page)),
    ]
    if image:
        result.append(f"![第 {number} 页原稿](../images/{number:02d}.{image[0]})")
    result.extend("**待确认**　" + _md(w) for w in page.get("warnings", []))
    for i, block in enumerate(page["blocks"], 1):
        result += [f'<a id="s{i}"></a>',
                   f"## {i:02d}　{_md(block['title'] or '未题段落', one_line=True)}"]
        meta = " · ".join(_metadata(block))
        if meta:
            result.append(_md(meta))
        result.append(_md(block["body"]))
        if block.get("transcript"):
            result.append("**识别稿**　" + _md(block["transcript"]))
        for w in block.get("warnings", []):
            result.append("**待确认**　" + _md(w))
        for note in block["annotations"]:
            lines = [f"**{_md(note['kind'])}**　" + _md(note["text"])]
            if note.get("evidence"):
                lines.append(_md(note["evidence"]))
            for ref in note["refs"]:
                url = _source(ref["url"])
                label = _md(ref["title"] or ref["url"], one_line=True)
                lines.append(f"[{label}]({url})" if url else label)
            result.append("> " + "  \n".join(lines).replace("\n", "\n> "))
        if block["personal"]:
            result.append("**我的补记**　" + _md(block["personal"]))
        if block["regions"]:
            coords = [" / ".join(f"{r[k]:.6g}" for k in "xywh") for r in block["regions"]]
            result.append("原稿定位（左、上、宽、高）　" + "；".join(coords))
    if page["personal"]:
        result += ["## 本页补记", _md(page["personal"])]
    for ln in page["links"]:
        route = _md_route(ln, locations)
        if route:
            result.append(_md(ln.get("kind", "关联手记")) + "　" + route)
    return "\n\n".join(result) + "\n"


def _markdown(data, name, pages, topics, locations):
    output = io.BytesIO()
    with ZipFile(output, mode="w", compression=ZIP_DEFLATED) as z:
        index = ["# " + _md(name, one_line=True), "笔记性 PenMind · 手记快照", "## 按原稿阅读"]
        for n, p in enumerate(pages, 1):
            image = _image(data, p)
            if image:
                z.writestr(f"images/{n:02d}.{image[0]}", image[1], compress_type=ZIP_STORED)
            z.writestr(f"pages/{n:02d}.md", _md_page(n, p, image, locations))
            title = ("[草稿] " if p["draft"] else "") + p["nav"]
            index.append(f"- [{n:02d}　{_md(title, one_line=True)}](pages/{n:02d}.md#p{n})")
        if topics:
            index.append("## 按主题串读")
        for topic in topics:
            index += ["### " + _md(topic["name"], one_line=True), _md(topic["intro"])]
            index.extend("- " + _md_route(ln, locations, "pages/") for ln in topic["items"])
        z.writestr("README.md", "\n\n".join(index) + "\n")
    return output.getvalue()


def _text(text):
    return escape(str(text), quote=True)


def _body(text):
    # Deliberately small formatting subset, all content escaped before formatting.
    html = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", _text(text))
    return re.sub(r"\x60([^\x60\n]+)\x60", r"<code>\1</code>", html)


def _note(note):
    kind = note["kind"]
    style = "fix" if kind == "校正" else "aside"
    out = [f'<details class="{style}"><summary>{_text(kind)}</summary>',
           f'<div class="body">{_body(note["text"])}</div>']
    for ref in note["refs"]:
        url = _source(ref["url"])
        label = _text(ref["title"] or ref["url"])
        if url:
            out.append(f'<a class="ref" target="_blank" rel="noopener noreferrer" href="{_text(url)}">{label} ↗</a>')
        else:
            out.append(f"<span>{label}</span>")
    if note.get("evidence"):
        out.append("<small>" + _text(note["evidence"]) + "</small>")
    return "".join(out) + "</details>"


def _route(link, locations):
    target = _target(link, locations)
    if target:
        n, i = target
        anchor = f"p{n}-{i}" if i else f"p{n}"
        return f'<a href="#{anchor}">{_text(link["label"])}</a>'
    return ""


def _html_page(n, p, image, locations, count):
    sections, zones = [], []
    for i, b in enumerate(p["blocks"], 1):
        key = f"p{n}-{i}"
        title = _text(b["title"] or "未题段落")
        for r in b["regions"]:
            style = "".join(f"{prop}:{100*float(r[k]):.5f}%;" for prop,k in
                            zip(("left","top","width","height"),"xywh"))
            zones.append(f'<a class="area" href="#{key}" title="{title}" style="{style}"></a>')
        sections += [f'<section id="{key}" data-title="{title}">',
                     f'<h3><a href="#{key}">{i:02d}</a> {title}</h3>',
                     '<small>' + _text(" · ".join(_metadata(b))) + "</small>",
                     '<div class="body">' + _body(b["body"]) + "</div>"]
        if b.get("transcript"):
            sections.append('<details><summary>识别稿</summary><div class="body">'
                            + _body(b["transcript"]) + "</div></details>")
        sections.extend('<p class="warn">待确认　' + _text(w) + "</p>" for w in b.get("warnings", []))
        sections.extend(_note(note) for note in b["annotations"])
        if b["personal"]:
            sections.append('<div class="personal body"><b>我的补记　</b>' + _body(b["personal"]) + "</div>")
        sections.append("</section>")
    scan = "<p>本页没有图片</p>"
    if image:
        mime = "jpeg" if image[0] == "jpg" else "png"
        encoded = base64.b64encode(image[1]).decode("ascii")
        scan = (f'<div class="paper"><img alt="原始手记第 {n} 页" src="data:image/{mime};base64,{encoded}">'
                + "".join(zones) + "</div>")
    left = f'<a href="#p{n-1}">← 上页</a>' if n > 1 else ""
    right = f'<a href="#p{n+1}">下页 →</a>' if n < count else ""
    notes = "".join('<p class="warn">待确认　' + _text(w) + "</p>" for w in p.get("warnings", []))
    if p["personal"]:
        notes += f'<div class="personal body"><b>本页补记　</b>{_body(p["personal"])}</div>'
    links = "".join(f'<p>{_text(ln.get("kind", "关联手记"))}　{_route(ln, locations)}</p>'
                    for ln in p["links"] if _target(ln, locations))
    return f"""<article id="p{n}" data-title="{_text(p['nav'])}">
    <header><h2><em>{n:02d}</em>{_text(_title(p))}</h2><div>{left}　{n} / {count}　{right}</div></header>
    <div class="pair">
      <div class="scan"><header><b>手写原稿</b><button class="zoom">放大查看</button></header>{scan}</div>
      <div class="notes"><header><b>顺稿整理</b><small>{_text(_info(p))}</small></header>
      {''.join(sections)}{notes}<footer>{links}</footer></div>
    </div></article>"""


def _html(data, name, pages, topics, locations):
    digest = base64.b64encode(hashlib.sha256(_JS.encode()).digest()).decode()
    menu = "".join(f'<a href="#p{n}">{n:02d}　{"[草稿] " if p["draft"] else ""}{_text(p["nav"])}</a>'
                   for n, p in enumerate(pages, 1))
    routes = "".join(f'<details><summary>{_text(t["name"])}</summary><p>{_text(t["intro"])}</p>'
                     + "".join(_route(ln, locations) for ln in t["items"]) + "</details>" for t in topics)
    out = io.BytesIO()
    out.write(f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-{digest}'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_text(name)} · 笔记性</title><style>{_CSS}</style></head>
<body><aside><h1>{_text(name)}</h1><small>笔记性　 /　 PenMind · 离线快照</small>
<input id="q" type="search" aria-label="搜索手记与批注" placeholder="搜索手记与批注　/">
<div id="hits"></div><nav>{menu}{"<h3>按主题串读</h3>" if topics else ""}{routes}</nav>
<div class="actions"><button id="fold">展开批注</button><button id="hide">隐藏原稿</button>
<button id="print">打印全部 / 保存为 PDF</button></div></aside><main>""".encode())
    for n, page in enumerate(pages, 1):
        out.write(_html_page(n, page, _image(data, page), locations, len(pages)).encode())
    out.write(f"</main><script>{_JS}</script></body></html>".encode())
    return out.getvalue()


def _local_links(pages, locations):
    """Include each end of a manual link only if both ends belong to this export."""
    with library._connection() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='crosslinks'").fetchone():
            return
        for row in db.execute("SELECT * FROM crosslinks ORDER BY rowid"):
            a, b = (row["src"], row["src_block"]), (row["dst"], row["dst_block"])
            if a not in locations or b not in locations:
                continue
            for here, there in ((a, b), (b, a)):
                src_page, src_block = locations[here]
                dst_page, dst_block = locations[there]
                dest = pages[dst_page - 1]
                text = f"第 {dst_page:02d} 页 · {dest['nav']}"
                if dst_block:
                    text += " · " + (dest["blocks"][dst_block - 1]["title"] or "未题段落")
                if row["note"]:
                    text += "　" + row["note"]
                pages[src_page - 1]["links"].append({
                    "pageId": there[0], "blockId": there[1], "label": text,
                    "kind": f"第 {src_block:02d} 段关联" if src_block else "本页关联",
                })


def render(data: Path, book_id: str, fmt: str) -> bytes:
    if fmt not in ("html", "markdown"):
        raise ValueError("请选择 Markdown 或 HTML 格式")
    tree = library.tree()
    book = next((b for b in tree["books"] if b["id"] == book_id), None)
    if not book or not book["pages"]:
        raise ValueError("该手记没有可导出的页面")
    pages = [library.page(p["id"]) for p in book["pages"]]
    if any(p["bookId"] != book_id for p in pages):
        raise ValueError("目录已变化，请重新导出")
    locations = {(p["id"], b["id"]): (n, i)
                 for n, p in enumerate(pages, 1) for i, b in enumerate(p["blocks"], 1)}
    locations.update({(p["id"], ""): (n, 0) for n, p in enumerate(pages, 1)})
    _local_links(pages, locations)
    topics = []
    for topic in tree["topics"]:
        items = [ln for ln in topic["items"] if _target(ln, locations)]
        if items:
            topics.append({**topic, "items": items})
    renderer = _markdown if fmt == "markdown" else _html
    return renderer(data, book["name"], pages, topics, locations)


_CSS = """
*{box-sizing:border-box}
:root{--accent:#096a61;--ink:#1e3337;--muted:#5c7474;--line:#d6e1db;--nav:247px}
body{margin:0;background:#fcfcf8;color:var(--ink);font:15.5px/1.8 "Noto Sans SC","Microsoft YaHei",sans-serif;overflow-wrap:anywhere}
aside{position:fixed;inset:0 auto 0 0;display:flex;flex-direction:column;width:var(--nav);padding:18px 14px 14px;background:#edf3f0;border-right:1px solid var(--line);font-size:13px}
h1,h2,h3,p{margin:0}h1,h2{font-family:"Noto Serif SC","SimSun",serif;line-height:1.4}
h1{font-size:22px}h2{font-size:25px}h3{font-size:16px;color:#124943}
small{color:var(--muted);font-size:12.5px}small:empty{display:none}
a,button,summary{color:var(--accent);text-decoration:none;cursor:pointer}
a:hover,button:hover{color:#a64121}
button,input{font:inherit;border:1px solid #bdd1c7;background:white;padding:5px 10px;border-radius:5px}
input{margin:16px 0;width:100%;padding:8px}
nav,#hits{overflow:auto;flex:1;padding-bottom:14px}
#hits:empty,[hidden]{display:none!important}
nav a,#hits a{display:block;padding:7px;border-radius:5px;color:var(--ink)}
nav a.on,nav a:hover,#hits a:hover{background:#d8e9e3;color:#004e46}
nav h3{margin-top:12px;padding-top:12px;border-top:1px solid var(--line)}
nav summary{font-weight:600;padding:6px 0}
.actions{border-top:1px solid var(--line);padding-top:12px;display:grid;grid-template-columns:1fr 1fr;gap:8px}
#print{grid-column:1 / -1;background:var(--accent);color:white}
main{margin-left:var(--nav);padding:0 2vw 56px}
article{max-width:1500px;margin:auto}
.js article:not(.current){display:none}
header{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:9px 0;color:var(--accent);font-size:14px}
header>div{white-space:nowrap}
article>header{border-bottom:1px solid var(--line);padding:18px 0 15px;color:var(--ink)}
em{font:25px Consolas,monospace;color:#a64121;border-right:1px solid var(--line);margin-right:12px;padding-right:12px}
.pair{display:grid;grid-template-columns:minmax(0,45fr) minmax(0,55fr);gap:2vw;align-items:start}
.scan{position:sticky;top:0;text-align:center}
.paper{display:inline-block;position:relative;vertical-align:top;border:1px solid var(--line);max-width:100%}
.paper img{display:block;max-width:100%;max-height:calc(100vh - 150px);width:auto;height:auto}
.area{position:absolute;display:block}
.area:hover,.area.on{background:#ffbf3025;outline:1px solid #bb862e;box-shadow:inset 3px 0 0 #bf7c23}
.area:hover{z-index:1}
.scan.zoomed{position:fixed;inset:0;z-index:4;overflow:auto;background:#f3f7f4ef}
.zoomed header{position:sticky;top:0;padding:10px 24px;z-index:2;background:#edf3f0}
.zoomed .paper,.zoomed img{max-width:none;max-height:none}
.textmode .pair{display:block;max-width:790px;margin:auto}
.textmode .scan{display:none}
section{border-top:1px solid var(--line);padding:13px 8px;cursor:pointer;scroll-margin-top:18px}
section.on{background:#fff8e8;box-shadow:inset 3px 0 0 #ce8d40}
section h3 a{font:600 14px Consolas,monospace;background:#e4f2ed;padding:3px 5px;margin-right:6px;border-radius:4px}
.body{white-space:pre-wrap;line-height:1.86;margin-top:5px;cursor:text}
code{background:#e6ecea;border-radius:3px;padding:1px 4px}
.notes details,.personal,.warn{margin-top:8px;padding:5px 11px;color:#19584f;background:#edf5f1;border-radius:4px;font-size:14px}
.notes details.fix,.warn{color:#933e1a;background:#fdf0e6}
.notes details summary{font-weight:600;color:inherit}
.notes details:not([open]){display:inline-block;margin-right:8px}
.personal{background:#eff2fb;color:#364c74}
.ref{display:inline-block;text-decoration:underline;font-size:13px;margin-right:12px}
footer{border-top:1px solid var(--line);margin-top:14px;padding:16px 0;color:var(--muted);font-size:14px}
@page{size:A3 landscape;margin:13mm}
@media print{
 *{print-color-adjust:exact;-webkit-print-color-adjust:exact}
 body{background:white;font-size:11pt;color:#182b2b}
 aside,button,.area,header>div{display:none!important}
 main{margin:0;padding:0}
 article,.js article:not(.current){display:flow-root!important;max-width:none;margin:0;break-before:page}
 article:first-child{break-before:auto}
 article>header{padding-top:0}header{padding:5px 0}
 h2{font-size:18pt}h3{font-size:12pt}
 .pair,.textmode .pair{display:block;max-width:none}
 .scan,.scan.zoomed,.textmode .scan{display:block;position:static;float:left;width:39%;margin:0 8mm 4mm 0;overflow:visible;background:white;break-inside:avoid}
 .paper,.zoomed .paper{max-width:100%}
 .paper img,.zoomed .paper img{max-height:225mm;max-width:100%}
 .notes{overflow:visible}
 section,section.on{padding:5px 3px;background:transparent;box-shadow:none;break-inside:avoid}
 .body{line-height:1.5}
 .notes details,.notes details:not([open]),.personal,.warn{display:block;font-size:10pt;margin:4px 0 0;padding:3px 8px}
 .notes details summary{display:block}
 .notes details::details-content{content-visibility:visible!important;display:block!important}
 .ref,small{font-size:9pt}
 footer{break-inside:avoid}
}
"""


_JS = r"""
(() => {
  'use strict';
  const all = selector => Array.from(document.querySelectorAll(selector));
  const $ = selector => document.querySelector(selector);
  const pages = all('article'), toc = all('nav>a'), sections = all('section');
  const details = all('.notes details'), query = $('#q'), hits = $('#hits');
  const norm = text => text.normalize('NFKC').toLowerCase().replace(/\s/g,'');
  let page = pages[0], expanded = false, beforePrint;
  function closeZoom(){
    const scan = $('.zoomed');
    if(scan){ scan.classList.remove('zoomed'); scan.querySelector('button').textContent='放大查看'; }
  }
  function openHash(){
    closeZoom();
    const id = location.hash.slice(1);
    const target = /^p\d+(-\d+)?$/.test(id) && document.getElementById(id);
    const next = target ? target.closest('article') : pages[0];
    page = next;
    for(const p of pages) p.classList.toggle('current',p===page);
    for(const a of toc) a.classList.toggle('on',a.hash==='#'+page.id);
    const chosen=target && target.tagName==='SECTION';
    for(const el of all('.area.on,section.on')) el.classList.remove('on');
    if(chosen){
      target.classList.add('on');
      for(const zone of page.querySelectorAll('.area')) if(zone.hash===location.hash) zone.classList.add('on');
      const key=norm(query.value);
      if(key) for(const d of target.querySelectorAll('details')) if(norm(d.textContent).includes(key)) d.open=true;
      target.scrollIntoView({block:'center'});
    } else window.scrollTo(0,0);
    if(!query.value) $('nav>a.on')?.scrollIntoView({block:'nearest'});
  }
  function move(id){
    if(location.hash==='#'+id) openHash(); else location.hash=id;
  }
  window.addEventListener('hashchange',openHash);
  document.addEventListener('click',e=>{
    const a=e.target.closest('a');
    if(a){
      if(a.getAttribute('href').startsWith('#')){ e.preventDefault(); move(a.hash.slice(1)); }
      return;
    }
    const section=e.target.closest('section');
    if(section && !e.target.closest('summary') && !window.getSelection().toString()) move(section.id);
    if(e.target.closest('.zoom')){
      const scan=e.target.closest('.scan');
      if(scan.classList.contains('zoomed')) return closeZoom();
      scan.classList.add('zoomed');
      scan.querySelector('button').textContent='返回对照';
      scan.querySelector('.on')?.scrollIntoView({block:'center',inline:'center'});
    }
  });
  function search(){
    const key=norm(query.value);
    hits.replaceChildren();
    $('nav').hidden=!!key;
    if(!key) return;
    let count=0;
    for(const p of pages){
      const matches=Array.from(p.querySelectorAll('section')).filter(s=>norm(s.textContent).includes(key));
      if(!matches.length && norm(p.dataset.title+' '+p.querySelector('h2').textContent+' '+Array.from(p.querySelectorAll('.notes>.personal')).map(n=>n.textContent).join(' ')).includes(key)) matches.push(p);
      for(const match of matches){
        const link=document.createElement('a');
        link.href='#'+match.id;
        link.textContent=match.id.slice(1).replace('-','.')+'　'+match.dataset.title;
        hits.append(link);count++;
      }
    }
    const label=document.createElement('small');
    label.textContent='找到 '+count+' 处';
    hits.prepend(label);
  }
  query.oninput=search;
  $('#hide').onclick=()=>{
    const hidden=document.body.classList.toggle('textmode');
    $('#hide').textContent=hidden?'显示原稿':'隐藏原稿';
  };
  $('#fold').onclick=()=>{
    expanded=!expanded;
    for(const d of details) d.open=expanded;
    $('#fold').textContent=expanded?'收起批注':'展开批注';
  };
  $('#print').onclick=()=>window.print();
  window.addEventListener('beforeprint',()=>{
    if(beforePrint) return;
    beforePrint=details.map(d=>d.open);
    for(const d of details) d.open=true;
  });
  window.addEventListener('afterprint',()=>{
    if(beforePrint) details.forEach((d,i)=>d.open=beforePrint[i]);
    beforePrint=null;
  });
  document.addEventListener('keydown',e=>{
    if(e.ctrlKey||e.altKey||e.metaKey||e.isComposing) return;
    if(e.key==='Escape'){closeZoom();query.value='';search();query.blur();return;}
    if(e.target===query){if(e.key==='Enter') $('#hits a')?.click(); return;}
    if(e.key==='/'){e.preventDefault();query.focus();}
    if($('.zoomed')) return;
    const i=pages.indexOf(page);
    if(e.key==='ArrowRight' && pages[i+1]) move(pages[i+1].id);
    if(e.key==='ArrowLeft' && pages[i-1]) move(pages[i-1].id);
  });
  document.documentElement.classList.add('js');
  openHash();
})();
"""
