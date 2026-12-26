"""Who needs which build, and removing what nobody needs. Used by agentplay.py; standard library only.

A build folder is a shared build (Builds/AgentPlay/<date>-...), a light copy (copies/copy-...) or a private build (_private_<name>).
A CLAIM says that one agent, under one name, uses one of them: taken by build, start and `private`, renewed by use, given back by
`stop` and `cleanup`. One agent's "done" ends only its own claim. A claim without a sign of life for `claimHours` (4) runs out by
itself, so a crashed agent holds nothing for ever.

A folder goes only when no program runs from it and no claim on it lives. It is renamed first and deleted then, under the same lock
that claims are taken with: nobody ever starts from half a folder, and two agents cleaning at once do not meet. Videos, runs and
everything else are never removed here: their size is only shown.
"""
import contextlib
import ctypes
import json
import os
import re
import shutil
import stat
import time
import uuid
from pathlib import Path

import agentplay_room

ap = None  # agentplay.py's functions and paths, set when it loads

CLAIM_HOURS = 4
MAX_KEEP_HOURS = 72
SHARED = re.compile(r"\d{8}-\d{6}-")
PRIVATE = "_private_"
OWNER = "owner.json"  # in a private build: whose it is
# A private build is made of hard links, except these: agents change them, and writing into a link would change the shared build.
OWN_FILES = ("AgentPlay_Data/Managed/", "AgentPlay_Data/RuntimeInitializeOnLoads.json", "AgentPlay_Data/ScriptingAssemblies.json",
             "AgentPlay_Data/boot.config", "fit.json")


def claim_seconds():
    return float(agentplay_room.setting("claimHours", CLAIM_HOURS)) * 3600


def me():
    return ap.agentplay_copy.agent_id()


def clock(at):
    return time.strftime("%H:%M", time.localtime(at))


# ------------------------------------------------------------------ claims

@contextlib.contextmanager
def claims(dry=False):
    """The claim list, locked. What is changed in it is saved, unless `dry`."""
    path = ap.HOME / "claims.json"
    with agentplay_room.locked(ap.HOME / "claims.lock"):
        try:
            rows = [r for r in json.loads(path.read_text(encoding="utf-8"))["claims"] if {"build", "agent", "by", "seen"} <= set(r)]
        except (OSError, ValueError, KeyError, TypeError):
            rows = []  # then nothing counts as done, and the age of a folder protects it
        before = json.dumps(rows)
        yield rows
        if not dry and json.dumps(rows) != before:
            ap.write_text_atomic(path, json.dumps({"claims": rows}, indent=1))


def key_of(folder):
    """"20261226-...", "_private_x" or "copies/copy-..." (lower case) for a build folder of this project, else None."""
    try:
        parts = Path(os.path.abspath(folder)).relative_to(os.path.abspath(ap.HOME)).parts
    except ValueError:
        return None
    if len(parts) == 1 and (SHARED.match(parts[0]) or parts[0].lower().startswith(PRIVATE)):
        return parts[0].lower()
    if len(parts) == 2 and parts[0].lower() == "copies" and parts[1].startswith("copy-"):
        return "/".join(parts).lower()
    return None


def claim(folder, by):
    """This agent uses the folder under the name `by`. False when the folder is gone: take another one."""
    key = key_of(folder)
    if key is None:
        return True  # not one of ours, nothing to protect it from
    agent, by, now = me(), by or "", time.time()
    with claims() as rows:
        if not (Path(folder) / ap.EXE).exists():
            return False
        row = next((r for r in rows if (r["build"], r["agent"], r["by"]) == (key, agent, by)), None)
        if row is None:
            row = {"build": key, "agent": agent, "by": by, "since": now}
            rows.append(row)
        row.update(seen=now, done=None)
    return True


def read_owner(folder):
    try:
        owner = json.loads((folder / OWNER).read_text(encoding="utf-8"))
        return owner if isinstance(owner, dict) else {}
    except (OSError, ValueError):
        return {}


