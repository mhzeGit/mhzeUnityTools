"""Room on the PC: how many games may run, graphics memory, disk space, and the keeper that ends forgotten games.

Used by agentplay.py; standard library only. Every limit has a default and can be set in tools/agentplay/agentplay.json:

  maxPlayers          games at the same time (half of the processor's threads, 4 to 12)
  playerGraphicsMB    graphics memory one game needs (1300; the largest running game counts when it needs more)
  lightGraphicsMB     the same for a light player (900)
  gamesGraphicsShare  how much of the graphics card all games together may use (0.5); the rest stays for the person at the PC. Not "so much
                      must be free": the desktop may hold gigabytes it does not need, and then no game could ever start
  diskReserveGB       disk space that always stays free (15)
  idleMinutes         a game that gets no command for this long is ended (30; 0 = never)
"""
import contextlib
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
import threading
from pathlib import Path

ap = None  # agentplay.py's functions and paths, set when it loads


def setting(name, default):
    value = ap.CONFIG.get(name)
    return default if value is None else value


def folder():
    path = ap.agentplay_schedule.shared_home() / "_room"
    path.mkdir(parents=True, exist_ok=True)
    return path


# ------------------------------------------------------------------ locks that Windows gives back when a process ends

@contextlib.contextmanager
def locked(path, wait=True):
    """Holds a lock file; yields False at once when `wait` is False and somebody else holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    try:
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if not wait:
                    yield False
                    return
                time.sleep(0.1)
        try:
            yield True
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        handle.close()


@contextlib.contextmanager
def slot(kind, count):
    """One of `count` places for heavy work of this kind; waits for a free one."""
    while True:
        for n in range(count):
            with locked(folder() / ("%s-%d.lock" % (kind, n)), wait=False) as mine:
                if mine:
                    yield n
                    return
        time.sleep(0.2)


# ------------------------------------------------------------------ processes

class _Process(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("usage", ctypes.c_uint32), ("pid", ctypes.c_uint32), ("heap", ctypes.c_size_t), ("module", ctypes.c_uint32),
                ("threads", ctypes.c_uint32), ("parent", ctypes.c_uint32), ("priority", ctypes.c_long), ("flags", ctypes.c_uint32), ("exe", ctypes.c_wchar * 260)]


def processes():
    """{pid: (parent pid, program name)} of everything that runs; {} when it can't be asked."""
    if os.name != "nt":
        return {}
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.Process32FirstW.argtypes = kernel32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Process)]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    snapshot = kernel32.CreateToolhelp32Snapshot(2, 0)
    if snapshot in (None, ctypes.c_void_p(-1).value):
        return {}
    found, entry = {}, _Process()
    entry.size = ctypes.sizeof(_Process)
    try:
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            found[entry.pid] = (entry.parent, entry.exe)
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


# ------------------------------------------------------------------ graphics memory, from Windows' own counters

class _Item(ctypes.Structure):
    _fields_ = [("name", ctypes.c_wchar_p), ("status", ctypes.c_uint32), ("value", ctypes.c_int64)]


def counters(path):
    """{instance: value} of one performance counter; {} when Windows can't tell."""
    try:
        pdh = ctypes.WinDLL("pdh")
    except (AttributeError, OSError):
        return {}
    query, counter = ctypes.c_void_p(), ctypes.c_void_p()
    if pdh.PdhOpenQueryW(None, None, ctypes.byref(query)):
        return {}
    try:
        if pdh.PdhAddEnglishCounterW(query, path, None, ctypes.byref(counter)) or pdh.PdhCollectQueryData(query):
            return {}
        size, count = ctypes.c_uint32(0), ctypes.c_uint32(0)
        pdh.PdhGetFormattedCounterArrayW(counter, 0x400, ctypes.byref(size), ctypes.byref(count), None)
        if not size.value:
            return {}
        data = ctypes.create_string_buffer(size.value)
        if pdh.PdhGetFormattedCounterArrayW(counter, 0x400, ctypes.byref(size), ctypes.byref(count), data):
            return {}
        items = ctypes.cast(data, ctypes.POINTER(_Item))
        found = {}
        for n in range(count.value):
            if items[n].name:
                found[items[n].name] = found.get(items[n].name, 0) + items[n].value
        return found
    finally:
        pdh.PdhCloseQuery(query)


