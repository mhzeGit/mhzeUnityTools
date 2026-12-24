"""Does a player folder's game code fit its data? For copies of a build with a DLL of your own.

  python tools/agentplay/agentplay_fit.py FOLDER                       is what lies in FOLDER now safe to start?
  python tools/agentplay/agentplay_fit.py FOLDER NEW.dll               would NEW.dll fit? Changes nothing
  python tools/agentplay/agentplay_fit.py FOLDER NEW.dll --make        puts it in; when it does not fit, a TEST version of it that does

Scenes and assets in a build are plain bytes in the order of the stored fields. Code with other stored fields ([SerializeField], public fields
of scripts and [Serializable] classes) reads them wrongly: "The file 'level10' is corrupted ... Position out of bounds", and the player crashes.
--make: new stored fields keep the default from the code, gone ones are put back unused, all in the old order. What such a copy shows about those
fields is not real: what you set in a scene or asset needs a full build. Exit codes: 0 fits, 3 does not fit, 2 cannot tell.

`agentplay.py start` asks problem() and refuses a copy that would crash. Standard library only; the work is done by DllCheck.cs and FitDll.cs.
"""
import argparse
import concurrent.futures
import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

ap = None  # agentplay.py's functions and paths, set when it loads

DATA = ("globalgamemanagers", "globalgamemanagers.assets", "resources.assets")
MARKER = "fit.json"  # in a player folder: the DLL that was found to fit
KEEP_DAYS = 7


class Unknown(Exception):
    """The code this folder's data was built with cannot be found."""


def code_of(folder):
    return folder / "AgentPlay_Data" / "Managed" / (ap.PLAYER_ASSEMBLY + ".dll")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def data_key(folder):
    """Copies and hard links keep size and time, so all copies of one build have the same key."""
    found = []
    for name in DATA:
        with contextlib.suppress(OSError):
            at = (folder / "AgentPlay_Data" / name).stat()
            found.append("%s %d %d" % (name, at.st_size, at.st_mtime_ns))
    return hashlib.sha256("\n".join(found).encode()).hexdigest()[:20] if found else None


def originals():
    return ap.HOME / "_originals"


def remember(build):
    """Keeps the code a build's data was made with, for copies that live longer than the build (a hard link: no disk space)."""
    key, code = data_key(build), code_of(build)
    if key is None or not code.exists():
        return
    target = originals() / (key + ".dll")
    if not target.exists():
        originals().mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(FileExistsError):
            try:
                os.link(code, target)
            except FileExistsError:
                raise
            except OSError:
                shutil.copy2(code, target)
        os.utime(originals())  # nothing else tells when it was used
    for old in originals().glob("*.dll"):
        with contextlib.suppress(OSError):
            if time.time() - old.stat().st_ctime > KEEP_DAYS * 86400:
                old.unlink()


def untouched(folder):
    """The DLL was written together with the data: a build writes it within seconds after, a swapped one is younger."""
    with contextlib.suppress(OSError, ValueError):
        return 0 <= code_of(folder).stat().st_mtime - max((folder / "AgentPlay_Data" / n).stat().st_mtime for n in DATA if (folder / "AgentPlay_Data" / n).exists()) < 10
    return False


def builds():
    return [p for p in ap.HOME.iterdir() if p.is_dir() and re.match(r"\d{8}-\d{6}-", p.name) and (p / "build-info.json").exists()] if ap.HOME.exists() else []


def original(folder):
    """The DLL this folder's data was made with. Raises Unknown."""
    for build in builds():
        remember(build)
    key = data_key(folder)
    kept = originals() / ("%s.dll" % key)
    if key and not kept.exists():  # another copy of the same build may still have its first DLL
        for other in ap.HOME.iterdir():
            if other.is_dir() and data_key(other) == key and untouched(other):
                remember(other)
                break
    if key and kept.exists():
        return kept
    raise Unknown("the build this copy was made from is gone and its code was not kept. Make a fresh copy of the newest build, or name the "
                  "original with --old")


def run(tool, *args):
    proc = ap.run_quiet([ap.dotnet_exe(), tool, *args], timeout=120)
    if proc.returncode != 0:
        raise Unknown("%s failed: %s" % (Path(tool).stem, (proc.stderr or proc.stdout).strip()[:400]))
    return proc.stdout


def compare(old, new, managed):
    return json.loads(run(ap.dllcheck_tool(), old, new, managed))


def stored(*dlls):
    tool = ap.dllcheck_tool()
    with concurrent.futures.ThreadPoolExecutor() as pool:
        return [json.loads(text) for text in pool.map(lambda d: run(tool, "stored", d), dlls)]


