"""File drop between the PC and the phone over the home network.

Off until switched on from the app window. While on, a second small server
listens on this PC's network address at a long random path. The phone opens
that address (by scanning the QR code) to upload files to the PC or download
files the PC has offered. It switches itself off after 15 idle minutes.

Plain HTTP on the local network: use it on a network you trust.
"""
import asyncio
import base64
import html
import io
import os
import re
import secrets
import socket
import time
from pathlib import Path

from aiohttp import web

PORT = 8792
IDLE_SECONDS = 15 * 60
MAX_FILE = 4 * 1024 ** 3
INBOX = Path.home() / "Downloads" / "iPhone Bridge"
OUTBOX = Path(__file__).parent / "data" / "drop_out"

state = {"on": False, "url": None, "token": None, "last": 0.0, "received": [], "offered": {}}
_runner = None
_watch = None


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))       # no packet is sent; this only picks the outbound interface
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def safe_name(name):
    name = os.path.basename((name or "file").replace("\\", "/"))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "file"
    return name[:150]


def unique(folder, name):
    path, n = folder / name, 1
    stem, ext = os.path.splitext(name)
    while path.exists():
        n += 1
        path = folder / f"{stem} ({n}){ext}"
    return path


async def save_stream(field, path):
    size = 0
    try:
        with open(path, "wb") as f:
            while True:
                chunk = await field.read_chunk(256 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_FILE:
                    raise web.HTTPRequestEntityTooLarge(max_size=MAX_FILE, actual_size=size)
                f.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return size


PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>iPhone Bridge file drop</title><style>body{font:17px -apple-system,system-ui,sans-serif;margin:0;padding:22px;background:#f4f5f7;color:#1c2330}
h1{font-size:20px}section{background:#fff;border-radius:14px;padding:16px;margin:14px 0}button,a.b{display:block;width:100%%;box-sizing:border-box;text-align:center;
font:inherit;padding:13px;border-radius:12px;border:0;background:#0a84ff;color:#fff;text-decoration:none;margin-top:10px}input{font:inherit;width:100%%}
li{margin:8px 0;word-break:break-all}p{color:#6a7383;font-size:14px}</style></head><body><h1>iPhone Bridge file drop</h1>
<section><b>Send to the PC</b><form method="post" action="up" enctype="multipart/form-data"><p>Photos, videos or files. They land in Downloads, iPhone Bridge.</p>
<input type="file" name="f" multiple><button>Send</button></form>%s</section>
<section><b>From the PC</b>%s</section></body></html>"""


def _check(request):
    if not state["on"] or not secrets.compare_digest(request.match_info.get("token", ""), state["token"] or "x"):
        raise web.HTTPNotFound()
    state["last"] = time.time()


async def page(request):
    _check(request)
    done = request.query.get("ok")
    msg = f"<p>Received {html.escape(done)} file(s).</p>" if done and done.isdigit() else ""
    files = "".join(f'<li><a href="f/{fid}">{html.escape(v["name"])}</a></li>' for fid, v in state["offered"].items())
    files = f"<ul>{files}</ul>" if files else "<p>Nothing offered yet. Add files in the iPhone Bridge window, then reload.</p>"
    return web.Response(text=PAGE % (msg, files), content_type="text/html", headers={"Cache-Control": "no-store"})


async def upload(request):
    _check(request)
    INBOX.mkdir(parents=True, exist_ok=True)
    count = 0
    async for field in await request.multipart():
        if field.name != "f" or not field.filename:
            continue
        path = unique(INBOX, safe_name(field.filename))
        size = await save_stream(field, path)
        if size == 0:
            path.unlink(missing_ok=True)
            continue
        state["received"].append({"name": path.name, "size": size, "ts": time.time()})
        count += 1
    state["last"] = time.time()
    raise web.HTTPSeeOther(f"./?ok={count}")


async def download(request):
    _check(request)
    item = state["offered"].get(request.match_info["fid"])
    if item is None or not Path(item["path"]).exists():
        raise web.HTTPNotFound()
    return web.FileResponse(item["path"], headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + __import__("urllib.parse").parse.quote(item["name"]),
        "Cache-Control": "no-store"})


def qr_data_uri(text):
    import qrcode
    img = qrcode.make(text, box_size=6, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def clear_outbox():
    state["offered"] = {}
    if OUTBOX.exists():
        for f in OUTBOX.iterdir():
            f.unlink(missing_ok=True)


async def start():
    global _runner, _watch
    if state["on"]:
        state["last"] = time.time()
        return public()
    ip = lan_ip()
    if not ip or ip.startswith("127."):
        raise RuntimeError("This PC has no network address the phone could reach")
    token = secrets.token_urlsafe(24)
    app = web.Application(client_max_size=1024 * 1024)
    app.add_routes([web.get("/{token}/", page), web.post("/{token}/up", upload), web.get("/{token}/f/{fid}", download)])
    _runner = web.AppRunner(app)
    await _runner.setup()
    try:
        await web.TCPSite(_runner, ip, PORT).start()
    except OSError as e:
        await _runner.cleanup()
        _runner = None
        raise RuntimeError(f"Could not open the file drop port: {e}") from e
    state.update(on=True, token=token, url=f"http://{ip}:{PORT}/{token}/", last=time.time(), received=[])
    _watch = asyncio.create_task(_idle_watch())
    return public()


async def _idle_watch():
    while state["on"]:
        await asyncio.sleep(20)
        if time.time() - state["last"] > IDLE_SECONDS:
            await stop()
            return


async def stop():
    global _runner
    runner, _runner = _runner, None
    state.update(on=False, url=None, token=None)
    clear_outbox()
    if runner is not None:
        await runner.cleanup()
    return public()


def public():
    out = {"on": state["on"], "url": state["url"], "received": state["received"][-30:], "folder": str(INBOX),
           "offered": [{"id": k, "name": v["name"], "size": v["size"]} for k, v in state["offered"].items()],
           "minutes_left": max(0, int((IDLE_SECONDS - (time.time() - state["last"])) / 60)) if state["on"] else 0}
    if state["on"]:
        out["qr"] = qr_data_uri(state["url"])
    return out


async def offer(request):
    """Called by the local window (already token-checked): take uploaded files and offer them to the phone."""
    if not state["on"]:
        raise RuntimeError("Turn file drop on first")
    OUTBOX.mkdir(parents=True, exist_ok=True)
    async for field in await request.multipart():
        if field.name != "f" or not field.filename:
            continue
        name = safe_name(field.filename)
        fid = secrets.token_hex(8)
        path = OUTBOX / fid
        size = await save_stream(field, path)
        state["offered"][fid] = {"name": name, "path": str(path), "size": size}
    state["last"] = time.time()
    return public()
