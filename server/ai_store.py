"""Local model configuration, per-call ledger and Windows-only credential vault."""
from __future__ import annotations

import ctypes
import hashlib
import ipaddress
import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError


OPENAI_BASE = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-5.4-mini"
# USD per million tokens, USD per web search. A snapshot, not a live invoice.
# https://developers.openai.com/api/docs/models/gpt-5.4-mini
# https://developers.openai.com/api/docs/pricing
DEFAULT_RATES = dict(input=0.75, cached=0.075, output=4.50, search=0.01)
_lock = threading.RLock()
_data: Path


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _default_prompt() -> str:
    source = Path(__file__).resolve().parents[1] / "docs" / "03-烂笔头系统提示词.md"
    text = source.read_text(encoding="utf-8").partition("## 系统提示词正文")[2]
    body = text.split("\n---", 1)[0].strip()
    if not body:
        raise ValueError("找不到默认解析提示词，请检查提示词文件。")
    return body


@contextmanager
def _db():
    db = sqlite3.connect(_data / "model.db", timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def init(data: Path) -> None:
    global _data
    _data = Path(data)
    _data.mkdir(exist_ok=True, parents=True)
    with _lock, _db() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS profile(id INTEGER PRIMARY KEY, config TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS prompts(
                id INTEGER PRIMARY KEY, time TEXT NOT NULL, prompt TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS calls(
                id INTEGER PRIMARY KEY, time TEXT NOT NULL, page_id TEXT NOT NULL,
                model TEXT NOT NULL, provider TEXT NOT NULL, fingerprint TEXT NOT NULL,
                rates TEXT NOT NULL, input INTEGER, output INTEGER, cached INTEGER,
                searches INTEGER, cost REAL, status TEXT NOT NULL
            );
        """)
        if not db.execute("SELECT 1 FROM profile").fetchone():
            prompt = _default_prompt()
            values = dict(provider="OpenAI", endpoint=OPENAI_BASE, model=DEFAULT_MODEL,
                          prompt=prompt, concurrency=2, web=True, prices=DEFAULT_RATES,
                          credential=None)
            db.execute("INSERT INTO profile VALUES(1, ?)", (json.dumps(values),))
            db.execute("INSERT INTO prompts(time,prompt) VALUES(?,?)", (_timestamp(), prompt))


def _load(db: sqlite3.Connection) -> dict:
    return json.loads(db.execute("SELECT config FROM profile WHERE id=1").fetchone()[0])


def _fingerprint(config: dict) -> str:
    data = json.dumps(config, sort_keys=True).encode()
    return hashlib.sha256(data).hexdigest()


def _vault_path(ref: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", ref):
        raise ValueError("密钥引用无效，请重新设置。")
    return _data / "credentials" / (ref + ".dpapi")


def _dpapi(raw: bytes, binding: bytes, *, encrypt: bool) -> bytes:
    """Current user's DPAPI with entropy binding each token to its exact receiver."""
    if os.name != "nt":
        raise ValueError("此版本需要 Windows 用户凭据保护 API Key。")
    from ctypes import wintypes as w

    class Blob(ctypes.Structure):
        _fields_ = [("length", w.DWORD), ("buffer", ctypes.c_void_p)]

    def blob(data: bytes) -> Blob:
        return Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data), ctypes.c_void_p))

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    free = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    call = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    ptr = ctypes.POINTER(Blob)
    call.argtypes = [ptr, ctypes.c_void_p, ptr, ctypes.c_void_p, ctypes.c_void_p, w.DWORD, ptr]
    call.restype = w.BOOL
    value, entropy, out = blob(raw), blob(binding), Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN. No machine-wide scope or insecure fallback.
        ok = call(ctypes.byref(value), None, ctypes.byref(entropy), None, None, 1, ctypes.byref(out))
        if not ok:
            raise ValueError("Windows 无法保护或读取密钥，请在当前账户重新设置 API Key。")
        return ctypes.string_at(out.buffer, out.length)
    finally:
        if out.buffer:
            ctypes.memset(out.buffer, 0, out.length)
            free(out.buffer)
        ctypes.memset(value.buffer, 0, value.length)


