"""iPhone Bridge desktop launcher.

Runs the local server with no console, opens the app in its own window, and
keeps an icon by the clock. Closing the window leaves the bridge running so
texts keep arriving; choose Quit from the icon to stop it.

Also handles "text this number" links (sms: and tel:), and the send-to-phone
shortcut (Ctrl+Alt+S asks first, the tray menu item sends directly).
"""
import asyncio
import ctypes
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote

HERE = Path(__file__).parent
os.chdir(HERE)
sys.path.insert(0, str(HERE))
import appicon  # noqa: E402
(HERE / "data").mkdir(exist_ok=True)
log = open(HERE / "data" / "bridge.log", "a", encoding="utf-8", buffering=1)
sys.stdout = sys.stderr = log

PORT = 8791
TOKEN_FILE = HERE / "data" / "token.txt"
BROWSERS = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]


def fail(text):
    ctypes.windll.user32.MessageBoxW(0, text, "iPhone Bridge", 0x10)


def bridge_windows():
    import win32gui
    found = []
    win32gui.EnumWindows(lambda h, _: found.append(h) if (
        win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "Chrome_WidgetWin_1"
        and win32gui.GetWindowText(h) == "iPhone Bridge") else None, None)
    return found


def tag_windows(wait=15):
    """Give the app window its own name, icon and start command, so pinning it to the
    taskbar pins iPhone Bridge and not the browser that draws the window."""
    try:
        from win32com.propsys import propsys, pscon
        exe = sys.executable.replace("python.exe", "pythonw.exe")
        values = ((pscon.PKEY_AppUserModel_RelaunchCommand, f'"{exe}" "{HERE / "launch.pyw"}"'),
                  (pscon.PKEY_AppUserModel_RelaunchDisplayNameResource, "iPhone Bridge"),
                  (pscon.PKEY_AppUserModel_RelaunchIconResource, f'{appicon.path("ico")},0'))
        end = time.time() + wait
        while time.time() < end:
            for h in bridge_windows():
                ps = propsys.SHGetPropertyStoreForWindow(h, propsys.IID_IPropertyStore)
                if ps.GetValue(values[0][0]).GetValue():
                    continue
                for k, v in values:
                    ps.SetValue(k, propsys.PROPVARIANTType(v))
                ps.Commit()
            time.sleep(1)
    except Exception as e:
        print("could not tag the window for pinning:", repr(e))


def open_window(extra=""):
    if not extra:                           # a window is already open: bring it forward
        try:
            import win32con
            import win32gui
            wins = bridge_windows()
            if wins:
                if win32gui.IsIconic(wins[0]):
                    win32gui.ShowWindow(wins[0], win32con.SW_RESTORE)
                ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)     # tap Alt so Windows allows the focus change
                ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)
                win32gui.SetForegroundWindow(wins[0])
                threading.Thread(target=tag_windows, args=(2,)).start()
                return
        except Exception as e:
            print("could not focus the open window:", repr(e))
    try:
        url = f"http://127.0.0.1:{PORT}/#t={TOKEN_FILE.read_text(encoding='utf-8').strip()}{extra}"
    except OSError:
        fail("iPhone Bridge is running but its access key file is missing. Quit it from the icon by the clock and start it again.")
        return
    exe = next((b for b in BROWSERS if os.path.exists(b)), None)
    if exe is None:
        import webbrowser
        webbrowser.open(url)
        return
    subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={HERE / 'data' / 'window-profile'}",
                      "--window-size=1150,780", "--no-first-run", "--no-default-browser-check"])
    threading.Thread(target=tag_windows).start()


def already_running():
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def link_extra(args):
    """Turn an sms:/tel: link from the command line into window parameters. A link can only
    open a conversation with the box filled in. It can never send or dial by itself."""
    link = next((a for a in args if re.match(r"(?i)^(sms|smsto|tel):", a)), None)
    if not link:
        return ""
    scheme, rest = link.split(":", 1)
    rest = rest.lstrip("/")
    target, _, query = rest.replace("&body=", "?body=", 1).partition("?")
    number = unquote(target).split(";")[0].split(",")[0].strip()
    if not re.fullmatch(r"\+?[\d ().\-]{3,24}", number):
        return ""
    extra = "&to=" + quote(number)
    body = parse_qs(query).get("body", [""])[0][:1000]
    if body and scheme.lower() != "tel":
        extra += "&body=" + quote(body)
    return extra