class _Desc(ctypes.Structure):
    _fields_ = [("name", ctypes.c_wchar * 128), ("vendor", ctypes.c_uint32), ("device", ctypes.c_uint32), ("subsystem", ctypes.c_uint32),
                ("revision", ctypes.c_uint32), ("dedicated", ctypes.c_size_t), ("system", ctypes.c_size_t), ("shared", ctypes.c_size_t),
                ("luid_low", ctypes.c_uint32), ("luid_high", ctypes.c_int32), ("flags", ctypes.c_uint32)]


def graphics_card():
    """(memory in bytes, its name in the counters) of the card with the most memory of its own, or None."""
    try:
        dxgi = ctypes.WinDLL("dxgi")
    except (AttributeError, OSError):
        return None
    # IID_IDXGIFactory1 = 770aae78-f26f-4dba-a829-253c83d1b387
    guid = (ctypes.c_ubyte * 16).from_buffer_copy(bytes.fromhex("78ae0a776ff2ba4da829253c83d1b387"))
    call = lambda obj, index, *types: ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(
        ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))[index])
    factory, best = ctypes.c_void_p(), None
    if dxgi.CreateDXGIFactory1(ctypes.byref(guid), ctypes.byref(factory)) < 0:
        return None
    try:
        for n in range(16):
            adapter, desc = ctypes.c_void_p(), _Desc()
            if call(factory, 12, ctypes.c_uint32, ctypes.c_void_p)(factory, n, ctypes.byref(adapter)) < 0:
                break
            try:
                if call(adapter, 10, ctypes.c_void_p)(adapter, ctypes.byref(desc)) >= 0 and (best is None or desc.dedicated > best[0]):
                    best = (desc.dedicated, "luid_0x%08x_0x%08x" % (desc.luid_high & 0xFFFFFFFF, desc.luid_low))
            finally:
                call(adapter, 2)(adapter)
    finally:
        call(factory, 2)(factory)
    return best


def graphics():
    """{"totalMB", "usedMB", "games": {pid: MB}} of the graphics card, or None when Windows can't tell."""
    card = graphics_card()
    used = counters(r"\GPU Adapter Memory(*)\Dedicated Usage") if card else {}
    mine = [v for k, v in used.items() if k.lower().startswith(card[1])] if card else []
    if not mine:
        return None
    pids, games = game_pids(), {}
    for key, value in counters(r"\GPU Process Memory(*)\Dedicated Usage").items():
        parts = key.split("_")
        if len(parts) > 1 and parts[1].isdigit() and int(parts[1]) in pids:
            games[int(parts[1])] = games.get(int(parts[1]), 0) + (value >> 20)
    return {"totalMB": card[0] >> 20, "usedMB": sum(mine) >> 20, "games": games}


# ------------------------------------------------------------------ room for one more game

def running():
    """[(name, pid)] of the players that run now."""
    if not ap.RUNS.exists():
        return []
    found = []
    for run in ap.RUNS.iterdir():
        pid = ap.instance_pid(run)
        if pid and ap.pid_alive(pid, ap.EXE):
            found.append((run.name, pid))
    return found


def game_pids():
    """Every running agent game on this PC, also those started without this tool: they need room too."""
    snapshot = processes()
    if snapshot:
        return {pid for pid, (_, exe) in snapshot.items() if exe.lower() == ap.EXE.lower()}
    return {pid for _, pid in running()}


def max_players():
    return ap.agentplay_schedule.controls()["maxPlayers"]


def booking(pid):
    return folder() / ("start-%d-%s.json" % (pid, threading.get_ident()))


def booked(shown=None):
    """(graphics memory that games just starting will still take, how many of them do not run yet). `shown`: {pid: MB} they have already."""
    total = count = 0
    for path in folder().glob("start-*.json"):
        try:
            entry = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if (entry.get("game") and time.time() - entry["at"] > 240) or not ap.pid_alive(entry["pid"]):
            path.unlink(missing_ok=True)
            continue
        total += max(0, entry["mb"] - (shown or {}).get(entry.get("game"), 0))
        count += 0 if entry.get("game") else 1
    return total, count


