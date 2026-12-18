"""iPhone Bridge local server.

Normal use: open the iPhone Bridge shortcut (launch.pyw). For a console with
error output: python server.py

Listens on this PC only (127.0.0.1). Nothing leaves the machine except the
Bluetooth traffic to the paired iPhone.
"""
import appicon
import asyncio
import json
import re
import secrets
import sqlite3
import sys
import time
from pathlib import Path

from aiohttp import web

import calls
import drop
import phone
import toast

PORT = 8791
HERE = Path(__file__).parent
DATA = HERE / "data"
DB = DATA / "messages.db"
TOKEN_FILE = DATA / "token.txt"
TOKEN = secrets.token_urlsafe(32)   # handed to our own window in the URL fragment, never served by a URL
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
ORIGINS = {f"http://{h}" for h in HOSTS}
MAX_TEXT = 1000                     # hard cap on one outgoing text, in characters

db = None
bt_lock = asyncio.Lock()
poll = {"ok": False, "error": None, "last": 0}
poll_now = None        # asyncio.Event: wakes the inbox loop for an immediate poll
open_window_hook = None  # set by the tray app: open_window_hook(extra) opens the app window
LOOP = None             # the server's event loop, for callbacks arriving on other threads
markread = {"supported": None}      # None = not tried yet
recent_sends = {}       # idempotency id -> time, so one composed text can only go out once
_names = None           # normalized number -> contact name


class NeedConfirm(Exception):
    pass


# ---------- storage ----------

def init_db():
    global db
    DATA.mkdir(exist_ok=True)
    db = sqlite3.connect(DB)
    db.execute("""CREATE TABLE IF NOT EXISTS messages(
        id INTEGER PRIMARY KEY, ts REAL, direction TEXT, peer TEXT, number TEXT,
        body TEXT, phone_date TEXT, UNIQUE(direction, peer, body, phone_date))""")
    cols = {r[1] for r in db.execute("PRAGMA table_info(messages)")}
    if "nkey" not in cols:      # threads are keyed by number so a reply can only go where the text came from
        db.execute("ALTER TABLE messages ADD COLUMN nkey TEXT")
        for mid, number, peer in db.execute("SELECT id, number, peer FROM messages").fetchall():
            db.execute("UPDATE messages SET nkey=? WHERE id=?", (phone.norm(number) or peer, mid))
    if "phone_read" not in cols:
        db.execute("ALTER TABLE messages ADD COLUMN phone_read INTEGER DEFAULT 1")
    db.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)")
    # incoming texts the user deleted here: remembered so the phone's copy is not imported again
    db.execute("CREATE TABLE IF NOT EXISTS deleted_in(phone_date TEXT PRIMARY KEY)")
    db.execute("CREATE INDEX IF NOT EXISTS by_key ON messages(nkey, ts)")
    db.execute("""CREATE TABLE IF NOT EXISTS thread_state(
        nkey TEXT PRIMARY KEY, hidden INTEGER DEFAULT 0, pinned INTEGER DEFAULT 0,
        muted INTEGER DEFAULT 0, read_ts REAL DEFAULT 0)""")
    if "blocked" not in {r[1] for r in db.execute("PRAGMA table_info(thread_state)")}:
        db.execute("ALTER TABLE thread_state ADD COLUMN blocked INTEGER DEFAULT 0")
    db.execute("""CREATE TABLE IF NOT EXISTS scheduled(
        id INTEGER PRIMARY KEY, number TEXT, text TEXT, send_at REAL, status TEXT DEFAULT 'pending', note TEXT)""")
    # a send that was in flight when the app last stopped: outcome unknown, never retried
    db.execute("UPDATE scheduled SET status='unknown', note='App stopped during the send. Check the phone.' WHERE status='sending'")
    db.commit()


def store(direction, number, body, phone_date=None, ts=None, phone_read=1):
    key = phone.norm(number) or number
    db.execute("INSERT OR IGNORE INTO messages(ts,direction,peer,number,body,phone_date,nkey,phone_read) VALUES(?,?,?,?,?,?,?,?)",
               (ts or time.time(), direction, key, number, body, phone_date or str(time.time()), key, phone_read))
    db.commit()


DEFAULTS = {"my_number": "", "popup_preview": "", "call_audio_pc": "1"}


def setting(key):
    r = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else DEFAULTS.get(key, "")


def set_setting(key, value):
    db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, value))
    db.commit()


