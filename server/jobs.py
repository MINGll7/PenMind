"""A durable, local, per-page queue. Only explicitly confirmed jobs can start."""
import json
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import datetime

from . import ai, library, media


def encode(obj):
    return json.dumps(obj, ensure_ascii=False)


class Jobs:
    def __init__(self, data, gate):
        self.data, self.gate = data, gate
        self.db = data / 'jobs.db'
        self.stop = threading.Event()
        self.workers = set()
        self.signal = threading.Event()
        with closing(sqlite3.connect(self.db)) as cx, cx:
            cx.execute("""CREATE TABLE IF NOT EXISTS jobs(
            id TEXT PRIMARY KEY, batch TEXT, pageId TEXT, title TEXT, status TEXT,
            message TEXT, created TEXT, box TEXT, fingerprint TEXT, revision INTEGER,
            candidate TEXT, endpoint TEXT, model TEXT, web INTEGER)""")
            cx.execute("UPDATE jobs SET status='unknown', message='上次发送中断，可能已计费，请确认后重试' WHERE status='running'")
            cx.execute("UPDATE jobs SET status='paused', message='重启后已暂停' WHERE status='queued'")

    def sql(self, query, *args, read=False):
        with closing(sqlite3.connect(self.db, timeout=10)) as cx, cx:
            cx.row_factory = sqlite3.Row
            result = cx.execute(query,args)
            if read:
                return [dict(row) for row in result]
            return result.rowcount

    def items(self):
        rows = self.sql("SELECT id,batch,pageId,title,status,message,created,box,endpoint,model,web FROM jobs ORDER BY rowid DESC", read=True)
        for row in rows:
            row['box'] = json.loads(row['box'])
        return rows

    def _job(self, jid):
        r = self.sql("SELECT * FROM jobs WHERE id=?",jid,read=True)
        if not r:
            raise ValueError("未找到任务")
        return r[0]

    def submit(self, req):
        with self.gate:
            cfg = ai.settings()
            if not cfg['hasKey']:
                raise ValueError("请先在模型设置中填写 API Key")
            if req.get("confirmed") is not True or req.get("fingerprint") != cfg["fingerprint"]:
                raise ValueError("模型配置已变化，请重新确认发送范围")
            ids = list(dict.fromkeys(req['ids']))
            if not 1 <= len(ids) <= 100 or (req.get('box') and len(ids)!=1):
                raise ValueError("页数或选区错误")
            batch = uuid.UUID(req['batch']).hex
            if self.sql('SELECT 1 FROM jobs WHERE batch=?', batch,read=True):
                return batch
            pages = [library.page(pid) for pid in ids]
            if "images" in req and req["images"] != [p["image"] for p in pages]:
                raise ValueError("预览后原稿发生变化，请重新确认发送范围")
            with closing(sqlite3.connect(self.db)) as cx, cx:
                for p in pages:
                    if cx.execute("SELECT 1 FROM jobs WHERE pageId=? AND status IN ('running','queued','paused')",(p['id'],)).fetchone():
                        raise ValueError("所选页已有任务，请先查看解析进度")
                    if req.get("retry"):
                        old = self._job(req['retry'])
                        if old["pageId"]!=p['id'] or old['status'] not in ('failed','unknown','cancelled','paused'):
                            raise ValueError("原任务状态已变化")
                        cx.execute("UPDATE jobs SET status='retried' WHERE id=?", (old['id'],))
                    cx.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (uuid.uuid4().hex,batch,p["id"],p["nav"],"queued","等待解析",
                       datetime.now().isoformat(timespec="seconds"),encode(req.get("box")),
                       cfg['fingerprint'],p["rev"],None,cfg['endpoint'],cfg['model'],int(cfg['web'])))
            self.signal.set()
            return batch

    def action(self, jid, action):
        with self.gate:
            j = self._job(jid)
            state = j["status"]
            if action == "cancel" and state in ("queued","running","paused"):
                self.sql("UPDATE jobs SET status='cancelled',message='已取消，已发出的请求可能计费' WHERE id=?",jid)
            elif action == "pause" and state == 'queued':
                self.sql("UPDATE jobs SET status='paused', message='等待继续' WHERE id=?",jid)
            elif action == 'resume' and state == 'paused':
                if j['fingerprint']!=ai.settings()['fingerprint']:
                    raise ValueError("配置已改变，请取消后重新发起")
                self.sql("UPDATE jobs SET status='queued',message='等待解析' WHERE id=?",jid)
                self.signal.set()
            elif action=="reject" and state=="review":
                self.sql("UPDATE jobs SET status='rejected',message='已保留现有内容' WHERE id=?",jid)
            else:
                raise ValueError("任务状态已变化，请刷新")

    def review(self, jid):
        j = self._job(jid)
        if not j["candidate"] or j['status']!='review':
            raise ValueError("没有待审建议")
        return dict(candidate=json.loads(j["candidate"]),baseline=library.baseline(j["pageId"]),box=json.loads(j["box"]))

    def apply(self, jid, req):
        with self.gate:
            j = self._job(jid)
            if j["status"]!='review' or j["pageId"]!=req["page"]["id"]:
                raise ValueError("任务已处理或页码不匹配")
            saved = library.save(req["page"], actor="确认解析", baseline=req.get("baseline"))
            self.sql("UPDATE jobs SET status='done',message='已采用选定修改' WHERE id=?",jid)
            return saved

    def start(self):
        self.scheduler = threading.Thread(target=self.loop, daemon=True)
        self.scheduler.start()

    def loop(self):
        while not self.stop.is_set():
            with self.gate:
                self.workers = {w for w in self.workers if w.is_alive()}
                pending = self.sql("SELECT id FROM jobs WHERE status='queued' ORDER BY rowid LIMIT 4", read=True)
                if pending:
                    free = max(0, int(ai.settings()['concurrency'])-len(self.workers))
                    for row in pending[:free]:
                        jid = row["id"]
                        self.sql("UPDATE jobs SET status='running', message='准备页图' WHERE id=?",jid)
                        t = threading.Thread(target=self.run,args=(jid,),daemon=True)
                        self.workers.add(t)
                        t.start()
            self.signal.wait(1)
            self.signal.clear()

    def run(self, jid):
        def progress(s):
            with self.gate:
                if not self.sql("UPDATE jobs SET message=? WHERE id=? AND status='running'",str(s)[:220],jid):
                    raise ValueError("任务已取消")
        try:
            j = self._job(jid)
            p = library.page(j["pageId"])
            box = json.loads(j["box"])
            raw = media.for_model(self.data, p, box)
            progress("正在识别笔迹")
            result = ai.parse(raw,p["id"],p["sourcePage"],j["fingerprint"],progress)
            if box:
                for b in result["blocks"]:
                    for r in b["regions"]:
                        r.update(x=box["x"]+box["w"]*r["x"],y=box["y"]+box["h"]*r["y"],
                                 w=box["w"]*r["w"],h=box["h"]*r["h"])
            with self.gate:
                self.sql("UPDATE jobs SET candidate=? WHERE id=?",encode(result),jid)
                if self._job(jid)["status"]!="running":
                    return
                current = library.page(p["id"])
                status, msg = "review","解析完成，等待对比"
                # Automatic staging only on an untouched, empty draft. Never publish here.
                if (not box and current["draft"] and not current["blocks"] and not current["personal"]
                    and current["rev"]==j["revision"] and current["rev"]==1 and result["blocks"]):
                    for key in ("title","nav","blocks","warnings"):
                        if key in result:
                            current[key]=result[key]
                    current["origin"]="ai"
                    library.save(current,actor="AI 初稿",baseline=result)
                    status, msg = "done","已存草稿，请校对入库"
                self.sql("UPDATE jobs SET status=?,message=? WHERE id=?",status,msg,jid)
        except Exception as exc:
            safe = str(exc)[:260] if isinstance(exc,ValueError) else "解析中断，请检查设置后重试"
            with self.gate:
                self.sql("UPDATE jobs SET status=?,message=? WHERE id=? AND status='running'",
                         'unknown' if '结果未知' in safe else 'failed',safe,jid)
                if any(t in safe for t in ("401","密钥无效","认证失败")):
                    self.sql("UPDATE jobs SET status='paused',message='请检查模型凭据' WHERE status='queued'")
        finally:
            self.signal.set()