def problem(headless, light=False):
    """(why there is no room for one more game, or None; the graphics memory it would get)."""
    games = len(game_pids())
    maximum = max_players()
    card = None if headless or games >= maximum else graphics()
    reserved, starting = booked(card["games"] if card else None)
    if games + starting >= maximum:
        names = ", ".join(sorted(n for n, _ in live_players()))
        return "%d games run already (at most %d: maxPlayers): %s" % (games + starting, maximum, names[:300]), 0
    if card is None:
        return None, 0
    # a light game takes far less than the biggest one running: it is judged by its own figure
    need = int(setting("lightGraphicsMB", 900)) if light else max(int(setting("playerGraphicsMB", 1300)), max(card["games"].values(), default=0) * 11 // 10)
    share = int(card["totalMB"] * float(setting("gamesGraphicsShare", 0.5)))
    taken = sum(card["games"].values()) + reserved
    if taken + need <= share or not (games + starting):  # one game may always run
        return None, need
    return "the games use %.1f GB of graphics memory, one more needs %.1f GB, and all together may use %.1f of the card's %.1f GB (gamesGraphicsShare)" % (
        taken / 1024, need / 1024, share / 1024, card["totalMB"] / 1024), need


def started(place, pid):
    """The game this place was kept for is running: it counts by itself now, only its graphics memory is still on the way."""
    with locked(folder() / "gate.lock"), contextlib.suppress(OSError, ValueError):
        entry = dict(json.loads(place.read_text()), game=pid)
        ap.write_text_atomic(place, json.dumps(entry))
        ap.write_text_atomic(folder() / ("game-%d.json" % pid), json.dumps(entry))


def live_players():
    """Also list agent games in linked checkouts, without scanning every historical run."""
    names = {}
    for path in folder().glob("game-*.json"):
        try:
            row = json.loads(path.read_text())
            names[row["game"]] = row["name"]
        except (OSError, ValueError, KeyError):
            continue
    return [(names.get(pid, ap.EXE), pid) for pid in sorted(game_pids())]


def for_one_game(headless, wait=None, name=None, light=False):
    return ap.agentplay_schedule.admission(name, headless, wait, light)


def disk_problem(need_gb=0.0):
    """Why there is not enough disk space for `need_gb` more, or None."""
    try:
        free = shutil.disk_usage(ap.HOME if ap.HOME.exists() else ap.ROOT).free / 2 ** 30
    except OSError:
        return None
    reserve = float(setting("diskReserveGB", 15))
    if free >= need_gb + reserve:
        return None
    return "only %.0f GB of disk space are free on %s; %.0f GB are needed and %.0f GB stay free (diskReserveGB)" % (
        free, ap.HOME.drive or ap.HOME.anchor, need_gb, reserve)


# ------------------------------------------------------------------ the keeper: one small process while games run

def track(run, idle_minutes):
    (run / "keeper.json").write_text(json.dumps({"idleMinutes": idle_minutes}))


def last_used(run):
    """When this player last got a command or gave an answer."""
    times = []
    for name in ("inbox", "outbox", "asked.txt", "keeper.json"):
        with contextlib.suppress(OSError):
            times.append((run / name).stat().st_mtime)
    return max(times, default=time.time())


def check_idle(now=None):
    """Ends players nobody has used for their idle time. Only players started with one are looked at. Returns how many are left."""
    left = 0
    for name, pid in running():
        run = ap.RUNS / name
        try:
            limit = json.loads((run / "keeper.json").read_text())["idleMinutes"]
        except (OSError, ValueError, KeyError):
            continue
        idle = ((now or time.time()) - last_used(run)) / 60
        if limit and idle >= limit:
            (run / "closed.txt").write_text("ended by itself after %.3g minutes without a command; start --idle-minutes N changes that" % idle)
            ap.stop_one(name)
        else:
            left += 1
    return left


def ensure_keeper():
    with locked(folder() / "keeper.lock", wait=False) as free:
        if not free:
            return
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 0
    subprocess.Popen([sys.executable, str(Path(ap.__file__).resolve()), "keeper"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     stdin=subprocess.DEVNULL, creationflags=flags, cwd=str(ap.ROOT))


def cmd_keeper(args):
    """Started by `start`: ends idle players and removes light copies nobody needs; ends itself when no player is left."""
    with locked(folder() / "keeper.lock", wait=False) as mine:
        if not mine:
            return
        empty = 0
        while empty < 3:
            empty = 0 if check_idle() else empty + 1
            for path in folder().glob("game-*.json"):
                with contextlib.suppress(OSError, ValueError):
                    if not ap.pid_alive(int(path.stem[5:]), ap.EXE):
                        path.unlink(missing_ok=True)
            ap.agentplay_copy.prune()
            time.sleep(args.every)