def register_links():
    """Offer iPhone Bridge to Windows as a handler for sms: and tel: links (per-user).
    Windows still asks the user which app to use; nothing is taken over."""
    import winreg
    pyw = Path(sys.executable).with_name("pythonw.exe")
    cmd = f'"{pyw}" "{HERE / "launch.pyw"}" "%1"'

    def put(path, values):
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, path)
        for name, val in values.items():
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, val)
        winreg.CloseKey(key)

    put(r"Software\Classes\iPhoneBridge.url", {"": "URL:iPhone Bridge", "URL Protocol": ""})
    put(r"Software\Classes\iPhoneBridge.url\DefaultIcon", {"": str(appicon.path("ico"))})
    put(r"Software\Classes\iPhoneBridge.url\shell\open\command", {"": cmd})
    put(r"Software\iPhoneBridge\Capabilities", {"ApplicationName": "iPhone Bridge",
                                               "ApplicationDescription": "Texts and calls through the iPhone"})
    put(r"Software\iPhoneBridge\Capabilities\URLAssociations", {"sms": "iPhoneBridge.url", "tel": "iPhoneBridge.url"})
    put(r"Software\RegisteredApplications", {"iPhoneBridge": r"Software\iPhoneBridge\Capabilities"})


def clipboard_text():
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    u.GetClipboardData.restype = ctypes.c_void_p
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    for _ in range(5):
        if u.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return ""
    try:
        h = u.GetClipboardData(13)          # CF_UNICODETEXT
        if not h:
            return ""
        p = k.GlobalLock(h)
        if not p:
            return ""
        try:
            return ctypes.wstring_at(p)
        finally:
            k.GlobalUnlock(h)
    finally:
        u.CloseClipboard()


def main():
    extra = link_extra(sys.argv[1:])
    if already_running():
        open_window(extra)
        return

    import pystray
    from PIL import Image
    import server
    import toast

    stop, started, failed = threading.Event(), threading.Event(), []

    def run_server():
        try:
            asyncio.run(server.serve(stop, started))
        except Exception as e:
            print("server stopped:", repr(e))
            failed.append(repr(e))
            started.set()

    threading.Thread(target=run_server, daemon=True).start()
    started.wait(20)
    if failed or not started.is_set():
        fail("iPhone Bridge could not start.\n\n" + (failed[0] if failed else "The server did not come up in time.")
             + "\n\nDetails are in app\\data\\bridge.log")
        return
    server.open_window_hook = open_window
    try:
        register_links()
    except Exception as e:
        print("could not register link handling:", repr(e))

    def send_clipboard():
        asyncio.run_coroutine_threadsafe(server.send_to_self(clipboard_text()), server.LOOP)

    def ask_send_clipboard():
        text = clipboard_text().strip()
        if not text:
            toast.show("iPhone Bridge", "The clipboard has no text to send.")
            return
        # Ask first: a stray keypress must not text whatever happens to be on the clipboard.
        toast.show("Send clipboard to your phone?", f"{len(text)} characters of text",
                   buttons=[("Send", "send"), ("Cancel", "cancel")],
                   on_action=lambda arg, typed: send_clipboard() if arg == "send" else None, group="clip")

    def hotkey_thread():
        u = ctypes.windll.user32
        if not u.RegisterHotKey(None, 1, 0x0002 | 0x0001 | 0x4000, ord("S")):      # Ctrl+Alt+S, no repeat
            print("Ctrl+Alt+S is taken by another program; use the tray menu instead")
            return
        from ctypes import wintypes
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:       # WM_HOTKEY
                try:
                    ask_send_clipboard()
                except Exception as e:
                    print("hotkey failed:", repr(e))

    threading.Thread(target=hotkey_thread, daemon=True).start()

    try:
        image = Image.open(appicon.path("png"))
    except OSError:
        image = Image.new("RGB", (64, 64), (28, 28, 30))

    icon = pystray.Icon("iphone-bridge", image, "iPhone Bridge", menu=pystray.Menu(
        pystray.MenuItem("Open iPhone Bridge", lambda: open_window(), default=True),
        pystray.MenuItem("Send clipboard to my phone", lambda: send_clipboard()),
        pystray.MenuItem("Test pop-up", lambda: toast.show("iPhone Bridge", "New message", on_action=server.toast_action)),
        pystray.MenuItem("Quit", lambda: (stop.set(), icon.stop()))))

    if "--background" not in sys.argv:      # started with Windows: sit by the clock, no window
        open_window(extra)
    icon.run()
    stop.set()
    time.sleep(1.5)                         # let the server close the phone session cleanly


if __name__ == "__main__":
    main()
