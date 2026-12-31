"""An ephemeral projection of published pages and explicit, traceable connections."""
from __future__ import annotations

import json
import re
import unicodedata

from . import library


def _preview(value):
    return re.sub(r"\s+", " ", value.replace("**", "")).strip()[:240]


def snapshot() -> dict:
    """Read one consistent revision set. Do not materialize a graph in the library."""
    nodes, edges = [], []
    targets, tags = {}, {}
    references = []

    def add(kind, title, **details):
        index = len(nodes)
        nodes.append({"kind": kind, "title": title, **details})
        return index

    def edge(source, target, kind, **details):
        edges.append({"source": source, "target": target, "kind": kind, **details})

    with library._connection() as db:
        # Compute displayed page numbers before filtering drafts, so "第 03 页"
        # always agrees with the reader even if the previous upload is incomplete.
        rows = db.execute("""
            WITH directory AS (
                SELECT b.id AS book, b.name AS name, p.id AS pid, p.draft, p.rev,
                       ROW_NUMBER() OVER(PARTITION BY b.id ORDER BY n.ord,n.rowid) AS pos,
                       b.ord AS shelf, b.rowid AS seq
                FROM pages p JOIN nodes n ON p.id=n.id JOIN nodes b ON b.id=n.parent
                WHERE n.removed IS NULL AND b.removed IS NULL
            )
            SELECT d.*, r.payload FROM directory d
            JOIN revisions r ON r.page=d.pid AND r.rev=d.rev
            WHERE d.draft=0 ORDER BY d.shelf,d.seq,d.pos
        """)
        books = {}
        for row in rows:
            doc = json.loads(row["payload"])
            book, pid, pos = row["book"], row["pid"], row["pos"]
            if book not in books:
                books[book] = add("book", row["name"], bookId=book)
            p = targets[pid, ""] = add("page", doc["title"], pageId=pid, bookId=book,
                                       pageNo=pos, nav=doc["nav"])
            edge(books[book], p, "contains", order=pos)
            for index, b in enumerate(doc["blocks"], 1):
                child = targets[pid, b["id"]] = add(
                    "block", b["title"] or "未题段落", pageId=pid, blockId=b["id"],
                    bookId=book, pageNo=pos, blockNo=index, located=bool(b["regions"]),
                    excerpt=_preview(b["body"]),
                )
                edge(p, child, "contains", order=index)
                seen = set()
                for tag in b["tags"]:
                    label = tag.strip()
                    key = unicodedata.normalize("NFKC", label).casefold()
                    if not key or key in seen:
                        continue
                    seen.add(key)
                    if key not in tags:
                        tags[key] = add("tag", label)
                    edge(tags[key], child, "tag")
            for link in doc["links"]:
                # Never trust old labels; use current node names for both endpoints.
                references.append((p, link["pageId"], link["blockId"], link.get("kind")))

        for source, pid, bid, kind in references:
            dest = targets.get((pid, bid))
            if dest is not None and source != dest:
                if kind in ("接上页", "续下页"):
                    edge(source, dest, "continuation", note=kind)
                else:
                    edge(source, dest, "reference")

        for row in db.execute("SELECT id,data FROM topics ORDER BY id"):
            route = json.loads(row["data"])
            members = [targets[ln["pageId"], ln["blockId"]] for ln in route["items"]
                       if (ln["pageId"], ln["blockId"]) in targets]
            if members:
                topic = add("topic", route["name"], topicId=row["id"], excerpt=_preview(route["intro"]))
                for i, member in enumerate(members, 1):
                    edge(topic, member, "route", order=i)
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='crosslinks'").fetchone():
            for row in db.execute("SELECT * FROM crosslinks ORDER BY rowid"):
                src = targets.get((row["src"], row["src_block"]))
                dst = targets.get((row["dst"], row["dst_block"]))
                if src is not None and dst is not None:
                    edge(src, dst, "manual", note=row["note"])
    return {"nodes": nodes, "edges": edges}


def register(app, gate):
    @app.get("/api/graph")
    def graph():
        with gate:
            return snapshot()