# ---------- notifications ----------

def open_window(extra=""):
    if open_window_hook:
        open_window_hook(extra)
    else:
        import webbrowser
        webbrowser.open(window_url() + extra)


def _on_loop(coro):
    if LOOP is not None:
        asyncio.run_coroutine_threadsafe(coro, LOOP)


def toast_action(arg, typed):
    """Runs on a Windows thread when a notification or one of its buttons is used."""
    from urllib.parse import quote
    kind, _, val = (arg or "open").partition(":")
    if kind == "reply" and typed and typed.strip():
        _on_loop(reply_from_toast(val, typed))
    elif kind in ("answer", "decline"):
        _on_loop(call_from_toast(val, kind))
    elif kind in ("open", "reply") and val:
        open_window("&to=" + quote(val))
    else:
        open_window()


async def reply_from_toast(number, text):
    try:
        to, warning = check_destination(number)
        if warning or len(text) > MAX_TEXT:
            raise RuntimeError("Open the app to send this one")
        async with bt_lock:
            await phone.send_text(to, text)
        store("out", to, text)
    except Exception as e:
        toast.show("iPhone Bridge", "Reply not sent. " + (str(e) if isinstance(e, RuntimeError) else "Open the app and try again."),
                   on_action=toast_action)


async def call_from_toast(call_id, kind):
    try:
        await calls.action(call_id, kind)
    except Exception as e:
        print("call action from notification failed:", repr(e))


def notify_text(number, body):
    try:
        if setting("popup_preview"):
            toast.show(name_for(number), body[:300], buttons=[("Open", "open:" + number)],
                       reply_arg="reply:" + number, on_action=toast_action)
        else:                       # no sender or text: pop-ups can show on the lock screen
            toast.show("iPhone Bridge", "New message", on_action=toast_action)
    except Exception as e:
        print("notification failed:", repr(e))


def notify_call(call_id, number, name):
    try:
        who = names().get(phone.norm(number)) or name or number or "Unknown caller"
        toast.show("Incoming call", who, buttons=[("Answer on PC", "answer:" + call_id), ("Decline", "decline:" + call_id)],
                   on_action=toast_action, group="call")
    except Exception as e:
        print("call notification failed:", repr(e))


async def send_to_self(text):
    """Text the given words to the user's own number (the send-to-phone shortcut)."""
    try:
        text = (text or "").strip()
        if not text:
            raise RuntimeError("The clipboard has no text")
        if len(text) > MAX_TEXT:
            raise RuntimeError(f"The clipboard text is {len(text)} characters. The limit is {MAX_TEXT}.")
        mine = setting("my_number")
        if not mine:
            raise RuntimeError("Set your own number in the app's Settings first")
        to, warning = check_destination(mine)
        if warning:
            raise RuntimeError("Your saved number needs checking in Settings")
        async with bt_lock:
            await phone.send_text(to, text)
        store("out", to, text)
        toast.show("iPhone Bridge", "Sent to your phone", on_action=toast_action)
    except Exception as e:
        toast.show("iPhone Bridge", "Not sent to your phone. " + (str(e) if isinstance(e, RuntimeError) else repr(e)),
                   on_action=toast_action)


async def mark_thread_read(key, since):
    """Tell the phone the texts in this thread have been read. Stops trying if the phone refuses."""
    if markread["supported"] is False:
        return
    rows = db.execute("SELECT id, phone_date FROM messages WHERE nkey=? AND direction='in' AND phone_read=0 AND ts>=?",
                      (key, since - 1)).fetchall()
    if not rows:
        return
    try:
        async with bt_lock:
            await phone.mark_read([h for _, h in rows])
        markread["supported"] = True
        db.executemany("UPDATE messages SET phone_read=1 WHERE id=?", [(i,) for i, _ in rows])
        db.commit()
    except phone.ObexError as e:
        markread["supported"] = False
        markread["error"] = str(e)
    except Exception as e:
        markread["error"] = repr(e)


def state_of(key):
    r = db.execute("SELECT hidden,pinned,muted,read_ts,blocked FROM thread_state WHERE nkey=?", (key,)).fetchone()
    return dict(zip(("hidden", "pinned", "muted", "read_ts", "blocked"), r or (0, 0, 0, 0, 0)))


