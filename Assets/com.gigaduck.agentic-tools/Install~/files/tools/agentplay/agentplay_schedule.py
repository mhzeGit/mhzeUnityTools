"""Coordination for independent Agent Play commands. No server: short file transactions, OS locks and live owners."""
import contextlib
import json
import functools
import math
import os
import sys
import time
import uuid
from pathlib import Path

import agentplay_room as room

ap = None


@functools.lru_cache(maxsize=1)
def shared_home():
    """Linked worktrees share local controls and player capacity. Build inputs and artifacts belong to one checkout."""
    git = ap.ROOT / ".git"
    if git.is_file():
        text = git.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            admin = ap.ROOT / text[7:].strip()
            if (admin / "commondir").exists():
                common = (admin / (admin / "commondir").read_text().strip()).resolve()
                if common.name == ".git":
                    return common.parent / "Builds" / "AgentPlay"
    return ap.HOME


def read_settings(path):
    """Share Unity's byte-range lock. On Windows even a brief reader can prevent file replacement."""
    with room.locked(path.with_suffix(".lock")):
        return path.read_text(encoding="utf-8-sig")


def controls():
    path = shared_home() / "_room" / "settings.json"
    values = dict(maxPlayers=int(room.setting("maxPlayers", min(12, max(4, (os.cpu_count() or 8) // 2)))),
                  playerWaitSeconds=90, batchSeconds=300, batching=True, allowEditor=True, preapprove=False)
    try:
        local = json.loads(read_settings(path))
        if not isinstance(local, dict):
            raise ValueError("expected an object")
        for key, default in values.items():
            if key in local:
                v = local[key]
                if type(v) is not type(default) or (type(v) is int and not (int(key == "maxPlayers") <= v <= 2147483647)):
                    raise ValueError("invalid " + key)
                values[key] = v
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        ap.fail("Cannot read local Agent Play settings %s (%s). Check Tools > Agentic Tools > Agent Play." % (path, e), 2)
    return values


def clock(at):
    return time.strftime("%H:%M:%S", time.localtime(at))


def ticket(name):
    return dict(id=uuid.uuid4().hex, name=name or "pid %d" % os.getpid(), pid=os.getpid(), at=time.time())


def alive(row):
    if row["pid"] == os.getpid():
        return True
    if os.name == "nt":
        return ap.pid_alive(row["pid"], "python", row["at"])
    try:
        os.kill(row["pid"], 0)
        return True
    except ProcessLookupError:
        return False


@contextlib.contextmanager
def state(path):
    """Never hold across a wait, source scan or build. Only publish actual changes."""
    with room.locked(path.with_suffix(".lock")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {"queue": [], "plans": []}
        before = json.dumps(data)
        data["queue"] = [r for r in data["queue"] if alive(r)]
        data["plans"] = [p for p in data["plans"] if p["eta"] > time.time()]
        if data.get("owner") and not alive(data["owner"]):
            owner = data.pop("owner")
            data["last"] = "Interrupted: " + owner["name"]
            if owner["phase"] == "Gathering":
                for row in data["queue"]:
                    row["cutoff"] = min(row["cutoff"], owner["cutoff"])
        yield data
        after = json.dumps(data)
        if before != after:
            ap.write_text_atomic(path, after)


def board():
    return ap.HOME / "schedule.json"


def players():
    return room.folder() / "players.json"


def remove(rows, key, value):
    rows[:] = [r for r in rows if r[key] != value]


def unplan(name):
    if name:
        with state(board()) as data:
            remove(data["plans"], "name", name)


def cmd_plan(args):
    ap.run_dir(args.by)  # validate the same unique task name used by start
    if not args.cancel and not (math.isfinite(args.minutes) and 0 < args.minutes <= 1440):
        ap.fail("--minutes must be positive and at most 1440", 2)
    with state(board()) as data:
        remove(data["plans"], "name", args.by)
        if not args.cancel:
            data["plans"].append(dict(name=args.by, eta=time.time() + args.minutes * 60))
    print(("Cancelled " if args.cancel else "Planned ") + args.by)
    status()


def gathering(data, prefs):
    """The original cutoff never moves later. Only plans inside it matter, even after an ETA update."""
    owner = data["owner"]
    end = min(owner["cutoff"], owner["at"] + prefs["batchSeconds"])
    near = [p for p in data["plans"] if p["eta"] <= end] if prefs["batching"] else []
    return near, max((p["eta"] for p in near), default=0)


def build_line(data, prefs):
    owner = data.get("owner")
    if not owner:
        return data.get("last", "idle")
    line = "%s by %s" % (owner["phase"], owner["name"])
    if owner["phase"] == "Gathering":
        near, start = gathering(data, prefs)
        if near:
            return "%s until %s or sooner for %s" % (line, clock(start), ", ".join(p["name"] for p in near))
        return "Starting now: " + owner["name"]
    return line + " since " + clock(owner["since"])


def check_cancelled():
    job = getattr(ap, "ACTIVE_JOB", None)
    if job and ap.job_file(job).with_suffix(".cancel").exists():
        ap.fail("cancelled waiting job " + job, 5)


def rest(path, seconds):
    """Followers need only cheap file timestamps until the queue changes. Periodic fallback catches killed owners."""
    settings = room.folder() / "settings.json"

    def stamp(p):
        try:
            return p.stat().st_mtime_ns
        except FileNotFoundError:
            return 0

    until = time.monotonic() + seconds
    initial = stamp(path), stamp(settings)
    while time.monotonic() < until:
        time.sleep(max(0, min(.75, until - time.monotonic())))
        check_cancelled()
        if initial != (stamp(path), stamp(settings)):
            break


@contextlib.contextmanager
def unity_slot():
    """Also serialize full builds across linked worktrees, whose Unity inputs may differ."""
    gate = room.folder() / "unity.lock"
    told = False
    while True:
        check_cancelled()
        with room.locked(gate, wait=False) as free:
            if free:
                with state(board()) as data:
                    if not data["owner"]["shader"]:
                        data["owner"].update(phase="Building", since=time.time())
                yield
                return
        if not told:
            print("Waiting for a Unity build in another checkout. Finish time unknown.", flush=True)
            told = True
        time.sleep(2)


def gather():
    """Called only after all cheap reuse paths and patching declined, by the exclusive builder."""
    previous = None
    while True:
        check_cancelled()
        with state(board()) as data:
            prefs = controls()
            owner = data["owner"]
            owner["phase"] = "Gathering"
            owner["cutoff"] = min(owner["cutoff"], owner["at"] + prefs["batchSeconds"])
            near, start = gathering(data, prefs)
            if not near:
                owner.pop("message", None)
                owner.update(phase="Waiting for Unity", since=time.time())
                return
            message = owner["message"] = build_line(data, prefs)
        if message != previous:
            print(message, flush=True)
            previous = message
        time.sleep(max(0, min(1, start - time.time())))


@contextlib.contextmanager
def request(name, asked, shader=False):
    """Publish readiness before waiting for the build lock. A killed waiter loses its ticket automatically."""
    row = ticket(name)
    row.update(at=asked, cutoff=asked + controls()["batchSeconds"], shader=shader)
    with state(board()) as data:
        data["queue"].append(row)
    try:
        yield row
    finally:
        with state(board()) as data:
            remove(data["queue"], "id", row["id"])
            if data.get("owner", {}).get("id") == row["id"]:
                owner = data.pop("owner")
                error = sys.exc_info()[1]
                result = ("Cancelled" if isinstance(error, KeyboardInterrupt) or getattr(error, "code", None) == 5
                          else "Failed" if error else "Completed")
                task = "build" if owner["phase"] == "Building" else owner["phase"].lower()
                data["last"] = "%s %s by %s at %s" % (result, task, row["name"], clock(time.time()))


def failed(inputs_at, summary):
    """Joiners whose inputs were already included should not each repeat an exhausted build."""
    with state(board()) as data:
        data["failure"] = dict(at=inputs_at, pins=ap.PIN_OVERRIDES, reason=summary[:400])


def turn(row, base):
    """Only the first waiter tries the lock. After promotion everyone can verify the new build independently."""
    previous = None
    while True:
        check_cancelled()
        if not row["shader"] and ap.latest_build() != base:
            return False
        with state(board()) as data:
            failure = data.get("failure")
            if not row["shader"] and failure and failure["at"] >= row["at"] and failure["pins"] == ap.PIN_OVERRIDES:
                ap.fail("the shared build failed: " + failure["reason"])
            if not data.get("owner") and data["queue"][0]["id"] == row["id"]:
                return True
            message = build_line(data, controls()) if data.get("owner") else "next: " + data["queue"][0]["name"]
        if previous != message:
            print("Waiting for shared build - " + message, flush=True)
            previous = message
        rest(board(), 4)


@contextlib.contextmanager
def exclusive(row):
    ap.acquire_build_lock()
    try:
        with state(board()) as data:
            claimed = data["queue"].pop(0)
            assert claimed["id"] == row["id"]
            data["owner"] = dict(claimed, phase="Shader report" if row["shader"] else "Checking", since=time.time())
        yield
    finally:
        # request() clears the owner under the board lock.
        ap.BUILD_LOCK.unlink(missing_ok=True)


def limit(row, prefs):
    seconds = prefs["playerWaitSeconds"]
    return seconds if row["wait"] is None else min(seconds, row["wait"])


def position(row, index, prefs, why):
    seconds = limit(row, prefs)
    return "#%d %s: %s (limit %gs, until %s, slot time unknown)" % (
        index + 1, row["name"], why, seconds, clock(row["at"] + seconds))


@contextlib.contextmanager
def admission(name, headless, wait, light=False):
    """Only the FIFO head checks processes, graphics and disk. Non-heads wait for a change or a liveness check."""
    if wait is not None and (not math.isfinite(wait) or wait < 0):
        ap.fail("--room-wait must be finite and non-negative", 2)
    row = dict(ticket(name), wait=wait)
    mine = room.booking(os.getpid())
    path = players()
    previous = None
    admitted = False
    first = True
    try:
        while True:
            check_cancelled()
            with state(path) as data:
                queue = data["queue"]
                if first:
                    queue.append(row)
                i = next(i for i, r in enumerate(queue) if r["id"] == row["id"])
                prefs = controls()
                seconds = limit(row, prefs)
                left = row["at"] + seconds - time.time()
                why = "behind " + queue[0]["name"] if i else data.get("reason", "no free slot")
                if not i and (first or left > 0):
                    with room.locked(room.folder() / "gate.lock"):
                        why, need = room.problem(headless, light)
                        why = why or room.disk_problem()
                        if not why:
                            ap.write_text_atomic(mine, json.dumps(dict(row, at=time.time(), mb=need)))
                            queue.pop(0)
                            admitted = True
                        data["reason"] = why or ""
                if i and data.get("reason"):
                    why += " - " + data["reason"]
            if admitted:
                break
            message = position(row, i, prefs, why)
            if left <= 0:
                ap.fail("no room for another game: " + message, 5)
            if message != previous:
                print("Player queue " + message, file=sys.stderr, flush=True)
                previous = message
            first = False
            rest(path, min(left, 1 if i == 0 else 4))
        yield mine
    finally:
        if not admitted:
            with state(path) as data:
                remove(data["queue"], "id", row["id"])
        else:
            with room.locked(room.folder() / "gate.lock"):
                mine.unlink(missing_ok=True)


def summary():
    prefs = controls()
    print("Routine silent tests: %s | Editor: %s | players: %d, wait %ds | batching: %s" % (
        "PREAPPROVED" if prefs["preapprove"] else "ASK once unless already answered",
        "idle + claim only" if prefs["allowEditor"] else "DISABLED", prefs["maxPlayers"], prefs["playerWaitSeconds"],
        "%ds" % prefs["batchSeconds"] if prefs["batching"] else "off"))
    with state(board()) as data:
        print("Build: " + build_line(data, prefs))
        for plan in data["plans"]:
            print("Plan: %s ready around %s" % (plan["name"], clock(plan["eta"])))
        for row in data["queue"]:
            print("Ready: %s waiting for shared build" % row["name"])
    return prefs


def status():
    prefs = summary()
    build = ap.latest_build()
    info = ap.read_info(build) if build else None
    print("Latest: " + (ap.one_line(info) if info else "none recorded"))
    for name, pid in room.live_players():
        print("Running: %s (pid %d)" % (name, pid))
    with state(players()) as data:
        for i, row in enumerate(data["queue"]):
            print(position(row, i, prefs, data.get("reason") or "waiting for admission"))


def register(sub):
    p = sub.add_parser("plan", help="announce or revise expected readiness. build --by NAME signals ready")
    p.add_argument("--by", required=True)
    choice = p.add_mutually_exclusive_group(required=True)
    choice.add_argument("--minutes", type=float, help="minutes from now until ready")
    choice.add_argument("--cancel", action="store_true", help="withdraw your estimate")
    p.set_defaults(func=cmd_plan)
    p = sub.add_parser("coordination", help="test approval, limits, build schedule, players and queue without a source scan")
    p.set_defaults(func=lambda args: status())