def _binding(config: dict) -> bytes:
    return f"PenMind|{config['provider']}|{config['endpoint']}".encode()


def _public(config: dict) -> dict:
    result = config.copy()
    ref = result.pop("credential")
    result["hasKey"] = bool(ref and _vault_path(ref).is_file())
    result["fingerprint"] = _fingerprint(config)
    return result


def settings() -> dict:
    with _lock, _db() as db:
        result = _public(_load(db))
        result["defaultPrompt"] = _default_prompt()
        result["prompts"] = [dict(row) for row in db.execute(
            "SELECT time,prompt FROM prompts ORDER BY id DESC"
        )]
        return result


def request_profile(fingerprint: str | None) -> tuple[dict, str]:
    with _lock, _db() as db:
        cfg = _load(db)
        public = _public(cfg)
        if fingerprint is not None and fingerprint != public["fingerprint"]:
            raise ValueError("模型配置已变更，请确认新的接收方和发送范围后重新解析。")
        if not public["hasKey"]:
            raise ValueError("请先在模型设置中保存 API Key。")
        try:
            raw = _vault_path(cfg["credential"]).read_bytes()
            key = _dpapi(raw, _binding(cfg), encrypt=False).decode("ascii")
        except (UnicodeError, OSError):
            raise ValueError("读取密钥失败，请在当前 Windows 用户下重新设置。") from None
        return public, key


class _Rates(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    input: float | None = Field(ge=0, le=1_000_000)
    output: float | None = Field(ge=0, le=1_000_000)
    cached: float | None = Field(ge=0, le=1_000_000)
    search: float | None = Field(ge=0, le=1_000_000)


class _Profile(BaseModel):
    model_config = ConfigDict(strict=True, str_strip_whitespace=True)
    provider: str
    endpoint: str = Field(max_length=500)
    model: str = Field(min_length=1, max_length=140, pattern=r"^[\w\-.:/]+$")
    concurrency: int = Field(ge=1, le=4)
    web: bool
    prices: _Rates
    prompt: str = Field(min_length=1, max_length=40000)


def _endpoint(value: str, provider: str) -> str:
    error = "请使用 HTTPS API 根地址，不含密钥、查询参数或本机地址。"
    if provider not in ("OpenAI", "OpenAI-compatible"):
        raise ValueError("请选择受支持的模型服务商。")
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::\d{1,5})?(?:/[\w.-]+)*/?", value, re.ASCII):
        raise ValueError(error)
    url = urlsplit(value)
    try:
        port = url.port
    except ValueError:
        raise ValueError(error) from None
    host = url.hostname or ""
    if (port == 0 or "." not in host or host.endswith((".local", ".localhost", ".internal", "."))
            or any(p in (".", "..") for p in url.path.split("/"))):
        raise ValueError(error)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if not host.split(".")[-1].isalpha():
            raise ValueError(error) from None
    else:
        if not ip.is_global:
            raise ValueError(error)
    base = f"https://{host}" + (f":{port}" if port and port != 443 else "")
    base += url.path.rstrip("/").removesuffix("/responses")
    if provider == "OpenAI" and base != OPENAI_BASE:
        raise ValueError("OpenAI 使用官方地址。自定义地址请选择 OpenAI 兼容服务。")
    return base