def set_state(key, **changes):
    db.execute("INSERT OR IGNORE INTO thread_state(nkey) VALUES(?)", (key,))
    for col, val in changes.items():
        if col in ("hidden", "pinned", "muted", "read_ts", "blocked"):
            db.execute(f"UPDATE thread_state SET {col}=? WHERE nkey=?", (val, key))
    db.commit()


def names():
    global _names
    if _names is None:
        _names = {}
        try:
            for c in json.loads(phone.CONTACTS_FILE.read_text(encoding="utf-8")):
                for p in c["phones"]:
                    _names.setdefault(phone.norm(p["number"]), c["name"])
        except (OSError, ValueError, KeyError, TypeError):
            pass                # no cache or a damaged one: fall back to bare numbers
    return _names


def name_for(number):
    return names().get(phone.norm(number)) or number


# ---------- destination checks ----------

def check_destination(number):
    """Return (clean_number, warning or None). Raises for anything that is not a phone number."""
    s = (number or "").strip()
    if not re.fullmatch(r"\+?[\d ().\-]{3,24}", s):
        raise RuntimeError("That does not look like a phone number")
    d = re.sub(r"\D", "", s)
    if not 3 <= len(d) <= 15:
        raise RuntimeError("That does not look like a phone number")
    if s.startswith("+") and not d.startswith("1"):
        return s, f"{s} is an international number. Your carrier may charge for it."
    if len(d) == 10 or (len(d) == 11 and d[0] == "1"):
        if phone.norm(s)[:3] in ("900", "976"):
            return s, f"{s} is a premium-rate number that bills per call or text."
        return s, None
    if len(d) in (5, 6):
        return s, f"{s} is a short code. Some short codes start paid subscriptions."
    return s, f"{s} is not a standard US number. Check it before going on."


# ---------- inbox polling ----------

async def inbox_loop(app):
    global poll_now
    poll_now = asyncio.Event()

    async def run():
        seen = None
        while True:
            try:
                known = {r[0] for r in db.execute("SELECT phone_date FROM messages WHERE direction='in' UNION SELECT phone_date FROM deleted_in")}
                async with bt_lock:
                    new = await phone.fetch_inbox(known)
                for m in new:
                    store("in", m["number"], m["body"], m["handle"], m["ts"], 1 if m.get("read") else 0)
                    key = phone.norm(m["number"]) or m["number"]
                    st = state_of(key)
                    if st["hidden"] and not st["blocked"] and m["ts"] > st["read_ts"]:
                        set_state(key, hidden=0)        # a hidden thread comes back when a new text arrives
                    if not st["muted"] and not st["blocked"] and poll["last"] and time.time() - m["ts"] < 600:
                        notify_text(m["number"], m["body"])
                poll.update(ok=True, error=None, last=time.time())
                li = phone.listing
                sig = (li["count"], li["newest"], len(new))
                if sig != seen:     # log only when the phone's offer changes, not every 5 seconds
                    seen = sig
                    newest = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(li["newest"])) if li["newest"] else "none"
                    print(f"{time.strftime('%H:%M:%S')} inbox: phone lists {li['count']} texts, newest {newest}, {len(new)} new to us", flush=True)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                poll.update(ok=False, error=str(e) if isinstance(e, RuntimeError) else repr(e))
            try:
                await asyncio.wait_for(poll_now.wait(), 5 if poll["ok"] else 15)
            except asyncio.TimeoutError:
                pass
            poll_now.clear()
    task = asyncio.create_task(run())
    yield
    task.cancel()


# ---------- scheduled sends ----------

async def schedule_loop(app):
    async def run():
        while True:
            try:
                now = time.time()
                due = db.execute("SELECT id, number, text, send_at FROM scheduled WHERE status='pending' AND send_at<=?",
                                 (now,)).fetchall()
                for sid, number, text, send_at in due:
                    if now - send_at > 900:
                        db.execute("UPDATE scheduled SET status='missed', note='The app was not running at the set time.' WHERE id=?", (sid,))
                        db.commit()
                        continue
                    # mark first, so nothing can ever send this row a second time
                    db.execute("UPDATE scheduled SET status='sending' WHERE id=?", (sid,))
                    db.commit()
                    try:
                        async with bt_lock:
                            await phone.send_text(number, text)
                        store("out", number, text)
                        db.execute("UPDATE scheduled SET status='sent' WHERE id=?", (sid,))
                    except Exception as e:
                        db.execute("UPDATE scheduled SET status='failed', note=? WHERE id=?", (str(e)[:300], sid))
                    db.commit()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            await asyncio.sleep(15)
    task = asyncio.create_task(run())
    yield
    task.cancel()


