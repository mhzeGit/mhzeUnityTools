"""Light copies: an agent's own changed scripts on the newest full build, in seconds, without Unity and without touching anybody.

A light copy is a folder of hard links to the newest build (no disk space) with its own Assembly-CSharp.dll, compiled from the
sources that build was made from plus only this agent's scripts. Any number of agents make theirs at the same time.

THE RULE: a copy must behave exactly like a full build with the same change, or it is not made. Every changed file must be a script
of Assembly-CSharp (or not part of the game at all); the unchanged sources must compile to the very code the build holds (the self-test,
once per build); and DllCheck must find nothing that a full build stores outside that assembly. Everything else: `Refused` with the
reason, and `build` makes a full build. Used by agentplay.py; standard library only."""
import contextlib
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

import agentplay_fit  # these lie beside this file
import agentplay_room

ap = None  # agentplay.py's functions and paths, set when it loads

SOURCES = "sources"  # in the build's _compile folder: the game scripts it was made from
KEEP_PER_AGENT = 2
KEEP_HOURS = 6
NAMED_HOURS = 24  # how long an agent's named files stay theirs
BUILD_HOOKS = re.compile(r"\b(IProcessSceneWithReport|IPreprocess\w*|IPostprocess\w*|IPostBuild\w*|IFilterBuildAssemblies|IUnityLinkerProcessor|"
                         r"BuildPlayerProcessor|BuildPlayerWindow|AssetPostprocessor|AssetModificationProcessor|ScriptedImporter|PostProcessScene|PostProcessBuild|DidReloadScripts)")
EDITOR_RUNS = re.compile(r"\b(OnValidate|OnBeforeSerialize|OnAfterDeserialize|ExecuteAlways|ExecuteInEditMode)\b|" + BUILD_HOOKS.pattern)


class Refused(Exception):
    """Why this change needs a full build."""


class CompileError(Exception):
    """The agent's own code does not compile."""


def copies_dir():
    return ap.HOME / "copies"


# ------------------------------------------------------------------ whose copy

SHELLS = ("python", "py.exe", "bash", "sh.exe", "zsh", "cmd", "powershell", "pwsh", "conhost", "timeout", "git", "node_repl", "wsl", "winpty")


def agent_id():
    """The session that runs this command, so `start` finds the copy `build` made: its session variable, else the program its shell belongs to."""
    if os.environ.get("AGENTPLAY_AGENT"):
        return os.environ["AGENTPLAY_AGENT"]  # a --bg job works for the session that started it
    for name in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "CODEX_SESSION_ID", "T3CODE_THREAD_ID", "CURSOR_TRACE_ID"):
        if os.environ.get(name):
            return name.split("_")[0].lower() + ":" + os.environ[name]
    alive = agentplay_room.processes()
    pid = os.getppid()
    for _ in range(20):
        if pid not in alive:
            return ""
        parent, exe = alive[pid]
        if not exe.lower().startswith(SHELLS):
            return "%s:%d" % (exe.lower(), pid)
        pid = parent
    return ""


def named_file(by):
    return copies_dir() / "_named" / (hashlib.sha256((agent_id() + "|" + (by or "")).encode()).hexdigest()[:16] + ".json")


def remember(by, names, files, held):
    """Adds what this agent names now to what was named before: an earlier change must never silently miss in a later copy. Kept with
    the state each file had: once a build holds that state, the change is in it, and a later edit of the file is somebody else's.
    Returns the names to look at: those of now, and the earlier files whose change this build (`held`: its file map) lacks."""
    path, now = named_file(by), time.time()
    kept = {n: e for n, e in read_named(path).get("files", {}).items() if now - e[0] < NAMED_HOURS * 3600 and held.get(n) != e[1]}
    differs = changed(files, held)
    kept.update({f: [now, v] for n in names for f, v in ap.files_at(differs, n).items()})
    path.parent.mkdir(parents=True, exist_ok=True)
    ap.write_text_atomic(path, json.dumps({"agent": agent_id(), "by": by, "files": kept}))
    return sorted(set(names) | set(kept))