def configure(payload: dict) -> dict:
    """Commit the pointer only after the new protected credential is durable."""
    if not isinstance(payload, dict):
        raise ValueError("模型设置格式错误。")
    key = payload.get("key")
    if "key" in payload and (not isinstance(key, str) or not re.fullmatch(r"[!-~]{0,2048}", key)):
        raise ValueError("API Key 不能包含空格、换行或非英文符号。")
    with _lock:
        new_ref = None
        try:
            with _db() as db:
                old = _load(db)
                if "fingerprint" in payload and payload["fingerprint"] != _fingerprint(old):
                    raise ValueError("设置已被其他窗口修改，请重新打开后再保存。")
                try:
                    cfg = _Profile.model_validate(old | payload).model_dump()
                except ValidationError:
                    raise ValueError("请检查模型名、提示词、非负费率和并发数（1–4）。") from None
                cfg["endpoint"] = _endpoint(cfg["endpoint"], cfg["provider"])
                changed = any(cfg[k] != old[k] for k in ("provider", "endpoint"))
                if changed or cfg["model"] != old["model"]:
                    if cfg["prices"] == old["prices"]:
                        cfg["prices"] = (DEFAULT_RATES if cfg["provider"] == "OpenAI"
                                         and cfg["model"] == DEFAULT_MODEL else dict.fromkeys(DEFAULT_RATES))
                cfg["credential"] = None if changed or key == "" else old["credential"]
                if key:
                    wrapped = _dpapi(key.encode(), _binding(cfg), encrypt=True)
                    new_ref = uuid.uuid4().hex
                    target = _vault_path(new_ref)
                    target.parent.mkdir(exist_ok=True)
                    with target.open("xb") as file:
                        file.write(wrapped)
                        file.flush()
                        os.fsync(file.fileno())
                    cfg["credential"] = new_ref
                if cfg["prompt"] != old["prompt"]:
                    db.execute("INSERT INTO prompts(time,prompt) VALUES(?,?)", (_timestamp(), cfg["prompt"]))
                db.execute("UPDATE profile SET config=? WHERE id=1", (json.dumps(cfg),))
        except Exception:
            if new_ref:
                _vault_path(new_ref).unlink(missing_ok=True)
            raise
        if old["credential"] and cfg["credential"] != old["credential"]:
            _vault_path(old["credential"]).unlink(missing_ok=True)
        return settings()


def start_call(profile: dict, page_id: str, label: str) -> int:
    with _db() as db:
        return db.execute(
            "INSERT INTO calls(time,page_id,model,provider,fingerprint,rates,status)"
            " VALUES(?,?,?,?,?,?,?)",
            (_timestamp(), page_id, profile["model"], profile["provider"], profile["fingerprint"],
             json.dumps(profile["prices"]), label + " · 结果未知"),
        ).lastrowid


def finish_call(call: int, profile: dict, status: str, response: dict) -> None:
    # Only metering fields are persisted. No payload, response body, query or path.
    def count(val):
        return val if type(val) is int and 0 <= val < 10**12 else None

    meter = response.get("usage")
    meter = meter if isinstance(meter, dict) else {}
    details = meter.get("input_tokens_details")
    details = details if isinstance(details, dict) else {}
    inp, out = count(meter.get("input_tokens")), count(meter.get("output_tokens"))
    cache = count(details.get("cached_tokens", 0))
    results = response.get("output")
    searches = sum(1 for item in results if isinstance(item, dict)
                   and item.get("type") == "web_search_call") if isinstance(results, list) else 0
    cost, rates = None, profile["prices"]
    if None not in (inp, out, cache) and cache <= inp:
        units = dict(input=inp - cache, cached=cache, output=out, search=searches * 1_000_000)
        if all(not units[k] or rates[k] is not None for k in units):
            cost = round(sum(n * (rates[k] or 0) for k, n in units.items()) / 1_000_000, 10)
    else:
        status += " · 用量未知"
    with _db() as db:
        db.execute("UPDATE calls SET input=?,output=?,cached=?,searches=?,cost=?,status=? WHERE id=?",
                   (inp, out, cache, searches, cost, status, call))


def usage() -> dict:
    with _db() as db:
        return {"rows": [dict(r) for r in db.execute(
            "SELECT time,model,page_id,coalesce(input,0) input,coalesce(output,0) output,"
            "coalesce(cached,0) cached,coalesce(searches,0) searches,cost,status"
            " FROM calls ORDER BY id DESC"
        )]}
