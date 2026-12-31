"""Permanent deletion from the current library. API callers hold the library gate."""
import hashlib
import json
from pathlib import Path
import sqlite3

from . import backups, library, media


def _selection(db, body):
    ids = body.get("ids")
    everything = body.get("all")
    if (type(everything) is not bool or not isinstance(ids, list) or not ids
            or not all(isinstance(key, str) and key for key in ids)
            or len(set(ids)) != len(ids) or (not everything and len(ids) != 1)):
        raise ValueError("请明确选择要永久删除的回收站条目")
    roots = {r[0] for r in db.execute("SELECT id FROM nodes WHERE removed=id")}
    if not set(ids) <= roots or everything and set(ids) != roots:
        raise library.Conflict("回收站内容已变化，请刷新后重新确认")

    # An earlier deletion under the same parent is an independent group.
    db.execute("CREATE TEMP TABLE picked(id TEXT PRIMARY KEY)")
    db.executemany("INSERT INTO picked VALUES(?)", [(key,) for key in ids])
    db.execute("CREATE TEMP TABLE removing(id TEXT PRIMARY KEY)")
    db.execute("INSERT INTO removing SELECT id FROM nodes WHERE removed IN (SELECT id FROM picked)")
    orphan = db.execute("""SELECT name FROM nodes WHERE parent IN (SELECT id FROM removing)
                           AND id NOT IN (SELECT id FROM removing) LIMIT 1""").fetchone()
    if orphan:
        raise ValueError(f"「{orphan[0]}」曾单独移入回收站。请先处理该子项，或恢复上级后重新整理。")
    return db.execute("""SELECT id,kind,name,removed,removed_at FROM nodes
                         WHERE id IN (SELECT id FROM removing) ORDER BY id""").fetchall()


def _assets(db, data):
    """Only consider content-addressed files belonging to the selected revisions."""
    candidates, protected = set(), set()
    for removing, path in db.execute(
        "SELECT id IN (SELECT id FROM removing),image FROM pages UNION ALL "
        "SELECT page IN (SELECT id FROM removing),json_extract(payload,'$.image') FROM revisions UNION ALL "
        "SELECT page IN (SELECT id FROM removing),json_extract(payload,'$.original') FROM revisions"
    ):
        if isinstance(path, str) and path.startswith("/api/files/"):
            name = path.removeprefix("/api/files/")
            if media._ASSET.fullmatch(name):
                (candidates if removing else protected).add(name)
    # A local recovery point shares files with the live library. Never make a
    # recovery point unusable, even if its manifest cannot be read.
    if candidates:
        try:
            for folder in (data / "snapshots").glob("*"):
                if not folder.is_dir():
                    continue
                assets = json.loads((folder / "manifest.json").read_text("utf8"))["assets"]
                if not isinstance(assets, list) or not all(isinstance(p,str) for p in assets):
                    raise ValueError
                protected.update(p.replace("\\","/").rsplit("/",1)[-1] for p in assets)
        except (KeyError, TypeError, ValueError, OSError):
            protected.update(candidates)
    safe = sorted(candidates - protected)
    if safe:
        backups._regular(data / "files")
        for name in safe:
            backups._regular(media.asset(data, name))
    return safe, len(candidates & protected)


def _plan(db, data, body):
    rows = _selection(db, body)
    def count(table, column):
        return db.execute(f"SELECT count(*) FROM {table} WHERE {column} IN (SELECT id FROM removing)").fetchone()[0]
    if db.execute("""SELECT 1 FROM queue.jobs WHERE pageId IN (SELECT id FROM removing)
                     AND status='running' LIMIT 1""").fetchone():
        raise ValueError("所选手记仍在解析。请等待完成或在「任务」中取消后再删除。")
    files, kept = _assets(db, data)
    summary = dict(categories=sum(r[1]=="category" for r in rows),
                   books=sum(r[1]=="book" for r in rows), pages=count("pages","id"),
                   revisions=count("revisions","page"), cards=count("study_cards","page"),
                   jobs=count("queue.jobs","pageId"), files=len(files), retained=kept)
    # Bind the confirmation to the exact set and deletion times shown previously.
    key = library._json([body["all"], rows, files, summary])
    summary["token"] = hashlib.sha256(key.encode("utf8")).hexdigest()
    return summary, files


def preview(data, body):
    try:
        with backups._connection(data) as db:
            return _plan(db, data, body)[0]
    except sqlite3.Error as exc:
        raise ValueError("无法核对删除范围，请稍后重试") from exc


def _delete(db):
    removed = {r[0] for r in db.execute("SELECT id FROM pages WHERE id IN (SELECT id FROM removing)")}
    if removed:
        for tid, raw in db.execute("SELECT id,data FROM topics").fetchall():
            route = json.loads(raw)
            items = [item for item in route["items"] if item["pageId"] not in removed]
            if len(items) != len(route["items"]):
                route["items"] = items
                db.execute("UPDATE topics SET data=? WHERE id=?", (library._json(route), tid))
        # Keep charge totals, not the reference to the deleted note.
        db.execute("UPDATE model.calls SET page_id='' WHERE page_id IN (SELECT id FROM removing)")
        db.execute("DELETE FROM queue.jobs WHERE pageId IN (SELECT id FROM removing)")
        db.execute("""DELETE FROM crosslinks WHERE src IN (SELECT id FROM removing)
                      OR dst IN (SELECT id FROM removing)""")
        db.execute("DELETE FROM study_cards WHERE page IN (SELECT id FROM removing)")
        db.execute("DELETE FROM documents WHERE page IN (SELECT id FROM removing)")
        if db.execute("""SELECT 1 FROM revisions WHERE page IN (SELECT id FROM removing)
                         AND actor='旧库导入' LIMIT 1""").fetchone():
            # The original import ZIP is an indivisible historical copy. Retain
            # it for old recovery points, but exclude it from future exports.
            db.execute("UPDATE imports SET name='legacy-retired' WHERE name='legacy'")
        db.execute("DELETE FROM revisions WHERE page IN (SELECT id FROM removing)")
        db.execute("DELETE FROM pages WHERE id IN (SELECT id FROM removing)")
    db.execute("DELETE FROM nodes WHERE id IN (SELECT id FROM removing)")


def purge(data: Path, body: dict):
    if body.get("confirmed") is not True or not body.get("token"):
        raise ValueError("请先查看删除范围并确认永久删除")
    try:
        with backups._connection(data, write=True) as db:
            summary, files = _plan(db, data, body)
            if summary["token"] != body["token"]:
                raise library.Conflict("所选内容已变化，请重新确认删除范围")
            _delete(db)
    except sqlite3.Error as exc:
        raise ValueError("永久删除未完成，请刷新回收站后重试") from exc
    # Remove files only after the transaction commits. All new file attachments
    # and snapshots share the same gate with this operation.
    missed = 0
    for name in files:
        try:
            media.asset(data, name).unlink(missing_ok=True)
        except OSError:
            missed += 1
    return {**summary, "failedFiles":missed}
