"""Call control and call audio through the Windows calling interface.

Watches the iPhone's phone line for calls, exposes answer / decline / hang up /
mute / keypad / audio routing, and (when the call's audio is on this PC) pumps
sound between the phone's hands-free audio devices and the PC's headset.

NOTE 2026-12-18: the owner placed an outgoing call and answered an incoming one from its pop-up.
Both had two-way sound on the PC. Windows routed the sound itself. The Bridge pump could not
find hands-free devices and is no longer started. Mute, keypad and moving audio back to the
phone have not been tried.
"""
import asyncio
import os
import threading
import time

from winrt.windows.applicationmodel.calls import (PhoneCall, PhoneCallAudioDevice, PhoneCallManager,
                                                  PhoneLine)

STATUS = {0: "lost", 1: "incoming", 2: "dialing", 3: "talking", 4: "held", 5: "ended"}
AUDIO = {0: "unknown", 1: "pc", 2: "phone"}

state = {"calls": [], "error": None, "audio": "off", "audio_error": None}
_calls = {}             # call id -> PhoneCall
on_incoming = None      # callback(call_id, number, name) for a newly ringing call
auto_pc = True          # move call audio to this PC automatically when a call connects
_seen_incoming = set()
_auto_tried = set()
_last = {}              # call id -> last logged (status, audio, muted), for the call log
_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "calls.log")


def _log(text):
    """One line per change in a call, without numbers or names, so a test call leaves a trace."""
    try:
        with open(_LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except Exception:
        pass


async def _line():
    store = await PhoneCallManager.request_store_async()
    return await PhoneLine.from_id_async(await store.get_default_line_async())


async def poll_once():
    line = await _line()
    if line is None:
        state.update(calls=[], error="No phone line")
        return
    res = await line.get_all_active_phone_calls_async()
    found, out = {}, []
    lst = res.all_active_phone_calls
    for i in range(lst.size if lst is not None else 0):
        call = lst.get_at(i)
        cid = call.call_id
        found[cid] = call
        number = name = ""
        try:
            info = call.get_phone_call_info()
            pi = info.call_info
            number, name = pi.phone_number or "", pi.display_name or ""
        except Exception:
            pass
        st = STATUS.get(int(call.status), "unknown")
        out.append({"id": cid, "status": st, "number": number, "name": name,
                    "muted": bool(call.is_muted), "audio": AUDIO.get(int(call.audio_device), "unknown")})
        snap = (st, out[-1]["audio"], out[-1]["muted"])
        if _last.get(cid) != snap:
            _last[cid] = snap
            _log("call %s: %s, audio on %s%s, number %s" % (cid, st, snap[1], ", muted" if snap[2] else "",
                                                          "known" if number else "not reported"))
        if st == "incoming" and cid not in _seen_incoming:
            _seen_incoming.add(cid)
            if on_incoming:
                try:
                    on_incoming(cid, number, name)
                except Exception:
                    pass
        if auto_pc and st in ("dialing", "talking") and int(call.audio_device) != 1 and cid not in _auto_tried:
            _auto_tried.add(cid)        # one attempt per call, so the user can still move it back to the phone
            try:
                await call.change_audio_device_async(PhoneCallAudioDevice.LOCAL_DEVICE)
                _log("call %s: asked Windows to move audio to the PC" % cid)
            except Exception as e:
                state.update(audio_error="Could not move the call to the PC: " + repr(e))
                _log("call %s: move to PC failed: %r" % (cid, e))
    _calls.clear()
    _calls.update(found)
    state.update(calls=out, error=None)
    live = [c for c in out if c["status"] in ("talking", "dialing") and c["audio"] == "pc"]
    # Windows carries the call's sound to the PC's own speaker and microphone once the call is
    # moved to the PC (seen on live calls 2026-12-18), so the Bridge pump below is left unused.
    state.update(audio="on" if live else "off", audio_error=None)


async def loop_forever():
    while True:
        try:
            await poll_once()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            state.update(error=repr(e))
        await asyncio.sleep(1.0 if state["calls"] else 2.5)


async def action(call_id, what, key=""):
    call = _calls.get(call_id)
    if call is None:
        raise RuntimeError("That call is no longer active")
    if what == "answer":
        await call.accept_incoming_async()
        await call.change_audio_device_async(PhoneCallAudioDevice.LOCAL_DEVICE)
    elif what == "decline":
        await call.reject_incoming_async()
    elif what == "end":
        await call.end_async()
    elif what == "mute":
        await call.mute_async()
    elif what == "unmute":
        await call.unmute_async()
    elif what == "audio_pc":
        await call.change_audio_device_async(PhoneCallAudioDevice.LOCAL_DEVICE)
    elif what == "audio_phone":
        await call.change_audio_device_async(PhoneCallAudioDevice.REMOTE_DEVICE)
    elif what == "key":
        if key not in list("0123456789*#"):
            raise RuntimeError("Not a keypad key")
        from winrt.windows.applicationmodel.calls import DtmfKey, DtmfToneAudioPlayback
        names = {"*": "STAR", "#": "POUND", **{str(d): "D%d" % d for d in range(10)}}
        await call.send_dtmf_key_async(getattr(DtmfKey, names[key]), DtmfToneAudioPlayback.PLAY)
    else:
        raise RuntimeError("Unknown call action")


class Bridge:
    """Pumps audio between the phone's hands-free devices and the PC headset."""

    def __init__(self):
        self.streams = []
        self.lock = threading.Lock()

    def _find(self):
        import sounddevice as sd
        sd._terminate()
        sd._initialize()            # device list is cached: refresh so the hands-free devices show up
        wasapi = next(i for i, a in enumerate(sd.query_hostapis()) if "WASAPI" in a["name"])
        api = sd.query_hostapis(wasapi)
        hf_in = hf_out = None
        for i, d in enumerate(sd.query_devices()):
            if d["hostapi"] != wasapi or "hands-free" not in d["name"].lower():
                continue
            if d["max_input_channels"] > 0:
                hf_in = i
            if d["max_output_channels"] > 0:
                hf_out = i
        if hf_in is None or hf_out is None:
            raise RuntimeError("Windows is not showing the phone's hands-free audio devices")
        pc_in, pc_out = api["default_input_device"], api["default_output_device"]
        if pc_in in (hf_in, -1) or pc_out in (hf_out, -1):
            raise RuntimeError("The PC's default microphone or speaker is the phone itself. Pick your "
                               "headset as the default device in Windows sound settings.")
        return sd, hf_in, hf_out, pc_in, pc_out

    def start(self):
        with self.lock:
            if self.streams:
                return
            try:
                sd, hf_in, hf_out, pc_in, pc_out = self._find()

                def copy(indata, outdata, frames, t, status):
                    outdata[:] = indata

                extra = sd.WasapiSettings(auto_convert=True)
                for pair in ((hf_in, pc_out), (pc_in, hf_out)):     # caller to you, you to caller
                    st = sd.Stream(device=pair, samplerate=16000, channels=1, dtype="int16", latency="low",
                                   extra_settings=extra, callback=copy)
                    st.start()
                    self.streams.append(st)
                state.update(audio="on", audio_error=None)
                _log("audio pump started")
            except Exception as e:
                self._close()
                state.update(audio="failed", audio_error=str(e) if isinstance(e, RuntimeError) else repr(e))
                _log("audio pump failed: " + state["audio_error"])

    def _close(self):
        for st in self.streams:
            try:
                st.stop()
                st.close()
            except Exception:
                pass
        self.streams = []

    def stop(self):
        with self.lock:
            self._close()
            state.update(audio="off", audio_error=None)


bridge = Bridge()
