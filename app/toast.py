"""Windows notifications for iPhone Bridge, with optional buttons and a reply box."""
import appicon
import winreg
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from winrt.windows.data.xml.dom import XmlDocument
from winrt.windows.ui.notifications import (ToastActivatedEventArgs, ToastNotification,
                                            ToastNotificationManager)

AUMID = "iPhoneBridge.App"
_live = []          # keep toast objects alive so their button callbacks can fire


def register():
    """Give Windows a name and icon for our notifications (per-user, no admin)."""
    key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{AUMID}")
    winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "iPhone Bridge")
    winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(appicon.path("png")))
    winreg.CloseKey(key)


def show(title, body="", buttons=(), reply_arg=None, on_action=None, group="msg"):
    """buttons: [(label, argument)]. reply_arg: adds a text box whose Send button reports
    (reply_arg, typed_text). on_action(argument, typed_text_or_None) runs on a Windows thread."""
    actions = ""
    if reply_arg:
        actions += '<input id="reply" type="text" placeHolderContent="Reply"/>'
        actions += f'<action content="Send" arguments={quoteattr(reply_arg)} hint-inputId="reply"/>'
    for label, arg in buttons:
        actions += f"<action content={quoteattr(label)} arguments={quoteattr(arg)}/>"
    xml = (f'<toast launch="open"><visual><binding template="ToastGeneric"><text>{escape(title)}</text>'
           f"<text>{escape(body)}</text></binding></visual>"
           + (f"<actions>{actions}</actions>" if actions else "") + "</toast>")
    doc = XmlDocument()
    doc.load_xml(xml)
    note = ToastNotification(doc)
    note.group = group

    def activated(sender, args):
        try:
            a = args.as_(ToastActivatedEventArgs)
            typed = None
            try:
                import winrt.windows.foundation as wf
                if a.user_input is not None and a.user_input.has_key("reply"):
                    typed = wf.IPropertyValue._from(a.user_input.lookup("reply")).get_string()
            except Exception:
                typed = None
            if on_action:
                on_action(a.arguments, typed)
        except Exception as e:
            print("toast action failed:", repr(e))

    if on_action:
        note.add_activated(activated)
    _live.append(note)
    del _live[:-30]
    ToastNotificationManager.create_toast_notifier_with_id(AUMID).show(note)
