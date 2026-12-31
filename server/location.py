"""Safe local directory changes for one PenMind desktop profile."""
from __future__ import annotations

from contextlib import closing, contextmanager, suppress
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import uuid

from . import snapshots

DATABASES = ("library.db", "jobs.db", "model.db")
FOLDERS = ("files", "snapshots", "archive", "credentials", "rollback", "staging")
ROOT = Path(__file__).resolve().parents[1]


def pointer(default: Path) -> Path:
    # Outside the original library, so an old copy can be archived independently.
    return default.with_name(default.name + ".location.json")


def _plain(path):
    if path.is_symlink() or path.is_junction():
        raise ValueError("知识库路径中不能包含符号链接或目录联接。")


def _local(raw):
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        raise ValueError("请填写新文件夹的完整路径。")
    dest = Path(raw.strip().strip('"'))
    if not dest.is_absolute() or dest == dest.parent or ".." in dest.parts:
        raise ValueError("请选择本地磁盘中的文件夹，请勿使用相对路径或磁盘根目录。")
    if os.name == "nt":
        if (len(dest.drive) != 2 or dest.drive[1] != ":" or os.path.isreserved(dest)
                or ctypes.windll.kernel32.GetDriveTypeW(str(dest.anchor)) not in (2, 3)):
            raise ValueError("请选择可用的本地磁盘，路径中不能有保留名称或无效字符。")
    for part in [*reversed(dest.parents), dest]:
        _plain(part)
    dest = dest.resolve()
    if any(dest.is_relative_to(ROOT / name) for name in ("dist","public")):
        raise ValueError("不能将私人手记存放到网页资源目录中。")
    return dest


def current(default: Path) -> Path:
    setting = pointer(default)
    _plain(setting)
    try:
        raw = setting.read_text("utf8")
    except FileNotFoundError:
        return default
    try:
        path = _local(json.loads(raw)["path"])
        if not all((path / f).is_file() for f in DATABASES) or not (path / "files").is_dir():
            raise ValueError
        for name in (*DATABASES, *FOLDERS):
            _plain(path / name)
    except (TypeError, ValueError, KeyError, OSError):
        raise ValueError(f"上次选定的知识库不可用。请检查磁盘连接及目录权限后重新启动。"
                         f"未创建空白库。位置记录保存在 {setting}") from None
    return path