def read_named(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def named_records():
    folder = copies_dir() / "_named"
    return [read_named(p) for p in folder.glob("*.json")] if folder.is_dir() else []


def named_for(player, held):
    """The files whoever starts `player` has named as changed (under that name, else in this session) and that this build lacks."""
    records = named_records()
    exact = [r for r in records if r.get("by") == player]
    me = agent_id()
    mine = exact or [r for r in records if me and r.get("agent") == me and like(player, r.get("by"))] or [r for r in records if me and r.get("agent") == me]
    return sorted({n for r in mine for n, e in r.get("files", {}).items() if time.time() - e[0] < NAMED_HOURS * 3600 and held.get(n) != e[1]})


# ------------------------------------------------------------------ which files

def changed(files, old):
    """{name: signature now, or None when deleted} of everything that differs from the build's file map."""
    found = {n: v for n, v in files.items() if old.get(n) != v}
    found.update({n: None for n in old if n not in files})
    return {n: v for n, v in found.items() if not n.startswith(ap.NOTES)}


def assembly_of(name, known):
    """"game" for a script Unity compiles into Assembly-CSharp, "editor" for one that is not in the game, else what owns it."""
    parts = name.split("/")
    folder = parts[:-1]
    while folder:
        owner = known.get("/".join(folder))
        if owner:
            return owner
        folder = folder[:-1]
    if any(p.lower() == "editor" or p.startswith(".") or p.endswith("~") for p in parts[:-1]):
        return "editor"  # not in the game; Unity does not even look into hidden folders
    if parts[1] in ("Plugins", "Standard Assets", "Pro Standard Assets"):
        return "Assembly-CSharp-firstpass"
    return "game"


def assembly_folders(*maps):
    """{folder: its .asmdef or .asmref} in any of the file maps."""
    return {n.rsplit("/", 1)[0]: n.rsplit("/", 1)[1] for files in maps for n in files if n.endswith((".asmdef", ".asmref"))}


def editor_only(text):
    """The lines that only the editor compiles (#if UNITY_EDITOR): a build runs them, the game does not hold them."""
    kept, stack = [], []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("#if"):
            stack.append("UNITY_EDITOR" in s and "!UNITY_EDITOR" not in s.replace(" ", ""))
            stack[-1] = (stack[-1], "!UNITY_EDITOR" in s.replace(" ", ""))
        elif s.startswith("#elif") and stack:
            stack[-1] = ("UNITY_EDITOR" in s and "!UNITY_EDITOR" not in s.replace(" ", ""), False)
        elif s.startswith("#else") and stack:
            stack[-1] = (stack[-1][1], False)
        elif s.startswith("#endif") and stack:
            stack.pop()
        elif any(inside for inside, _ in stack):
            kept.append(s)
    return "\n".join(kept)


def read_text(path):
    return path.read_text(encoding="utf-8-sig", errors="replace") if path.is_file() else ""


def sort_changes(changes, old, files, sources):
    """Splits an agent's changes into game scripts and files that are not part of the game. Raises Refused for anything else.
    Returns (scripts [names], outside [names])."""
    owners, scripts, outside = assembly_folders(old, files), [], []
    for name in sorted(changes):
        what = name[:-5] if name.endswith(".meta") else name
        if not name.startswith("Assets/"):
            raise Refused("%s changed (%s)" % (name, "project settings" if name.startswith("ProjectSettings/") else "packages"))
        if not what.endswith(".cs"):
            if name.endswith(".meta") and (ap.ROOT / what).is_dir():
                outside.append(name)  # a new folder
                continue
            if any(p.lower() == "editor" for p in what.split("/")[:-1]) and not what.endswith((".asmdef", ".asmref", ".rsp", ".dll")):
                outside.append(name)
                continue
            raise Refused("%s is not a script" % name)
        owner = assembly_of(what, owners)
        if owner == "editor":
            texts = [read_text(ap.ROOT / what)] + ([] if name.endswith(".meta") else [""])
            if any(BUILD_HOOKS.search(t) for t in texts):
                raise Refused("%s is editor code that takes part in a build" % what)
            outside.append(name)
        elif owner != "game":
            raise Refused("%s belongs to another assembly (%s)" % (what, owner))
        elif name.endswith(".meta"):
            if changes[name] is None and what not in files:
                scripts.append(name)  # deleted with its script
            elif name in old:
                if (sources / name).exists() and read_text(sources / name) == read_text(ap.ROOT / name):
                    continue  # written again without a change
                raise Refused("%s changed: a script's settings (execution order, default references) are stored in the build" % name)
            elif re.search(r"^\s*executionOrder:\s*-?[1-9]", read_text(ap.ROOT / name), re.M) or re.search(r"defaultReferences:\s*\n\s*-", read_text(ap.ROOT / name)):
                raise Refused("%s sets an execution order or default references, which are stored in the build" % name)
            else:
                scripts.append(name)
        else:
            before, after = editor_only(read_text(sources / what)), editor_only(read_text(ap.ROOT / what))
            if before != after and (EDITOR_RUNS.search(before + "\n" + after)):
                raise Refused("%s changed code that only the editor runs while it builds (#if UNITY_EDITOR)" % what)
            scripts.append(name)
    return scripts, outside


# ------------------------------------------------------------------ the build's own sources

def signature(data):
    return "%d|%s" % (len(data), hashlib.sha256(data).hexdigest())


def game_scripts(manifest):
    owners = assembly_folders(manifest)
    return sorted(n for n in manifest if n.startswith("Assets/") and n.endswith(".cs") and assembly_of(n, owners) == "game")


def save_sources(build, manifest):
    """Keeps the game scripts a build was made from beside it. Exact: every file is taken by its fingerprint, from the build copy or
    the working tree, whichever still holds it. Returns the folder; raises Refused when one is gone (a build of an older tool)."""
    target = build / ap.COMPILE_DIR / SOURCES
    if (target / "complete.txt").exists():
        return target
    with agentplay_room.locked(agentplay_room.folder() / "sources.lock"):
        if (target / "complete.txt").exists():
            return target
        work = target.with_name(SOURCES + ".tmp")
        shutil.rmtree(work, ignore_errors=True)
        names = game_scripts(manifest)
        for name in names:
            for root in (ap.CLONE, ap.ROOT):
                try:
                    data = (root / name).read_bytes()
                except OSError:
                    continue
                if signature(data) == manifest[name]:
                    break
            else:
                shutil.rmtree(work, ignore_errors=True)
                raise Refused("the newest build does not keep its sources and %s has changed since" % name)
            path = work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            meta = root / (name + ".meta")
            with contextlib.suppress(OSError):  # its settings, to see later whether they really changed; not needed for compiling
                at = meta.stat()
                if manifest.get(name + ".meta") == "%d|%d" % (at.st_size, at.st_mtime_ns):
                    shutil.copy2(meta, path.with_name(path.name + ".meta"))
        if not names:
            raise Refused("the newest build has no game scripts of its own")
        shutil.rmtree(target, ignore_errors=True)
        (work / "complete.txt").write_text("%d scripts" % len(names))
        os.replace(work, target)
    return target


# ------------------------------------------------------------------ compiling, the way Unity's player build does

def builtin_processors():
    """Unity 6000.7 and newer: the folder of the code post-processors Unity runs over every player assembly. None before."""
    path = ap.dotnet_exe().parent.parent / "Tools" / "BuildPipeline" / "BuiltinILPPs"
    return path if (path / "Unity.CompilationPipeline.Common.dll").exists() else None


def find_postprocess_command():
    """The response file of Unity's own post-processing of the game code in the build copy."""
    folder = ap.CLONE / "Library" / "Bee" / "artifacts" / "rsp"
    wanted = re.compile(rb'"[^"]*P\.dag/' + ap.PLAYER_ASSEMBLY.encode() + rb'\.dll" "[^"]*post-processed"')
    found = []
    for path in folder.glob("*.rsp") if folder.is_dir() else []:
        data = path.read_bytes()
        if wanted.search(data[:600]) and b'"AGENT_PLAY"' in data:
            found.append(path)
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def save_postprocess_command(folder):
    source = find_postprocess_command()
    if source is not None:
        shutil.copy2(source, folder / "postprocess.rsp")


def compile_command(build):
    """The folder with the compile command this build was made with."""
    command = build / ap.COMPILE_DIR
    if not ap.is_agent_rsp(command / (ap.PLAYER_ASSEMBLY + ".rsp")):
        raise Refused("the newest build does not hold its compile command")
    if builtin_processors() is not None and not (command / "postprocess.rsp").exists():
        with agentplay_room.locked(agentplay_room.folder() / "sources.lock"):
            if not (command / "postprocess.rsp").exists():
                save_postprocess_command(command)
    return command


# A compiler that stays in memory answers in seconds instead of a minute. All light copies share this one, and it never uses more than a
# quarter of the processor, however many agents ask at once: the person at the PC and the games go first. It leaves after half an hour
# without work. Lower priority instead would starve it on a full PC (a copy then took three minutes instead of twenty seconds).
COMPILER_SERVER = ("/shared:agentplay-light-copies", "/keepalive:1800")


def threads():
    return max(2, (os.cpu_count() or 8) // 4)


def tool(cmd, cwd=None, timeout=300, cores=1):
    """Runs a .NET program on a few processor threads at most."""
    env = dict(os.environ, DOTNET_PROCESSOR_COUNT=str(cores), DOTNET_TieredPGO="0", DOTNET_gcConcurrent="0")
    return subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True, errors="replace", timeout=timeout, env=env,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def compile_game(build, own, own_root, out):
    """Assembly-CSharp from the build's sources, with `own` ([names]) taken from `own_root` instead (missing there: deleted).
    Returns the finished DLL; raises CompileError with the compiler's messages."""
    command, sources = compile_command(build), save_sources(build, ap.read_manifest(build) or {})
    managed = build / "AgentPlay_Data" / "Managed"
    raw, dll = out / "raw" / (ap.PLAYER_ASSEMBLY + ".dll"), out / (ap.PLAYER_ASSEMBLY + ".dll")
    raw.parent.mkdir(parents=True, exist_ok=True)
    own = [n for n in own if n.endswith(".cs")]
    lines, order = [], []
    for line in (command / (ap.PLAYER_ASSEMBLY + ".rsp")).read_text(encoding="utf-8").splitlines():
        if not line or line.startswith(("-out:", "-refout:", "-pathmap:")):
            continue
        if line.endswith('.cs"'):
            order.append(line.strip('"').replace("\\", "/"))
            continue
        match = re.match(r'^(-r:|-analyzer:|/additionalfile:)"(.*)"$', line)
        if match:
            flag, path = match.groups()
            if flag == "-r:" and "/Bee/artifacts/" in path:
                path = str(managed / (Path(path).name[:-len(".ref.dll")] + ".dll"))  # the build's own library
                if not Path(path).exists():
                    raise Refused("the newest build has no %s" % Path(path).name)
            elif flag == "/additionalfile:":
                path = str(command / Path(path).name)
            elif not Path(path).is_absolute():
                path = str(ap.CLONE / path)
            line = '%s"%s"' % (flag, path)
        lines.append(line)
    held = {p.relative_to(sources).as_posix() for p in sources.rglob("*.cs")}
    final = [n for n in order if n in held] + sorted(held - set(order))
    final = [str(own_root / n) if n in own else n for n in final if n not in own or (own_root / n).exists()]
    final += [str(own_root / n) for n in own if n not in held and (own_root / n).exists()]
    # File paths are baked into some methods and the debug data: they must read as in Unity's own build.
    lines.append('-pathmap:"%s=%s","%s=%s"' % (sources, ap.CLONE, own_root, ap.CLONE))
    lines.append('-out:"%s"' % raw)
    rsp = out / "compile.rsp"
    rsp.write_text("\n".join(lines + ['"%s"' % s for s in final]) + "\n", encoding="utf-8")
    extra = command / (ap.PLAYER_ASSEMBLY + ".rsp2")
    with agentplay_room.slot("compile", max(1, threads() // 2)):
        for server in (COMPILER_SERVER, ()):
            proc = tool([ap.dotnet_exe(), "exec", ap.csc_dll(), "/nostdlib", "/noconfig", *server, "@" + str(rsp),
                         *(["@" + str(extra)] if extra.exists() else [])], cwd=sources, cores=threads())
            errors = [l.strip() for l in proc.stdout.splitlines() if "error CS" in l]
            if errors or (proc.returncode == 0 and raw.exists()):
                break  # it answered; else the compiler in memory failed (a full PC): once more without it
        if proc.returncode != 0 or not raw.exists():
            if not errors:
                raise OSError("the compiler did not run (exit %d): %s" % (proc.returncode, (proc.stdout + proc.stderr).strip()[-300:]))
            if any("CS0006" in e for e in errors):  # a library or analyzer of the build copy is gone: not the agent's doing
                raise Refused("the build copy no longer holds what the newest build was compiled with")
            raise CompileError("\n  ".join(errors[:12]).replace(str(own_root) + os.sep, ""))
    processors = builtin_processors()
    if processors is None or not (command / "postprocess.rsp").exists():
        shutil.copy2(raw, dll)  # an older Unity: the self-test says whether that is all there is to it
        return dll
    with agentplay_room.slot("check", threads()):
        proc = tool([ap.dotnet_exe(), ap.cs_tool("Ilpp", [processors / n for n in ("Unity.CompilationPipeline.Common.dll", "Mono.Cecil.dll", "Mono.Cecil.Pdb.dll")]),
                     raw, dll, command / "postprocess.rsp", managed, processors, ap.CLONE])
    if proc.returncode != 0 or not dll.exists():
        raise Refused("Unity's code post-processing could not be repeated: " + (proc.stdout + proc.stderr).strip()[-300:])
    return dll


def self_test(build):
    """Once per build: its unchanged sources, compiled here, must give the code it holds. Otherwise no copy of it is made."""
    result = build / ap.COMPILE_DIR / "selftest.txt"
    mark = "tool %s: " % hashlib.sha256(Path(__file__).read_bytes() + ap.cs_source("DllCheck").read_bytes() + ap.cs_source("Ilpp").read_bytes()).hexdigest()[:12]
    text = read_text(result)
    if not text.startswith(mark):
        with agentplay_room.locked(agentplay_room.folder() / "selftest.lock"):
            text = read_text(result)
            if not text.startswith(mark):
                work = copies_dir() / "_work" / ("selftest-" + uuid.uuid4().hex[:8])
                try:
                    dll = compile_game(build, [], work / "none", work)
                    proc = tool([ap.dotnet_exe(), ap.dllcheck_tool(), "same", dll, build / "AgentPlay_Data" / "Managed" / (ap.PLAYER_ASSEMBLY + ".dll")])
                    if not proc.stdout.startswith(("SAME", "DIFFERENT")):  # it did not run: nothing to remember
                        raise OSError("DllCheck did not run (exit %d): %s" % (proc.returncode, proc.stderr[-300:]))
                    text = mark + proc.stdout.strip()
                except CompileError as error:
                    text = mark + "DIFFERENT: the build's own sources do not compile here: " + str(error)[:400]
                finally:
                    shutil.rmtree(work, ignore_errors=True)
                ap.write_text_atomic(result, text)
    if not text.startswith(mark + "SAME"):
        raise Refused("the newest build's code can't be reproduced without Unity (%s)" % text[len(mark):].splitlines()[0][:160])


def start_self_test(build):
    """Runs the self-test beside the agent's own compile; the returned function waits for it and raises what it found."""
    found = []

    def run():
        try:
            self_test(build)
        except (Refused, OSError, subprocess.SubprocessError) as error:
            found.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()

    def wait():
        thread.join()
        if found:
            raise found[0]
    return wait


BLOCKERS = (("layout", "stored fields changed in "), ("defaults", "the default of a stored field changed: "), ("removed", "a type that scenes or assets may use is gone: "),
            ("editorHooks", "code changed that Unity runs while it builds: "), ("burst", "Burst code changed (the build holds it as native code): "),
            ("order", "the execution order changed: "), ("missing", "the build does not hold "))


def check_code(build, dll, test=None):
    """DllCheck's answer. Raises Refused for everything a swapped DLL can't do. `test`: a list; then only what cannot run at all is refused, and
    the list gets a line for everything that is not real in the copy."""
    managed = build / "AgentPlay_Data" / "Managed"
    with agentplay_room.slot("check", threads()):
        proc = tool([ap.dotnet_exe(), ap.dllcheck_tool(), managed / (ap.PLAYER_ASSEMBLY + ".dll"), dll, managed])
    if proc.returncode != 0:
        raise Refused("DllCheck failed: " + (proc.stderr or proc.stdout)[-600:])
    check = json.loads(proc.stdout)
    why = [text + ", ".join(check[key][:3]) + (" and %d more" % (len(check[key]) - 3) if len(check[key]) > 3 else "") for key, text in BLOCKERS if check[key] and (test is None or key == "missing")]
    if test is not None:
        test += agentplay_fit.notes(dict(check, missing=[]))
        if check["burst"]:
            test.append("Burst jobs still run the build's old native code: " + list_names(sorted({b.split("/")[0].split("::")[0].split(".")[-1] for b in check["burst"]}), 4))
    if why:
        raise Refused("; ".join(why)[:600])
    return check


def used_by_data(names, changes):
    """{script: [changed scenes, prefabs and assets that refer to it]}. They may belong to the change, and a light copy holds only code."""
    guids, found = {}, {}
    for name in names:
        match = re.search(r"^guid:\s*([0-9a-f]{32})", read_text(ap.ROOT / (name + ".meta")), re.M) if name.endswith(".cs") else None
        if match:
            guids[name] = match.group(1)
    for other, value in changes.items():
        if value is None or not other.endswith((".unity", ".prefab", ".asset", ".controller", ".playable", ".mat")):
            continue
        try:
            data = (ap.ROOT / other).read_bytes()
        except OSError:
            continue
        for name, guid in guids.items():  # as text, or as Unity writes it in binary files: the digits of each byte swapped
            if guid.encode() in data or bytes.fromhex("".join(guid[i + 1] + guid[i] for i in range(0, 32, 2))) in data:
                found.setdefault(name, []).append(other)
    return found


# ------------------------------------------------------------------ making a copy

def swap_code(build, folder, dll, check):
    """Puts new game code into a linked copy of a build, with the list of methods Unity calls at the start of the game."""
    ap.replace_file(folder / "AgentPlay_Data" / "Managed" / (ap.PLAYER_ASSEMBLY + ".dll"), dll.read_bytes())
    if check["runtimeInitChanged"]:
        path = folder / "AgentPlay_Data" / "RuntimeInitializeOnLoads.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        kept = [e for e in data["root"] if e.get("assemblyName") != ap.PLAYER_ASSEMBLY]
        data["root"] = kept + [dict(e, assemblyName=ap.PLAYER_ASSEMBLY, isUnityClass=False) for e in check["runtimeInit"]]
        ap.replace_file(path, json.dumps(data, separators=(",", ":")).encode("utf-8"))


def take(names, target):
    """Copies the agent's files at one moment, so that nothing changes while it compiles."""
    for name in names:
        source = ap.ROOT / name
        if source.is_file():
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, path)


def needed_from_others(error, others, sources):
    """Other agents' changed scripts that define what the compiler misses: those where a missing name is new, else those that hold it."""
    words = {w for w in re.findall(r"'(?:[\w.<>]+\.)?([A-Za-z_]\w+)", error)}
    new, holding = [], []
    for name in others:
        now, before = ({w for w in words if re.search(r"\b%s\b" % re.escape(w), read_text(root / name))} for root in (ap.ROOT, sources))
        if now - before:
            new.append(name)
        elif now:
            holding.append(name)
    return new or holding


def split_for_test(mine, old, files, sources):
    """For a test copy: ({change: signature} that can go into it, {the others}). One file at a time, so one of them does not stop the rest."""
    fit, without = {}, {}
    for name, value in mine.items():
        try:
            sort_changes({name: value}, old, files, sources)
            fit[name] = value
        except Refused:
            without[name] = value
    return fit, without


def make(build, names, files, by, began, now=False):
    """The light copy of `build` with this agent's changes. Returns (info, None), or (None, line) when no change is in
    the game. Raises Refused (a full build is needed) or CompileError. `now`: a TEST copy when a true one is not possible; info["test"] says what
    is not real in it, info["without"] which of the files it does not hold."""
    old = ap.read_manifest(build)
    if old is None:
        raise Refused("the newest build has no list of its files")
    all_changes = changed(files, old)
    named = [n for n in names if ap.files_at(all_changes, n)]
    mine = {k: v for n in named for k, v in ap.files_at(all_changes, n).items()}
    if not mine:
        return None, "none of your files differs from the newest build"
    sources = save_sources(build, old)
    without, test = {}, None
    try:
        scripts, outside = sort_changes(mine, old, files, sources)
    except Refused:
        if not now:
            raise
        test = []
        mine, without = split_for_test(mine, old, files, sources)
        scripts, outside = sort_changes(mine, old, files, sources)
        if not scripts:
            raise Refused("none of your changes is a script a copy can hold (%s)" % list_names(sorted(without)))
    if not scripts:
        return None, "only editor files changed (%s); they are not part of the game" % ", ".join(outside[:3])
    why = agentplay_room.disk_problem(0.1)
    if why:
        ap.fail(why)
    short = re.sub(r"[^A-Za-z0-9_-]+", "-", by or "agent")[:40].strip("-") or "agent"
    name = "copy-%s-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), short, uuid.uuid4().hex[:4])
    work = copies_dir() / "_work" / name
    try:
        own_root = work / "own"
        take(scripts, own_root)
        tested = start_self_test(build)
        others = sorted(n for n in all_changes if n.endswith(".cs") and n not in mine and all_changes[n] is not None and assembly_of(n, assembly_folders(old, files)) == "game")
        borrowed = []
        for attempt in range(5):
            try:
                dll = compile_game(build, scripts + borrowed, own_root, work / "code")
                break
            except CompileError as error:
                # The code may need what somebody else has just changed: take exactly those files too, and say so.
                more = [n for n in needed_from_others(str(error), others, sources) if n not in borrowed]
                if not more or attempt == 4:
                    raise
                sort_changes({n: all_changes[n] for n in more}, old, files, sources)
                take(more + [n + ".meta" for n in more], own_root)
                borrowed += more
        tested()
        try:
            check = check_code(build, dll)
        except Refused:
            if not now:
                raise
            test = [] if test is None else test
            dll, check, changed_fields = agentplay_fit.for_copy(build, dll, work / "fit" / dll.name)
            test += changed_fields
            check = check_code(build, dll, test)
        users = used_by_data(scripts, all_changes) if scripts else {}
        new = {t.split(".")[-1].split("/")[-1] for t in check["added"]}
        for script, data in users.items():
            if Path(script).stem in new and test is not None:
                test.append("%s uses the new script %s, but the copy holds the old file" % (data[0].rsplit("/", 1)[-1], Path(script).stem))
            elif Path(script).stem in new:  # the build has no entry for this script, so the object in that file would lose it
                raise Refused("%s already uses the new script %s" % (data[0], script.rsplit("/", 1)[1]))
        game = work / "game"
        ap.link_tree(build, game)
        swap_code(build, game, dll, check)
        os.link(build / "source-manifest.json.gz", game / "base-manifest.json.gz")
        shutil.move(str(own_root), str(game / "_own"))
        own = {}
        for n in scripts + borrowed + [b + ".meta" for b in borrowed if b + ".meta" in all_changes]:
            path = game / "_own" / n
            own[n] = None if not path.exists() else signature(path.read_bytes()) if n.endswith(".cs") else files.get(n)
        own.update({n: files.get(n) for n in outside})
        left = [n for n in others if n not in borrowed]
        info = {"name": name, "light": True, "base": build.name, "by": by, "builtBy": by, "agent": agent_id(), "own": own, "borrowed": borrowed, "newTypes": check["added"],
                "notIn": left[:200], "dataNotIn": sorted({d for data in users.values() for d in data})[:50], "builtAt": time.strftime("%Y-%m-%d %H:%M:%S"), "builtAtEpoch": time.time(), "durationSeconds": round(time.time() - began, 1),
                "unity": "light copy of %s, no Unity" % build.name}
        if test is not None:
            if without:
                test.insert(0, "NOT IN IT, the old version is: " + list_names(sorted(n for n in without if not n.endswith(".meta") or n[:-5] not in without), 12))
            info.update(test=test, without=without)
        agentplay_fit.mark(game, agentplay_fit.digest(dll))
        ap.write_text_atomic(game / "build-info.json", json.dumps(info, indent=1))
        os.replace(game, copies_dir() / name)
        return info, None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def list_names(names, most=3):
    short = [n.rsplit("/", 1)[-1] for n in names if not n.endswith(".meta")]
    return ", ".join(short[:most]) + (" and %d more" % (len(short) - most) if len(short) > most else "")


def describe(info):
    """The one line that says what a copy is."""
    own = [n for n in info["own"] if n not in info["borrowed"] and n.endswith(".cs")]
    text = "%s COPY %s in %.0fs: the build %s with only your %d script(s) (%s)" % ("LIGHT" if info.get("test") is None else "TEST", info["name"], info["durationSeconds"], info["base"], len(own), list_names(own))
    if info["borrowed"]:
        text += " and %d of other agents that yours need(s) (%s)" % (len(info["borrowed"]), list_names(info["borrowed"]))
    return text + "; no Unity, no waiting"


# ------------------------------------------------------------------ finding, choosing and removing copies

def all_copies():
    """[(folder, info)] newest first."""
    found = []
    for path in copies_dir().glob("copy-*") if copies_dir().is_dir() else []:
        info = ap.read_info(path)
        if info and (path / ap.EXE).exists():
            found.append((path, info))
    return sorted(found, key=lambda c: -c[1]["builtAtEpoch"])


def effective_manifest(path, info):
    try:
        with gzip.open(path / "base-manifest.json.gz", "rt", encoding="utf-8") as handle:
            files = json.load(handle)
    except (OSError, ValueError):
        return None
    for name, value in info["own"].items():
        if value is None:
            files.pop(name, None)
        else:
            files[name] = value
    for name, value in info.get("without", {}).items():  # a test copy says itself that it holds the old one
        if value is None:
            files.pop(name, None)
        else:
            files[name] = value
    return files


def like(name, by):
    return bool(by) and (name == by or name.startswith(by) or by.startswith(name))


def my_copies(player):
    """The copies of whoever starts `player`: made under that name, else by this session. Raises Refused when it can't be told."""
    me, found = agent_id(), all_copies()
    exact = [c for c in found if c[1].get("by") == player]
    if exact or any(r.get("by") == player for r in named_records()):
        return exact  # known by name; without a copy, another agent's of this session would be the wrong one
    found = [c for c in found if me and c[1].get("agent") == me]
    found = [c for c in found if like(player, c[1].get("by"))] or found
    starts = [c[1]["by"] for c in found if c[1].get("by") and player.startswith(c[1]["by"])]
    if starts:  # me-boss-1 belongs to me-boss, not to me
        found = [c for c in found if c[1].get("by") == max(starts, key=len)]
    if len({c[1].get("by") for c in found}) > 1:
        raise Refused("this session has light copies for %s: say which with start %s --mine <your files>" % (", ".join(sorted({str(c[1].get("by")) for c in found})), player))
    return found


def unreal(info):
    return None if not info.get("test") else "TEST COPY, not real in it: " + " | ".join(info["test"])


def choose(player, names, files, latest, latest_holds):
    """Which build `player` starts from: (folder, info of the light copy or None, note or None). A copy goes before the shared build unless
    that build is newer and holds the same files."""
    try:
        mine = my_copies(player)
    except Refused as error:
        if not names:
            ap.fail(str(error), 2)
        mine = [c for c in all_copies() if c[1].get("agent") == agent_id()]
    if names:
        if latest_holds(names):
            return latest, None, None
        for path, info in mine:
            manifest = effective_manifest(path, info)
            if manifest is not None and not ap.missing_from(manifest, files, names):
                return path, info, unreal(info)
        return latest, None, None  # the caller says that it does not hold them
    if not mine:
        held = ap.read_manifest(latest) or {}
        lost = [n for n in named_for(player, held) if files.get(n) != held.get(n)]
        return latest, None, "THIS BUILD DOES NOT HOLD YOUR CHANGES in %s: run build --mine <your files> first" % list_names(lost) if lost else None
    path, info = mine[0]
    own = [n for n in info["own"] if n not in info["borrowed"]]
    if latest is not None and (ap.read_info(latest) or {}).get("builtAtEpoch", 0) > info["builtAtEpoch"] and latest_holds(own):
        return latest, None, None
    stale = [n for n in own if files.get(n) != info["own"][n]]
    return path, info, "you changed %s after this copy was made: build --mine again" % list_names(stale) if stale else unreal(info)


def prune():
    """Removes copies nobody needs: older ones of the same agent, old ones, and those of a build that is gone. Never one in use."""
    if not copies_dir().is_dir():
        return
    used = {(run / "build.txt").read_text().strip() for run in ap.RUNS.glob("*") if (run / "build.txt").exists() and ap.pid_alive(ap.instance_pid(run) or 0, ap.EXE)} if ap.RUNS.exists() else set()
    now, count = time.time(), {}
    for path, info in all_copies():
        key = (info.get("agent"), info.get("by"))
        count[key] = count.get(key, 0) + 1
        age = (now - info["builtAtEpoch"]) / 3600
        # A copy of a deleted build is the only thing that still keeps that build's gigabytes on the disk.
        if path.name not in used and (count[key] > KEEP_PER_AGENT or age > KEEP_HOURS or (age > 1 and not (ap.HOME / info["base"]).is_dir())):
            gone = path.with_name("_gone-" + path.name)
            try:
                os.replace(path, gone)  # at once, so that nobody starts from half of it; fails while a game uses it
            except OSError:
                continue
            shutil.rmtree(gone, ignore_errors=True)
    for path in [*copies_dir().glob("_gone-*"), *(copies_dir() / "_work").glob("*")]:
        if now - path.stat().st_mtime > 3600:
            shutil.rmtree(path, ignore_errors=True)
