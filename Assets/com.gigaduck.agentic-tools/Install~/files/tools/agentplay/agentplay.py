#!/usr/bin/env python3
"""Drive standalone players of the game for agents, with no Unity editor open.

Several agents can each run their own player at once: every instance has its own folder and its
own save file. See Docs/AGENT_PLAY.md. Standard library only. Installed from the Agentic Tools package
(com.gigaduck.agentic-tools, Install~/files/tools/agentplay): change it there, not in a project.
Project settings: tools/agentplay/agentplay.json; project commands: tools/agentplay/agentplay_project.py.

  agentplay.py plan --by NAME --minutes 3      announce/update while finishing, --cancel to withdraw. build --by NAME signals ready
  agentplay.py coordination                    check approval before asking, shared schedule and player queue
  agentplay.py info [--files]                  newest build: age, commit, changes; exit 0 current, 3 stale, 2 none
  agentplay.py build --by NAME --mine PATH...  make YOUR changes testable, the quickest way that is right: SHARED (the newest build
                                               holds them), LIGHT COPY (only scripts changed: seconds, no Unity), or a full build
  agentplay.py start NAME [--headless] ...     start a player called NAME
  agentplay.py send NAME '{"op":"status"}'     send one command and print the answer
  agentplay.py shot NAME --pos 1,2,3 --look 4,5,6 [--as hall]
  agentplay.py sheet NAME                      pack the player's pictures into contact sheets
  agentplay.py stop NAME | stop --all          quit players
  agentplay.py list                            show builds (who needs each, when it goes), running players, sizes
  agentplay.py private NAME [--keep-hours H]    a build folder of your own (_private_NAME), removed when your test is done
  agentplay.py cleanup [--by NAME] [--dry-run]  at the end of your task: give your builds back, remove what nobody needs
  agentplay.py editor status|claim|release --by NAME   the one agent slot for editor Play Mode tests

  agentplay.py record NAME start|mark|snap|status|stop   record what the player sees (MP4 + captions + keyframes)
  agentplay.py video list|info|sheet|frame|open|prune    recorded videos (Builds/AgentPlay/videos)
  agentplay.py observe NAME / step NAME '{...}'          what the bot can see and use; one recorded exploration step
  agentplay.py learn NAME --scope S                      learn to play segments until mastered (shared knowledge base)
  agentplay.py playtest NAME --scope S                   play a whole chunk with the learned routes, record it, report
  agentplay.py deeptest NAME --scope S                   try everything in a section (interactables, items, moves): find bugs
  agentplay.py kb status|brief|show|lesson|route ...     the shared knowledge base other agents reuse
  agentplay.py serve [--port 8765]                       dashboard and HTTP API: players, videos, playtests, knowledge
"""
import argparse
import contextlib
import ctypes
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import agentplay_clean
import agentplay_copy
import agentplay_schedule
import agentplay_fit
import agentplay_room
import agentplay_sound

def find_root():
    """The Unity project this tool belongs to: the nearest folder above it with ProjectSettings/ProjectVersion.txt."""
    here = Path(__file__).resolve().parent
    for folder in [here, *here.parents]:
        if (folder / "ProjectSettings" / "ProjectVersion.txt").is_file():
            return folder
    return here.parents[1]


ROOT = find_root()
CONFIG_FILE = Path(__file__).resolve().parent / "agentplay.json"
PLUGIN_FILE = Path(__file__).resolve().parent / "agentplay_project.py"


def load_config():
    """Project settings (all optional): defaultScene, buildMethod, unityEditorRoot."""
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as error:
        print("ERROR: %s is not valid JSON: %s" % (CONFIG_FILE, error), file=sys.stderr)
        sys.exit(1)


CONFIG = load_config()
CLONE = ROOT.parent / (ROOT.name + "_AgentBuild")  # beside the project, so package paths and path lengths stay the same
SEEDED = "agentplay-seeded.txt"
HOME = ROOT / "Builds" / "AgentPlay"
STAGE = HOME / "_stage"
RUNS = HOME / "runs"
LATEST = HOME / "latest.txt"
BUILD_LOCK = HOME / "build.lock"
EXE = "AgentPlay.exe"
KEEP_BUILDS = 2
STALE_HEARTBEAT = 90  # seconds; a slow scene load can block the main thread for a while
BUILD_OPTIONS = ("-batchmode", "-buildTarget", "Win64", "-executeMethod",
                 CONFIG.get("buildMethod") or "Gigaduck.AgenticTools.AgentPlay.AgentPlayBuild.BuildFromCommandLine")
BUILD_ENV = {"AGENTPLAY_BUILD": "1"}
INPUT_FOLDERS = ("Assets", "Packages", "ProjectSettings")
# Part of every build's name. Change it when builds made by an older tool must no longer be used (other build options, another way to
# drive the player); not for every change of this file, or an update of the tool would cost everybody a full build. This value is what
# version 1.14.0 wrote, so its builds stay valid.
BUILD_RECIPE = "be6c1a8b1c851ef7ba19f5d71deebf24bd3ed6dfee14103a77ef79a9672668fd"


def fail(message, code=1):
    print("ERROR: " + message, file=sys.stderr)
    sys.exit(code)


# ------------------------------------------------------------------ build

def scan_sources(root=None):
    """Scan the Unity inputs of the project or build copy. Returns (extras, files): `extras` are non-file inputs
    (build options, this tool, unresolved packages); `files` maps "Assets/x.cs" to "size|signature". The stamp is a
    hash of both; the file map is kept with each build so a later build can list exactly what changed."""
    root = ROOT if root is None else root
    extras = [repr((BUILD_OPTIONS, BUILD_ENV)), BUILD_RECIPE]
    files = {}

    def walk(top, label):
        stack, cut = [str(top)], len(str(top)) + 1  # plain text paths: pathlib took most of the time of this scan
        while stack:
            with os.scandir(stack.pop()) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name != ".git":
                            stack.append(entry.path)
                    else:
                        st = entry.stat(follow_symlinks=False)
                        name = label + "/" + entry.path[cut:].replace(os.sep, "/")
                        if entry.name.lower().endswith((".cs", ".asmdef", ".asmref", ".json")) or label == "ProjectSettings":
                            signature = hashlib.sha256(Path(entry.path).read_bytes()).hexdigest()
                        else:
                            signature = str(st.st_mtime_ns)
                        files[name] = f"{st.st_size}|{signature}"

    for folder in INPUT_FOLDERS:
        walk(root / folder, folder)
    # Packages referenced with file: live outside the project but compile into the player.
    manifest = json.loads((root / "Packages" / "manifest.json").read_text(encoding="utf-8"))
    for name, reference in manifest.get("dependencies", {}).items():
        if reference.startswith("file:"):
            package = (root / "Packages" / reference[5:]).resolve()
            if package.is_dir():
                walk(package, f"package:{name}")
            else:
                extras.append(f"missing local package: {name}")
    return extras, files


def stamp_of(extras, files):
    entries = list(extras) + [f"{name}|{value}" for name, value in files.items()]
    entries.sort()
    return hashlib.sha256("\n".join(entries).encode("utf-8", "surrogateescape")).hexdigest()[:12]


def source_stamp(root=None):
    """Fingerprint Unity inputs and build options, relative to the project or build copy."""
    return stamp_of(*scan_sources(root))


def editor_is_open():
    """The editor keeps Temp/UnityLockfile open exclusively while it has this project."""
    lock = ROOT / "Temp" / "UnityLockfile"
    if not lock.exists():
        return False
    try:
        with open(lock, "r+b"):
            return False
    except OSError:
        return True


def unity_exe():
    if os.environ.get("UNITY_EXE"):
        return Path(os.environ["UNITY_EXE"])
    text = (ROOT / "ProjectSettings" / "ProjectVersion.txt").read_text(encoding="utf-8")
    version = re.search(r"m_EditorVersion:\s*(\S+)", text).group(1)
    editors = Path(CONFIG.get("unityEditorRoot") or r"C:\Program Files\Unity\Hub\Editor")
    exe = editors / version / "Editor" / "Unity.exe"
    if not exe.exists():
        fail("Unity %s is not installed at %s (set unityEditorRoot in %s or the UNITY_EXE environment variable)"
             % (version, exe, CONFIG_FILE.name))
    return exe


def latest_build():
    if not LATEST.exists():
        return None
    path = HOME / LATEST.read_text(encoding="utf-8").strip()
    return path if (path / EXE).exists() else None


# ------------------------------------------------------------------ build records
# Every build writes build-info.json (read it, or Builds/AgentPlay/latest.json, to see when it was made, from which
# commit and what changed since the previous build) and source-manifest.json.gz (the file map the next build and
# `agentplay.py info` diff against). history.jsonl keeps one short line per build.

KINDS = {".cs": "code", ".asmdef": "code", ".asmref": "code", ".unity": "scene", ".prefab": "prefab",
         ".shader": "shader", ".shadergraph": "shader", ".hlsl": "shader", ".cginc": "shader"}
# Notes about where an art file came from (the asset-sources package): only its editor window reads them. They are in the fingerprint of older
# builds, but a new one is no reason to build.
NOTES = "ProjectSettings/AssetSources/"
LISTED_FILES = 60  # changed files stored in the record; `info --files` prints them all


def kind_of(name):
    if name.startswith("ProjectSettings/"):
        return "settings"
    if name.startswith("Packages/") or name.startswith("package:"):
        return "packages"
    base = name[:-5] if name.endswith(".meta") else name
    return KINDS.get(os.path.splitext(base)[1].lower(), "assets")


def change_summary(old, new):
    """Diff two file maps from scan_sources. Pure and cheap; works on uncommitted work because it never asks Git."""
    old, new = ({n: v for n, v in files.items() if not n.startswith(NOTES)} for files in (old, new))
    added = sorted(set(new) - set(old))
    deleted = sorted(set(old) - set(new))
    modified = sorted(name for name in set(new) & set(old) if new[name] != old[name])
    by_kind = {}
    for letter, names in (("added", added), ("modified", modified), ("deleted", deleted)):
        for name in names:
            by_kind.setdefault(kind_of(name), {"added": 0, "modified": 0, "deleted": 0})[letter] += 1
    kinds = ", ".join("%s %d" % (kind, sum(counts.values())) for kind, counts in sorted(by_kind.items()))
    total = len(added) + len(modified) + len(deleted)
    text = ("%d file(s) changed (+%d ~%d -%d: %s)" % (total, len(added), len(modified), len(deleted), kinds)
            if total else "no source file differs")
    lines = ["A " + n for n in added] + ["M " + n for n in modified] + ["D " + n for n in deleted]
    return {"total": total, "added": len(added), "modified": len(modified), "deleted": len(deleted),
            "byKind": by_kind, "text": text, "files": lines}


