"""Preview locally, never upload photos to a provider during file intake."""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from PIL import Image, ImageOps

_ASSET = re.compile(r"[a-f0-9]{64}\.(?:jpg|png|pdf)")
_TOKEN = re.compile(r"[a-f0-9]{32}")
_pdf_lock = threading.Lock()
MAX_BYTES = 250 * 1024**2


def asset(data: Path, name: str):
    if not _ASSET.fullmatch(name):
        raise ValueError("文件名无效")
    return data / "files" / name


def _put(data, payload, ext):
    name = hashlib.sha256(payload).hexdigest() + ext
    target = asset(data, name)
    if not target.exists():
        tmp = target.with_suffix("." + uuid.uuid4().hex)
        tmp.write_bytes(payload)
        os.replace(tmp, target)
    return name


def jpeg(img, edge=3200):
    if img.width * img.height > 50_000_000:
        raise ValueError("单张图片不能超过 5000 万像素")
    img.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        img = Image.new("RGB", rgba.size, "white")
        img.paste(rgba, mask=rgba.getchannel("A"))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=94, subsampling=0)
    return buf.getvalue()


def _render_pdf(folder, limit):
    cmd = [sys.executable, "-I", "-B", str(Path(__file__).with_name("pdf_worker.py")),
           str(folder.resolve()), str(limit)]
    try:
        with _pdf_lock:
            status = subprocess.run(cmd, timeout=180, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode
    except subprocess.TimeoutExpired:
        raise ValueError("PDF 预览超过三分钟，请拆分文件后再试") from None
    if status == 2:
        raise ValueError(f"超过批次可用页数（剩余 {limit} 页），请拆分 PDF")
    count = len(list(folder.glob("*.jpg")))
    if status or not 1 <= count <= limit:
        raise ValueError("无法读取 PDF，请检查文件完整性或密码")
    return count


def preview(data, stream, name, limit):
    raw = stream.read(MAX_BYTES + 1)
    size = len(raw)
    if size > MAX_BYTES:
        raise ValueError("单次最多上传 250 MB")
    if shutil.disk_usage(data).free < len(raw)*2 + 100 * 1024**2:
        raise ValueError("磁盘空间不足，请释放空间后再试")
    staging = data / "staging"
    staging.mkdir(exist_ok=True)
    token = uuid.uuid4().hex
    folder = staging / token
    folder.mkdir()
    items = []

    def add(payload, num, original=None):
        items.append(dict(token=token, num=num, name=name, size=size,
                          digest=hashlib.sha256(payload).hexdigest(),
                          originalDigest=original,
                          image=f"/api/preview/{token}/{num}"))
    try:
        if raw.startswith(b"%PDF-"):
            (folder / "original.pdf").write_bytes(raw)
            del raw
            for n in range(1, _render_pdf(folder, limit) + 1):
                add((folder / f"{n}.jpg").read_bytes(), n)
        else:
            with Image.open(io.BytesIO(raw), formats=["JPEG","PNG"]) as im:
                if im.width * im.height > 50_000_000:
                    raise ValueError("单张图片不能超过 5000 万像素")
                ext = ".png" if im.format == "PNG" else ".jpg"
                payload = jpeg(ImageOps.exif_transpose(im))
                (folder / "1.jpg").write_bytes(payload)
                (folder / ("original"+ext)).write_bytes(raw)
                add(payload, 1, hashlib.sha256(raw).hexdigest())
        (folder / "manifest.json").write_text(json.dumps(items), encoding="utf-8")
        return items
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("无法读取文件，请检查文件完整性、格式或 PDF 密码") from exc
    finally:
        if not (folder / "manifest.json").is_file():
            cleanup(data, [token])


def staged(data, token, num):
    if not _TOKEN.fullmatch(token) or not 1 <= num <= 100:
        raise ValueError("预览参数无效")
    path = data / "staging" / token / f"{num}.jpg"
    if not path.is_file():
        raise ValueError("预览已过期，请重新选择文件")
    return path


def collect(data, items):
    if not 1 <= len(items) <= 100:
        raise ValueError("请选择 1 至 100 页")
    result, originals = [], {}
    for item in items:
        token, num, rotation = item["token"], int(item["num"]), int(item.get("rotation",0))
        path = staged(data, token, num)
        if rotation not in (0,90,180,270):
            raise ValueError("旋转角度无效")
        if token not in originals:
            src = next(path.parent.glob("original.*"))
            originals[token] = _put(data, src.read_bytes(), src.suffix)
        payload = path.read_bytes()
        if rotation:
            with Image.open(io.BytesIO(payload)) as img:
                payload = jpeg(img.rotate(-rotation, expand=True))
        title = str(item.get("title","")).strip()[:120] or "未命名页"
        result.append(dict(id=uuid.uuid4().hex, title=title, nav=title, personal="", blocks=[], links=[],
                           draft=True, origin="本地上传", sourcePage=num, rotation=rotation,
                           image="/api/files/"+_put(data,payload,".jpg"),
                           original="/api/files/"+originals[token]))
    return result


def cleanup(data, tokens=None):
    staging = data / "staging"
    if not staging.is_dir():
        return
    for folder in staging.iterdir():
        if not _TOKEN.fullmatch(folder.name) or not folder.is_dir() or folder.is_symlink():
            continue
        if (tokens is not None and folder.name in tokens) or (
                tokens is None and time.time() - folder.stat().st_mtime > 86400):
            for f in folder.iterdir():
                if re.fullmatch(r"(\d+\.jpg|original\.(?:jpg|png|pdf)|manifest\.json)", f.name):
                    f.unlink(missing_ok=True)
            if not any(folder.iterdir()):
                folder.rmdir()


def for_model(data, page, box):
    path = asset(data, page["image"].split("/")[-1])
    with Image.open(path) as im:
        if box:
            x,y,w,h = (float(box[k]) for k in ("x","y","w","h"))
            if not (0 <= x < x+w <= 1.000001 and 0 <= y < y+h <= 1.000001):
                raise ValueError("所选区域超出原稿")
            edges = [round(k*s) for k,s in zip((x,y,x+w,y+h), im.size*2)]
            if edges[2]-edges[0]<8 or edges[3]-edges[1]<8:
                raise ValueError("所选区域太小")
            im = im.crop(edges)
        return jpeg(im, 2600)
