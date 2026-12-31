"""Portable PenMind archive. The caller holds the app gate during either operation.

Only typed data rows cross the trust boundary, never executable SQL or an uploaded
SQLite file. The optional out-of-band digest authenticates the entire received
archive against a trusted copy. A manifest alone cannot establish provenance.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import shutil
import sqlite3
import stat
import uuid
import zipfile
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO

from . import ai_store, lib_search, library, snapshots

MAX_BYTES = 8 * 1024**3
_MAX_ITEMS = 50000
_MAX_LINE = 32 * 1024**2
_MANIFEST = "manifest.json"
_VERSION = 2
_FILE = re.compile(r"files/[a-f0-9]{64}\.(?:jpg|png|pdf)")
_ARCHIVE = re.compile(r"archive/[a-f0-9]{64}\.zip")
# All names and SQL identifiers come from this code, not from the upload.
# Table order controls both foreign-key insertion and reverse-order deletion.
_TABLES = {
    "main.nodes": "id kind parent name ord removed removed_at",
    "main.pages": "id nav image source_page draft rev baseline",
    "main.revisions": "page rev actor time payload",
    "main.topics": "id data",
    "main.imports": "name digest time",
    "main.crosslinks": "id src src_block dst dst_block note",
    "main.study_cards": "id page block data",
    "queue.jobs": "id batch pageId title status message created box fingerprint revision candidate endpoint model web",
    "model.profile": "id config",
    "model.prompts": "id time prompt",
    "model.calls": "id time page_id model provider fingerprint rates input output cached searches cost status",
}
_ROWS = {table: "data/" + table + ".jsonl" for table in _TABLES}


def _check(ok: bool, reason="备份内容不完整或格式错误，未恢复。"):
    if not ok:
        raise ValueError(reason)


def _json(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _regular(path: Path):
    _check(not path.is_symlink() and not path.is_junction(), "备份目录不能使用符号链接或联接。")


@contextmanager
def _connection(data: Path, write=False):
    for filename in ("library.db", "jobs.db", "model.db"):
        _regular(data / filename)
        _check((data / filename).is_file(), "本机数据库未初始化，无法备份或恢复。")
    with closing(sqlite3.connect(data / "library.db", timeout=10)) as db, db:
        db.execute("ATTACH DATABASE ? AS queue", (str(data / "jobs.db"),))
        db.execute("ATTACH DATABASE ? AS model", (str(data / "model.db"),))
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        for table, columns in _TABLES.items():
            schema, name = table.split(".")
            fields = [row[1] for row in db.execute(f"PRAGMA {schema}.table_info({name})")]
            _check(fields == columns.split(), "本机数据结构与此备份版本不兼容，请先完成升级。")
        yield db


def _profile(raw: str, restoring: bool) -> str:
    parsed = json.loads(raw)
    if restoring:
        _check(set(parsed) == set(ai_store._Profile.model_fields), "备份中出现未授权的模型配置字段。")
    try:
        config = ai_store._Profile.model_validate(parsed).model_dump()
        config["endpoint"] = ai_store._endpoint(config["endpoint"], config["provider"])
    except ValueError:
        raise ValueError("备份中的模型配置无效。") from None
    if restoring:
        config["credential"] = None
    return _json(config).decode()


def _refs(table: str, row: dict, assets: set[str]):
    if table == "main.imports" and row["name"] == "legacy":
        name = "archive/" + row["digest"] + ".zip"
        _check(_ARCHIVE.fullmatch(name))
        assets.add(name)
    elif table == "main.revisions":
        doc = json.loads(row["payload"])
        _check(doc["id"] == row["page"] and doc["rev"] == row["rev"])
        library._validate(doc)
        for key in ("image", "original"):
            link = doc.get(key)
            if link:
                _check(link.startswith("/api/") and _FILE.fullmatch(link[5:]),
                       "备份含有无效的原稿路径。")
                assets.add(link[5:])


def _entry(archive, manifest, name: str, chunks):
    checksum, count = hashlib.sha256(), 0
    with archive.open(name, "w", force_zip64=True) as dest:
        for chunk in chunks:
            checksum.update(chunk)
            count += len(chunk)
            dest.write(chunk)
    digest = checksum.hexdigest()
    if _FILE.fullmatch(name):
        _check(digest == Path(name).stem, "原始文件与内容摘要不一致，请检查本机文件。")
    manifest[name] = {"sha256": digest, "size": count}


def _dump(db: sqlite3.Connection, table: str, assets: set[str]):
    columns = _TABLES[table].split()
    for values in db.execute(f"SELECT {','.join(columns)} FROM {table} ORDER BY rowid"):
        row = dict(zip(columns, values, strict=True))
        if table == "model.profile":
            row["config"] = _profile(row["config"], False)
        elif table == "queue.jobs":
            row["fingerprint"] = ""  # a previous approval is never portable
        _refs(table, row, assets)
        line = _json(row) + b"\n"
        _check(len(line) <= _MAX_LINE, "有单条内容超出备份格式上限。")
        yield line


def create(data: Path) -> Path:
    """Return a private temporary ZIP. The HTTP caller unlinks it after delivery."""
    data = Path(data)
    temp = data / (".export-" + uuid.uuid4().hex + ".part")
    files, assets = {}, set()
    try:
        with zipfile.ZipFile(temp, "x", compression=zipfile.ZIP_STORED) as archive:
            with _connection(data) as db:
                for table, name in _ROWS.items():
                    _entry(archive, files, name, _dump(db, table, assets))
            _check(len(files) + len(assets) + 1 <= _MAX_ITEMS, "文件数超过单份备份允许的数量。")
            for name in sorted(assets):
                path = data / name
                _regular(path.parent)
                _regular(path)
                _check(path.is_file(), "本机缺少原稿或旧库快照，请先核对本机数据。")
                with path.open("rb") as source:
                    _entry(archive, files, name, iter(lambda: source.read(1024**2), b""))
            archive.writestr(_MANIFEST, _json({
                "app": "PenMind", "version": _VERSION, "time": datetime.now(timezone.utc).isoformat(),
                "tables": _TABLES, "files": files,
            }))
        _check(temp.stat().st_size <= MAX_BYTES, "备份超过 8 GiB，请分库处理。")
        output = temp.with_name(f"{temp.stem}-{snapshots.digest(temp)}.zip")
        temp.rename(output)
        return output
    except sqlite3.Error:
        raise ValueError("本机数据库读取失败，请检查磁盘空间和数据库状态。") from None
    finally:
        temp.unlink(missing_ok=True)


def _unpack(upload: BinaryIO, staging: Path, expected_digest: str | None):
    length = upload.seek(0, os.SEEK_END)
    _check(0 < length <= MAX_BYTES, "请选择小于 8 GiB 的笔记性备份。")
    upload.seek(0)
    if expected_digest:
        expected = expected_digest.strip().lower()
        _check(re.fullmatch("[a-f0-9]{64}", expected)
               and hmac.compare_digest(hashlib.file_digest(upload, "sha256").hexdigest(), expected),
               "备份整体 SHA-256 与提供的摘要不一致，已停止恢复。")
        upload.seek(0)
    with zipfile.ZipFile(upload) as archive:
        items = archive.infolist()
        names = {item.filename for item in items}
        _check(len(names) == len(items) <= _MAX_ITEMS and _MANIFEST in names,
               "缺少清单或备份存在重复条目。")
        total = 0
        for item in items:
            name = item.filename
            _check(name == item.orig_filename and (name == _MANIFEST or name in _ROWS.values()
                                                    or _FILE.fullmatch(name) or _ARCHIVE.fullmatch(name)),
                   "备份包含不允许的文件或路径。")
            _check(stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
                   and not item.flag_bits & 1 and item.compress_type == zipfile.ZIP_STORED,
                   "备份存在非常规文件或不兼容的压缩格式。")
            total += item.file_size
        _check(total <= MAX_BYTES and archive.getinfo(_MANIFEST).file_size <= 16 * 1024**2,
               "展开后的备份超过容量限制。")
        _check(shutil.disk_usage(staging).free >= total + 64 * 1024**2, "磁盘空间不足，无法预检备份。")
        manifest = json.loads(archive.read(_MANIFEST))
        prior = manifest["version"] == 1
        expected_tables = {k:v for k,v in _TABLES.items() if not (prior and k == "main.study_cards")}
        _check(manifest["app"] == "PenMind" and (prior or manifest["version"] == _VERSION)
               and manifest["tables"] == expected_tables, "备份格式与当前版本不兼容。")
        records = manifest["files"]
        _check(set(records) == names - {_MANIFEST}
               and set(_ROWS.values()) & set(records) == {_ROWS[k] for k in expected_tables},
               "备份内容与清单不一致。")
        for name, metadata in records.items():
            dest = staging / name
            dest.parent.mkdir(exist_ok=True)
            sha = hashlib.sha256()
            with archive.open(name) as src, dest.open("xb") as out:
                while chunk := src.read(1024**2):
                    out.write(chunk)
                    sha.update(chunk)
            _check(dest.stat().st_size == metadata["size"] and sha.hexdigest() == metadata["sha256"]
                   and (not _FILE.fullmatch(name) or dest.stem == sha.hexdigest()),
                   "备份校验失败，有文件缺失、损坏或被改动。")
        if prior:
            # The original format predates review cards.
            (staging / _ROWS["main.study_cards"]).touch(exist_ok=False)
        return set(records) - set(_ROWS.values())


def _candidate(value: str, *, partial=False):
    if value is not None:
        content = json.loads(value)
        if partial:
            # ReaderDiff records only fields the user has accepted. Validate with
            # defaults in memory, never fill the missing comparison bases on disk.
            default = dict(title="", body="", tags=[], annotations=[], personal="", regions=[])
            content = {**content,
                       "title": content.get("title") or "未采纳标题",
                       "blocks": [{**default, **b} for b in content["blocks"]]}
        library._validate({**content, "links": [], "personal": "", "origin": "ai", "draft": True})


def _validate_row(table: str, row: dict):
    _check(set(row) == set(_TABLES[table].split()))
    _check(all(v is None or type(v) in (int, str) or type(v) is float and math.isfinite(v)
               for v in row.values()))
    if table == "main.nodes":
        library._id(row["id"])
        library._name(row["name"])
        _check(row["kind"] in ("book", "category", "page") and type(row["ord"]) is int)
    elif table == "main.pages":
        _candidate(row["baseline"], partial=True)
        _check(row["draft"] in (0, 1) and type(row["rev"]) is int and row["rev"] > 0)
    elif table == "main.study_cards":
        from . import study
        for key in ("id", "page", "block"):
            library._id(row[key])
        study.validate(json.loads(row["data"]))
    elif table == "main.topics":
        topic = json.loads(row["data"])
        library._name(topic["name"])
        _check(isinstance(topic["items"], list) and isinstance(topic["intro"], str))
        for item in topic["items"]:
            _check(all(isinstance(item[k], str) for k in ("label", "pageId", "blockId")))
    elif table == "model.profile":
        _check(row["id"] == 1)
        row["config"] = _profile(row["config"], True)
    elif table == "queue.jobs":
        box = json.loads(row["box"])
        if box is not None:
            x, y, w, h = (box[k] for k in "xywh")
            _check(0 <= x < x + w <= 1.000001 and 0 <= y < y + h <= 1.000001)
        _candidate(row["candidate"])
        row["fingerprint"] = ""
        if row["status"] in ("running", "queued", "paused"):
            row.update(status="paused", message="备份恢复后已暂停，请取消后重新确认发送。")
        _check(row["status"] in ("unknown", "failed", "paused", "cancelled", "review",
                                 "done", "retried", "rejected"))


def _import_rows(db, staging: Path, assets: set[str]):
    """Rehydrate only parameterized values, with the current app's own schema."""
    required = set()
    db.execute("DELETE FROM documents")
    for table in reversed(_TABLES):
        db.execute(f"DELETE FROM {table}")
    for table, name in _ROWS.items():
        columns = _TABLES[table].split()
        params = ",".join("?" for _ in columns)
        statement = f"INSERT INTO {table}({','.join(columns)}) VALUES({params})"
        with (staging / name).open("rb") as src:
            while line := src.readline(_MAX_LINE + 1):
                _check(len(line) <= _MAX_LINE)
                row = json.loads(line)
                _validate_row(table, row)
                _refs(table, row, required)
                db.execute(statement, tuple(row[k] for k in columns))
    _check(assets == required, "备份附件与手记记录不匹配。")
    _check(db.execute("SELECT count(*) FROM model.profile").fetchone()[0] == 1)
    _check(not db.execute("PRAGMA foreign_key_check").fetchone())
    # UNION deduplicates cycles. An unattached cycle cannot be reached from root.
    _check(not db.execute("""
        WITH RECURSIVE reachable(id) AS (
          SELECT id FROM nodes WHERE parent='' AND kind IN ('category','book')
          UNION SELECT n.id FROM nodes n JOIN nodes p ON p.id=n.parent
          JOIN reachable r ON p.id=r.id
          WHERE ((p.kind='category' AND n.kind IN ('category','book'))
             OR (p.kind='book' AND n.kind='page')) AND (p.removed IS NULL OR n.removed IS NOT NULL)
        ) SELECT 1 FROM nodes WHERE id NOT IN reachable LIMIT 1
    """).fetchone(), "备份中的分类或手记层级异常。")
    _check(not db.execute("""SELECT 1 FROM nodes n LEFT JOIN pages p ON p.id=n.id
                            WHERE (n.kind='page') != (p.id IS NOT NULL) LIMIT 1""").fetchone())
    for source in ("src", "dst"):
        _check(not db.execute(f"SELECT 1 FROM crosslinks WHERE {source} NOT IN (SELECT id FROM pages)").fetchone())
    for rev, image, draft, raw in db.execute("""
        SELECT p.rev,p.image,p.draft,r.payload FROM pages p
        LEFT JOIN revisions r ON p.id=r.page AND p.rev=r.rev
    """):
        _check(raw is not None)
        page = json.loads(raw)
        _check(page["rev"] == rev and page["image"] == image and page["draft"] == draft)
        lib_search.refresh(db, page)
    for schema in ("main", "queue", "model"):
        _check(db.execute(f"PRAGMA {schema}.quick_check").fetchone()[0] == "ok")


