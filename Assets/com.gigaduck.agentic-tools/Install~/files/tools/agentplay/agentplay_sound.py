"""What the Windows volume mixer says about a program's sound, and the mute there (Core Audio through ctypes).

Agent players must be silent on the user's speakers. The proof is Windows' own state: every sound session of the player is
muted. A session's peak meter reads the sound before that mute, so a muted player that plays still shows a peak; muted is
what counts. Used by agentplay.py (`start`, `sound`).
"""

import ctypes
import os
import uuid

if os.name == "nt":
    from ctypes import wintypes

    _ole32 = ctypes.windll.ole32
    _kernel32 = ctypes.windll.kernel32
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                     ctypes.POINTER(wintypes.DWORD)]


class _Guid(ctypes.Structure):
    _fields_ = [("b", ctypes.c_ubyte * 16)]

    def __init__(self, text):
        super().__init__()
        self.b[:] = uuid.UUID(text).bytes_le


_ENUMERATOR_CLASS = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_ENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"
_MANAGER = "77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"
_CONTROL = "BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"
_VOLUME = "87CE5498-68D6-44E5-9215-6DA47EF883D8"
_METER = "C02216F6-8C67-4B5B-9D00-D008E73E0064"
_CLSCTX_ALL = 23


def _call(instance, index, argtypes, *args):
    """Method number `index` of a COM object's table; raises OSError when it fails."""
    table = ctypes.cast(instance, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    method = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(table[index])
    result = method(instance, *args)
    if result < 0:
        raise OSError("Core Audio call failed: 0x%08X" % (result & 0xFFFFFFFF))


def _release(instance):
    table = ctypes.cast(instance, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(instance)


def _query(instance, iid):
    out = ctypes.c_void_p()
    _call(instance, 0, [ctypes.c_void_p, ctypes.c_void_p], ctypes.byref(_Guid(iid)), ctypes.byref(out))
    return out


def process_path(pid):
    handle = _kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buffer, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        return buffer.value if _kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)) else ""
    finally:
        _kernel32.CloseHandle(handle)


def sessions(wanted, mute=None):
    """The sound sessions, on every active output device, of the processes `wanted(pid)` picks: a list of
    {pid, muted, peak}. With mute=True or False each is set first. Raises OSError when Windows cannot be asked."""
    if os.name != "nt":
        return []
    _ole32.CoInitializeEx(None, 0)  # this thread may already have COM: any answer is fine
    found = []
    held = []

    def new():
        held.append(ctypes.c_void_p())
        return held[-1]

    try:
        enumerator = new()
        result = _ole32.CoCreateInstance(ctypes.byref(_Guid(_ENUMERATOR_CLASS)), None, _CLSCTX_ALL,
                                         ctypes.byref(_Guid(_ENUMERATOR)), ctypes.byref(enumerator))
        if result < 0:
            raise OSError("no audio device enumerator: 0x%08X" % (result & 0xFFFFFFFF))
        devices = new()
        _call(enumerator, 3, [ctypes.c_int, ctypes.c_int, ctypes.c_void_p], 0, 1, ctypes.byref(devices))
        count = ctypes.c_int()
        _call(devices, 3, [ctypes.c_void_p], ctypes.byref(count))
        for d in range(count.value):
            device, manager, listing = new(), new(), new()
            _call(devices, 4, [ctypes.c_int, ctypes.c_void_p], d, ctypes.byref(device))
            _call(device, 3, [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p],
                  ctypes.byref(_Guid(_MANAGER)), _CLSCTX_ALL, None, ctypes.byref(manager))
            _call(manager, 5, [ctypes.c_void_p], ctypes.byref(listing))
            total = ctypes.c_int()
            _call(listing, 3, [ctypes.c_void_p], ctypes.byref(total))
            for i in range(total.value):
                session = new()
                _call(listing, 4, [ctypes.c_int, ctypes.c_void_p], i, ctypes.byref(session))
                control = _query(session, _CONTROL)
                held.append(control)
                pid = ctypes.c_uint32()
                try:
                    _call(control, 14, [ctypes.c_void_p], ctypes.byref(pid))
                except OSError:
                    continue  # a session of several processes: not one of ours
                if not pid.value or not wanted(pid.value):
                    continue
                volume, meter = _query(control, _VOLUME), _query(control, _METER)
                held.extend((volume, meter))
                if mute is not None:
                    _call(volume, 5, [ctypes.c_int, ctypes.c_void_p], int(mute), None)
                muted, peak = ctypes.c_int(), ctypes.c_float()
                _call(volume, 6, [ctypes.c_void_p], ctypes.byref(muted))
                _call(meter, 3, [ctypes.c_void_p], ctypes.byref(peak))
                found.append({"pid": pid.value, "muted": bool(muted.value), "peak": round(peak.value, 4)})
    finally:
        for instance in reversed(held):
            if instance.value:
                _release(instance)
    return found


def of_process(pid, mute=None):
    return sessions(lambda p: p == pid, mute)


def of_program(exe, mute=None):
    """The sessions of every running program with this file name (all agent players), with its path."""
    paths = {}

    def wanted(pid):
        paths.setdefault(pid, process_path(pid))
        return os.path.basename(paths[pid]).lower() == exe.lower()

    return [dict(s, path=paths[s["pid"]]) for s in sessions(wanted, mute)]
