"""SQLite library. One immutable revision per page save, with transactional FTS."""
from __future__ import annotations

import json
import math
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from . import legacy as old, lib_search


class Conflict(ValueError):
    """Revision mismatch; the caller must retain the local edit and show a comparison."""


_path: Path | None = None
_SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes(
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, parent TEXT NOT NULL, name TEXT NOT NULL,
    ord INTEGER NOT NULL, removed TEXT, removed_at TEXT
);
CREATE INDEX IF NOT EXISTS siblings ON nodes(parent,kind,ord);
CREATE INDEX IF NOT EXISTS trash_roots ON nodes(removed);
CREATE TABLE IF NOT EXISTS pages(
    id TEXT PRIMARY KEY REFERENCES nodes(id), nav TEXT NOT NULL, image TEXT NOT NULL,
    source_page INTEGER NOT NULL, draft INTEGER NOT NULL, rev INTEGER NOT NULL DEFAULT 0,
    baseline TEXT
);
CREATE TABLE IF NOT EXISTS revisions(
    page TEXT REFERENCES pages(id), rev INTEGER, actor TEXT NOT NULL, time TEXT NOT NULL,
    payload TEXT NOT NULL, PRIMARY KEY(page,rev)
);
CREATE TABLE IF NOT EXISTS topics(id INTEGER PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS imports(name TEXT PRIMARY KEY, digest TEXT NOT NULL, time TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS study_cards(
    id TEXT PRIMARY KEY, page TEXT NOT NULL REFERENCES pages(id), block TEXT NOT NULL, data TEXT NOT NULL
);
"""
_SUBTREE = """
    WITH RECURSIVE subtree(id) AS (
        SELECT ? UNION ALL
        SELECT n.id FROM nodes n JOIN subtree s ON n.parent=s.id WHERE n.removed IS NULL
    )
"""


def _json(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@contextmanager
def _connection(write=False):
    if _path is None:
        raise ValueError("知识库尚未初始化")
    db = sqlite3.connect(_path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    except sqlite3.IntegrityError as error:
        raise ValueError("数据编号重复或关联失效，请刷新目录后重试") from error
    except sqlite3.Error as error:
        raise ValueError("知识库读写失败，请检查磁盘空间和目录权限后重试") from error
    finally:
        db.close()  # Rolls back any uncommitted transaction.


def init(data: Path, legacy: Path | None = None, pdf: Path | None = None):
    """Initialize an empty or existing library. Never reapply the legacy snapshot."""
    global _path
    directory = Path(data)
    (directory / "files").mkdir(parents=True, exist_ok=True)
    _path = directory / "library.db"
    db = sqlite3.connect(_path, timeout=10)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(_SCHEMA + lib_search.SCHEMA)
    finally:
        db.close()
    if not legacy or not Path(legacy).exists():
        return
    with _connection(True) as db:
        if db.execute("SELECT 1 FROM imports WHERE name IN ('legacy','legacy-retired')").fetchone():
            return
        try:
            pages, topics, digest = old.read(directory, Path(legacy), Path(pdf) if pdf else None)
        except ValueError:
            raise
        except Exception as error:
            raise ValueError("旧库预检未通过，请检查原稿、HTML 和 Markdown 是否完整") from error
        _insert_node(db, old.CATEGORY, "category", "", "AI 产品经理")
        _insert_node(db, old.BOOK, "book", old.CATEGORY, "AI 产品经理手记")
        for p in pages:
            _create(db, old.BOOK, p, "旧库导入")
            db.execute("UPDATE pages SET baseline=? WHERE id=?",
                       (_json({k: p[k] for k in ("title", "nav", "blocks")}), p["id"]))
        db.executemany("INSERT INTO topics(data) VALUES(?)", [(_json(t),) for t in topics])
        db.execute("INSERT INTO imports VALUES('legacy',?,?)", (digest, _now()))


def tree() -> dict:
    with _connection() as db:
        rows = db.execute("""
            SELECT n.*,p.nav,p.image,p.source_page,p.draft FROM nodes n
            LEFT JOIN pages p ON p.id=n.id WHERE n.removed IS NULL ORDER BY n.ord,n.rowid
        """).fetchall()
        categories = [{"id": n["id"], "name": n["name"], "parentId": n["parent"]}
                      for n in rows if n["kind"] == "category"]
        books = {n["id"]: {"id": n["id"], "name": n["name"], "categoryId": n["parent"], "pages": []}
                 for n in rows if n["kind"] == "book"}
        for n in rows:
            if n["kind"] == "page":
                books[n["parent"]]["pages"].append({
                    "id": n["id"], "title": n["name"], "nav": n["nav"], "draft": bool(n["draft"]),
                    "image": n["image"], "sourcePage": n["source_page"],
                })
        topics = []
        routes = [dict(json.loads(r["data"]),id=r["id"]) for r in db.execute("SELECT id,data FROM topics ORDER BY id")]
        targets = {ln["pageId"] for t in routes for ln in t["items"]}
        active = {n["id"] for n in rows if n["kind"] == "page" and not n["draft"]}
        available = {(key, r["block"]): r["label"] for key in targets & active
                     for r in db.execute("SELECT block,label FROM documents WHERE page=?", (key,))}
        paths = {p['id']: book['name'] + ' / ' + p['nav']
                 for book in books.values() for p in book['pages']}
        for topic in routes:
            topic["items"] = [ln for ln in topic["items"] if (ln["pageId"], ln["blockId"]) in available]
            for ln in topic["items"]:
                # Imported routes have curated captions. New routes follow renames.
                if 'kind' not in ln:
                    pid, bid = ln['pageId'], ln['blockId']
                    ln['label'] = paths[pid] + ' · ' + available[pid, bid]
            topics.append(topic)
        return {"categories": categories, "books": list(books.values()), "topics": topics}


def _node(db, key, kind=None, deleted=False):
    row = db.execute("SELECT * FROM nodes WHERE id=?", (key,)).fetchone()
    if not row or (kind and row["kind"] != kind) or bool(row["removed"]) != deleted:
        raise ValueError("未找到此条目，可能已移动或删除，请刷新目录")
    return row


def _page(db, key, rev=None):
    node = _node(db, key, "page")
    row = db.execute("""
        SELECT payload FROM revisions r JOIN pages p ON r.page=p.id
        WHERE p.id=? AND r.rev=COALESCE(?,p.rev)
    """, (key, rev)).fetchone()
    if not row:
        raise ValueError("未找到该页的指定版本")
    record = json.loads(row["payload"])
    record["bookId"] = node["parent"]
    if rev is None and record.get("links"):
        # Imported references live inside immutable revisions. Do not offer
        # navigation to a page permanently removed from this library.
        record["links"] = [link for link in record["links"]
                           if db.execute("SELECT 1 FROM pages WHERE id=?", (link["pageId"],)).fetchone()]
    return record


def page(id: str) -> dict:
    with _connection() as db:
        return _page(db, id)


def references_file(name: str) -> bool:
    """Files held solely for a recovery point are not live notebook content."""
    link = "/api/files/" + name
    with _connection() as db:
        if db.execute("SELECT 1 FROM pages WHERE image=? LIMIT 1", (link,)).fetchone():
            return True
        return db.execute("""SELECT 1 FROM pages p JOIN revisions r ON p.id=r.page AND p.rev=r.rev
                             WHERE json_extract(r.payload,'$.original')=? LIMIT 1""", (link,)).fetchone() is not None


def history(page_id: str) -> list[dict]:
    with _connection() as db:
        _node(db, page_id, "page")
        return [dict(r) for r in db.execute(
            "SELECT rev,actor,time FROM revisions WHERE page=? ORDER BY rev DESC", (page_id,))]


def revision(page_id: str, rev: int) -> dict:
    with _connection() as db:
        return _page(db, page_id, rev)


def baseline(page_id: str) -> dict | None:
    with _connection() as db:
        _node(db, page_id, "page")
        raw = db.execute("SELECT baseline FROM pages WHERE id=?", (page_id,)).fetchone()[0]
        return json.loads(raw) if raw else None


def set_baseline(page_id: str, candidate: dict | None):
    with _connection(True) as db:
        _node(db, page_id, "page")
        db.execute("UPDATE pages SET baseline=? WHERE id=?",
                   (_json(candidate) if candidate else None, page_id))


def _name(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise ValueError("名称不能为空或超过 512 字符")
    return value.strip()


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[-\w.:\u4e00-\u9fff]{1,180}", value):
        raise ValueError("页或段落编号无效")
    return value


def _valid_texts(xs):
    return isinstance(xs, list) and all(isinstance(t, str) for t in xs)


def _validate(doc):
    """Enforce shape and domain constraints before an immutable revision is committed."""
    doc["title"] = _name(doc["title"])
    doc["nav"] = _name(doc.get("nav") or doc["title"])
    if (not isinstance(doc["draft"], bool) or not isinstance(doc["personal"], str)
            or not isinstance(doc["origin"], str)):
        raise ValueError("页面状态或补记格式无效")
    if not isinstance(doc["links"], list) or not isinstance(doc["blocks"], list):
        raise ValueError("段落或关联格式无效")
    for link in doc["links"]:
        if not all(isinstance(link[field], str) for field in ("label", "pageId", "blockId")):
            raise ValueError("关联目标无效")
    if not _valid_texts(doc.get("warnings", [])):
        raise ValueError("待核对提示格式无效")
    seen = set()
    for block in doc["blocks"]:
        key = _id(block["id"])
        if key in seen:
            raise ValueError("同一页不能重复使用段落编号")
        seen.add(key)
        if not all(isinstance(block[k], str) for k in ("title", "body", "personal")):
            raise ValueError("标题、正文和补记须为文本")
        if block.get("transcript") is not None and not isinstance(block["transcript"], str):
            raise ValueError("识别稿格式无效")
        if not all(_valid_texts(block.get(k, [])) for k in ("tags", "warnings", "marks")) or "tags" not in block:
            raise ValueError("标签或待核对提示格式无效")
        if not isinstance(block["annotations"], list) or not isinstance(block["regions"], list):
            raise ValueError("批注或框选格式无效")
        for annotation in block["annotations"]:
            if (annotation["kind"] not in ("校正", "补充", "细化", "出处")
                    or not isinstance(annotation["text"], str) or not isinstance(annotation["refs"], list)):
                raise ValueError("批注类型或内容无效")
            for ref in annotation["refs"]:
                if not isinstance(ref["title"], str) or not isinstance(ref["url"], str):
                    raise ValueError("来源标题和地址必须是文本")
                if not ref["url"]:
                    continue  # An empty reference created in the editor may still be a draft.
                try:
                    url = urlsplit(ref["url"])
                except ValueError:
                    raise ValueError("资料来源须为有效的网页链接") from None
                if (url.scheme not in ("http", "https") or not url.hostname
                        or url.username is not None or url.password is not None):
                    raise ValueError("资料来源须为有效的网页链接")
        for region in block["regions"]:
            x, y, w, h = (region[k] for k in "xywh")
            if (not all(isinstance(v, (float, int)) and math.isfinite(v) for v in (x, y, w, h))
                    or min(x, y) < 0 or min(w, h) <= 0 or x+w > 1.000001 or y+h > 1.000001):
                raise ValueError("定位框超出原稿范围，请重新框选")


def _write(db, doc, actor):
    try:
        _validate(doc)
    except (KeyError, TypeError, AttributeError, OverflowError) as error:
        raise ValueError("页面数据不完整，未保存本次修改") from error
    payload = _json(doc)
    if len(payload) > 4_000_000:
        raise ValueError("单页内容过大，请拆分后再保存")
    db.execute("INSERT INTO revisions VALUES(?,?,?,?,?)",
               (doc["id"], doc["rev"], actor, _now(), payload))
    db.execute("UPDATE pages SET nav=?,draft=?,rev=? WHERE id=?",
               (doc["nav"], doc["draft"], doc["rev"], doc["id"]))
    db.execute("UPDATE nodes SET name=? WHERE id=?", (doc["title"], doc["id"]))
    lib_search.refresh(db, doc)


def save(page: dict, actor="user", *, baseline: dict | None = None) -> dict:
    """Atomically update a page and, only when accepting AI changes, its comparison base."""
    with _connection(True) as db:
        current = _page(db, _id(page.get("id")))
        if current["rev"] != page.get("rev"):
            raise Conflict("该页已在其他窗口更新。已保留当前输入，请核对最新版后再合并")
        doc = dict(current)
        for key in ("title", "nav", "personal", "blocks", "links", "warnings", "draft", "origin"):
            if key in page:
                doc[key] = page[key]
        if actor == "user" and isinstance(doc["blocks"], list):
            prior = {b["id"]: b for b in current["blocks"]}
            doc["blocks"] = list(doc["blocks"])
            for i, block in enumerate(doc["blocks"]):
                if not isinstance(block, dict):
                    raise ValueError("段落格式无效")
                before = prior.get(_id(block.get("id")))
                if before != block:
                    doc["blocks"][i] = {**block, "edited": True}
        doc["rev"] += 1
        _write(db, doc, actor)
        if baseline is not None:
            if not isinstance(baseline, dict) or not isinstance(baseline.get("blocks"), list):
                raise ValueError("解析基线格式无效，未采用本次结果")
            db.execute("UPDATE pages SET baseline=? WHERE id=?", (_json(baseline), doc["id"]))
        return doc


def _create(db, book, p, actor):
    doc = {"links": [], "personal": "", "origin": "手动录入", "draft": True, "blocks": [],
           "sourcePage": 1, **p, "bookId": book, "rev": 1}
    key = _id(doc.get("id") or uuid4().hex)
    doc["id"] = key
    doc.setdefault("title", "未题页")
    image = doc.get("image", "")
    if not isinstance(image, str) or image and not re.fullmatch(r"/api/files/[-\w.]+", image):
        raise ValueError("原稿文件地址无效")
    doc["image"] = image
    _insert_node(db, key, "page", book, doc["title"])
    db.execute("INSERT INTO pages(id,nav,image,source_page,draft) VALUES(?,?,?,?,?)",
               (key, "", image, doc["sourcePage"], doc["draft"]))
    _write(db, doc, actor)
    return key


def create_pages(book_id: str, pages: list[dict]) -> list[str]:
    with _connection(True) as db:
        _node(db, book_id, "book")
        return [_create(db, book_id, item, "上传原稿") for item in pages]


def create_book_with_pages(name: str, category_id: str, pages: list[dict]) -> tuple[str, list[str]]:
    """No empty notebooks or partial batches if even one upload cannot be stored."""
    if not pages:
        raise ValueError("请选择要导入的原稿")
    book = uuid4().hex
    with _connection(True) as db:
        _insert_node(db, book, "book", category_id or "", name)
        return book, [_create(db, book, item, "上传原稿") for item in pages]


def publish(ids: list[str]) -> None:
    """Publish the latest local drafts atomically, never substitute model candidates."""
    if not isinstance(ids, list) or not ids:
        raise ValueError("请选择需要确认入库的页面")
    with _connection(True) as db:
        for key in dict.fromkeys(_id(value) for value in ids):
            doc = _page(db, key)
            if doc["draft"]:
                _write(db, {**doc, "draft": False, "rev": doc["rev"] + 1}, "确认入库")


def search(q: str, scope: str = "") -> list[dict]:
    with _connection() as db:
        return lib_search.find(db, q, scope or "")


def _tail(db, parent, kind):
    return db.execute("SELECT COALESCE(MAX(ord),0)+1 FROM nodes WHERE parent=? AND kind=?",
                      (parent, kind)).fetchone()[0]


def _check_parent(db, kind, parent, key, name):
    if parent or kind == "page":
        _node(db, parent, "book" if kind == "page" else "category")
    if kind == "category":
        cycle = db.execute(_SUBTREE + "SELECT 1 FROM subtree WHERE id=?", (key, parent)).fetchone()
        if cycle:
            raise ValueError("不能移入自身或其子分类")
        duplicate = db.execute("""
            SELECT 1 FROM nodes WHERE parent=? AND kind='category' AND name=? COLLATE NOCASE
            AND id<>? AND removed IS NULL
        """, (parent, name, key)).fetchone()
        if duplicate:
            raise ValueError("此层级已有同名分类，请先重命名")


def _insert_node(db, key, kind, parent, name):
    title = _name(name)
    _check_parent(db, kind, parent, key, title)
    db.execute("INSERT INTO nodes(id,kind,parent,name,ord) VALUES(?,?,?,?,?)",
               (key, kind, parent, title, _tail(db, parent, kind)))


def _move(db, row, parent):
    kind = row["kind"]
    _check_parent(db, kind, parent, row["id"], row["name"])
    db.execute("UPDATE nodes SET parent=?,ord=? WHERE id=?", (parent, _tail(db, parent, kind), row["id"]))


def _delete(db, row, keep_children):
    key = row["id"]
    if keep_children and row["kind"] == "category":
        children = db.execute("SELECT * FROM nodes WHERE parent=? AND removed IS NULL ORDER BY ord",
                              (key,)).fetchall()
        for child in children:
            _move(db, child, row["parent"])
    # Previous independent deletions are deliberately left in their own group.
    db.execute(_SUBTREE + "UPDATE nodes SET removed=?,removed_at=? WHERE id IN subtree", (key, key, _now()))


def _restore(db, row, target):
    key = row["id"]
    if row["removed"] != key:
        raise ValueError("请先恢复所属的上级条目")
    parent = row["parent"] if target is None else target
    if parent and not db.execute("SELECT 1 FROM nodes WHERE id=? AND removed IS NULL", (parent,)).fetchone():
        if row["kind"] == "page":
            raise ValueError("请先恢复本页所属的手记")
        parent = ""
    _check_parent(db, row["kind"], parent, key, row["name"])
    if parent != row["parent"]:
        _move(db, row, parent)
    db.execute("UPDATE nodes SET removed=NULL,removed_at=NULL WHERE removed=?", (key,))


def _reorder(db, row, direction):
    siblings = db.execute("""
        SELECT id,ord FROM nodes WHERE kind=? AND parent=? AND removed IS NULL ORDER BY ord
    """, (row["kind"], row["parent"])).fetchall()
    i = next(idx for idx, sibling in enumerate(siblings) if sibling["id"] == row["id"])
    j = i + (-1 if direction == "up" else 1)
    if 0 <= j < len(siblings):
        other = siblings[j]
        db.executemany("UPDATE nodes SET ord=? WHERE id=?",
                       [(other["ord"], row["id"]), (row["ord"], other["id"])])


def manage(cmd: dict) -> str:
    kind, action = cmd.get("kind"), cmd.get("action")
    if kind not in ("book", "category", "page"):
        raise ValueError("未知的知识库条目类型")
    parent = cmd.get("parentId") or ""
    with _connection(True) as db:
        if action == "add":
            key = uuid4().hex
            name = _name(cmd.get("name"))
            if kind == "page":
                return _create(db, parent, {"id": key, "title": name, "draft": False}, "新建页面")
            _insert_node(db, key, kind, parent, name)
            return key
        key = _id(cmd.get("id"))
        row = _node(db, key, kind, deleted=action == "restore")
        if action == "restore":
            _restore(db, row, cmd.get("parentId"))
        elif action == "delete":
            _delete(db, row, cmd.get("keepChildren") is True)
        elif action == "move":
            _move(db, row, parent)
        elif action in ("up", "down"):
            _reorder(db, row, action)
        elif action == "rename":
            name = _name(cmd.get("name"))
            if kind == "page":
                prev = _page(db, key)
                _write(db, {**prev, "title": name, "nav": name, "rev": prev["rev"] + 1}, "重命名")
            else:
                _check_parent(db, kind, row["parent"], key, name)
                db.execute("UPDATE nodes SET name=? WHERE id=?", (name, key))
        else:
            raise ValueError("未知的知识库操作")
        return key


def trash() -> list[dict]:
    with _connection() as db:
        return [dict(row) for row in db.execute("""
            SELECT n.id,n.kind,n.name,n.removed_at AS removedAt,parent.name AS parentName,
                   count(CASE WHEN child.kind='page' THEN 1 END) AS pages
            FROM nodes n LEFT JOIN nodes parent ON parent.id=n.parent
            JOIN nodes child ON child.removed=n.id
            WHERE n.removed=n.id GROUP BY n.id ORDER BY n.removed_at DESC
        """)]
