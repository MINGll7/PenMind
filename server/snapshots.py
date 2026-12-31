"""Local recovery points share immutable files. Callers serialize changes with the app gate."""
import hashlib
import json
import re
import sqlite3
import stat
import uuid
from contextlib import closing
from datetime import datetime

_SID = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}_[a-f0-9]{6}")
_ASSET = re.compile(r"files/[a-f0-9]{64}\.(?:jpg|png|pdf)")
_DATABASES = ("library.db", "jobs.db")
_MEMBERS = (*_DATABASES, "manifest.json")


def copy_db(source, target):
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA quick_check").fetchone()[0] != 'ok':
            raise ValueError("快照数据库校验失败")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def _check(path, *, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not directory and info.st_nlink != 1):
        raise ValueError("恢复点及附件必须是普通目录和文件，不能包含链接或联接。")
    return info.st_size


def _root(data, *, create=False):
    _check(data, directory=True)
    root = data / "snapshots"
    if create:
        root.mkdir(exist_ok=True)
    _check(root, directory=True)
    return root


def _folder(data, sid):
    if not isinstance(sid, str) or not _SID.fullmatch(sid):
        raise ValueError("请选择有效的恢复点。")
    try:
        datetime.strptime(sid[:19], "%Y-%m-%d_%H-%M-%S")
    except ValueError as exc:
        raise ValueError("恢复点编号中的时间无效。") from exc
    folder = _root(data) / sid
    _check(folder, directory=True)
    return folder


def _manifest(folder):
    if {item.name for item in folder.iterdir()} != set(_MEMBERS):
        raise ValueError("恢复点目录存在额外文件或缺失必要文件，请先检查。")
    size = sum(_check(folder / name) for name in _MEMBERS)
    try:
        record = json.loads((folder / "manifest.json").read_text("utf8"))
        if (not isinstance(record["label"], str) or not isinstance(record["assets"], list)
                or not isinstance(record["db"], dict) or set(record["db"]) != set(_DATABASES)
                or not all(re.fullmatch(r"[a-f0-9]{64}", value) for value in record["db"].values())):
            raise ValueError
        # Legacy manifests stored Windows and POSIX relative paths.
        assets = {item.replace("\\", "/") for item in record["assets"]}
        if any(not _ASSET.fullmatch(name) for name in assets):
            raise ValueError
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        raise ValueError("恢复点清单无效，请先检查。") from exc
    return record, assets, size


def _verified_assets(folder):
    record, assets, _ = _manifest(folder)
    if any(digest(folder / db) != record["db"][db] for db in _DATABASES):
        raise ValueError("恢复点数据库校验失败。")
    if not _references(folder / "library.db", frozen=True) <= assets:
        raise ValueError("恢复点清单缺少原稿引用。")
    return assets


def _references(path, *, frozen=False):
    """Include deleted pages, drafts and *all* revisions, including their source PDFs."""
    _check(path)
    # Only a closed backup can ignore the WAL. The working DB must include it.
    uri = path.absolute().as_uri() + "?mode=ro" + ("&immutable=1" if frozen else "")
    assets = set()
    with closing(sqlite3.connect(uri, uri=True)) as db:
        for (url,) in db.execute("""
            SELECT image FROM pages
            UNION ALL SELECT json_extract(payload,'$.image') FROM revisions
            UNION ALL SELECT json_extract(payload,'$.original') FROM revisions
        """):
            if url is None or url == "":
                continue
            if not isinstance(url, str) or not url.startswith("/api/") or not _ASSET.fullmatch(url[5:]):
                raise ValueError("知识库存在格式异常的原稿地址，请先检查。")
            assets.add(url[5:])
    return assets


def points(data):
    try:
        root = _root(data)
    except FileNotFoundError:
        return []
    result = []
    for folder in sorted(root.iterdir(), reverse=True):
        if not _SID.fullmatch(folder.name):
            continue
        try:
            _check(folder, directory=True)
            record, _, size = _manifest(folder)
        except (OSError, ValueError):
            continue  # Never offer incomplete or redirected directories for deletion.
        result.append({"id": folder.name, "time": folder.name[:10]+" "+folder.name[11:19].replace("-", ":"),
                       "label": record["label"], "bytes": size})
    return result