def bytes_of(fields):
    """What lies in the data for these fields: their types in order. A finished build does not hold their names."""
    return [text.split("\t")[0] for _, text in fields]


def sort_layout(before, now, layout):
    """DllCheck's `layout` split into (classes whose data would be read wrongly, classes where only names differ)."""
    named = [t for t in layout if before.get(t) != now.get(t) and bytes_of(before.get(t, [])) == bytes_of(now.get(t, []))]
    return [t for t in layout if t in before and t not in named], named  # a class the old code did not store is not in the data either


def difference(before, now, layout):
    """["Class (new: a, b; gone: c)"] of these classes."""
    lines = []
    for name in layout:
        a, b = ([tuple(f) for f in side.get(name, [])] for side in (before, now))
        new, gone = [f[0] for f in b if f not in a], [f[0] for f in a if f not in b]
        parts = [word + ", ".join(fields[:6]) + (" and %d more" % (len(fields) - 6) if len(fields) > 6 else "") for word, fields in (("new: ", new), ("gone: ", gone)) if fields]
        lines.append("%s (%s)" % (name.split(".")[-1].replace("/", "."), "; ".join(parts) or ("other order" if a != b else "other base class or kind")))
    return lines


UNREAL = (("missing", "calls code this build does not hold, which will fail: "), ("order", "execution order as before: "),
          ("defaults", "stored objects keep the old default of: "), ("editorHooks", "editor code that shapes data did not run: "), ("removed", "still used by the data, but gone: "))


def notes(check, named=()):
    return (["same data, but fields have other names (fine when you put them there to fill the gap): " + ", ".join(t.split(".")[-1] for t in named)] if named else []) + [text + ", ".join(check[key][:4]) + (" and %d more" % (len(check[key]) - 4) if len(check[key]) > 4 else "") for key, text in UNREAL if check.get(key)]


def mark(folder, dll_digest, **more):
    ap.write_text_atomic(folder / MARKER, json.dumps(dict(dll=dll_digest, **more), indent=1))


def marked(folder):
    with contextlib.suppress(OSError, ValueError):
        return json.loads((folder / MARKER).read_text(encoding="utf-8"))
    return {}


def problem(folder):
    """For `start`: one line why this folder would crash, or None. A copy whose original is unknown is let through."""
    code = code_of(folder)
    if not code.exists():
        return None
    now = digest(code)
    if marked(folder).get("dll") == now:
        return None
    try:
        old = original(folder)
        check = {} if digest(old) == now else compare(old, code, code.parent)
        lists = stored(old, code) if check.get("layout") else [{}, {}]
        wrong = sort_layout(*lists, check.get("layout", []))[0]
        if wrong:
            lines = difference(*lists, wrong)
            return ("the DLL in %s does not fit its data, the player would crash when it loads: %s%s. Put your DLL in with `python %s %s YOUR.dll --make` (a test version that fits), "
                    "use a light copy (`build --mine`), or make a full build" % (folder.name, "; ".join(lines[:3]), " and %d more classes" % (len(lines) - 3) if len(lines) > 3 else "", Path(__file__).as_posix(), folder.as_posix()))
    except (Unknown, OSError, ValueError):
        return None
    with contextlib.suppress(OSError):
        mark(folder, now)
    return None


def make(old, new, out, libraries):
    """Writes a version of `new` that reads the data written for `old`. Returns one line for each class it had to change."""
    managed = ap.dotnet_exe().parent.parent
    cecil = next((p for p in (managed / "Tools" / "BuildPipeline" / "BuiltinILPPs", managed / "il2cpp" / "build" / "deploy") if (p / "Mono.Cecil.dll").exists()), None)
    if cecil is None:
        raise Unknown("Unity's Mono.Cecil.dll was not found")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        lists = [Path(work) / "old.json", Path(work) / "new.json"]
        for path, data in zip(lists, stored(old, new)):
            path.write_text(json.dumps(data), encoding="utf-8")
        said = run(ap.cs_tool("FitDll", [cecil / "Mono.Cecil.dll"]), old, new, *lists, out, cecil, libraries)
    lines = []
    for line in said.splitlines():
        name, new_fields, gone = line.split("\t")
        lines.append("%s%s%s" % (name.split(".")[-1].replace("/", "."), " | only the code's default: " + new_fields.replace(",", ", ") if new_fields else "", " | put back, unused: " + gone.replace(",", ", ") if gone else ""))
    return lines


