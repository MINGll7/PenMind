"""Derived, rebuildable block search. User input is always a literal substring."""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata


SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY, page TEXT NOT NULL REFERENCES pages(id),
    block TEXT NOT NULL, label TEXT NOT NULL, fields TEXT NOT NULL, folded TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS page_docs ON documents(page);
CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
    folded, content='documents', content_rowid='id', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS index_insert AFTER INSERT ON documents BEGIN
    INSERT INTO search_index(rowid,folded) VALUES(new.id,new.folded);
END;
CREATE TRIGGER IF NOT EXISTS index_delete AFTER DELETE ON documents BEGIN
    INSERT INTO search_index(search_index,rowid,folded) VALUES('delete',old.id,old.folded);
END;
"""


def _fold(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _strip(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("**", "").replace(chr(96), "")).strip()


def refresh(db: sqlite3.Connection, page: dict):
    """Replace the affected page's index inside the same transaction as its revision."""
    pid = page["id"]
    db.execute("DELETE FROM documents WHERE page=?", (pid,))
    rows = []

    def document(block_id, label, fields):
        clean = [(key, _strip(value)) for key, value in fields if value]
        folded = "\x1f".join(_fold(text) for key, text in clean)
        rows.append((pid, block_id, label, json.dumps(clean, ensure_ascii=False), folded))

    for block in page["blocks"]:
        fields = [("标题", block["title"]), ("正文", block["body"]),
                  ("识别稿", block.get("transcript")), ("我的补记", block["personal"])]
        fields.extend(("标签", tag) for tag in block["tags"])
        for a in block["annotations"]:
            fields.append(("批注", a["text"]))
            fields.extend(("来源", ref["title"]) for ref in a["refs"])
        document(block["id"], block["title"] or "未题段落", fields)

    document("", page["title"], [("我的补记", page["personal"]), ("页标题", page["title"]),
                                  ("页标题", page["nav"])])
    db.executemany("INSERT INTO documents(page,block,label,fields,folded) VALUES(?,?,?,?,?)", rows)


def _snippet(text: str, needle: str) -> str:
    # Build a display offset map only for a matching field. NFKC can expand one
    # original character to several indexed characters (e.g. enclosed numbers).
    start = _fold(text).find(needle)
    if start < 0:
        return text[:78]
    before, after = 0, len(text)
    offset = 0
    for i, char in enumerate(text):
        offset += len(_fold(char))
        if offset <= start:
            before = i + 1
        if offset >= start + len(needle):
            after = i + 1
            break
    left, right = max(0, before - 20), min(len(text), after + 45)
    return ("…" if left else "") + text[left:right] + ("…" if right < len(text) else "")


def find(db: sqlite3.Connection, query: str, scope: str) -> list[dict]:
    needle = _fold(query)
    if not needle:
        return []
    if len(needle) > 256 or any(ord(ch) < 32 for ch in needle):
        raise ValueError("搜索词过长或含有无效字符")
    draft = int(scope == "draft")
    root = "" if scope in ("draft", "all") else scope
    ordered = db.execute("""
        WITH RECURSIVE scope(id) AS (
            SELECT ? UNION ALL
            SELECT n.id FROM nodes n JOIN scope s ON n.parent=s.id WHERE n.removed IS NULL
        )
        SELECT n.id,b.id AS book,b.name AS book_name,b.parent AS category,c.name AS category_name
        FROM pages p JOIN nodes n ON n.id=p.id
        JOIN scope s ON s.id=n.id
        JOIN nodes b ON b.id=n.parent LEFT JOIN nodes c ON c.id=b.parent
        WHERE n.removed IS NULL AND p.draft=?
        ORDER BY b.rowid,n.ord
    """, (root, draft)).fetchall()
    positions = {p["id"]: idx for idx, p in enumerate(ordered)}
    if not positions:
        return []
    if len(needle) >= 3:
        rows = db.execute("""SELECT d.* FROM search_index f JOIN documents d ON d.id=f.rowid
                             WHERE search_index MATCH ?""", ('"' + needle.replace('"', '""') + '"',))
    else:
        rows = db.execute("SELECT * FROM documents WHERE instr(folded,?)", (needle,))
    priorities = ["标题", "正文", "识别稿", "我的补记", "标签", "批注", "来源", "页标题", "手记", "分类"]
    hits = []
    matched_pages = set()

    def add(pid, bid, label, field, snippet, order):
        record = {"pageId": pid, "blockId": bid, "label": label, "field": field, "snippet": snippet}
        hits.append((priorities.index(field), positions[pid], order, record))

    for row in rows:
        pid, bid = row["page"], row["block"]
        if pid not in positions:
            continue
        fields = json.loads(row["fields"])
        for key, text in fields:
            if needle not in _fold(text):
                continue
            if key == "标题":
                text = next((v for k, v in fields if k == "正文"), text)
            add(pid, bid, row["label"], key, _snippet(text, needle), row["id"])
            if bid:
                matched_pages.add(pid)
            break

    # A direct title hit should still find a page when its body does not mention
    # the term. Avoid reporting a redundant third hit for KV Cache on page 3.
    seen = set()
    for page in ordered:
        for kind, field in (("book", "手记"), ("category", "分类")):
            name = page[kind + "_name"]
            if not name or page[kind] in seen or needle not in _fold(name):
                continue
            seen.add(page[kind])
            add(page["id"], "", name, field, page["book_name"], 0)
    hits.sort(key=lambda item: item[:3])
    return [record for _, _, _, record in hits
            if record["field"] != "页标题" or record["pageId"] not in matched_pages]