def _install_assets(data: Path, staging: Path, assets: set[str], added: list[Path],
                    previous_archives: dict[Path, Path]):
    # Existing immutable blobs stay available to older local recovery points.
    for name in sorted(assets):
        target, source = data / name, staging / name
        _regular(target.parent)
        target.parent.mkdir(exist_ok=True)
        _regular(target)
        if target.exists():
            if snapshots.digest(target) == snapshots.digest(source):
                continue
            # The historical container uses the HTML digest, not the ZIP digest.
            # Independently imported copies can have different file timestamps.
            _check(_ARCHIVE.fullmatch(name), "本机存在同名但内容不同的附件，已停止恢复。")
            old = source.with_suffix(".previous")
            target.rename(old)
            previous_archives[old] = target
        source.rename(target)
        added.append(target)


def restore(data: Path, upload: BinaryIO, expected_digest: str | None = None) -> None:
    """Validate transport and archive, save rollback ZIP, then atomically commit rows."""
    data = Path(data)
    staging = data / (".restore-" + uuid.uuid4().hex)
    staging.mkdir()
    try:
        assets = _unpack(upload, staging, expected_digest)
        rollback = data / "rollback"
        _regular(rollback)
        rollback.mkdir(exist_ok=True)
        previous = create(data)
        name = datetime.now().strftime("PenMind-%Y%m%d-%H%M%S-") + previous.name.rsplit("-", 1)[1]
        previous.replace(rollback / name)
        added, previous_archives = [], {}
        try:
            with _connection(data, write=True) as db:
                _import_rows(db, staging, assets)
                _install_assets(data, staging, assets, added, previous_archives)
        except Exception:
            for old, target in previous_archives.items():
                old.replace(target)
            for target in added:
                if target not in previous_archives.values():
                    target.unlink(missing_ok=True)
            raise
    except (sqlite3.Error, zipfile.BadZipFile, KeyError, AttributeError, TypeError, RuntimeError,
            OverflowError, json.JSONDecodeError, UnicodeError, EOFError):
        raise ValueError("无法恢复，备份损坏或版本不兼容。本机知识库未替换。") from None
    finally:
        # Only a new, locally named workspace and validated member names are used.
        if staging.parent == data and re.fullmatch(r"\.restore-[a-f0-9]{32}", staging.name):
            shutil.rmtree(staging, ignore_errors=True)
