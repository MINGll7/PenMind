"""Same-origin desktop application. All data writes happen on the loopback service."""
import json
import sqlite3
import threading
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path

from fastapi import FastAPI, UploadFile, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse, Response
from starlette.background import BackgroundTask
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError

from . import ai, library, media, snapshots, connections, exports, backups
from . import graph, inquiry, study, recycle, location, ai_store
from .jobs import Jobs

ROOT = Path(__file__).resolve().parents[1]
LEGACY = ROOT.parent / 'AI产品经理知识库-手记对照版'
PDF = ROOT.parent.parent.parent / 'AI' / 'ai产品经理.pdf'


def build(data, port=49371, legacy=LEGACY, pdf=PDF, shutdown=None, lease=None):
    gate = threading.RLock()
    profile = Path(data).resolve()
    data = location.current(profile)
    if lease and lease.marker.parent != data:
        raise ValueError("启动期间知识库位置发生变化，请重新启动。")
    data.mkdir(parents=True, exist_ok=True)
    (data / "files").mkdir(exist_ok=True)
    media.cleanup(data)
    # An existing library can intentionally have no legacy content after a
    # restore. Seed only on first startup, allowing interrupted imports to retry.
    initial = not (data / "library.db").is_file() or not (data / "jobs.db").is_file()
    library.init(data, legacy if initial and legacy and legacy.is_dir() else None, pdf)
    connections.init()
    ai.init(data)
    jobs = Jobs(data,gate)
    if initial and not snapshots.points(data):
        snapshots.create(data,"首次启动")

    @asynccontextmanager
    async def lifespan(app):
        jobs.start()
        yield
        jobs.stop.set()
        jobs.signal.set()

    app = FastAPI(docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
    app.state.jobs = jobs
    graph.register(app,gate)
    inquiry.register(app,gate)
    study.register(app,gate)

    # Cover requests that can write outside the library gate, such as a model
    # probe's usage ledger, an inquiry or PDF staging in another window.
    activity = threading.Lock()
    moving, writers = False, 0

    @app.middleware("http")
    async def protect(request:Request, call_next):
        nonlocal moving, writers
        host = f"127.0.0.1:{port}"
        h = request.headers
        post = request.method not in ('GET','HEAD')
        needs_header = request.url.path.startswith('/api/') and not request.url.path.startswith(('/api/files/', '/api/preview/','/api/events'))
        if (h.get("host") != host or h.get("origin") not in (None,"http://"+host)
                or (h.get('sec-fetch-site') in ('cross-site','same-site')
                    and not (request.method == 'GET' and request.url.path == '/'
                             and h.get('sec-fetch-mode') == 'navigate'))
                or ((post or needs_header) and h.get('x-penmind') != 'desktop')):
            return JSONResponse({"detail":"只允许从本机笔记性页面访问"},403)
        limit = {'/api/preview':media.MAX_BYTES+1_000_000, '/api/import-backup':backups.MAX_BYTES+1_000_000}
        if int(h.get("content-length","0")) > limit.get(request.url.path,8_000_000):
            return JSONResponse({"detail":"请求内容太大，请分批处理"},413)
        relocating = request.url.path == '/api/storage/move'
        if post:
            with activity:
                if moving or (relocating and writers):
                    return JSONResponse({"detail":"正在迁移或写入知识库，请稍后重试。"},409)
                if relocating:
                    moving = True
                writers += 1
        try:
            res = await call_next(request)
        finally:
            if post:
                with activity:
                    writers -= 1
                    if relocating:
                        moving = False
        res.headers.update({"X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer",
            "Cross-Origin-Resource-Policy":"same-origin","Cache-Control":"no-store",
            "Content-Security-Policy":"default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; object-src 'none'"})
        return res

    @app.exception_handler(ValueError)
    async def invalid(req,exc):
        return JSONResponse({"detail":str(exc)},409 if isinstance(exc,library.Conflict) else 400)

    @app.exception_handler(RequestValidationError)
    async def validation(req,exc):
        return JSONResponse({"detail":"缺少必要参数或格式不正确"},422)

    @app.exception_handler(OSError)
    async def io_error(req,exc):
        return JSONResponse({"detail":"文件读写失败，请检查本机磁盘空间和权限"},507)

    @app.get("/health")
    def health():
        return {"app":"PenMind","version":3}

    @app.get("/api/tree")
    def tree():
        with gate:
            return library.tree()

    @app.get("/api/page/{pid}")
    def page(pid:str):
        with gate:
            return library.page(pid)

    @app.post("/api/save")
    def save(body:dict):
        with gate:
            return library.save(body)

    @app.get("/api/history/{pid}")
    def history(pid:str):
        return library.history(pid)

    @app.get("/api/history/{pid}/{rev}")
    def version(pid:str,rev:int):
        return library.revision(pid,rev)

    @app.post("/api/restore-page")
    def restore_page(body:dict):
        with gate:
            previous=library.revision(body["id"], int(body["oldRev"]))
            current=library.page(body["id"])
            for key in ("title","nav","blocks","personal","warnings"):
                if key in previous:
                    current[key]=previous[key]
            current["rev"]=body["rev"]
            return library.save(current,actor="恢复版本")

    @app.get("/api/search")
    def search(q:str, scope:str=""):
        return library.search(q[:250],scope)

    @app.get("/api/trash")
    def trash():
        return library.trash()

    @app.post("/api/trash/preview")
    def check_delete(body:dict):
        with gate:
            return recycle.preview(data, body)

    @app.post("/api/trash/purge")
    def delete_forever(body:dict):
        with gate:
            return recycle.purge(data, body)

    @app.get("/api/links/{pid}")
    def links(pid:str):
        with gate:
            return connections.links(pid)

    @app.post("/api/links")
    def connect(cmd:dict):
        with gate:
            return connections.connect(cmd)

    @app.post("/api/topics")
    def topics(cmd:dict):
        with gate:
            return connections.edit_topic(cmd)

    @app.post("/api/manage")
    def manage(body:dict):
        with gate:
            return {"id":library.manage(body)}

    @app.get("/api/files/{name}")
    def files(name:str):
        file = media.asset(data,name)
        if not file.is_file() or not library.references_file(name):
            raise ValueError("原件不存在")
        return FileResponse(file, filename="原始文件.pdf" if name.endswith('.pdf') else None)

    @app.post("/api/preview")
    def preview(file:UploadFile, limit:int=100):
        with file.file as f:
            return media.preview(data,f,Path(file.filename or '手记').name, min(limit,100))

    @app.get("/api/preview/{token}/{num}")
    def preview_file(token:str, num:int):
        return FileResponse(media.staged(data,token,num))

    @app.post("/api/discard")
    def discard(body:dict):
        media.cleanup(data,body["tokens"])

    @app.post("/api/commit")
    def commit(body:dict):
        with gate:
            pages=media.collect(data,body["items"])
            book=body.get("bookId")
            if book:
                ids=library.create_pages(book,pages)
            else:
                book,ids=library.create_book_with_pages(body["name"],body.get("categoryId",""),pages)
            try:
                media.cleanup(data,[i["token"] for i in body["items"]])
            except OSError:
                pass
            return {"ids":ids,"bookId":book}

    @app.post("/api/publish")
    def publish(body:dict):
        with gate:
            library.publish(body["ids"])

    @app.get("/api/settings")
    def settings():
        return ai.settings()

    @app.post("/api/settings")
    def configure(body:dict):
        with gate:
            return ai.configure(body)

    @app.post("/api/test")
    def test():
        return ai.test()

    @app.get("/api/usage")
    def usage():
        return ai.usage()

    @app.get("/api/jobs")
    def tasks():
        return jobs.items()

    @app.get("/api/events")
    async def events(request:Request):
        import asyncio
        async def stream():
            last = None
            count = 0
            while not jobs.stop.is_set() and not await request.is_disconnected():
                rows=await asyncio.to_thread(jobs.items)
                if rows!=last:
                    yield "data: "+json.dumps(rows,ensure_ascii=False)+"\n\n"
                    last=rows
                elif count%15==0:
                    yield ": heartbeat\n\n"
                count+=1
                await asyncio.sleep(0.8 if any(r["status"] in ("queued","running") for r in rows) else 2)
        return StreamingResponse(stream(),media_type="text/event-stream")

    @app.post("/api/jobs")
    def parse(body:dict):
        return {"batch":jobs.submit(body)}

    @app.post("/api/job/{jid}")
    def job_action(jid:str,body:dict):
        jobs.action(jid,body['action'])
        return jobs.items()

    @app.get("/api/review/{jid}")
    def review(jid:str):
        return jobs.review(jid)

    @app.post("/api/review/{jid}")
    def apply(jid:str,body:dict):
        return jobs.apply(jid,body)

    @app.get("/api/storage")
    def storage():
        with gate:
            return storage_info(data)

    def storage_info(path):
        total = 0
        for file in path.rglob("*"):
            try:
                if file.is_file() and not file.is_symlink():
                    total += file.stat().st_size
            except FileNotFoundError:
                continue  # SQLite may retire temporary journal files while counting.
        return {"path":str(path),"points":snapshots.points(path),"bytes":total}

    @app.post("/api/storage/choose")
    def choose_directory():
        return {"path":location.choose_directory(data.parent)}

    @app.post("/api/storage/move")
    def move_storage(body:dict):
        nonlocal data
        with gate:
            if body.get("confirmed") is not True:
                raise ValueError("请确认是否将当前知识库复制到新位置。")
            if body.get("source") != str(data) or location.current(profile) != data:
                raise library.Conflict("知识库位置已变更，请重新打开设置。")
            if (any(w.is_alive() for w in jobs.workers)
                    or jobs.sql("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1",read=True)):
                raise ValueError("请先等待正在解析的页面完成，并暂停排队中的任务。")
            try:
                with location.copied(data, body.get("path")) as target:
                    info = storage_info(target)
                    with lease.handover(target) if lease else nullcontext():
                        # Last fallible operation. Everything below just rebinds
                        # existing objects; the queue retains its single scheduler.
                        location.remember(profile, target)
                        library._path = target / 'library.db'
                        ai_store._data = target
                        jobs.data, jobs.db = target, target / 'jobs.db'
                        data = target
                return info
            except (OSError, sqlite3.Error) as exc:
                raise ValueError("未能完成迁移，仍使用原知识库。请检查目标路径、写入权限与可用空间。") from exc

    @app.post("/api/snapshot/delete")
    def remove_point(body:dict):
        with gate:
            if body.get("confirmed") is not True:
                raise ValueError("请先确认删除此恢复点。")
            if body.get("source",str(data)) != str(data):
                raise library.Conflict("知识库位置已变更，请重新打开设置。")
            result = snapshots.remove(data, body.get("id"))
            return {**storage_info(data), **result}

    @app.post("/api/export")
    def export(body:dict):
        with gate:
            fmt=body.get("format")
            raw=exports.render(data,body["bookId"],fmt)
        ext="zip" if fmt=="markdown" else "html"
        return Response(raw,media_type="application/octet-stream",
                        headers={"Content-Disposition":"attachment; filename=PenMind."+ext})

    @app.post("/api/backup")
    def backup():
        with gate:
            temp=backups.create(data)
        return FileResponse(temp,filename='PenMind-'+temp.name.rsplit('-',1)[1],
                            background=BackgroundTask(temp.unlink,missing_ok=True))

    @app.post("/api/import-backup")
    def recover(file:UploadFile, digest:str=""):
        with gate, file.file as stream:
            if any(w.is_alive() for w in jobs.workers):
                raise ValueError("请等待正在解析的页面完成")
            backups.restore(data,stream,digest)
        return True

    @app.post("/api/snapshot")
    def snapshot(body:dict):
        with gate:
            if body.get("source",str(data)) != str(data):
                raise library.Conflict("知识库位置已变更，请重新打开设置。")
            if body.get("id"):
                if any(w.is_alive() for w in jobs.workers):
                    raise ValueError("请等解析完成再回退")
                snapshots.restore(data,body["id"])
                connections.init()
                study.init()
                jobs.sql("UPDATE jobs SET status='paused',message='回退后已暂停' WHERE status IN ('queued','running')")
            else:
                snapshots.create(data)
            return storage()

    @app.post("/api/quit")
    def quit_app():
        if shutdown:
            threading.Timer(.3,shutdown).start()
        return True

    app.mount("/", StaticFiles(directory=ROOT/"dist",html=True,check_dir=False), name="web")
    return app