def git_text(*args):
    """Read-only Git (the shared tree must never be changed). Empty text when Git is missing or slow."""
    try:
        proc = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, errors="replace", timeout=90,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def git_state():
    inputs = ["--", *INPUT_FOLDERS]
    dirty = git_text("status", "--porcelain", *inputs)
    return {"commit": git_text("rev-parse", "--short", "HEAD") or None,
            "branch": git_text("rev-parse", "--abbrev-ref", "HEAD") or None,
            "uncommittedPaths": len(dirty.splitlines()),
            "diffStatVsCommit": git_text("diff", "--shortstat", "HEAD", *inputs) or "none"}


def read_info(build):
    try:
        return json.loads((build / "build-info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_manifest(build):
    try:
        with gzip.open(build / "source-manifest.json.gz", "rt", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def age_text(epoch):
    seconds = max(0, int(time.time() - epoch))
    if seconds < 90:
        return "%ds" % seconds
    if seconds < 5400:
        return "%d min" % round(seconds / 60)
    return "%.1f h" % (seconds / 3600)


def one_line(info):
    git = info.get("git") or {}
    since = info.get("sinceBuild")
    previous = since["text"] + " vs the previous build" if since else "no previous build to compare"
    return "%s built %s (%s ago, took %ds, by %s) from commit %s on %s with %d uncommitted path(s); %s" % (
        info.get("name"), info.get("builtAt"), age_text(info.get("builtAtEpoch", time.time())), info.get("durationSeconds", 0),
        info.get("builtBy") or "unknown", git.get("commit"), git.get("branch"), git.get("uncommittedPaths", 0), previous)


def make_info(stamp, summary, files, previous_build, began, attempts, built_by, inputs_at=0):
    old = read_manifest(previous_build) if previous_build is not None else None
    since = None
    if old is not None:
        since = change_summary(old, files)
        since = dict(since, previous=previous_build.name, files=since["files"][:LISTED_FILES],
                     filesTruncated=since["total"] > LISTED_FILES)
    now = time.time()
    return {"stamp": stamp, "builtAt": time.strftime("%Y-%m-%d %H:%M:%S"), "builtAtEpoch": int(now),
            "durationSeconds": int(now - began), "inputsAtEpoch": inputs_at, "attempts": attempts, "builtBy": built_by, "unity": summary,
            "git": git_state(), "fileCount": len(files), "sinceBuild": since}


def write_text_atomic(path, text):
    temp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_text(text, encoding="utf-8")
        for retry in range(8):  # a short-lived Windows reader can prevent replacement
            try:
                os.replace(temp, path)
                return
            except PermissionError:
                if retry == 7:
                    raise
                time.sleep(.02)
    finally:
        temp.unlink(missing_ok=True)


def promote(stamp, info, files):
    """Move a finished _stage to its own folder and record it. Running players keep using their old one."""
    name = "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), stamp)
    info = dict(info, name=name)
    write_text_atomic(STAGE / "build-info.json", json.dumps(info, indent=1))
    with gzip.open(STAGE / "source-manifest.json.gz", "wt", encoding="utf-8") as handle:
        json.dump(files, handle)
    os.replace(STAGE, HOME / name)
    write_text_atomic(HOME / "latest.json", json.dumps(info, indent=1))
    short = {key: info[key] for key in ("name", "builtAt", "durationSeconds", "builtBy", "git")}
    short["changes"] = (info["sinceBuild"] or {}).get("text")
    with open(HOME / "history.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(short) + "\n")
    write_text_atomic(LATEST, name)
    prune(keep=name)
    return name, info


def prune(keep):
    """Deletes what nobody needs (agentplay_clean.py): never a build a player runs from or an agent has a claim on, never `keep`."""
    agentplay_clean.tidy(keep=keep)


def acquire_build_lock():
    """Only one build at a time; a second caller waits for it, then usually finds the build it wanted."""
    HOME.mkdir(parents=True, exist_ok=True)
    told = False
    while True:
        try:
            fd = os.open(BUILD_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return
        except FileExistsError:
            try:
                owner = int(BUILD_LOCK.read_text() or "0")
            except (OSError, ValueError):
                owner = 0
            # New callers reach this only as head of the board. Also recover an interrupted legacy lock write.
            try:
                written = BUILD_LOCK.stat().st_mtime
            except FileNotFoundError:
                continue
            if not owner and time.time() - written > 10:
                BUILD_LOCK.unlink(missing_ok=True)
                continue
            if owner and not pid_alive(owner, "python", written):
                BUILD_LOCK.unlink(missing_ok=True)
                continue
            if not told:  # once: a line every few seconds only fills the waiting agent's context
                print("waiting for another agent's build (pid %s)..." % owner, flush=True)
                told = True
            agentplay_schedule.check_cancelled()
            time.sleep(5)


def robocopy(source, target, *extra):
    """Mirror a folder keeping file times, so Unity in the copy only re-imports what really changed."""
    proc = subprocess.run(["robocopy", str(source), str(target), "/MIR", "/COPY:DAT", "/DCOPY:T", "/MT:8", "/R:1", "/W:1",
                           "/NFL", "/NDL", "/NJH", "/NJS", "/NP", *extra],
                          capture_output=True, text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode >= 8:  # robocopy: below 8 means success
        fail("copying %s failed (robocopy %d): %s" % (source, proc.returncode, proc.stdout[-800:]))


def sync_clone():
    """The build copy has its own Library and is only opened in batch mode, so an open editor is never disturbed."""
    if not (CLONE / "Library").exists() or not (CLONE / SEEDED).exists():
        print("first build: seeding the build copy's Library (only happens once)...", flush=True)
        # A copied PID file can make the batch editor terminate another editor's compiler.
        robocopy(ROOT / "Library", CLONE / "Library", "/XF", "*-lock", "*.lock", "*.pid", "/XD", "Temp", "RunState")
        (CLONE / SEEDED).write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
    for folder in INPUT_FOLDERS:
        robocopy(ROOT / folder, CLONE / folder)


def compile_errors(log):
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    # A licensing timeout (several Unitys starting together) disables every package, which then shows up as
    # hundreds of false "namespace not found" errors. It passes by itself, so it counts as retryable.
    if "Unknown entitlement status" in text:
        return ["Unity licensing timed out while the machine was busy (not a code problem)"]
    # A git package that cannot be downloaded (a network or TLS hiccup) stops the build before it compiles; it passes too.
    fetch = re.search(r"Error when executing git command\. fatal: unable to access[^\n]*", text)
    if fetch:
        return ["a git package could not be downloaded (network, not a code problem): " + fetch.group(0)[:200]]
    seen = []
    for line in text.splitlines():
        if "error CS" in line and not line.startswith("[AgentPlayBuild]") and line not in seen:
            seen.append(line)
    return seen[:12]


PIN_OVERRIDES = {}  # package name -> revision, applied to the build copy only (build --pin)


def resolve_pins(specs):
    """--pin NAME=REV, REV a commit hash or "committed" (the revision in the last commit's Packages/manifest.json)."""
    pins = {}
    committed = None
    for spec in specs or []:
        if "=" not in spec:
            fail("--pin wants NAME=REVISION (a commit hash or 'committed'), got '%s'" % spec, 2)
        name, rev = spec.split("=", 1)
        if rev == "committed":
            if committed is None:
                proc = subprocess.run(["git", "-C", str(ROOT), "show", "HEAD:Packages/manifest.json"], capture_output=True, text=True,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                committed = json.loads(proc.stdout).get("dependencies", {}) if proc.returncode == 0 else {}
            url = committed.get(name, "")
            if "#" not in url:
                fail("the last commit pins no revision of %s" % name, 2)
            rev = url.rsplit("#", 1)[1]
        pins[name] = rev
    return pins


def apply_pins(pins):
    """Points the build copy's manifest and lock at the given revisions. Returns {name: (from, to)}."""
    applied = {}
    manifest_path, lock_path = CLONE / "Packages" / "manifest.json", CLONE / "Packages" / "packages-lock.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    lock = json.loads(lock_path.read_text(encoding="utf-8")) if lock_path.exists() else {"dependencies": {}}
    for name, rev in pins.items():
        url = manifest.get("dependencies", {}).get(name)
        if not url or "#" not in url:
            fail("--pin %s: the manifest has no git revision for it" % name, 2)
        base, old = url.rsplit("#", 1)
        manifest["dependencies"][name] = base + "#" + rev
        entry = lock.get("dependencies", {}).get(name)
        if entry:
            entry["version"] = base + "#" + rev
            entry["hash"] = rev
        applied[name] = (old, rev)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    return applied


def same_resolution(before, after, ignore):
    """Lock files equal apart from the overridden packages (Unity may fill in their dependencies differently)."""
    try:
        a, b = json.loads(before), json.loads(after)
    except ValueError:
        return before == after
    for name in ignore:
        a.get("dependencies", {}).pop(name, None)
        b.get("dependencies", {}).pop(name, None)
    return a == b


def worker_limit():
    """Unity's switch for fewer worker threads: AGENTPLAY_BUILD_WORKERS or "buildWorkers" in agentplay.json, else a third of the PC's threads
    (from 12 on); 0 = Unity decides. Unity starts a worker for every thread of the PC. When something holds the build to a part of the
    processor, they are too many and wake each other millions of times a second: reading the stored shader variants then takes more than an
    hour instead of a minute. Not part of the build's fingerprint: the result is the same."""
    count, threads = os.environ.get("AGENTPLAY_BUILD_WORKERS") or CONFIG.get("buildWorkers"), os.cpu_count() or 1
    count = int(count) if count is not None else threads // 3 if threads >= 12 else 0
    return ["-job-worker-count", str(count)] if count > 0 else []


def build_once(timeout):
    """One sync and batch-mode build. Returns (stamp, summary, compile errors, file map); a stamp of None means it failed."""
    for attempt in range(3):
        extras, files = scan_sources()
        stamp = stamp_of(extras, files)
        sync_clone()
        if stamp == source_stamp(CLONE) == source_stamp():
            break
        print("Source and build copy differ after sync; retrying.", flush=True)
    else:
        return None, "source changed during sync or the build copy resolves different local packages", [], None
    applied = apply_pins(PIN_OVERRIDES) if PIN_OVERRIDES else {}
    if applied:
        print("build copy only: " + ", ".join("%s at %s (working tree: %s)" % (n, to[:10], fr[:10]) for n, (fr, to) in applied.items()),
              flush=True)
    lock = CLONE / "Packages" / "packages-lock.json"
    package_resolution = lock.read_bytes()
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    log = HOME / "build.log"
    print("building (log: %s)..." % log, flush=True)
    env = dict(os.environ, **BUILD_ENV)
    env.pop("UNITY_MCP_ALLOW_BATCH", None)  # the build copy must never register with the agents' MCP server
    try:
        proc = subprocess.run([str(unity_exe()), "-projectPath", str(CLONE), *BUILD_OPTIONS, *worker_limit(),
                               "-agentOut", str(STAGE), "-logFile", str(log)], timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return None, "did not finish within %ds; see %s" % (timeout, log), [], None
    result = STAGE / "build-result.txt"
    summary = result.read_text(encoding="utf-8") if result.exists() else "no result written"
    if proc.returncode != 0 or not (STAGE / EXE).exists():
        return None, "exit %d: %s; see %s" % (proc.returncode, summary, log), compile_errors(log), None
    if not same_resolution(package_resolution, lock.read_bytes(), applied):
        return None, "Unity resolved different package revisions in the build copy; check Packages/packages-lock.json", [], None
    return stamp, summary, [], files


def cmd_shader_report(args):
    """Dry run: says how many shader variants a build would compile and which keywords cause them. Compiles none."""
    with agentplay_schedule.request("shader-report", time.time(), shader=True) as row:
        agentplay_schedule.turn(row, None)
        with agentplay_schedule.exclusive(row), agentplay_schedule.unity_slot():
            run_shader_report(args)


def run_shader_report(args):
    try:
        report = HOME / "shader-report.txt"
        report.unlink(missing_ok=True)
        os.environ["AGENTPLAY_SHADER_REPORT"] = str(report)
        began = time.time()
        for attempt in range(args.retries + 1):
            stamp, summary, errors, _ = build_once(args.timeout)
            if not errors:
                break
            print("attempt %d: %s" % (attempt + 1, errors[0][:300]), flush=True)
            if attempt < args.retries:
                time.sleep(args.retry_wait)
        shutil.rmtree(STAGE, ignore_errors=True)  # a player without shaders must never be used
        if errors:
            fail("errors:\n  " + "\n  ".join(errors))
        if not report.exists():
            fail("no report written: " + summary)
        print("dry run took %.0fs, report: %s" % (time.time() - began, report))
        print(report.read_text(encoding="utf-8")[:6000])
    finally:
        os.environ.pop("AGENTPLAY_SHADER_REPORT", None)


# ------------------------------------------------------------------ code-only changes, no Unity
# Changed scripts need no Unity: agentplay_copy.py compiles Assembly-CSharp again as Unity's player build did and swaps that one DLL
# into a hardlinked copy of the build. `build --mine` makes such a light copy for one agent, with only that agent's scripts;
# `build` without --mine patches the shared build with every saved script. Whatever a swapped DLL cannot do truthfully is refused,
# and a full build runs.

PLAYER_ASSEMBLY = "Assembly-CSharp"
COMPILE_DIR = "_compile"  # in each build: the player compile command it was made with
TOOLS = HOME / "_tools"


def dotnet_exe():
    exe = unity_exe().parent / "Data" / "DotNetSdk" / "dotnet.exe"
    if not exe.exists():
        fail("Unity's bundled .NET SDK is missing: " + str(exe))
    return exe


def csc_dll():
    found = sorted((dotnet_exe().parent / "sdk").glob("*/Roslyn/bincore/csc.dll"))
    if not found:
        fail("Roslyn csc.dll not found in Unity's .NET SDK")
    return found[-1]


def run_quiet(cmd, cwd=None, timeout=600):
    return subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True, errors="replace",
                          timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def cs_source(name):
    return Path(__file__).with_name(name + ".cs")


def cs_tool(name, libraries=()):
    """Compile tools/agentplay/NAME.cs once (and again when it changes) with Unity's bundled .NET (8 or later)."""
    source = cs_source(name)
    digest = hashlib.sha256(source.read_bytes() + "".join(str(l) for l in libraries).encode() + b"rollForward=Major").hexdigest()[:12]
    out = TOOLS / ("%s-%s.dll" % (name, digest))  # each version its own file: another agent may just be running the last one
    config = out.with_suffix(".runtimeconfig.json")  # written last: with it the tool is complete
    if config.exists():
        return out
    with agentplay_room.locked(TOOLS / "compile.lock"):  # several agents may need it for the first time at the same moment
        if config.exists():
            return out
        packs = list((dotnet_exe().parent / "packs" / "Microsoft.NETCore.App.Ref").glob("*/ref/net*"))
        if not packs:
            fail("the .NET reference assemblies are not in Unity's .NET SDK")
        pack = max(packs, key=lambda p: [int(n) for n in re.findall(r"\d+", p.parts[-3])])  # .NET 8 up to Unity 6000.6, 10 from 6000.7
        refs, version = [*sorted(pack.glob("*.dll")), *libraries], pack.parts[-3]
        proc = run_quiet([dotnet_exe(), "exec", csc_dll(), "/nologo", "/noconfig", "/nostdlib", "/target:exe", "/optimize+", "/langversion:latest",
                          "/nullable:disable", "/out:" + str(out), *("/r:" + str(r) for r in refs), str(source)])
        if proc.returncode != 0:
            fail("%s did not compile:\n%s" % (name, proc.stdout[-2000:]))
        write_text_atomic(config, json.dumps(
            {"runtimeOptions": {"tfm": pack.name, "rollForward": "Major",
                                "framework": {"name": "Microsoft.NETCore.App", "version": version}}}))
        return out


def dllcheck_tool():
    return cs_tool("DllCheck")


AGENT_DEFINE = "-define:AGENT_PLAY"


def is_agent_rsp(rsp):
    try:
        return AGENT_DEFINE in rsp.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False


def player_dag():
    """The build copy's player compile folder (Library/Bee/artifacts/<hash>P.dag) that the agent build used: Bee also
    keeps graphs for other build kinds (PDev = Development, E = editor) with different defines, so pick by the define."""
    found = [p for p in (CLONE / "Library" / "Bee" / "artifacts").glob("*.dag") if is_agent_rsp(p / (PLAYER_ASSEMBLY + ".rsp"))]
    return max(found, key=lambda p: (p / (PLAYER_ASSEMBLY + ".dll")).stat().st_mtime if (p / (PLAYER_ASSEMBLY + ".dll")).exists() else 0) if found else None


def save_compile_command(stage):
    """Keep the player compile command beside a full build, so later patches use exactly its options."""
    dag = player_dag()
    if dag is None:
        return
    target = stage / COMPILE_DIR
    target.mkdir(exist_ok=True)
    for suffix in (".rsp", ".rsp2", ".UnityAdditionalFile.txt"):
        source = dag / (PLAYER_ASSEMBLY + suffix)
        if source.exists():
            shutil.copy2(source, target / source.name)
    agentplay_copy.save_postprocess_command(target)


def patch_reason(change):
    """None when every changed input is a script under Assets/, else why a full build is needed."""
    for line in change["files"]:
        name = line[2:]
        if not (name.startswith("Assets/") and (name.endswith(".cs") or name.endswith(".cs.meta"))):
            return "%s is not a script" % name
    return None


# Agents who make a private copy of a build by hand use these two; light copies have their own, stricter way (agentplay_copy.py).

def player_sources():
    """Assets/ scripts that Unity compiles into Assembly-CSharp: not under an Editor folder, not in a folder
    with its own .asmdef/.asmref, not in Plugins/Standard Assets (firstpass). Matches Unity's list (checked 2026-11-08)."""
    owned, sources = [], []
    for folder, dirs, names in os.walk(ROOT / "Assets"):
        if any(n.endswith((".asmdef", ".asmref")) for n in names):
            owned.append(Path(folder))
    owned_set = {p.as_posix() for p in owned}
    for folder, dirs, names in os.walk(ROOT / "Assets"):
        rel = Path(folder).relative_to(ROOT)
        parts = rel.parts
        if any(p.lower() == "editor" for p in parts) or (len(parts) > 1 and parts[1] in ("Plugins", "Standard Assets", "Pro Standard Assets")):
            dirs[:] = []
            continue
        if Path(folder).as_posix() in owned_set:
            dirs[:] = []
            continue
        sources += [(rel / n).as_posix() for n in names if n.endswith(".cs")]
    return sorted(sources)


def compile_patch(base, out_dir):
    """Recompile Assembly-CSharp from the working tree, referencing the base build's own DLLs. Returns (dll, errors)."""
    command = base / COMPILE_DIR
    rsp = command / (PLAYER_ASSEMBLY + ".rsp")
    if not is_agent_rsp(rsp):
        dag = player_dag()
        if dag is None:
            return None, ["no player compile command saved; a full build records one"]
        command, rsp = dag, dag / (PLAYER_ASSEMBLY + ".rsp")
    managed = base / "AgentPlay_Data" / "Managed"
    out_dir.mkdir(parents=True, exist_ok=True)
    dll = out_dir / (PLAYER_ASSEMBLY + ".dll")
    lines = []
    for line in rsp.read_text(encoding="utf-8").splitlines():
        if not line or line.endswith('.cs"') or line.startswith(("-out:", "-refout:")):
            continue
        match = re.match(r'^(-r:|-analyzer:|/additionalfile:)"(.*)"$', line)
        if match:
            flag, path = match.groups()
            if flag == "-r:" and "/Bee/artifacts/" in path:
                path = str(managed / (Path(path).name[:-len(".ref.dll")] + ".dll"))  # the build's own copy
                if not Path(path).exists():
                    return None, ["the build has no %s" % Path(path).name]
            elif flag == "/additionalfile:":
                path = str(command / Path(path).name)
            elif not Path(path).is_absolute():
                path = str(CLONE / path)
            line = '%s"%s"' % (flag, path)
        lines.append(line)
    lines.append('-out:"%s"' % dll)
    lines += ['"%s"' % s for s in player_sources()]
    patch_rsp = out_dir / "patch.rsp"
    patch_rsp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    extra = [command / (PLAYER_ASSEMBLY + ".rsp2")]
    proc = run_quiet([dotnet_exe(), "exec", csc_dll(), "/nostdlib", "/noconfig", "/shared", "@" + str(patch_rsp),
                      *("@" + str(p) for p in extra if p.exists())], cwd=ROOT)
    if proc.returncode != 0 or not dll.exists():
        errors = [l.strip() for l in proc.stdout.splitlines() if "error CS" in l]
        return None, (errors or [proc.stdout[-1500:]])[:12]
    return dll, []


def link_tree(source, target):
    """Hardlink every file of a build into a new folder: instant and costs no disk space."""
    for folder, dirs, names in os.walk(source):
        rel = Path(folder).relative_to(source)
        if rel.parts and rel.parts[0] == COMPILE_DIR:
            continue
        (target / rel).mkdir(parents=True, exist_ok=True)
        for n in names:
            if not rel.parts and n in ("build-info.json", "source-manifest.json.gz", "build-result.txt"):
                continue
            os.link(Path(folder) / n, target / rel / n)


def replace_file(path, data):
    """Break the hardlink before writing, so the base build is never changed."""
    path.unlink(missing_ok=True)
    path.write_bytes(data)


def try_patch(base, files, stamp, by, began, inputs_at=0):
    """Make a new build from `base` by swapping in a recompiled Assembly-CSharp. Returns (name, None) or (None, reason)."""
    old = read_manifest(base)
    if old is None:
        return None, "the newest build has no file map"
    change = change_summary(old, files)
    reason = patch_reason(change)
    if reason:
        return None, reason
    changes = agentplay_copy.changed(files, old)
    work = HOME / "_patch"
    shutil.rmtree(work, ignore_errors=True)
    try:
        sources = agentplay_copy.save_sources(base, old)
        scripts, outside = agentplay_copy.sort_changes(changes, old, files, sources)
        agentplay_copy.take(scripts, work / "own")
        tested = agentplay_copy.start_self_test(base)
        dll = agentplay_copy.compile_game(base, scripts, work / "own", work / "code")
        tested()
        check = agentplay_copy.check_code(base, dll)
    except agentplay_copy.CompileError as error:
        return None, "compile failed:\n  %s" % error
    except (agentplay_copy.Refused, OSError, subprocess.SubprocessError) as why:
        return None, str(why)
    if STAGE.exists():
        shutil.rmtree(STAGE)
    link_tree(base, STAGE)
    agentplay_copy.swap_code(base, STAGE, dll, check)
    shutil.copytree(base / COMPILE_DIR, STAGE / COMPILE_DIR, ignore=shutil.ignore_patterns(agentplay_copy.SOURCES, "selftest.txt"))
    summary = "patched %s.dll onto %s (%s; no Unity)" % (PLAYER_ASSEMBLY, base.name, change["text"])
    (STAGE / "build-result.txt").write_text(summary, encoding="utf-8")
    info = make_info(stamp, summary, files, base, began, 1, by, inputs_at)
    info["patchedFrom"] = base.name
    name, info = promote(stamp, info, files)
    agentplay_fit.remember(HOME / name)
    with contextlib.suppress(agentplay_copy.Refused):
        agentplay_copy.save_sources(HOME / name, files)  # now, while the working tree still holds them
    return name, None


# ------------------------------------------------------------------ sharing one build
# Agents share the working tree, so some file has nearly always changed since the newest build. That alone is no reason to
# build again: a build serves everybody whose own files are in it.

def own_paths(paths):
    """--mine paths as build input names ("Assets/x.cs", "Assets/Folder"); paths that never go into a build are named and dropped."""
    names, outside = [], []
    for path in paths or []:
        full = Path(os.path.abspath(ROOT / path))
        try:
            name = full.relative_to(ROOT).as_posix()
        except ValueError:
            name = str(path)
        (names if name.split("/")[0] in INPUT_FOLDERS else outside).append(name)
    if outside:
        print("not part of a build, ignored: " + ", ".join(outside), flush=True)
    if outside and not names:
        fail("none of the --mine paths goes into a build (%s), so they need no build" % ", ".join(INPUT_FOLDERS), 2)
    return names


def files_at(files, name):
    """The entries of a file map that a --mine path covers: the file and its .meta, or everything in the folder."""
    return {key: value for key, value in files.items() if key in (name, name + ".meta") or key.startswith(name + "/")}


def missing_from(old, files, names):
    """Which --mine paths a build's file map (`old`) does not hold exactly as they are now. A deleted file counts too."""
    unknown = [n for n in names if not files_at(files, n) and not files_at(old, n)]
    if unknown:
        fail("no such file or folder, now or in the newest build: " + ", ".join(unknown), 2)
    return [n for n in names if files_at(files, n) != files_at(old, n)]


def same_inputs(build, extras, files):
    """The build is made from exactly what is saved now."""
    if build.name.endswith("-" + stamp_of(extras, files)):
        return True
    old = read_manifest(build)
    return old is not None and build.name.endswith("-" + stamp_of(extras, old)) and not change_summary(old, files)["total"]


def share_problem(build, extras, files, names, asked=0, pins=None):
    """Why the caller cannot use `build` as it is, or None when it can: it holds all of his files (`names`), or, when he
    named none, it was started after he asked (`asked`), so everything he had saved is in it. `pins`: the --pin he wants."""
    info, old = read_info(build), read_manifest(build)
    if info is None or old is None:
        return "it has no record of its files"
    if pins is not None and (info.get("pinOverrides") or {}) != pins:
        return "it was made with other package pins (--pin)"
    if not build.name.endswith("-" + stamp_of(extras, old)):
        return "the build tool, its options or a local package changed"
    if change_summary(files_at(old, "ProjectSettings"), files_at(files, "ProjectSettings"))["total"]:
        return "the project settings (such as the scene list) changed"
    if names:
        missing = missing_from(old, files, names)
        return "not in it as they are now: " + ", ".join(missing) if missing else None
    return None if asked and info.get("inputsAtEpoch", 0) >= asked else "it was started before you asked"


def print_shared(build, files, names):
    print("SHARED %s: %s. Start your own player from it (start NAME%s), do not build again." % (
        build.name, "it holds your files as they are now" if names else "it was started after you asked",
        " --mine ..." if names else ""))
    print(one_line(read_info(build)))
    change = change_summary(read_manifest(build), files)
    if change["total"]:
        print("Changed since and not in it: %s" % change["text"])
        for line in [] if names else change["files"][:10]:
            print("  " + line)
        if not names:
            print("Is one of these yours? Then: build --mine <your files>")


def make_light_copy(build, extras, files, mine, by, now=False):
    """Tries to serve --mine with a light copy of the newest build. True when it answered; False when a full build is needed."""
    began = time.time()
    old = read_manifest(build)
    if old is None or not missing_from(old, files, mine) or not agentplay_clean.claim(build, by):
        return False  # not these files are the reason to build (the scene list, for example)
    names = agentplay_copy.remember(by, mine, files, old)
    if (read_info(build) or {}).get("pinOverrides", {}) != PIN_OVERRIDES or not build.name.endswith("-" + stamp_of(extras, old)):
        print("no light copy, a full build is needed: the newest build has other build options or package pins", flush=True)
        return False
    try:
        info, nothing = agentplay_copy.make(build, names, files, by, began, now)
    except agentplay_copy.CompileError as error:
        fail("your scripts do not compile on the newest build:\n  %s\nFix them and run build again. When they need a change another agent has not "
             "finished, wait for it to land." % error)
    except agentplay_copy.Refused as why:
        print("no light copy, a full build is needed: %s%s" % (why, "" if now else ". Or add --now: a TEST copy at once, which says what is not real in it"), flush=True)
        return False
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:  # never in the way of the build it stands in for
        print("no light copy (%s: %s), a full build is needed" % (type(error).__name__, str(error)[:200]), flush=True)
        return False
    if not nothing:
        agentplay_clean.claim(agentplay_copy.copies_dir() / info["name"], by)
    if nothing:
        print("NOTHING TO BUILD: %s. Use the newest build: start NAME" % nothing)
        return True
    print(agentplay_copy.describe(info))
    if info.get("test") is not None:
        print("Not real in it (that needs a full build):\n" + "\n".join("  " + line for line in info["test"] or ["nothing found that differs"]))
    print("Start it: start NAME --mine <the same files>. Your changes only: other agents' later work is not in it"
          + (" (%d script(s), such as %s; if one is yours, add it to --mine)" % (len(info["notIn"]), agentplay_copy.list_names(info["notIn"])) if info["notIn"] else ""))
    if info["dataNotIn"]:
        print("NOT IN IT: %s changed too and use(s) your script(s). If that is your work, name it as well: it needs a full build" % agentplay_copy.list_names(info["dataNotIn"]))
    again = [n for n in info["own"] if n not in info["borrowed"] and not any(files_at({n: 1}, m) for m in mine)]
    if again:
        print("Also in it, because you named them before: " + agentplay_copy.list_names(again, 8))
    agentplay_copy.prune()
    return True


def scan_for_agent():
    # Ten simultaneous starts or joiners must still verify their own files, without ten competing tree walks.
    with agentplay_room.slot("scan", 2):
        return scan_sources()


def cmd_build(args):
    asked = time.time()
    agentplay_schedule.unplan(args.by)
    agentplay_clean.tidy()
    PIN_OVERRIDES.clear()
    PIN_OVERRIDES.update(resolve_pins(args.pin))
    mine = own_paths(args.mine)
    share = not args.force and not args.full
    now = getattr(args, "now", False)
    refused = None
    with contextlib.ExitStack() as stack:
        row = None
        while True:
            base = latest_build()
            if base and base != refused and share and mine:
                # First try without queuing. Recheck each promotion outside the exclusive build lock.
                extras, files = scan_for_agent()
                if share_problem(base, extras, files, mine, pins=PIN_OVERRIDES) is None and agentplay_clean.claim(base, args.by):
                    print_shared(base, files, mine)
                    return
                if make_light_copy(base, extras, files, mine, args.by, now):
                    return
                refused = base
            if now:
                fail("no copy possible right now (reason above)" if refused else "--now needs --mine <your files> and a build to copy", 3)
            if row is None:
                row = stack.enter_context(agentplay_schedule.request(args.by, asked))
            if agentplay_schedule.turn(row, base):
                break
        with agentplay_schedule.exclusive(row):
            build_locked(args, asked, mine, share, refused)


def build_locked(args, asked, mine, share, refused):
    current = latest_build()
    inputs_at = time.time()  # everything saved before this moment is in the scan, so in the build made from it
    extras, files = scan_sources()
    stamp = stamp_of(extras, files)
    compatible = current and ((read_info(current) or {}).get("pinOverrides") or {}) == PIN_OVERRIDES
    if compatible and same_inputs(current, extras, files) and not args.force:
        recorded = read_info(current)
        agentplay_clean.claim(current, args.by)
        print("UP TO DATE " + (one_line(recorded) if recorded else current.name))
        return
    if current is not None and share and share_problem(current, extras, files, mine, asked, PIN_OVERRIDES) is None:
        agentplay_clean.claim(current, args.by)
        print_shared(current, files, mine)
        return
    if mine and share and current is not None and current != refused:
        # Somebody else's full build has just ended: it does not hold these files, but it may serve as the base of a light copy.
        if make_light_copy(current, extras, files, mine, args.by):
            return
        refused = current
    began = time.time()
    if compatible and not PIN_OVERRIDES and not args.full and not args.force and current != refused:
        name, reason = try_patch(current, files, stamp, args.by, began, inputs_at)
        if name is not None:
            agentplay_clean.claim(HOME / name, args.by)
            print("PATCHED %s in %.1fs (code-only change: swapped Assembly-CSharp.dll, no Unity started)" % (name, time.time() - began))
            return
        if reason.startswith("compile failed"):
            fail("%s\nFix the compile errors (or wait for the other agent's edit to land) and run build again." % reason)
        print("full build needed: " + reason, flush=True)
    agentplay_schedule.gather()
    with agentplay_schedule.unity_slot():
        full_build(args, current)


def full_build(args, current):
    began = time.time()
    size = re.search(r"(\d+)MB", str((read_info(current) or {}).get("unity"))) if current is not None else None
    no_disk = agentplay_room.disk_problem(int(size.group(1)) / 1024 if size else 3)
    if no_disk:
        fail(no_disk)
    attempt = 0
    while True:
        attempt += 1
        inputs_at = time.time()
        stamp, summary, errors, files = build_once(args.timeout)
        if stamp is not None:
            break
        if not errors or attempt > args.retries:
            agentplay_schedule.failed(inputs_at, summary)
            detail = ("\nCompile errors in the working tree:\n  " + "\n  ".join(errors)) if errors else ""
            note = "\nThe newest working build is still there: " + current.name if current is not None else ""
            fail("build failed after %.0fs: %s%s%s" % (time.time() - began, summary, detail, note))
        # Several agents share the tree, so these are usually somebody's edit in progress. Wait for it to land.
        print("build errors (attempt %d of %d), usually an edit in progress; retrying in %ds:\n  %s"
              % (attempt, args.retries + 1, args.retry_wait, errors[0][:300]), flush=True)
        time.sleep(args.retry_wait)
    save_compile_command(STAGE)
    made = make_info(stamp, summary, files, current, began, attempt, args.by, inputs_at)
    if PIN_OVERRIDES:
        made["pinOverrides"] = dict(PIN_OVERRIDES)  # not what the working tree pins: say so wherever the build is read
    name, info = promote(stamp, made, files)
    agentplay_fit.remember(HOME / name)
    with contextlib.suppress(agentplay_copy.Refused):
        agentplay_copy.save_sources(HOME / name, files)  # what light copies of this build are compiled from
    agentplay_clean.claim(HOME / name, args.by)
    print("BUILT %s in %.0fs, %d attempt(s) (%s)" % (name, time.time() - began, attempt, summary))
    print(one_line(info))


def cmd_info(args):
    """Is the newest build usable right now? Exit 0 = matches the working tree, 3 = stale (lists what differs), 2 = no build."""
    agentplay_schedule.summary()
    build = latest_build()
    if build is None:
        print("NO BUILD: run agentplay.py build")
        sys.exit(2)
    info = read_info(build)
    print(one_line(info) if info else "%s (made before build records existed)" % build.name)
    extras, files = scan_for_agent()
    if same_inputs(build, extras, files):
        print("STATUS: CURRENT - the build matches the working tree; start your own player from it, do not rebuild")
        overrides = (read_info(build) or {}).get("pinOverrides")
        if overrides:
            print("NOTE: built with " + ", ".join("%s at %s" % kv for kv in overrides.items()) + " instead of the working tree's "
                  "pin (build --pin): changes in those packages are not in this build")
        return
    mine = own_paths(args.mine)
    if mine:
        problem = share_problem(build, extras, files, mine)
        if problem is None:
            print("STATUS: CURRENT FOR YOUR FILES - it holds them as they are now; start your own player from it, do not rebuild")
            return
        for path, own in agentplay_copy.all_copies():
            manifest = agentplay_copy.effective_manifest(path, own)
            if own.get("agent") == agentplay_copy.agent_id() and manifest is not None and not missing_from(manifest, files, mine):
                print("STATUS: CURRENT FOR YOUR FILES in your light copy %s: start NAME --mine <the same files>" % path.name)
                return
        print("NOT FOR YOUR FILES: " + problem)
    old = read_manifest(build)
    if old is None:
        print("STATUS: STALE - sources changed since this build (it has no file map to list them): agentplay.py build")
        sys.exit(3)
    change = change_summary(old, files)
    if not change["total"]:
        print("STATUS: STALE - no source file differs; the build tool or its options changed: agentplay.py build")
        sys.exit(3)
    print("STATUS: STALE - %s since this build:" % change["text"])
    shown = change["files"] if args.files else change["files"][:25]
    for line in shown:
        print("  " + line)
    if len(shown) < len(change["files"]):
        print("  ... %d more (info --files lists all)" % (len(change["files"]) - len(shown)))
    print("If none of these affect what you test, you may start without --require-current and say so in your report.")
    sys.exit(3)


# ------------------------------------------------------------------ background jobs

JOBS = HOME / "bg"
ACTIVE_JOB = None


def job_file(job):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", job or ""):
        fail("job names may only use letters, digits, _ and -")
    return JOBS / (job + ".txt")


def start_job(job):
    with agentplay_room.locked(job_file(job).with_suffix(".lock")):
        launch_job(job)


def launch_job(job):
    """`--bg JOB`: the same command, detached, so it outlives an agent's tool call (a full build can take longer than any
    tool's time limit); its output and a last line `[agentplay exit N]` go to JOB.txt, which `wait JOB` reads."""
    path = job_file(job)
    pidf = path.with_suffix(".pid")
    exe = "python"  # by its start: the Microsoft Store's python.exe runs as python3.12.exe
    try:
        old = int(pidf.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        old = 0
    if old and pid_alive(old, exe) and b"[agentplay exit " not in path.read_bytes():
        fail("job %s is still running (pid %d): `agentplay.py wait %s`" % (job, old, job))
    argv, skip = [], False
    for a in sys.argv[1:]:
        if skip:
            skip = False
        elif a == "--bg":
            skip = True
        elif not a.startswith("--bg="):
            argv.append(a)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_suffix(".cancel").unlink(missing_ok=True)
    path.with_suffix(".seen").unlink(missing_ok=True)
    env = dict(os.environ, AGENTPLAY_JOB=job, PYTHONIOENCODING="utf-8")
    env.setdefault("AGENTPLAY_AGENT", agentplay_copy.agent_id())  # detached from its session, it still works for the same agent
    with open(path, "wb") as out:
        proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve())] + argv, stdout=out, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, env=env,
                                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    pidf.write_text("%d %s" % (proc.pid, exe))
    print("STARTED job %s (pid %d): %s\nWait for it: python tools/agentplay/agentplay.py wait %s   (blocks up to 9 min a call: "
          "give the call a 10 min timeout and call again until it prints ENDED)" % (job, proc.pid, " ".join(argv), job))


def cmd_cancel(args):
    path = job_file(args.job)
    with agentplay_room.locked(path.with_suffix(".lock")):
        if not path.exists():
            fail("unknown job " + args.job, 2)
        path.with_suffix(".cancel").touch()
    print("Cancellation requested for queued work only. Already running builds and games are left alone.")


def job_code(data):
    m = re.search(rb"\[agentplay exit (-?\d+)\]", data)
    return int(m.group(1)) if m else None


def cmd_wait(args):
    """Block until a `--bg` job ends, at most --max seconds, then print what it wrote since the last wait. Exit: the job's
    own exit code once it ENDED, 4 while it is still RUNNING."""
    path = job_file(args.job)
    if not path.exists():
        fail("no job %s: start one with `agentplay.py --bg %s <command>`" % (args.job, args.job))
    seen = path.with_suffix(".seen")
    try:
        start = int(seen.read_text())
    except (OSError, ValueError):
        start = 0
    try:
        pid, exe = path.with_suffix(".pid").read_text().split()[:2]
        pid = int(pid)
    except (OSError, ValueError):
        pid, exe = 0, None
    deadline = time.time() + max(0, args.max)
    data = b""
    code = None
    while True:
        if path.stat().st_size != len(data):
            with path.open("rb") as log:
                log.seek(len(data))
                data += log.read()
            code = job_code(data[-256:])
        if code is not None:
            break
        if pid and not pid_alive(pid, exe):
            data = path.read_bytes()  # it may have written its last line just now
            code = job_code(data)
            code = -1 if code is None else code
            break
        if time.time() >= deadline:
            break
        time.sleep(min(3, max(0, deadline - time.time())))
    seen.write_text(str(len(data)))
    lines = data[start:].decode("utf-8", errors="replace").splitlines()
    cap = args.lines if args.lines is not None else (100 if code is not None else 15)
    if len(lines) > cap:
        print("(%d earlier new line(s) not shown, all in %s)" % (len(lines) - cap, path))
        lines = lines[-cap:]
    if lines:
        print("\n".join(lines))
    if code is None:
        took = time.time() - job_started(path)
        print("RUNNING %s (%s so far): call wait again" % (args.job, "%.0f min" % (took / 60) if took >= 120 else "%.0f s" % took))
        sys.exit(4)
    if code == -1:
        print("ENDED %s without its exit line: the process was stopped from outside" % args.job)
        sys.exit(1)
    print("ENDED %s, exit %d" % (args.job, code))
    sys.exit(code)


def job_started(path):
    try:
        return path.with_suffix(".pid").stat().st_mtime
    except OSError:
        return path.stat().st_ctime


# ------------------------------------------------------------------ instances

def pid_alive(pid, program=None, born_before=None):
    """Asks Windows directly: spawning tasklist in a poll loop is slow and flashes console windows.
    Windows reuses process ids, so with `program` (an exe name) the id must also belong to that program:
    a stale pid file must never make a long-dead player or build look alive."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    kernel32.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.OpenProcess(0x1000, 0, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not (kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value == 259):  # STILL_ACTIVE
            return False
        if born_before is not None:  # a recycled Python PID must not inherit a ticket
            created, end, kernel, user = (ctypes.c_ulonglong() for _ in range(4))
            if kernel32.GetProcessTimes(ctypes.c_void_p(handle), ctypes.byref(created), ctypes.byref(end),
                                        ctypes.byref(kernel), ctypes.byref(user)):
                if created.value / 1e7 - 11644473600 > born_before + .05:
                    return False
        if program is None:
            return True
        size = ctypes.c_ulong(1024)
        name = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)):
            return False
        exe = os.path.basename(name.value).lower()
        return exe == program.lower() or (not program.endswith(".exe") and exe.startswith(program.lower()))
    finally:
        kernel32.CloseHandle(handle)


def run_dir(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        fail("instance names may only use letters, digits, _ and -")
    return RUNS / name


def instance_pid(folder):
    try:
        return int((folder / "pid.txt").read_text())
    except (OSError, ValueError):
        return 0


def require_running(name):
    folder = run_dir(name)
    pid = instance_pid(folder)
    if not pid or not pid_alive(pid, EXE):
        closed = folder / "closed.txt"
        fail("player '%s' is not running%s: agentplay.py start %s. Log: %s" % (
            name, " (%s)" % closed.read_text() if closed.exists() else "", name, folder / "player.log"), 2)
    return folder, pid


BEFORE_CLEAN = []  # functions(folder) run before a run folder is wiped (agentplay_video keeps unfinished recordings)


class MuteWhileStarting:
    """Mutes the new player's sound in the Windows volume mixer from the moment a sound session exists, until it has booted.
    The player mutes itself (AgentPlaySilence); this covers a build made before it did."""

    def __init__(self, pid):
        self.stop, self.pid = threading.Event(), pid
        self.thread = threading.Thread(target=self.run, daemon=True)

    def run(self):
        while not self.stop.is_set():
            try:
                agentplay_sound.of_process(self.pid, mute=True)
            except OSError:
                pass  # said by check_silent after the boot
            self.stop.wait(0.1)

    def __enter__(self):
        self.thread.start()

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(5)


def check_silent(proc):
    """The proof that a player is silent: what Windows says about its sound sessions. {"muted": bool or None when Windows
    could not be asked, "sessions": n}. A session left unmuted is muted; a player that cannot be muted is ended."""
    if os.name != "nt":
        return {"muted": None, "sessions": 0}
    try:
        found = agentplay_sound.of_process(proc.pid)
        if not all(s["muted"] for s in found):
            found = agentplay_sound.of_process(proc.pid, mute=True)
    except OSError as error:
        print("warning: could not ask Windows whether the player is muted: %s" % error, file=sys.stderr)
        return {"muted": None, "sessions": 0}
    if not all(s["muted"] for s in found):
        proc.kill()
        fail("the player could not be muted in Windows, so it was ended: tests must be silent")
    return {"muted": True, "sessions": len(found)}


def graphics_refused(folder, boot):
    """Direct3D 12 was refused (the card's memory is full) and Unity fell back to another interface, for which an agent build holds no
    shaders: every picture would be black."""
    if boot.get("graphics") in (None, "Direct3D12", "Null"):
        return False
    with contextlib.suppress(OSError):
        return "failed to create D3D12 device" in (folder / "player.log").read_text(encoding="utf-8", errors="replace")
    return False


@contextlib.contextmanager
def no_error_windows():
    """A program started in here shows no window of Windows' own when it crashes: it inherits this setting."""
    if os.name != "nt":
        yield
        return
    kernel32 = ctypes.WinDLL("kernel32")
    before = kernel32.SetErrorMode(0x8003)  # SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX
    kernel32.SetErrorMode(0x8003 | before)
    try:
        yield
    finally:
        kernel32.SetErrorMode(before)


def start_player(name, *args, **kwargs):
    # Reserve before choosing a build or touching the old run. A queued start rechecks the latest inputs on admission.
    folder = run_dir(name)
    with agentplay_room.locked(HOME / "_room" / ("launch-" + name.lower() + ".lock"), wait=False) as mine:
        pid = instance_pid(folder)
        if not mine or (pid and pid_alive(pid, EXE)):
            fail("player '%s' is already starting or running" % name)
        agentplay_schedule.unplan(name)
        return launch_player(name, *args, **kwargs)


def hold(build, name):
    """Claims the build folder that player `name` starts from. A private build made by hand becomes this agent's."""
    private = (agentplay_clean.key_of(build) or "").startswith(agentplay_clean.PRIVATE)
    if not agentplay_clean.claim(build, name):
        fail("%s is not there%s" % (build, ": a private build is removed when its last player stops. Make it again (private NAME), and keep "
                                    "it with --keep-hours 4" if private else ": run agentplay.py build"), 2)
    if private and not (build / agentplay_clean.OWNER).exists():
        agentplay_clean.write_owner(build, name)


# How much picture a player draws (the player's AgentPlayQuality does it). `start` gives light; the tool's own runs that film
# or time the game (playtest, learn, deeptest, studio) give normal. A project tunes it in agentplay.json "quality":
# {"level": "Highest", "lightRes": "640x360", "lightFps": 30, "fullRes": "1920x1080", "light": {"scale": 0.75, "mip": 2}}
QUALITIES = ("light", "normal", "full", "none")
HEADLESS_FPS = 60  # a player without a picture has nothing that stops its loop: it would turn a whole core for nothing


def quality_config():
    return CONFIG.get("quality") or {}


def has_quality(build):
    """Builds from before light mode ignore it: they start as they always did."""
    try:
        return b"AgentPlayQuality" in (build / "AgentPlay_Data" / "Managed" / "Gigaduck.AgenticTools.AgentPlay.dll").read_bytes()
    except OSError:
        return False


def quality_arguments(build, quality, res, fps):
    """(quality in force, window size, frame cap, the player's arguments, a note or None)."""
    config, note = quality_config(), None
    known = quality != "none" and has_quality(build)
    if quality == "light" and not known:
        quality, note = "normal", "this build is older than light mode: it starts with the normal picture (a full build brings light mode)"
    res = res or (config.get("lightRes", "640x360") if quality == "light" else config.get("fullRes", "1920x1080") if quality == "full" else "640x360")
    fps = fps or (config.get("lightFps", 30) if quality == "light" else HEADLESS_FPS if quality == "none" else 0)
    extra = []
    if known:
        extra = ["-agent-quality", quality]
        if config.get("level"):
            extra += ["-agent-level", config["level"]]
        if config.get("light"):
            extra += ["-agent-light", ";".join("%s=%s" % pair for pair in config["light"].items())]
    return quality, res, fps, extra, note


def launch_player(name, scene="", headless=False, window=True, res=None, fps=0, scale=1.0, script=None,
                 timeout=180, require_current=False, audio=False, mine=None, user_input=False, idle_minutes=None, room_wait=None, folder_of_build=None,
                 quality="normal"):
    """Starts player NAME and waits for its boot answer. Returns the start record (dict). It starts from the newest shared build, or from
    the light copy `build --mine` made for the same agent, or from any player folder (`folder_of_build`)."""
    if folder_of_build:
        hold(Path(folder_of_build).resolve(), name)  # before the wait in the player queue: no clean-up takes it meanwhile
    for attempt in range(3):
        # a build from before light mode draws normally, so it needs a normal game's graphics memory
        newest = Path(folder_of_build).resolve() if folder_of_build else latest_build()
        light = quality == "light" and newest is not None and has_quality(newest)
        with agentplay_room.for_one_game(headless, room_wait, name, light) as place:
            build = Path(folder_of_build).resolve() if folder_of_build else latest_build()
            if build is None or not (build / EXE).exists():
                fail("no build yet: run agentplay.py build" if not folder_of_build else "no player in %s" % build, 2)
            private = bool(folder_of_build) and build != latest_build()  # a folder of the agent's own, not the shared build
            names = own_paths(mine)
            extras, files = scan_for_agent()
            current = same_inputs(build, extras, files)
            copy = note = None
            if not current and not private:
                build, copy, note = agentplay_copy.choose(name, names, files, build, lambda n: share_problem(build, extras, files, n) is None)
            if require_current and not current:
                fail(f"build {build.name} is stale: run agentplay.py build" + (" (a light copy never matches the whole tree: use --mine <your files> instead)" if copy else ""), 2)
            problem = share_problem(build, extras, files, names) if names and not current and copy is None else None
            if problem:
                fail("build %s cannot test your files (%s): run agentplay.py build --mine <your files>" % (build.name, problem), 2)
            misfit = agentplay_fit.problem(build)
            if misfit:
                fail(misfit, 2)
            hold(build, name)
            folder = run_dir(name)
            pid = instance_pid(folder)
            if pid and pid_alive(pid, EXE):
                fail("player '%s' is already running (pid %d)" % (name, pid))
            if folder.exists():
                for hook in BEFORE_CLEAN:
                    hook(folder)
                shutil.rmtree(folder)  # a run folder is one session: pictures from the last one are gone
            folder.mkdir(parents=True)
            drawn, size, cap, picture, older = quality_arguments(build, "none" if headless else quality, res, fps)
            width, height = size.lower().split("x")
            cmd = [str(build / EXE), "-agent", name, "-agent-out", str(folder), *picture,
                   "-agent-fps", str(cap), "-agent-scale", str(scale),
                   "-logFile", str(folder / "player.log"),
                   "-screen-fullscreen", "0", "-screen-width", width, "-screen-height", height,
                   "-silent-crashes"]  # no crash window on the screen of the person at the PC: the answer below says it in one line
            # A real window by default: the game draws to a real screen exactly as for a player (overlay UI, the presented frame,
            # its frame pacing). Batch mode draws no screen at all, so overlay UI never appears in pictures or videos.
            if headless or not window:
                cmd.append("-batchmode")
            if headless:
                cmd.append("-nographics")
            if audio:
                cmd.append("-agent-audio")  # agent players are silent without it (AgentPlayOps, Silencer)
            if user_input:
                cmd.append("-agent-user-input")  # without it a player ignores the real mouse, keyboard and gamepads (AgentPlayHandsOff)
            startupinfo = None
            if os.name == "nt" and window and not headless:
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = 4  # SW_SHOWNOACTIVATE: a real window that does not take the keyboard focus
            if scene:
                cmd += ["-agent-scene", scene]
            if script:
                cmd += ["-agent-script", str(Path(script).resolve())]
            with no_error_windows():
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, startupinfo=startupinfo,
                                        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
            agentplay_room.started(place, proc.pid)
            (folder / "pid.txt").write_text(str(proc.pid))
            (folder / "build.txt").write_text(build.name)
            if audio:
                (folder / "audio.txt").write_text("sound asked for with --audio")  # `sound` does not report this one
            # The boot command loads the scene; wait for its answer so the first real command finds a ready game.
            with MuteWhileStarting(proc.pid) if not audio else contextlib.nullcontext():
                answer = wait_answer(folder, proc.pid, "boot", timeout)
        if headless or not graphics_refused(folder, answer):
            break
        stop_one(name)
        if attempt == 2:
            fail("the graphics card has no memory for another game (Direct3D 12 was refused three times), so its pictures would be black: "
                 "stop your idle players or try again later", 5)
        print("the graphics card's memory is full, so the game was ended and starts again", file=sys.stderr, flush=True)
        time.sleep(5)
    agentplay_room.track(folder, 0 if user_input else agentplay_room.setting("idleMinutes", 30) if idle_minutes is None else idle_minutes)
    agentplay_room.ensure_keeper()
    record = {"started": name, "pid": proc.pid, "build": build.name, "sourceMatches": current, "quality": drawn, "folder": str(folder), "boot": answer}
    if older:
        print("NOTE: " + older, file=sys.stderr, flush=True)
    if copy is not None:
        record["lightCopy"] = {"of": copy["base"], "yourFiles": [n for n in copy["own"] if n not in copy["borrowed"]]}
        if copy["borrowed"]:
            record["lightCopy"]["alsoFromOthers"] = copy["borrowed"]
    if note:
        record["note"] = note
        print("NOTE: " + note, file=sys.stderr, flush=True)
    if not audio:
        record["windowsSound"] = check_silent(proc)
    agentplay_clean.tidy()  # now: what this player starts from is claimed and in use
    return record


def cmd_sound(args):
    """What Windows says about every running agent player's sound: muted or not, and the loudest peak of N seconds (the peak
    is read before the mute, so a muted player that plays still shows one). Exit 1 when one that should be silent is not."""
    asked = {instance_pid(folder) for folder in RUNS.glob("*") if (folder / "audio.txt").exists()} if RUNS.exists() else set()
    seen, until = {}, time.time() + args.seconds
    while True:
        for s in agentplay_sound.of_program(EXE):
            row = seen.setdefault((s["pid"], s["path"]), {"muted": True, "peak": 0.0})
            row["muted"] &= s["muted"]
            row["peak"] = max(row["peak"], s["peak"])
        if time.time() >= until:
            break
        time.sleep(0.1)
    audible = 0
    for (pid, path), row in seen.items():
        state = "muted" if row["muted"] else "sound asked for" if pid in asked else "AUDIBLE"
        audible += state == "AUDIBLE"
        print("%-16s pid %-7d peak %.4f  %s" % (state, pid, row["peak"], path))
    if not seen:
        print("no agent player has a sound session")
    if audible:
        fail("%d agent player(s) can be heard" % audible)


def cmd_start(args):
    headless = args.headless or args.quality == "none"
    quality = args.quality or ("normal" if args.user_input or args.audio else "light")  # a person who plays or listens gets the game as it is
    record = start_player(args.name, args.scene, headless, not args.batchmode, args.res, args.fps, args.scale,
                          args.script, args.timeout, args.require_current, args.audio, args.mine, args.user_input,
                          args.idle_minutes, args.room_wait, args.folder, quality=quality)
    print(json.dumps(record, indent=1))
    if not record["boot"].get("ok"):
        sys.exit(1)


def wait_answer(folder, pid, command_id, timeout):
    final = folder / "outbox" / (command_id + ".json")
    until = time.time() + timeout
    checks = 0
    while time.time() < until:
        if final.exists():
            try:
                return json.loads(final.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass  # being replaced; look again
        time.sleep(0.2)
        checks += 1
        if checks % 100 == 0:
            with contextlib.suppress(OSError):
                (folder / "asked.txt").touch()  # somebody waits for an answer: this player is in use
        if checks % 25 == 0 and not pid_alive(pid, EXE):
            return {"ok": False, "error": agentplay_fit.crash_line(folder) or "the player exited; see " + str(folder / "player.log")}
    return {"ok": False, "error": "no answer within %ds (the command may still be running)" % timeout, "id": command_id}


def send(name, command, timeout):
    folder, pid = require_running(name)
    command = dict(command)
    command["id"] = command.get("id") or "c" + uuid.uuid4().hex[:10]
    # Numbered by time so commands from one agent keep their order; renamed so the player never reads half a file.
    stem = "%d_%s" % (time.time_ns(), command["id"])
    tmp = folder / "inbox" / (stem + ".tmp")
    tmp.write_text(json.dumps(command), encoding="utf-8")
    os.replace(tmp, folder / "inbox" / (stem + ".json"))
    return folder, wait_answer(folder, pid, command["id"], timeout)


def finish(answer):
    print(json.dumps(answer, indent=1))
    if not answer.get("ok"):
        sys.exit(1)


def cmd_send(args):
    try:
        command = json.loads(args.json)
    except ValueError as error:
        fail("bad JSON: %s" % error)
    finish(send(args.name, command, args.timeout)[1])


def triple(text):
    parts = [float(x) for x in text.split(",")]
    if len(parts) != 3:
        fail("expected x,y,z but got " + text)
    return parts


def quality_of(name):
    """What a running player draws, as it wrote it itself ("light (640x360, ...)"), or "" (a build without light mode)."""
    try:
        return (run_dir(name) / "quality.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def cmd_quality(args):
    if not args.quality:
        finish(send(args.name, {"op": "quality"}, args.timeout)[1])
        return
    command = {"op": "quality", "set": args.quality}
    if args.res:
        command["res"] = args.res
    if args.fps:
        command["fps"] = args.fps
    finish(send(args.name, command, args.timeout)[1])


def need_normal(name, why):
    """For a run that films or times the game: a light player draws normally until this command ends."""
    if not quality_of(name).startswith("light"):
        return
    import atexit
    answer = send(name, {"op": "quality", "set": "normal"}, 60)[1]
    if answer.get("ok"):
        print("%s: light mode off while %s" % (name, why), file=sys.stderr, flush=True)
        atexit.register(lambda: quality_back(name))


def story_rate(name, fps=20):
    """For story checks that need no picture to be smooth: a light player draws still fewer frames until this command ends."""
    if not quality_of(name).startswith("light"):
        return
    import atexit
    if send(name, {"op": "quality", "set": "light", "fps": fps}, 60)[1].get("ok"):
        atexit.register(lambda: quality_back(name))


def quality_back(name, fps=None):
    folder = run_dir(name)
    pid = instance_pid(folder)
    if pid and pid_alive(pid, EXE):
        command = {"op": "quality", "set": "light"}
        command["fps"] = fps or quality_config().get("lightFps", 30)
        send(name, command, 60)


def cmd_shot(args):
    if args.screen:
        command = {"op": "sharp", "now": True}
    elif args.hq:
        command = {"op": "sharp", "res": args.res or "%dx%d" % (args.w or 1920, args.h or 1080)}
    else:
        command = {"op": "shot", "w": args.w or 1280, "h": args.h or 720}
    if args.as_name:
        command["name"] = args.as_name
    if args.pos:
        command["pos"] = triple(args.pos)
    if args.look:
        command["look_at"] = triple(args.look)
    if args.euler:
        command["euler"] = triple(args.euler)
    if args.fov:
        command["fov"] = args.fov
    folder, answer = send(args.name, command, args.timeout)
    if answer.get("file"):
        answer["path"] = str(folder / answer["file"])
    finish(answer)


def cmd_sheet(args):
    """Packs a player's pictures into labelled contact sheets, cheap to look through."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        fail("contact sheets need Pillow: python -m pip install pillow")
    folder = run_dir(args.name)
    shots = sorted((folder / "shots").glob("*.png"))
    if not shots:
        fail("no pictures in " + str(folder / "shots"))
    out = folder / "sheets"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()
    cols, rows, width, height = 3, 4, 480, 270
    per = cols * rows
    for n in range(0, len(shots), per):
        sheet = Image.new("RGB", (cols * width, rows * height), (20, 20, 20))
        draw = ImageDraw.Draw(sheet)
        for i, path in enumerate(shots[n:n + per]):
            x, y = (i % cols) * width, (i // cols) * height
            sheet.paste(Image.open(path).convert("RGB").resize((width, height)), (x, y))
            draw.rectangle([x, y, x + width, y + 16], fill=(0, 0, 0))
            draw.text((x + 3, y + 2), path.stem[:72], fill=(255, 255, 0))
        target = out / ("sheet_%d.png" % (n // per + 1))
        sheet.save(target)
        print(target)


def stop_one(name):
    folder = run_dir(name)
    pid = instance_pid(folder)
    if not pid or not pid_alive(pid, EXE):
        return "%s: not running" % name
    send(name, {"op": "quit"}, 15)
    for _ in range(40):
        if not pid_alive(pid, EXE):
            return "%s: stopped" % name
        time.sleep(0.25)
    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return "%s: killed" % name


def cmd_stop(args):
    if not args.all and not args.name:
        fail("name a player or pass --all")
    agentplay_clean.check_keep(args.keep_hours)
    names = [p.name for p in RUNS.iterdir() if p.is_dir()] if args.all and RUNS.exists() else [args.name]
    for name in names:
        pid = instance_pid(run_dir(name))
        ran = bool(pid) and pid_alive(pid, EXE)
        print(stop_one(name))
        if ran:  # its test is done; --all also stops others' players, whose builds stay theirs
            agentplay_clean.stopped(name, args.keep_hours, own_only=args.all)
    agentplay_clean.tidy()


def cmd_list(args):
    build = latest_build()
    print("latest build: " + (build.name if build else "none"))
    print("sources changed since: " + ("unknown" if not build else str(not same_inputs(build, *scan_sources()))))
    print("editor open: " + str(editor_is_open()))
    for path, info in agentplay_copy.all_copies():
        print("light copy %s: by %s, %s ago, of %s, own files: %s" % (path.name, info.get("by"), age_text(info["builtAtEpoch"]), info["base"], agentplay_copy.list_names(info["own"], 5)))
    card = agentplay_room.graphics()
    print("room: %d of %d games run%s" % (len(agentplay_room.game_pids()), agentplay_room.max_players(),
                                          ", graphics memory %.1f of %.1f GB in use" % (card["usedMB"] / 1024, card["totalMB"] / 1024) if card else ""))
    if RUNS.exists():
        for folder in sorted(RUNS.iterdir()):
            pid = instance_pid(folder)
            beat = folder / "heartbeat.txt"
            state = "stopped"
            if pid and pid_alive(pid, EXE):
                state = "running"
                if beat.exists():
                    parts = beat.read_text(encoding="utf-8").split(" ", 1)
                    age = time.time() - int(parts[0])
                    state = "%s, %s, heartbeat %ds ago%s" % (state, parts[1] if len(parts) > 1 else "", age, " (STUCK?)" if age > STALE_HEARTBEAT else "")
                if quality_of(folder.name):
                    state += ", " + quality_of(folder.name)
            print("%s: %s" % (folder.name, state))
    agentplay_clean.print_list()


# ------------------------------------------------------------------ editor Play Mode claim
# One agent at a time may test in the shared editor's Play Mode (Docs/rules/TESTING.md rule 1). The claim is a file with
# an expiry; renewing it is `claim` again by the same name. It is held only while an agent tests in the editor (released
# right after, expires if not renewed), so finished agents never block. Whether Unity is busy is checked by the agent first.

EDITOR_CLAIM = HOME / "editor-play.json"
EDITOR_CLAIM_MINUTES = 15


def read_claim():
    try:
        claim = json.loads(EDITOR_CLAIM.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return claim if claim.get("until", 0) > time.time() else None


def cmd_editor(args):
    with agentplay_room.locked(HOME / "_room" / "editor.lock"):
        editor_action(args)


def editor_action(args):
    if args.action != "release" and not agentplay_schedule.controls()["allowEditor"]:
        if args.action == "status":
            print("DISABLED")
            return
        fail("editor Play Mode disabled by user: use the standalone player", 4)
    claim = read_claim()
    if args.action == "status":
        print("FREE" if claim is None else "CLAIMED by %s until %s (%s)" % (
            claim["by"], time.strftime("%H:%M:%S", time.localtime(claim["until"])), claim.get("why", "")))
        return
    if not args.by:
        fail("--by NAME is required")
    if args.action == "claim":
        if claim is not None and claim["by"] != args.by:
            fail("editor Play Mode is claimed by %s until %s: use the standalone player (agentplay.py build/start)"
                 % (claim["by"], time.strftime("%H:%M:%S", time.localtime(claim["until"]))), 4)
        until = time.time() + args.minutes * 60
        write_text_atomic(EDITOR_CLAIM, json.dumps({"by": args.by, "why": args.why or "", "since": int(time.time()), "until": int(until)}))
        agentplay_schedule.unplan(args.by)
        print("CLAIMED editor Play Mode for %s until %s (Play Mode is muted meanwhile); renew with the same command, "
              "release when done"
              % (args.by, time.strftime("%H:%M:%S", time.localtime(until))))
    else:
        if claim is not None and claim["by"] != args.by:
            fail("not yours: claimed by " + claim["by"])
        EDITOR_CLAIM.unlink(missing_ok=True)
        print("RELEASED")


def main():
    try:  # every line shows at once, also when the output goes to a file another agent watches
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bg", metavar="JOB", help="run the command detached, output in Builds/AgentPlay/bg/JOB.txt; then "
                        "`wait JOB` (for commands longer than your tool's time limit: a full build, a full deep test)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("cancel", help="withdraw your waiting --bg JOB without killing any process")
    p.add_argument("job")
    p.set_defaults(func=cmd_cancel)

    p = sub.add_parser("wait", help="block until a --bg job ends (at most --max s); print what it wrote since the last wait")
    p.add_argument("job")
    p.add_argument("--max", type=int, default=540, help="seconds to block (540 fits a 10 min tool timeout)")
    p.add_argument("--lines", type=int, help="new lines to print at most (default 15 while running, 100 once ended)")
    p.set_defaults(func=cmd_wait)

    p = sub.add_parser("build")
    p.add_argument("--force", action="store_true", help="full rebuild even when the build is current")
    p.add_argument("--full", action="store_true", help="never patch: always run the full Unity build")
    p.add_argument("--now", action="store_true",
                   help="with --mine: never wait and never start Unity. When a true light copy is not possible, make a TEST copy: it runs your "
                        "scripts on the old data, and the output lists what is not real in it")
    p.add_argument("--by", help="who asked for the build, kept in the build record (your agent name)")
    p.add_argument("--mine", nargs="+", action="extend", metavar="PATH",
                   help="the files or folders you changed: when the newest build holds them as they are now, use it and do "
                        "not build, whatever other agents changed since")
    p.add_argument("--timeout", type=int, default=3600)
    p.add_argument("--retries", type=int, default=5, help="retries after compile errors (another agent's edit in progress)")
    p.add_argument("--retry-wait", type=int, default=120)
    p.add_argument("--pin", action="append", metavar="NAME=REV",
                   help="build a git package at another revision, in the build copy only: REV is a commit or 'committed' (the "
                        "last commit's pin). For a working-tree pin that cannot be fetched (an unpublished commit); recorded "
                        "in the build and shown by info")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("shader-report", help="dry run: which keywords multiply the shader variants")
    p.add_argument("--timeout", type=int, default=3600)
    p.add_argument("--retries", type=int, default=5)
    p.add_argument("--retry-wait", type=int, default=120)
    p.set_defaults(func=cmd_shader_report)

    p = sub.add_parser("start")
    p.add_argument("name")
    p.add_argument("--require-current", action="store_true", help="refuse a build made from different inputs")
    p.add_argument("--mine", nargs="+", action="extend", metavar="PATH",
                   help="refuse a build that does not hold these files or folders of yours as they are now; other agents' "
                        "later changes do not matter (use it instead of --require-current)")
    p.add_argument("--scene", default=CONFIG.get("defaultScene", ""),
                   help="build scene to load at boot (default: agentplay.json defaultScene, else the first build scene), or 'none'")
    p.add_argument("--headless", action="store_true", help="no GPU: lightest, for logic checks, cannot take pictures")
    p.add_argument("--window", action="store_true", help="(the default) a real window, as a player runs the game")
    p.add_argument("--batchmode", action="store_true", help="no window: overlay UI is never drawn, so pictures and videos "
                   "miss it; only for quick logic checks")
    p.add_argument("--quality", choices=QUALITIES, help="how much picture: light (default: small window, 3D at three quarters, no "
                   "shadows, 30 pictures a second), normal (the game's own settings and pacing), full (1920x1080), none (= --headless). "
                   "Frame times, fights, jumps, key timing and picture checks need normal or full")
    p.add_argument("--res", help="window size, e.g. 1280x720 (default: by --quality)")
    p.add_argument("--fps", type=int, default=0, help="cap the frame rate (default: by --quality; light 30, normal the game's own)")
    p.add_argument("--scale", type=float, default=1.0, help="Time.timeScale")
    p.add_argument("--user-input", action="store_true", help="let the person at this PC play it: real mouse, keyboard and "
                   "gamepad work (default: ignored, and its window never holds the mouse pointer)")
    p.add_argument("--audio", action="store_true", help="play the game's sound (default: muted), only for a test of the sound itself")
    p.add_argument("--folder", help="start from this player folder of yours (a copy of a build with your own DLL) instead of a shared build or light "
                   "copy; refused when its DLL does not fit its data (agentplay_fit.py)")
    p.add_argument("--idle-minutes", type=float, help="end the game after this long without a command (agentplay.json idleMinutes, "
                   "else 30; 0: never)")
    p.add_argument("--room-wait", type=float, help="shorter player queue deadline in seconds (local limit defaults to 90)")
    p.add_argument("--script", help="JSON file with a list of commands to run after boot")
    p.add_argument("--timeout", type=int, default=180)
    p.set_defaults(func=cmd_start)

    p = sub.add_parser("sound", help="what Windows says about every agent player's sound; exit 1 when one can be heard")
    p.add_argument("--seconds", type=float, default=3)
    p.set_defaults(func=cmd_sound)

    p = sub.add_parser("send")
    p.add_argument("name")
    p.add_argument("json")
    p.add_argument("--timeout", type=int, default=120)
    p.set_defaults(func=cmd_send)

    p = sub.add_parser("shot")
    p.add_argument("name")
    p.add_argument("--as", dest="as_name")
    p.add_argument("--pos")
    p.add_argument("--look")
    p.add_argument("--euler")
    p.add_argument("--fov", type=float)
    p.add_argument("--w", type=int, help="width (default 1280, with --hq 1920)")
    p.add_argument("--h", type=int, help="height (default 720, with --hq 1080)")
    p.add_argument("--hq", action="store_true", help="one picture of the finished screen (interface included) in full quality, from the "
                   "player's eye or --pos; the game stands still for it and nothing else changes")
    p.add_argument("--res", help="--hq: size, e.g. 1920x1080 (default) or 3840x2160")
    p.add_argument("--screen", action="store_true", help="the screen exactly as it is now, interface included, at the window's size "
                   "(cheap: what a light player sees)")
    p.add_argument("--timeout", type=int, default=60)
    p.set_defaults(func=cmd_shot)

    p = sub.add_parser("sheet", help="pack a player's pictures into labelled contact sheets")
    p.add_argument("name")
    p.set_defaults(func=cmd_sheet)

    p = sub.add_parser("stop")
    p.add_argument("name", nargs="?")
    p.add_argument("--all", action="store_true")
    p.add_argument("--keep-hours", type=float, help="keep the player's private build this long for more tests (at most 72)")
    p.set_defaults(func=cmd_stop)

    sub.add_parser("list").set_defaults(func=cmd_list)

    p = sub.add_parser("quality", help="switch how much picture a running player draws: light, normal or full (nothing: say which)")
    p.add_argument("name")
    p.add_argument("quality", nargs="?", choices=QUALITIES[:3])
    p.add_argument("--res", help="window size for this preset")
    p.add_argument("--fps", type=int, help="frame cap (light: default 30, 20 is enough for story checks)")
    p.add_argument("--timeout", type=int, default=60)
    p.set_defaults(func=cmd_quality)

    p = sub.add_parser("editor", help="claim, release or check the one agent slot for editor Play Mode testing")
    p.add_argument("action", choices=("status", "claim", "release"))
    p.add_argument("--by", help="your agent name (the same name renews or releases)")
    p.add_argument("--why", help="what you test, shown to other agents")
    p.add_argument("--minutes", type=int, default=EDITOR_CLAIM_MINUTES)
    p.set_defaults(func=cmd_editor)

    p = sub.add_parser("info", help="when the newest build was made, from which commit, what changed, and whether it is current")
    p.add_argument("--files", action="store_true", help="list every changed file, not the first 25")
    p.add_argument("--mine", nargs="+", action="extend", metavar="PATH",
                   help="the files or folders you changed: exit 0 when the build holds them as they are now")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("keeper")  # started by `start`, no command for people: ends forgotten players and removes old light copies
    p.add_argument("--every", type=float, default=20)
    p.set_defaults(func=agentplay_room.cmd_keeper)

    agentplay_schedule.register(sub)
    agentplay_clean.register(sub)
    load_modules(sub)
    load_plugin(sub)
    args = parser.parse_args()
    if args.bg:
        start_job(args.bg)
        return
    global ACTIVE_JOB
    job = ACTIVE_JOB = os.environ.pop("AGENTPLAY_JOB", None)  # popped: tools this job starts are not the job
    if not job:
        args.func(args)
        return
    code = 0
    try:
        args.func(args)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except BaseException:
        traceback.print_exc()
        code = 1
    finally:
        print("[agentplay exit %d]" % code, flush=True)
    sys.exit(code)


MODULES = ("agentplay_video", "agentplay_learn", "agentplay_deep", "agentplay_web")  # beside this file; each has register(sub, ap)


def load_modules(sub):
    """Recording, learning and the dashboard live in their own files; they get this module (ap) at register time."""
    import importlib
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    me = sys.modules[__name__]
    for name in MODULES:
        if not (Path(here) / (name + ".py")).is_file():
            continue
        module = importlib.import_module(name)
        setattr(me, name.split("_", 1)[1], module)  # ap.video, ap.learn, ap.web
        module.register(sub, me)


def load_plugin(sub):
    """The project's own commands (tools/agentplay/agentplay_project.py): register(sub, ap) adds subcommands."""
    if not PLUGIN_FILE.is_file():
        return
    import importlib.util
    spec = importlib.util.spec_from_file_location("agentplay_project", PLUGIN_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.register(sub, sys.modules[__name__])


class Here:
    """This module's functions and paths for the files beside it, as they are at the moment of the call."""

    def __getattr__(self, name):
        try:
            return globals()[name]
        except KeyError:
            raise AttributeError(name) from None


agentplay_clean.ap = agentplay_copy.ap = agentplay_fit.ap = agentplay_room.ap = agentplay_schedule.ap = Here()

if __name__ == "__main__":
    main()