def for_copy(build, dll, out):
    """For a test copy: (a DLL that reads the build's data, DllCheck's answer for it, [lines about changed fields]). Raises agentplay_copy.Refused."""
    old, managed = code_of(build), code_of(build).parent
    try:
        check, lines = compare(old, dll, managed), []
        if check["layout"] and sort_layout(*stored(old, dll), check["layout"])[0]:
            lines = make(old, dll, out, managed)
            dll, check = out, compare(old, out, managed)
            wrong = sort_layout(*stored(old, dll), check["layout"])[0] if check["layout"] else []
            if wrong:
                raise ap.agentplay_copy.Refused("not even a test copy can read the build's data: " + "; ".join(difference(*stored(old, dll), wrong)))
        return dll, check, lines
    except Unknown as why:
        raise ap.agentplay_copy.Refused(str(why))


def put_in(folder, dll, check):
    """The DLL and the list of methods Unity calls at the start of the game. Breaks hard links, so the build stays as it is."""
    ap.agentplay_copy.swap_code(folder, folder, dll, dict(check, runtimeInitChanged=True))  # always: the list may be from an earlier DLL


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="the player folder (it holds AgentPlay.exe)")
    parser.add_argument("dll", type=Path, nargs="?", help="your new Assembly-CSharp.dll; without it, the one in the folder is checked")
    parser.add_argument("--make", action="store_true", help="put the DLL into the folder, as a test version that fits when it has to be")
    parser.add_argument("--old", type=Path, help="the DLL the folder's data was made with (found by itself for copies of builds of the last days)")
    args = parser.parse_args(argv)
    folder = (args.folder if args.folder.is_absolute() or args.folder.exists() else ap.HOME / args.folder).resolve()
    if not code_of(folder).exists():
        print("CANNOT TELL: %s is no player folder" % folder)
        return 2
    if args.make and not args.dll:
        parser.error("--make needs your new DLL")
    if args.make and re.match(r"\d{8}-\d{6}-", folder.name):
        print("NOT DONE: %s is a shared build. Work in a copy of your own" % folder.name)
        return 2
    new = (args.dll or code_of(folder)).resolve()
    try:
        old = (args.old or original(folder)).resolve()
        check = compare(old, new, code_of(folder).parent)
        lists = stored(old, new) if check["layout"] else [{}, {}]
        wrong, named = sort_layout(*lists, check["layout"])
        lines = difference(*lists, wrong)
        if not lines:
            print("FITS: %s stores the same fields as the data in %s" % (new.name, folder.name))
        elif not args.make:
            print("DOES NOT FIT: a player with this DLL crashes when it loads one of these. Classes with other stored fields than the data in %s:" % folder.name)
            print("\n".join("  " + line for line in lines))
            print("Do this: the same command with --make (a test version that fits)" + ("" if args.dll else ", with your DLL") + ", or a light copy / full build")
        if args.make:
            if lines:
                made = Path(tempfile.mkdtemp()) / new.name
                said = make(old, new, made, code_of(folder).parent)
                left = compare(old, made, code_of(folder).parent)
                lists = stored(old, made) if left["layout"] else [{}, {}]
                wrong, named = sort_layout(*lists, left["layout"])
                if wrong:
                    print("CANNOT BE MADE TO FIT: %s. This needs a full build" % "; ".join(difference(*lists, wrong)))
                    return 3
                put_in(folder, made, left)
                mark(folder, digest(made), testOnly=said)
                shutil.rmtree(made.parent, ignore_errors=True)
                print("PUT IN as a TEST VERSION that fits the old data. Not real in it, for that you need a full build:")
                print("\n".join("  " + line for line in said))
            else:
                put_in(folder, new, check)
                mark(folder, digest(new))
                print("PUT IN: %s" % folder)
        for line in notes(check, named):
            print("  note: " + line)
        return 3 if lines and not args.make else 0
    except Unknown as why:
        print("CANNOT TELL: %s" % why)
        return 2
    except PermissionError as error:
        print("NOT DONE: %s is in use. Stop your player that runs from it" % error.filename)
        return 2


CRASHED = re.compile(r"The file '([^']*)' is corrupted|(different serialization layout)|(Crash!!!)")


def crash_line(run_folder):
    """One line about a player that is gone, from its log; None when it did not crash."""
    try:
        log = (run_folder / "player.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    found = CRASHED.search(log)
    if not found:
        return None
    if found[3] and "ExecuteV2ReadStream" not in log[found.start():]:  # Unity reading the stored fields of a script
        return "the player crashed; its log: %s" % (run_folder / "player.log")
    return "the player crashed: its DLL does not fit its data%s (agentplay_fit.py says which classes)" % (", noticed in " + os.path.basename(found[1] or "") if found[1] else "")


if __name__ == "__main__":
    import agentplay  # sets `ap` in the module it imports, which is not this one
    sys.exit(agentplay.agentplay_fit.main())