# ---------- web layer ----------

@web.middleware
async def security(request, handler):
    # Host check stops a hostile web page from reaching us under its own name (DNS rebinding).
    if request.host not in HOSTS:
        return web.Response(status=403, text="forbidden")
    origin = request.headers.get("Origin")
    if origin is not None and origin not in ORIGINS:
        return web.Response(status=403, text="forbidden")
    try:
        resp = await handler(request)
    except web.HTTPException as e:
        resp = e
    resp.headers.update({
        "Cache-Control": "no-store, private", "Pragma": "no-cache",
        "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                   "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                                   "form-action 'none'"})
    return resp


def guard(handler):
    async def wrapped(request):
        if not secrets.compare_digest(request.headers.get("X-Bridge-Token", ""), TOKEN):
            return web.json_response({"error": "bad token"}, status=403)
        try:
            return web.json_response(await handler(request))
        except NeedConfirm as e:
            return web.json_response({"confirm": str(e)}, status=409)
        except Exception as e:
            msg = str(e) if isinstance(e, RuntimeError) else repr(e)
            return web.json_response({"error": msg}, status=500)
    return wrapped


async def index(request):
    return web.FileResponse(HERE / "static" / "index.html")


async def photo(request):
    name = request.match_info["name"]
    path = phone.PHOTOS / f"{name}.jpg"
    if not re.fullmatch(r"[0-9a-f]{24}", name) or not path.exists():
        raise web.HTTPNotFound()
    return web.FileResponse(path)


async def icon(request):
    return web.FileResponse(appicon.path("png"))


@guard
async def api_status(request):
    s = await phone.status()
    s["listening"] = poll["ok"]
    s["listen_error"] = poll["error"]
    li = phone.listing
    s["inbox_listing"] = {"count": li["count"], "newest": li["newest"], "checked": li["at"]}
    s["mark_read"] = markread
    return s


@guard
async def api_settings(request):
    if request.method == "POST":
        data = await request.json()
        if "my_number" in data:
            mine = str(data["my_number"]).strip()
            if mine:
                mine, warning = check_destination(mine)
                if warning:
                    raise RuntimeError("Use a standard 10-digit US mobile number here")
            set_setting("my_number", mine)
        for k in ("popup_preview", "call_audio_pc"):
            if k in data:
                set_setting(k, "1" if data[k] else "")
        calls.auto_pc = bool(setting("call_audio_pc"))
    return {k: setting(k) for k in DEFAULTS}


@guard
async def api_call(request):
    out = dict(calls.state)
    out["calls"] = [dict(c, name=names().get(phone.norm(c["number"])) or c["name"] or c["number"] or "Unknown")
                    for c in calls.state["calls"]]
    return out


@guard
async def api_call_action(request):
    data = await request.json()
    await calls.action(str(data["id"]), str(data["action"]), str(data.get("key", "")))
    return {"ok": True}


@guard
async def api_reconnect(request):
    async with bt_lock:
        await phone.reconnect()
    poll_now.set()
    return {"ok": True}


@guard
async def api_drop(request):
    if request.method == "POST":
        what = request.match_info["what"]
        if what == "start":
            return await drop.start()
        if what == "stop":
            return await drop.stop()
        if what == "offer":
            return await drop.offer(request)
        raise RuntimeError("Unknown file drop action")
    return drop.public()


@guard
async def api_contacts(request):
    global _names
    async with bt_lock:
        people = await phone.contacts(refresh=request.query.get("refresh") == "1")
    _names = None
    return people


@guard
async def api_threads(request):
    rows = db.execute("""SELECT m.nkey, m.number, m.body, m.ts, m.direction FROM messages m
                         WHERE m.id = (SELECT id FROM messages WHERE nkey = m.nkey ORDER BY ts DESC, id DESC LIMIT 1)
                         ORDER BY m.ts DESC""").fetchall()
    out = []
    for k, n, b, t, d in rows:
        st = state_of(k)
        unread = db.execute("SELECT COUNT(*) FROM messages WHERE nkey=? AND direction='in' AND ts>?",
                            (k, st["read_ts"])).fetchone()[0]
        out.append({"key": k, "name": name_for(n), "number": n, "last": b, "ts": t, "direction": d,
                    "unread": unread, "hidden": st["hidden"], "pinned": st["pinned"], "muted": st["muted"],
                    "blocked": st["blocked"]})
    out.sort(key=lambda r: (-r["pinned"], -r["ts"]))
    return out


