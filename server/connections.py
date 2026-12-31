"""Stable cross-page references. The same edge is shown at both endpoints."""
import json
import uuid
from . import library


def init():
    with library._connection(True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS crosslinks(
          id TEXT PRIMARY KEY, src TEXT NOT NULL, src_block TEXT NOT NULL,
          dst TEXT NOT NULL, dst_block TEXT NOT NULL, note TEXT NOT NULL,
          UNIQUE(src,src_block,dst,dst_block))""")


def _target(db,pid,bid):
    page = library._page(db, pid)
    if page['draft']:
        raise ValueError('请先确认入库，再建立关联')
    block=next((b for b in page["blocks"] if b["id"]==bid),None)
    if bid and not block:
        raise ValueError("所选段落已被删除")
    book=library._node(db,page['bookId'])
    return dict(pageId=pid,blockId=bid,label=book['name']+' / '+page['nav']+
                (' · '+(block["title"] or "未题段落") if block else ''))


def links(pid):
    with library._connection() as db:
        library._node(db,pid,'page')
        rows=db.execute('SELECT * FROM crosslinks WHERE src=? OR dst=? ORDER BY rowid DESC',(pid,pid))
        out=[]
        for row in rows:
            rev=row["dst"]==pid
            target=('src' if rev else 'dst')
            try:
                link=_target(db,row[target],row[target+'_block'])
            except ValueError:
                link=dict(pageId="",blockId="",label="关联目标已删除或移入回收站")
            out.append({**link,'edge':row["id"],'note':row['note'],'reverse':rev,
                        'localBlock':row['dst_block' if rev else 'src_block']})
        return out


def connect(cmd):
    pid=cmd['pageId']
    with library._connection(True) as db:
        if cmd.get('remove'):
            db.execute('DELETE FROM crosslinks WHERE id=? AND (src=? OR dst=?)',(cmd["remove"],pid,pid))
        else:
            src=(pid,cmd.get('blockId',''))
            dst=(cmd['target'],cmd.get('targetBlock',''))
            if src[0]==dst[0]:
                raise ValueError("请选择另一页")
            _target(db,*src)
            _target(db,*dst)
            if src>dst:
                a,b=dst,src
            else:
                a,b=src,dst
            # Both directions describe the same association.
            if db.execute('SELECT 1 FROM crosslinks WHERE (src=? AND src_block=? AND dst=? AND dst_block=?) OR (src=? AND src_block=? AND dst=? AND dst_block=?)',(*a,*b,*b,*a)).fetchone():
                raise ValueError("这两个位置已有双向关联")
            db.execute("INSERT INTO crosslinks VALUES (?,?,?,?,?,?)",(uuid.uuid4().hex,*src,*dst,str(cmd.get('note','')).strip()[:400]))
    return links(pid)


def edit_topic(cmd):
    with library._connection(True) as db:
        action=cmd['action']
        if action in ("new", "rename"):
            name=library._name(cmd['name'])
            own = cmd.get("topicId") if action == "rename" else None
            if any(json.loads(r["data"])["name"] == name and r["id"] != own
                   for r in db.execute("SELECT id,data FROM topics")):
                raise ValueError("此主题已存在")
        if action=="new":
            intro=cmd.get('intro','').strip()[:512]
            data={'name':name,'intro':intro,'items':[]}
            if not cmd.get('blockId'):
                raise ValueError("请先选中要串读的段落")
            data["items"].append(_target(db,cmd["pageId"],cmd["blockId"]))
            return db.execute("INSERT INTO topics(data) VALUES(?)",(library._json(data),)).lastrowid
        topic_id=cmd["topicId"]
        record=db.execute('SELECT data FROM topics WHERE id=?',(topic_id,)).fetchone()
        if not record:
            raise ValueError("没有找到主题，请刷新")
        data=json.loads(record[0])
        if action=="rename":
            data.update(name=name,intro=cmd.get('intro','').strip()[:512])
        elif action=="add":
            if not cmd.get('blockId'):
                raise ValueError("请先选中要串读的段落")
            if any(i["blockId"]==cmd["blockId"] and i["pageId"]==cmd["pageId"] for i in data["items"]):
                raise ValueError("当前段落已经在此主题中")
            data['items'].append(_target(db,cmd['pageId'],cmd['blockId']))
        elif action in ('up','down','remove'):
            items=data["items"]
            idx=next((i for i,v in enumerate(items) if v['pageId']==cmd['pageId'] and v['blockId']==cmd['blockId']),None)
            if idx is None:
                raise ValueError("关联已变更，请刷新")
            if action=="remove":
                items.pop(idx)
            else:
                j=idx+(1 if action=='down' else -1)
                if 0<=j<len(items):
                    items[idx],items[j]=items[j],items[idx]
        elif action=="delete":
            db.execute('DELETE FROM topics WHERE id=?',(topic_id,))
            return
        else:
            raise ValueError("无效的主题操作")
        db.execute('UPDATE topics SET data=? WHERE id=?',(library._json(data),topic_id))
        return topic_id