def remember(default: Path, target: Path):
    setting = pointer(default)
    _plain(setting)
    temp = setting.with_name(setting.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf8") as file:
            json.dump({"path":str(target)}, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, setting)
    finally:
        with suppress(OSError):
            temp.unlink(missing_ok=True)


class ServiceLease:
    """The second launcher must find the running service, including after a move."""
    def __init__(self, data, *, fresh=False):
        self.marker = data / "service.port"
        self.lock = (data / "service.lock").open("x+b" if fresh else "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self.lock.seek(0)
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self.lock.close()
            if fresh:
                with suppress(OSError):
                    (data / "service.lock").unlink(missing_ok=True)
            raise

    def close(self, *, remove_marker=True):
        if remove_marker:
            with suppress(OSError):
                self.marker.unlink(missing_ok=True)
        with suppress(OSError):
            self.lock.close()

    @contextmanager
    def handover(self, target):
        new = ServiceLease(target, fresh=True)
        created = False
        try:
            with new.marker.open("x") as marker:
                created = True
                marker.write(self.marker.read_text())
            yield
        except BaseException:
            new.close(remove_marker=created)
            with suppress(OSError):
                (target / "service.lock").unlink(missing_ok=True)
            raise
        self.close()
        self.lock, self.marker = new.lock, new.marker


def choose_directory(start):
    # A dedicated process owns Tk's GUI thread; the HTTP pool never owns Tcl.
    script = ROOT / "server" / "choose_folder.py"
    try:
        result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(script), str(start)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=300, check=True)
        return result.stdout.decode("utf8").strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise ValueError("未能打开文件夹选择窗口，请手动输入完整路径。") from None


def _walk(folder):
    _plain(folder)
    if not folder.exists():
        return
    if not folder.is_dir():
        raise ValueError(f"本地知识库的 {folder.name} 目录异常，请检查后重试。")
    yield folder
    for entry in folder.iterdir():
        _plain(entry)
        if entry.is_dir():
            yield from _walk(entry)
        elif entry.is_file():
            yield entry
        else:
            raise ValueError("知识库包含无法复制的文件，请先检查本机文件。")


def _verify(target):
    with closing(sqlite3.connect(target / "library.db")) as db:
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("迁移后的数据关联校验失败。")
        refs = db.execute("""SELECT image FROM pages UNION
            SELECT json_extract(payload,'$.image') FROM revisions UNION
            SELECT json_extract(payload,'$.original') FROM revisions""")
        for (url,) in refs:
            if url and (not url.startswith('/api/files/') or not (target / 'files' / Path(url).name).is_file()):
                raise ValueError("知识库缺少原稿附件，请检查原目录。")
        for (key,) in db.execute("SELECT digest FROM imports WHERE name='legacy'"):
            if not (target / "archive" / (key + ".zip")).is_file():
                raise ValueError("旧库导入存档缺失，请先检查原目录。")
    with closing(sqlite3.connect(target / "model.db")) as db:
        cfg = json.loads(db.execute("SELECT config FROM profile WHERE id=1").fetchone()[0])
        ref = cfg.get("credential")
        if ref and not (target / "credentials" / (ref + ".dpapi")).is_file():
            raise ValueError("本机密钥文件缺失，请先在设置里检查或清除旧密钥。")


def _copy(source, dest, created):
    checksum = hashlib.sha256()
    with source.open('rb') as src, dest.open('xb') as out:
        created.append(dest)
        while buf := src.read(1024 * 1024):
            checksum.update(buf)
            out.write(buf)
        out.flush()
        os.fsync(out.fileno())
    if snapshots.digest(dest) != checksum.hexdigest():
        raise ValueError("文件复制校验失败，仍使用原知识库。")


@contextmanager
def copied(source: Path, raw: str):
    """Write only new files. The caller commits the launcher pointer as its last step."""
    target = _local(raw)
    if target.is_relative_to(source) or source.is_relative_to(target):
        raise ValueError("新位置不能与当前目录相同，也不能与它互为上下级。")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError("目标位置已有内容。请选择空文件夹或填写一个新文件夹路径，不会覆盖现有文件。")
    paths = [f for name in FOLDERS for f in _walk(source / name)]
    for name in DATABASES:
        _plain(source / name)
        if not (source / name).is_file():
            raise ValueError("当前知识库的数据库文件不完整。")
    size = sum(f.stat().st_size for f in paths if f.is_file())
    size += sum(f.stat().st_size for f in source.glob("*.db*") if f.is_file())
    base = next(p for p in [target,*target.parents] if p.exists())
    if shutil.disk_usage(base).free < size + 16 * 1024**2:
        raise ValueError("目标磁盘可用空间不足，请选择其他磁盘。")
    created = []
    try:
        if not target.exists():
            target.mkdir(parents=True)
            created.append(target)
        _plain(target)
        if target.resolve() != target or any(target.iterdir()):
            raise ValueError("目标目录已发生变化，请重新选择。")
        for name in DATABASES:
            dst = target / name
            dst.touch(exist_ok=False)
            created.append(dst)
            # Online backup includes all committed WAL entries and runs quick_check.
            snapshots.copy_db(source / name, dst)
        for src in paths:
            dst = target / src.relative_to(source)
            if src.is_dir():
                dst.mkdir()
                created.append(dst)
            else:
                _copy(src, dst, created)
        _verify(target)
        yield target
    except BaseException:
        # Never delete a user folder recursively. Only undo our exclusive creates.
        for item in reversed(created):
            with suppress(OSError):
                if item.resolve() == item and item.is_relative_to(target):
                    if item.is_dir():
                        item.rmdir()
                    else:
                        item.unlink(missing_ok=True)
        raise
