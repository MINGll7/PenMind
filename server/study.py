"""Offline retrieval practice. A card remembers its source; it never edits that source."""
from datetime import date, timedelta
from hashlib import sha256
import json
import re
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import library


class _Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)


class _Event(_Strict):
    day: str
    action: Literal["again", "hard", "good", "easy", "reset", "skip"]
    due: str


class _Data(_Strict):
    question: str = Field(min_length=1, max_length=1200)
    answer: str = Field(min_length=1, max_length=12000)
    source: str = Field(pattern=r"^[0-9a-f]{64}$")
    due: str
    rev: int = Field(ge=1)
    paused: bool
    interval: int = Field(ge=0, le=365)
    history: list[_Event]


def validate(data: dict):
    try:
        card = _Data.model_validate(data)
        dates = [card.due] + [d for event in card.history for d in (event.day, event.due)]
        if any(date.fromisoformat(d).isoformat() != d for d in dates):
            raise ValueError
        if data != card.model_dump():
            raise ValueError
    except (ValidationError, TypeError, ValueError):
        raise ValueError("复习卡格式无效，请检查题目、答案和复习记录。") from None


def init():
    with library._connection(True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS study_cards(
            id TEXT PRIMARY KEY, page TEXT NOT NULL REFERENCES pages(id),
            block TEXT NOT NULL, data TEXT NOT NULL)""")


def today():
    # Use the local calendar. A review before midnight counts for that local day.
    return date.today()


def new_data(question, answer, source):
    data = dict(question=question, answer=answer, source=source, due=today().isoformat(),
                rev=1, paused=False, interval=0, history=[])
    validate(data)
    return data


def _fingerprint(block):
    content = [block["title"], block["body"], block["annotations"],
               block.get("marks", []), block.get("warnings", [])]
    return sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _suggest(block):
    """Generate prompts from the author's words only. No inference of missing facts."""
    raw = block["body"].strip()
    if not raw or "待确认" in raw or block.get("warnings"):
        return None
    title = block["title"].strip() or "本段"
    corrections = [a["text"].strip() for a in block["annotations"]
                   if a["kind"] == "校正" and a["text"].strip()]
    bold = re.search(r"\*\*([^*\n]{2,45})\*\*", raw)
    if corrections:
        q = f"关于「{title}」，原判断有哪些地方需要校正？适用条件是什么？"
        a = "手记原文\n" + raw + "\n\n校正批注 · 请核对来源\n" + "\n".join(corrections)
    elif bold and len(raw) <= 440 and len(raw) - len(bold[0]) >= 8:
        word = bold[1]
        q = "补全原句中的关键词\n\n" + raw.replace(bold[0], "______").replace(word, "______")
        a = word + "\n\n" + raw
    elif "→" in raw:
        q, a = f"「{title}」里的流程按什么顺序进行？请复述各环节。", raw
    else:
        q = title if title.endswith(("？", "?")) else f"笔记中如何解释「{title}」？请复述要点。"
        a = raw
    if len(a) > 12000 or len(q) > 1200 or "待确认" in q:
        return None
    return dict(block=block["id"], title=title, question=q, answer=a, source=_fingerprint(block))


def _intervals(previous):
    return {"again": 1, "hard": min(14, max(2, previous // 2)),
            "good": min(365, max(3, previous * 2)),
            "easy": min(365, max(5, previous * 3))}


def _stats(data):
    recent = []
    for event in reversed(data["history"]):
        if len(recent) >= 5 or event["action"] == "reset":
            break
        if event["action"] != "skip":
            recent.append(event)
    missed = sum(e["action"] in ("again", "hard") for e in recent)
    enough = len({e["day"] for e in recent}) >= 3
    return dict(recent=len(recent), missed=missed, enough=enough,
                weak=enough and missed * 5 >= len(recent) * 3)


def _reset(data):
    day = today().isoformat()
    data.update(interval=0, due=day)
    data["history"].append(dict(day=day, action="reset", due=day))


def overview(page=""):
    with library._connection() as db:
        now = today().isoformat()
        cards, suggestions = [], []
        if page:
            doc = library._page(db, page)
            if not doc["draft"]:
                suggestions = [s for b in doc["blocks"] if (s := _suggest(b))]
        # Only current, published, non-trashed pages. One read per page with cards.
        rows = db.execute("""SELECT p.id, p.nav, b.name, c.id AS card_id, c.block, c.data
            FROM study_cards c JOIN pages p ON p.id=c.page
            JOIN nodes n ON n.id=p.id JOIN nodes b ON b.id=n.parent
            WHERE n.removed IS NULL AND b.removed IS NULL AND p.draft=0
            ORDER BY c.page,c.rowid""")
        previous = None
        for row in rows:
            if previous != row["id"]:
                previous = row["id"]
                blocks = {b["id"]: b for b in library._page(db, previous)["blocks"]}
            block = blocks.get(row["block"])
            if not block:
                continue
            data = json.loads(row["data"])
            source = _fingerprint(block)
            changed = source != data["source"]
            cards.append(dict(**data, **_stats(data), id=row["card_id"], page=previous,
                              block=row["block"], current=source, changed=changed,
                              ready=not (changed or data["paused"]) and data["due"] <= now,
                              label=f"{row['name']} / {row['nav']} · {block['title'] or '未题段落'}",
                              intervals=_intervals(data["interval"])))
        cards.sort(key=lambda c: c["due"])
        return dict(today=now, cards=cards, suggestions=suggestions)


def change(cmd):
    action = cmd.get("action")
    if not isinstance(action, str):
        raise ValueError("无效的复习操作。")
    with library._connection(True) as db:
        if action == "add":
            pid, bid = library._id(cmd.get("page")), library._id(cmd.get("block"))
            cid = uuid4().hex
        else:
            cid = library._id(cmd.get("id"))
            row = db.execute("SELECT * FROM study_cards WHERE id=?", (cid,)).fetchone()
            if not row:
                raise ValueError("找不到复习卡，请刷新。")
            data = json.loads(row["data"])
            if cmd.get("rev") != data["rev"]:
                raise library.Conflict("复习卡已在其他窗口更新，请重新打开。")
            data["rev"] += 1
            pid, bid = row["page"], row["block"]
        doc = library._page(db, pid)
        block = next((b for b in doc["blocks"] if b["id"] == bid), None)
        if doc["draft"] or not block:
            raise ValueError("请选用已入库的有效段落。")
        source = _fingerprint(block)
        if action in ("add", "edit"):
            if cmd.get("source") != source:
                raise library.Conflict("原段已变化，请重新查看后确认。")
            q, a = cmd.get("question"), cmd.get("answer")
            if not isinstance(q, str) or not isinstance(a, str) or not q.strip() or not a.strip():
                raise ValueError("题目与答案均不能为空。")
            q, a = q.strip(), a.strip()
            others = db.execute("SELECT data FROM study_cards WHERE page=? AND block=? AND id<>?",
                                (pid, bid, cid))
            if any(json.loads(other["data"])["question"] == q for other in others):
                raise ValueError("本段已有相同题目，可直接编辑已有复习卡。")
            if action == "add":
                data = new_data(q, a, source)
            else:
                if (q, a) != (data["question"], data["answer"]):
                    _reset(data)
                data.update(question=q, answer=a, source=source)
        elif action in ("pause", "resume"):
            data["paused"] = action == "pause"
        elif action == "reset":
            _reset(data)
            data["paused"] = False
        elif action == "skip" or action in _intervals(data["interval"]):
            now = today()
            if data["paused"] or data["source"] != source or data["due"] > now.isoformat():
                raise ValueError("此卡已暂停、尚未到期或原段有更新，请检查卡片。")
            if action != "skip":
                data["interval"] = _intervals(data["interval"])[action]
            days = 1 if action == "skip" else data["interval"]
            data["due"] = (now + timedelta(days=days)).isoformat()
            data["history"].append(dict(day=now.isoformat(), action=action, due=data["due"]))
        else:
            raise ValueError("无效的复习操作。")
        validate(data)
        if action == "add":
            db.execute("INSERT INTO study_cards VALUES (?,?,?,?)", (cid, pid, bid, library._json(data)))
        else:
            db.execute("UPDATE study_cards SET data=? WHERE id=?", (library._json(data), cid))
        return cid


def register(app, gate):
    init()

    @app.get("/api/study")
    def study_cards(page: str = ""):
        with gate:
            return overview(page)

    @app.post("/api/study")
    def update_study(body: dict):
        with gate:
            return {"id": change(body)}