def write_owner(folder, by, keep_hours=None, **more):
    owner = read_owner(folder)
    owner.update(by=by, agent=me(), **more)
    owner.setdefault("made", time.time())
    if keep_hours:
        owner["keepUntil"] = time.time() + keep_hours * 3600
    ap.write_text_atomic(folder / OWNER, json.dumps(owner, indent=1))


def check_keep(hours):
    if hours is not None and not 0 < hours <= MAX_KEEP_HOURS:
        ap.fail("--keep-hours must be above 0 and at most %d" % MAX_KEEP_HOURS, 2)


# ------------------------------------------------------------------ what is in use now

def programs():
    """The full paths of the programs that run now: a player counts however it was started, also from another checkout."""
    if os.name != "nt":
        return []
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel32.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    found = []
    name = ctypes.create_unicode_buffer(1024)
    for pid in agentplay_room.processes():
        handle = kernel32.OpenProcess(0x1000, 0, pid)
        if not handle:
            continue
        size = ctypes.c_ulong(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)):
            found.append(os.path.normcase(name.value))
        kernel32.CloseHandle(handle)
    return found


class Moment:
    """What is true at the time of one clean-up."""

    def __init__(self, now=None):
        self.now = now or time.time()
        self.programs = programs()
        self.runs = {}  # player name -> (build key, running, run folder)
        for run in ap.RUNS.iterdir() if ap.RUNS.exists() else []:
            try:
                build = (run / "build.txt").read_text().strip().lower()
            except OSError:
                continue
            pid = ap.instance_pid(run)
            self.runs[run.name] = ("copies/" + build if build.startswith("copy-") else build, bool(pid) and bool(ap.pid_alive(pid, ap.EXE)), run)

    def players(self, key):
        return sorted(name for name, (build, running, _) in self.runs.items() if running and build == key)

    def running_from(self, folder, key):
        inside = os.path.normcase(os.path.realpath(folder)) + os.sep
        found = self.players(key)
        return found or sorted({os.path.basename(p) for p in self.programs if p.startswith(inside)})

    def used(self, key, name):
        """When player `name` last did something with this build, else 0."""
        build, _, run = self.runs.get(name, (None, False, None))
        return agentplay_room.last_used(run) if build == key else 0

    def seen(self, row):
        return max(row["seen"], self.used(row["build"], row["by"]))

    def expires(self, row):
        return 0 if row.get("done") else self.seen(row) + claim_seconds()

    def alive(self, row):
        return self.expires(row) > self.now