@guard
async def api_thread(request):
    key = phone.norm(request.query["number"]) or request.query["number"]
    rows = db.execute("SELECT id,ts,direction,body FROM messages WHERE nkey=? ORDER BY ts, id", (key,)).fetchall()
    return [{"id": i, "ts": t, "direction": d, "body": b} for i, t, d, b in rows]


@guard
async def api_thread_state(request):
    data = await request.json()
    key = phone.norm(data["number"]) or data["number"]
    changes = {k: int(bool(data[k])) for k in ("hidden", "pinned", "muted", "blocked") if k in data}
    if data.get("read"):
        asyncio.ensure_future(mark_thread_read(key, 0))
        changes["read_ts"] = time.time()
    set_state(key, **changes)
    return state_of(key)


@guard
async def api_delete_thread(request):
    """Remove a conversation from this app only. The phone is not touched."""
    data = await request.json()
    key = phone.norm(data["number"]) or data["number"]
    db.execute("INSERT OR IGNORE INTO deleted_in(phone_date) SELECT phone_date FROM messages WHERE nkey=? AND direction='in'", (key,))
    n = db.execute("DELETE FROM messages WHERE nkey=?", (key,)).rowcount
    if not state_of(key)["blocked"]:
        db.execute("DELETE FROM thread_state WHERE nkey=?", (key,))
    db.commit()
    return {"deleted": n}


@guard
async def api_delete_message(request):
    data = await request.json()
    r = db.execute("SELECT direction, phone_date FROM messages WHERE id=?", (int(data["id"]),)).fetchone()
    if r:
        if r[0] == "in":
            db.execute("INSERT OR IGNORE INTO deleted_in(phone_date) VALUES(?)", (r[1],))
        db.execute("DELETE FROM messages WHERE id=?", (int(data["id"]),))
        db.commit()
    return {"deleted": 1 if r else 0}


@guard
async def api_search(request):
    q = request.query.get("q", "").strip()
    if len(q) < 2:
        return []
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = db.execute("""SELECT nkey, number, body, ts, direction FROM messages
                         WHERE body LIKE ? ESCAPE '\\' ORDER BY ts DESC LIMIT 40""", (like,)).fetchall()
    return [{"key": k, "name": name_for(n), "number": n, "body": b, "ts": t, "direction": d}
            for k, n, b, t, d in rows]


@guard
async def api_send(request):
    data = await request.json()
    to, text = checked_text(data)
    send_id = str(data.get("id") or "")
    if not send_id:
        raise RuntimeError("Missing send id")
    now = time.time()
    for k in [k for k, t in recent_sends.items() if now - t > 3600]:
        del recent_sends[k]
    if send_id in recent_sends:
        return {"ok": True, "duplicate": True}
    recent_sends[send_id] = now
    async with bt_lock:
        await phone.send_text(to, text)
    store("out", to, text)
    return {"ok": True}


def checked_text(data):
    text = str(data.get("text", ""))
    to, warning = check_destination(data.get("number"))
    if not text.strip():
        raise RuntimeError("The message is empty")
    if len(text) > MAX_TEXT:
        raise RuntimeError(f"That message is {len(text)} characters. The limit here is {MAX_TEXT}.")
    if warning and not data.get("confirm"):
        raise NeedConfirm(warning + " Send anyway?")
    return to, text


@guard
async def api_schedule(request):
    data = await request.json()
    to, text = checked_text(data)
    send_at = float(data["send_at"])
    if not time.time() + 30 < send_at < time.time() + 366 * 86400:
        raise RuntimeError("Pick a time at least a minute from now and within a year")
    if db.execute("SELECT COUNT(*) FROM scheduled WHERE status='pending'").fetchone()[0] >= 50:
        raise RuntimeError("There are already 50 texts waiting. Cancel some first.")
    db.execute("INSERT INTO scheduled(number,text,send_at) VALUES(?,?,?)", (to, text, send_at))
    db.commit()
    return {"ok": True}


@guard
async def api_scheduled(request):
    rows = db.execute("""SELECT id, number, text, send_at, status, note FROM scheduled
                         WHERE status='pending' OR send_at > ? ORDER BY send_at""", (time.time() - 7 * 86400,)).fetchall()
    return [{"id": i, "key": phone.norm(n) or n, "number": n, "text": t, "send_at": a, "status": st, "note": no}
            for i, n, t, a, st, no in rows]