def create(data, label="手动创建"):
    name = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_")+uuid.uuid4().hex[:6]
    root = _root(data, create=True)
    folder = data / (".snapshot-" + uuid.uuid4().hex)
    folder.mkdir()
    try:
        files = {}
        for db in _DATABASES:
            _check(data / db)
            copy_db(data / db, folder / db)
            files[db] = digest(folder / db)
        assets = sorted(_references(folder / "library.db", frozen=True))
        if assets:
            _check(data / "files", directory=True)
            for path in assets:
                _check(data / path)
        record = {"db": files, "assets": assets, "label": label}
        (folder / "manifest.json").write_text(json.dumps(record), "utf8")
        folder.rename(root / name)
    except Exception:
        for member in _MEMBERS:
            (folder / member).unlink(missing_ok=True)
        folder.rmdir()
        raise
    return name


def _unreferenced(data, selected, assets):
    candidates = assets - _references(data / "library.db")
    for other in selected.parent.iterdir():
        if not candidates:
            break
        if other == selected or not _SID.fullmatch(other.name):
            continue
        _check(other, directory=True)
        _, kept, _ = _manifest(other)
        candidates.difference_update(kept)
        # A damaged manifest may omit a file still referenced by the SQLite copy.
        if candidates:
            candidates.difference_update(_references(other / "library.db", frozen=True))
    paths = []
    if candidates:
        _check(data / "files", directory=True)
    for name in sorted(candidates):
        path = data / name
        try:
            _check(path)
        except FileNotFoundError:
            continue
        if digest(path) != path.stem:
            raise ValueError("附件内容和文件名不一致，已停止删除。")
        paths.append(path)
    return paths


def remove(data, sid):
    """Remove one vetted point, then reclaim only the files that it alone held."""
    try:
        folder = _folder(data, sid)
        assets = _verified_assets(folder)
        paths = _unreferenced(data, folder, assets)
        # Withdraw the point in one rename. Never recursively delete a directory.
        pending = data / (".removing-" + uuid.uuid4().hex)
        folder.rename(pending)
    except (OSError, sqlite3.Error) as exc:
        raise ValueError("无法访问恢复点或核对原稿引用，未删除。请刷新后重试。") from exc
    try:
        for name in _MEMBERS:
            (pending / name).unlink()
        pending.rmdir()
    except OSError as exc:
        if all((pending / name).is_file() for name in _MEMBERS):
            try:
                pending.rename(folder)
            except OSError:
                pass
            else:
                raise ValueError("恢复点文件被占用或无法删除，已保留原恢复点。") from exc
        raise ValueError(f"恢复点已移出列表，文件未完全清理。请检查数据目录中的 {pending.name}。") from exc
    removed = failed = 0
    for path in paths:
        try:
            _check(data / "files", directory=True)
            _check(path)
            path.unlink()
            removed += 1
        except (OSError, ValueError):
            failed += 1
    return {"removedFiles": removed, "failedFiles": failed}


def restore(data, sid):
    try:
        folder = _folder(data, sid)
        assets = _verified_assets(folder)
        if assets:
            _check(data / "files", directory=True)
        for name in assets:
            asset = data / name
            _check(asset)
            if digest(asset) != asset.stem:
                raise ValueError("快照底图或原始文件缺失或损坏")
    except (OSError, sqlite3.Error) as exc:
        raise ValueError("无法访问恢复点，或快照原稿不完整。") from exc
    rollback = create(data,"回退前自动保存")
    try:
        for db in ("library.db","jobs.db"):
            copy_db(folder/db,data/db)
    except Exception:
        for db in ("library.db","jobs.db"):
            copy_db(data/"snapshots"/rollback/db,data/db)
        raise