def link_stat(st):
    """A symbolic link, a junction or another reparse point: what it leads to is somebody else's."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def is_link(path):
    try:
        return link_stat(os.lstat(path))
    except OSError:
        return False


def walk(folder):
    """(path, stat) of everything in the folder, never through a link."""
    stack = [str(folder)]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                entries = list(entries)
        except OSError:
            continue
        for entry in entries:
            with contextlib.suppress(OSError):
                st = entry.stat(follow_symlinks=False)  # comes with the listing: no extra call for each file
                if link_stat(st):
                    continue
                if stat.S_ISDIR(st.st_mode):
                    stack.append(entry.path)
                yield entry.path, st


def last_change(folder):
    """When anything in the folder was last made or written: a folder that is still being filled is never old."""
    with contextlib.suppress(OSError):
        st = os.lstat(folder)
        return max([st.st_mtime, st.st_ctime, *(max(s.st_mtime, s.st_ctime) for _, s in walk(folder))])
    return time.time()


def size_of(folder, freed=False):
    """(files, bytes). `freed`: only what deleting would give back, so without files that are linked elsewhere too."""
    count = total = 0
    for path, st in walk(folder):
        if stat.S_ISDIR(st.st_mode):
            continue
        count += 1
        if freed:
            with contextlib.suppress(OSError):
                st = os.lstat(path)  # scandir does not tell the number of links
                total += st.st_size if st.st_nlink <= 1 else 0
        else:
            total += st.st_size
    return count, total


def size_text(number):
    return "%.1f GB" % (number / 2 ** 30) if number >= 2 ** 30 / 10 else "%.0f MB" % (number / 2 ** 20)


# ------------------------------------------------------------------ removing

def unlink(path):
    try:
        os.unlink(path)
    except OSError:
        with contextlib.suppress(OSError):
            os.rmdir(path)  # a junction


def remove_tree(folder):
    """Deletes a folder. A link or junction in it is removed itself and never entered. No file is changed before it is deleted (it may
    be a hard link of a build), so a read-only one stays."""
    if is_link(folder):
        unlink(folder)
        return
    try:
        with os.scandir(folder) as entries:
            entries = list(entries)
    except OSError:
        return
    for entry in entries:
        if is_link(entry.path) or not entry.is_dir(follow_symlinks=False):
            unlink(entry.path)
        else:
            remove_tree(entry.path)
    with contextlib.suppress(OSError):
        os.rmdir(folder)


def discard(folder):
    """Takes the folder out of use at once. None when a program holds it."""
    gone = folder.with_name("_gone-%s-%s" % (folder.name, uuid.uuid4().hex[:6]))
    try:
        os.replace(folder, gone)
    except OSError:
        return None
    return gone


def who(rows):
    return ", ".join(sorted({r["by"] or r["agent"] or "somebody" for r in rows}))


def judge(item, rows, moment):
    """(remove it, why, until when it stays or None) for one build folder."""
    folder, kind, key = item["path"], item["kind"], item["key"]
    if is_link(folder):
        return False, "a link or junction: never touched", None
    games = moment.running_from(folder, key)
    if games:
        return False, "a game runs from it (%s)" % ", ".join(games), None
    mine = [r for r in rows if r["build"] == key]
    live = [r for r in mine if moment.alive(r)]
    needed = ("needed by " + who(live), max(map(moment.expires, live))) if live else None
    now, hold = moment.now, claim_seconds()
    if kind == "shared":
        if item["newest"]:
            return False, item["newest"], None
        if needed:
            return (False, *needed)
        if item["base_of"]:
            return False, item["base_of"] + " was made from it", None
        return True, "older than the newest builds and nobody needs it", None
    if kind == "private":
        owner = read_owner(folder)
        if needed:
            return (False, *needed)
        keep = owner.get("keepUntil", 0)
        cleaned = any(r.get("done") == "cleanup" and (r["agent"] == owner.get("agent") or r["by"] == owner.get("by")) for r in mine)
        if keep > now and not cleaned:
            return False, "kept (--keep-hours)", keep
        if any(r.get("done") for r in mine):
            return True, "its test is done", None
        last = max([last_change(folder), owner.get("made", 0), *map(moment.seen, mine),
                    *(moment.used(key, name) for name in moment.runs)])
        if now - last < hold:
            return False, "used or changed less than %g h ago" % (hold / 3600), last + hold
        return True, "not used for %g h" % (hold / 3600), None
    info = item["info"]
    age = now - info["builtAtEpoch"]
    others = [r for r in live if r["agent"] != info.get("agent")]
    if others:
        return False, "needed by " + who(others), max(map(moment.expires, others))
    if not live and any(r.get("done") == "cleanup" for r in mine):
        return True, "cleaned up by its agent", None
    if item["superseded"]:
        return True, "its agent has newer copies", None
    if needed:
        return (False, *needed)
    if age > ap.agentplay_copy.KEEP_HOURS * 3600:
        return True, "older than %d h" % ap.agentplay_copy.KEEP_HOURS, None
    if age > 3600 and not (ap.HOME / info["base"]).is_dir():
        return True, "its build is gone", None
    return False, "a light copy", info["builtAtEpoch"] + ap.agentplay_copy.KEEP_HOURS * 3600


def inventory(keep):
    """Every build folder: light copies first, then private builds, then shared builds (a copy holds its base)."""
    items, count = [], {}
    for path, info in ap.agentplay_copy.all_copies():  # newest first
        owner = (info.get("agent"), info.get("by"))
        count[owner] = count.get(owner, 0) + 1
        items.append({"path": path, "kind": "copy", "info": info, "base": info.get("base"), "superseded": count[owner] > ap.agentplay_copy.KEEP_PER_AGENT})
    folders = sorted(p for p in ap.HOME.iterdir() if p.is_dir()) if ap.HOME.is_dir() else []
    for path in folders:
        if path.name.lower().startswith(PRIVATE):
            items.append({"path": path, "kind": "private", "base": read_owner(path).get("base")})
    shared = [p for p in folders if SHARED.match(p.name)]
    try:
        latest = ap.LATEST.read_text(encoding="utf-8").strip()
    except OSError:
        latest = None
    for path in shared:
        newest = ("the newest shared build always stays" if path.name in (keep, latest) else
                  "one of the %d newest shared builds" % ap.KEEP_BUILDS if path in shared[-ap.KEEP_BUILDS:] else None)
        items.append({"path": path, "kind": "shared", "newest": newest})
    for item in items:
        item["key"] = key_of(item["path"])
    return items


def sweep(done=None, dry=False, now=None, keep=None, measure=False):
    """Removes every build folder nobody needs. `done(rows, moment)` first gives claims back. Returns the folders with what was decided."""
    gone = []
    with claims(dry) as rows:
        moment = Moment(now)
        if done:
            done(rows, moment)
        items, bases = inventory(keep), {}
        for item in items:
            if item["kind"] == "shared":
                item["base_of"] = bases.get(item["path"].name)
            item["remove"], item["why"], item["until"] = judge(item, rows, moment)
            item["needed"] = sorted({r["by"] or r["agent"] for r in rows if r["build"] == item["key"] and moment.alive(r)})
            item["playing"] = moment.players(item["key"])
            if measure and item["remove"]:
                item["freed"] = size_of(item["path"], freed=True)[1]
            if item["remove"] and not dry:
                moved = discard(item["path"])
                if moved is None:
                    item["remove"], item["why"] = False, "a program holds it"
                else:
                    gone.append(moved)
                    rows[:] = [r for r in rows if r["build"] != item["key"]]
            if not item["remove"] and item.get("base"):
                bases.setdefault(item["base"], item["path"].name)
        rows[:] = [r for r in rows if (ap.HOME / r["build"]).is_dir()]
    if not dry:
        copies = ap.agentplay_copy.copies_dir()
        gone += [*ap.HOME.glob("_gone-*"), *copies.glob("_gone-*")]
        for path in [*(copies / "_work").glob("*"), *(ap.HOME / "_making").glob("*")]:
            with contextlib.suppress(OSError):
                if (now or time.time()) - path.stat().st_mtime > 3600:
                    gone.append(path)
        for path in gone:
            remove_tree(path)
    return items


def tidy(**kw):
    """The clean-up that build, start and stop run. It never gets in their way."""
    try:
        return sweep(**kw)
    except Exception as error:  # a folder in a strange state is no reason to stop a test
        print("note: old builds were not cleaned up (%s: %s)" % (type(error).__name__, str(error)[:200]), flush=True)
        return []


# ------------------------------------------------------------------ done

def stopped(name, keep_hours=None, own_only=False):
    """The player `name` was stopped: its agent needs that build no longer, unless it has another game on it."""
    build = Moment().runs.get(name, (None,))[0]
    if build is None:
        return
    folder = ap.HOME / build
    until = time.monotonic() + 5  # Unity's crash handler runs from the same folder and ends a moment later
    while build.startswith(PRIVATE) and Moment().running_from(folder, build) and time.monotonic() < until:
        time.sleep(0.25)

    def give_back(rows, moment):
        agents = {r["agent"] for r in rows if r["build"] == build and r["by"] == name}
        if own_only:
            agents &= {me()}
        for agent in agents:
            busy = any(r["agent"] == agent and r["by"] != name and r["by"] in moment.players(build) for r in rows if r["build"] == build)
            for row in rows:  # without a session id there is no telling who is who: only the player's own claim then
                if row["build"] == build and row["agent"] == agent and (row["by"] == name or (agent and not busy)):
                    row["done"] = row.get("done") or "stop"
        if keep_hours and agents and build.startswith(PRIVATE) and folder.is_dir():
            write_owner(folder, read_owner(folder).get("by") or name, keep_hours)

    for item in tidy(done=give_back):
        if item["remove"]:
            print("removed %s (%s)%s" % (item["path"].name, item["why"], "; keep one longer with stop NAME --keep-hours 4" if item["kind"] == "private" else ""))


def matches(row, by):
    """Claims under the name `by`, and this session's under names that begin with it (by-1, by_boss); without a name, all of this session's."""
    mine = bool(row["agent"]) and row["agent"] == me()
    if by:
        return row["by"] == by or (mine and row["by"].startswith((by + "-", by + "_")))
    return mine


def shelves():
    """Lines about what is never removed automatically."""
    lines = []
    for name, what in (("videos", "recordings"), ("runs", "players' run folders"), ("_originals", "code of older builds")):
        folder = ap.HOME / name
        if folder.is_dir():
            count, total = size_of(folder)
            lines.append("%-11s %6d files, %s (%s)" % (name, count, size_text(total), what))
    others = sorted(p.name for p in ap.ROOT.parent.glob(ap.ROOT.name + "_*Build*") if p.is_dir())
    if others:
        lines.append("build projects beside this one (size not measured): " + ", ".join(others))
    return lines


def cmd_cleanup(args):
    said = []

    def give_back(rows, moment):
        found = [r for r in rows if matches(r, args.by)]
        for row in found:
            row["done"] = "cleanup"
        running = sorted(name for name, (build, on, _) in moment.runs.items() if on and any(r["by"] == name for r in found))
        said.append((len(found), running))

    items = sweep(done=give_back, dry=args.dry_run, measure=True)
    count, running = said[0]
    print("CLEANUP%s: %d claim(s) of %s given back%s" % (" (dry run, nothing changed)" if args.dry_run else "", count,
                                                         args.by or "this session", " (would be)" if args.dry_run else ""))
    removed = [i for i in items if i["remove"]]
    print("%s %d build folder(s), %s:" % ("would remove" if args.dry_run else "removed", len(removed), size_text(sum(i.get("freed", 0) for i in removed))))
    for item in removed:
        print("  %-7s %s: %s (%s)" % (item["kind"], item["path"].name, item["why"], size_text(item.get("freed", 0))))
    print_kept([i for i in items if not i["remove"]])
    if running:
        print("Still running, so their builds stay: %s. Stop them: stop NAME" % ", ".join(running))
    print("Never removed automatically (the user decides):")
    for line in shelves():
        print("  " + line)


def print_kept(items):
    waiting = []
    with contextlib.suppress(Exception):
        with ap.agentplay_schedule.state(ap.agentplay_schedule.board()) as data:
            waiting = [r["name"] for r in ([data["owner"]] if data.get("owner") else []) + data["queue"]]
    try:
        latest = ap.LATEST.read_text(encoding="utf-8").strip()
    except OSError:
        latest = None
    print("builds that stay:")
    for item in items:
        needed = ["%s (playing)" % n for n in item["playing"]] + [n for n in item["needed"] if n not in item["playing"]]
        if item["path"].name == latest:
            needed += ["%s (waiting for a build)" % n for n in waiting]
        print("  %-7s %s: %s%s%s" % (item["kind"], item["path"].name, item["why"],
                                     " until " + clock(item["until"]) if item["until"] else "",
                                     " | needed by: " + ", ".join(needed) if needed else ""))


def print_list():
    """For `list`: every build folder, who needs it and when it goes."""
    items = sweep(dry=True)
    print_kept([i for i in items if not i["remove"]])
    for item in items:
        if item["remove"]:
            print("  %-7s %s: goes at the next clean-up (%s)" % (item["kind"], item["path"].name, item["why"]))
    for line in shelves():
        print(line)


# ------------------------------------------------------------------ a private build

def copy_build(source, target):
    """Hard links to every file of a build, real copies of those an agent may change."""
    for path, st in walk(source):
        rel = os.path.relpath(path, source).replace(os.sep, "/")
        if rel.split("/")[0] == ap.COMPILE_DIR or rel in ("build-info.json", "source-manifest.json.gz", "build-result.txt", OWNER):
            continue
        out = target / rel
        if stat.S_ISDIR(st.st_mode):
            out.mkdir(parents=True, exist_ok=True)
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        if rel.startswith(OWN_FILES):
            shutil.copy2(path, out)
        else:
            os.link(path, out)


def cmd_private(args):
    """`private NAME`: a build folder of your own, or take over and renew the one that is there."""
    name = args.name[len(PRIVATE):] if args.name.startswith(PRIVATE) else args.name
    ap.run_dir(name)  # the same letters as a player's name
    check_keep(args.keep_hours)
    target, by = ap.HOME / (PRIVATE + name), args.by or name
    if target.exists():
        if is_link(target) or not (target / ap.EXE).exists():
            ap.fail("%s is there but is no player folder of its own" % target, 2)
        owner, moment = read_owner(target), Moment()
        with claims(dry=True) as rows:
            others = [r for r in rows if r["build"] == key_of(target) and r["agent"] != me() and moment.alive(r)]
        if owner.get("agent") not in (None, me()) and others:
            ap.fail("%s is in use by %s: choose another name" % (target.name, who(others)), 4)
        write_owner(target, by, args.keep_hours)
        claim(target, by)
        how = "yours now (it was there)"
    else:
        source = Path(args.source).resolve() if args.source else ap.latest_build()
        if source is None or not (source / ap.EXE).exists():
            ap.fail("no build to copy: run agentplay.py build, or --from FOLDER", 2)
        no_disk = agentplay_room.disk_problem(0.2)
        if no_disk:
            ap.fail(no_disk)
        holder = by + "-copying"
        if not claim(source, holder):
            ap.fail("%s has just been removed: run it again" % source.name)
        work = ap.HOME / "_making" / ("%s-%s" % (target.name, uuid.uuid4().hex[:6]))
        try:
            work.mkdir(parents=True)
            copy_build(source, work)
            write_owner(work, by, args.keep_hours, base=source.name)
            os.replace(work, target)  # only a whole folder gets the name
        finally:
            remove_tree(work)
            with claims() as rows:
                rows[:] = [r for r in rows if not (r["agent"] == me() and r["by"] == holder)]
        claim(target, by)
        how = "made from " + source.name
    print("PRIVATE %s, %s. AgentPlay_Data/Managed is a real copy; every other file is a hard link to a build: delete it before you write a new one."
          % (target, how))
    print('Start: start NAME --folder "%s". It is removed when its last player stops%s. When your test is done: cleanup --by %s'
          % (target, ", but not before %s" % clock(read_owner(target)["keepUntil"]) if args.keep_hours else " (keep it: --keep-hours 4)", by))
    tidy()


def register(sub):
    p = sub.add_parser("private", help="a build folder of your own (_private_NAME, hard links), removed when your test is done")
    p.add_argument("name")
    p.add_argument("--from", dest="source", help="the player folder to copy (default: the newest shared build)")
    p.add_argument("--by", help="your agent name, when it is not NAME")
    p.add_argument("--keep-hours", type=float, help="do not remove it for this long, also when its players stop (at most 72)")
    p.set_defaults(func=cmd_private)
    p = sub.add_parser("cleanup", help="at the end of your task: give your builds back and remove what nobody needs; videos and runs are only shown")
    p.add_argument("--by", help="your agent name: its claims, and this session's under NAME-... (default: all of this session's)")
    p.add_argument("--dry-run", action="store_true", help="only say what would be removed")
    p.set_defaults(func=cmd_cleanup)