@guard
async def api_schedule_cancel(request):
    data = await request.json()
    cur = db.execute("UPDATE scheduled SET status='cancelled' WHERE id=? AND status='pending'", (int(data["id"]),))
    db.commit()
    return {"ok": cur.rowcount == 1}


@guard
async def api_calls(request):
    async with bt_lock:
        calls = await phone.call_history()
    for c in calls:
        c["name"] = names().get(phone.norm(c["number"])) or c["name"] or c["number"]
    return calls


@guard
async def api_export(request):
    from datetime import datetime
    number = request.query.get("number", "")
    if number:
        key = phone.norm(number) or number
        rows = db.execute("SELECT ts,direction,number,body FROM messages WHERE nkey=? ORDER BY ts,id", (key,)).fetchall()
        label = re.sub(r"[^\w -]", "", name_for(number)).strip() or key
    else:
        rows = db.execute("SELECT ts,direction,number,body FROM messages ORDER BY nkey,ts,id").fetchall()
        label = "all conversations"
    lines = [f"[{datetime.fromtimestamp(t):%Y-%m-%d %H:%M}] {'Me to ' + name_for(n) if d == 'out' else name_for(n)}: {b}"
             for t, d, n, b in rows]
    return {"filename": f"iPhone Bridge - {label} - {datetime.now():%Y-%m-%d}.txt", "text": "\r\n".join(lines)}


@guard
async def api_dial(request):
    data = await request.json()
    to, warning = check_destination(data.get("number"))
    if warning and not data.get("confirm"):
        raise NeedConfirm(warning + " Call anyway?")
    await phone.dial(to, str(data.get("name", ""))[:80])
    return {"ok": True}


async def calls_loop(app):
    calls.on_incoming = notify_call
    calls.auto_pc = bool(setting("call_audio_pc"))
    task = asyncio.create_task(calls.loop_forever())
    yield
    task.cancel()
    calls.bridge.stop()
    await drop.stop()


def build_app():
    init_db()
    app = web.Application(middlewares=[security], client_max_size=64 * 1024)
    app.cleanup_ctx.append(inbox_loop)
    app.cleanup_ctx.append(schedule_loop)
    app.cleanup_ctx.append(calls_loop)
    app.add_routes([web.get("/", index), web.get("/icon.png", icon), web.get("/photo/{name}", photo),
                    web.post("/api/schedule", api_schedule), web.get("/api/scheduled", api_scheduled),
                    web.post("/api/schedule_cancel", api_schedule_cancel), web.get("/api/calls", api_calls),
                    web.get("/api/export", api_export), web.get("/api/settings", api_settings),
                    web.post("/api/settings", api_settings), web.get("/api/call", api_call),
                    web.post("/api/call_action", api_call_action), web.get("/api/drop", api_drop),
                    web.post("/api/drop/{what}", api_drop), web.get("/api/status", api_status),
                    web.get("/api/contacts", api_contacts), web.get("/api/threads", api_threads),
                    web.get("/api/thread", api_thread), web.post("/api/send", api_send),
                    web.post("/api/thread_state", api_thread_state),
                    web.post("/api/delete_thread", api_delete_thread), web.post("/api/delete_message", api_delete_message), web.get("/api/search", api_search),
                    web.post("/api/dial", api_dial), web.post("/api/reconnect", api_reconnect)])
    return app


def window_url():
    return f"http://127.0.0.1:{PORT}/#t={TOKEN}"


async def serve(stop_event=None, started=None):
    """Run the server on the current event loop until stop_event is set (or forever)."""
    global LOOP
    LOOP = asyncio.get_running_loop()
    try:
        toast.register()
    except Exception as e:
        print("could not register notifications:", repr(e))
    runner = web.AppRunner(build_app())
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", PORT).start()
    TOKEN_FILE.write_text(TOKEN, encoding="utf-8")
    if started is not None:
        started.set()
    try:
        if stop_event is None:
            await asyncio.Event().wait()
        else:
            while not stop_event.is_set():
                await asyncio.sleep(0.5)
    finally:
        await runner.cleanup()


def main():
    import threading
    import webbrowser
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8")
        print(f"iPhone Bridge running on http://127.0.0.1:{PORT} (opening a browser window)", flush=True)
    threading.Timer(2.0, lambda: webbrowser.open(window_url())).start()
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
