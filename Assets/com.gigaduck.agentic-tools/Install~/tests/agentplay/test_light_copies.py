"""Offline tests of agentplay's light copies and limits (no Unity process, no game; the parts marked .NET use the compiler of an installed
Unity editor and are skipped without one).

  python Install~/tests/agentplay/test_light_copies.py            everything
  python Install~/tests/agentplay/test_light_copies.py Code       only one class: Code, Rules, Copies, Choice, Room
"""
import argparse
import contextlib
import gzip
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent.parent / "files" / "tools" / "agentplay"
sys.dont_write_bytecode = True


def installed_unity():
    root = Path(r"C:\Program Files\Unity\Hub\Editor")
    found = [p for p in root.glob("*/Editor/Unity.exe") if (p.parent / "Data" / "DotNetSdk" / "dotnet.exe").exists()] if root.is_dir() else []
    return max(found, key=lambda p: p.parts[-3]) if found else None


UNITY = installed_unity()
needs_dotnet = unittest.skipIf(UNITY is None, "no Unity editor with a .NET SDK on this PC")


def load_tool(root):
    """A throwaway project with this package's tools/agentplay; returns the loaded agentplay module."""
    (root / "ProjectSettings").mkdir(parents=True)
    (root / "Packages").mkdir()
    (root / "Assets").mkdir()
    (root / "Packages" / "manifest.json").write_text('{"dependencies": {}}')
    (root / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: %s\n" % (UNITY.parts[-3] if UNITY else "6000.0.0f1"))
    shutil.copytree(TOOL, root / "tools" / "agentplay", ignore=shutil.ignore_patterns("__pycache__"))
    for name in [m for m in list(sys.modules) if m.startswith("agentplay")]:
        del sys.modules[name]
    sys.path.insert(0, str(root / "tools" / "agentplay"))
    spec = importlib.util.spec_from_file_location("agentplay_main", root / "tools" / "agentplay" / "agentplay.py")
    ap = importlib.util.module_from_spec(spec)
    sys.modules["agentplay_main"] = ap
    spec.loader.exec_module(ap)
    return ap


class Project(unittest.TestCase):
    """One throwaway project per test class."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="agentplay-copies-"))
        cls.ap = load_tool(cls.tmp / "Proj")
        cls.copy, cls.room, cls.root = cls.ap.agentplay_copy, cls.ap.agentplay_room, cls.ap.ROOT
        cls.ap.git_state = lambda: {}
        os.environ["AGENTPLAY_AGENT"] = "test:me"

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("AGENTPLAY_AGENT", None)
        sys.path[:] = [p for p in sys.path if "agentplay-copies-" not in p]
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def put(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def drop(self, name):
        (self.root / name).unlink()


# ------------------------------------------------------------------ DllCheck: what a swapped DLL may change

ENGINE = """
namespace UnityEngine {
  using System;
  public class Object { } public class Component : Object { } public class Behaviour : Component { } public class MonoBehaviour : Behaviour { } public class ScriptableObject : Object { }
  public class SerializeField : Attribute { } public class SerializeReference : Attribute { } public class ExecuteAlways : Attribute { }
  public class DefaultExecutionOrder : Attribute { public DefaultExecutionOrder(int order) { } }
  public enum RuntimeInitializeLoadType { AfterSceneLoad, BeforeSceneLoad } public class RuntimeInitializeOnLoadMethodAttribute : Attribute { public RuntimeInitializeOnLoadMethodAttribute() { } public RuntimeInitializeOnLoadMethodAttribute(RuntimeInitializeLoadType t) { } }
  public struct Vector3 { public float x, y, z; public Vector3(float a, float b, float c) { x = a; y = b; z = c; } }
  public interface ISerializationCallbackReceiver { void OnBeforeSerialize(); void OnAfterDeserialize(); } public static class Debug { public static void Log(object o) { } }
}
namespace UnityEngine.Serialization { public class FormerlySerializedAsAttribute : System.Attribute { public FormerlySerializedAsAttribute(string old) { } } }
namespace Unity.Burst { public class BurstCompileAttribute : System.Attribute { } }
namespace Unity.Jobs { public interface IJob { void Execute(); } }
"""

GAME = """
using System; using System.Collections.Generic; using UnityEngine; using Unity.Burst; using Unity.Jobs;
[Serializable] public class Wave { public int count = 3; public float pause; private int seen; }
public class Plain { public int a; }
public enum Mood { Calm, Angry }
public class Door : MonoBehaviour
{
    [SerializeField] private float speed = 1f; public Wave wave; public List<Wave> waves = new List<Wave>(); public Mood mood; public Vector3 at = new Vector3(1, 2, 3);
    [SerializeField] private int fromStatic = Numbers.Start;
    public Action Opened; public Dictionary<string, int> table = new Dictionary<string, int>(); public Plain plain; [NonSerialized] public int hidden = 5; private float inside = 2f; public static int All = 4;
    public Door() { inside = 7f; }
    private void Update() { inside += speed * 2f; Debug.Log("open"); }
    private void OnValidate() { speed = Limit(speed); }
    private float Limit(float v) { return v < 0 ? 0 : v; }
}
public static class Numbers { public static readonly int Start = 10; public static int Next(int i) => i + 1; }
public class Settings : ScriptableObject { public float volume = 0.5f; }
[ExecuteAlways] public class Preview : MonoBehaviour { private void OnEnable() { Debug.Log("on"); } private void Update() { Debug.Log("tick"); } }
[DefaultExecutionOrder(5)] public class First : MonoBehaviour { }
public struct Weights { public float a; public float b; }
public interface IRule { float Rate(float x); }
public struct Slow : IRule { public float Rate(float x) => x * 0.5f; }
[BurstCompile] public struct Move : IJob { public Weights weights; public float[] data; public void Execute() { data[0] = Curve.Of(weights.a) + Table.Values[0]; } }
[BurstCompile] public struct Rated<T> : IJob where T : struct, IRule { public T rule; public float r; public void Execute() { r = rule.Rate(r); } }
public static class UseRated { public static void Go() { var j = new Rated<Slow>(); j.Execute(); } }
public static class Curve { public static float Of(float x) => Twice(x) + 1f; static float Twice(float x) => x * 2f; public static float Free(float x) => x; }
public static class Table { public static readonly float[] Values = { 1f, 2f, 3f, 4f, 5f }; }
public static class Boot { [RuntimeInitializeOnLoadMethod] private static void Go() { Debug.Log("boot"); } }
public class Saved : MonoBehaviour, ISerializationCallbackReceiver { public int[] keys; void ISerializationCallbackReceiver.OnBeforeSerialize() { keys = new int[1]; } void ISerializationCallbackReceiver.OnAfterDeserialize() { } }
"""

# what changes, the text that is replaced, its replacement, and which findings DllCheck must report (nothing else may appear)
CASES = [
    ("nothing", "", "", []),
    ("a method body", "speed * 2f", "speed * 3f", []),
    ("a new private method and field", "private float inside = 2f;", "private float inside = 2f; private int more = 9; private int Twice() { return more * 2; }", []),
    ("the default of a private field", "inside = 2f", "inside = 3f", []),
    ("the constructor's own body", "inside = 7f", "inside = 8f", []),
    ("a public field of a class that is never stored", "public class Plain { public int a; }", "public class Plain { public int a; public int b; }", []),
    ("a public field Unity never stores", "public Action Opened;", "public Action Opened; public Func<int, bool> Allowed; public Dictionary<int, int> other;", []),
    ("[NonSerialized] public field", "public int hidden = 5;", "public int hidden = 6;", []),
    ("a static value", "public static int All = 4;", "public static int All = 5;", []),
    ("a new plain class", "public static class Numbers", "public class Helper { public int Do() => 1; } public static class Numbers", []),
    ("Update of an [ExecuteAlways] script", 'Debug.Log("tick")', 'Debug.Log("tock")', []),
    ("a method beside Burst code", "Free(float x) => x;", "Free(float x) => x * 9f;", []),
    ("a new script type", "public static class Numbers", "public class Window : MonoBehaviour { public int size; } public static class Numbers", ["added"]),
    ("a new stored field", "private float speed = 1f;", "private float speed = 1f; [SerializeField] private int steps;", ["layout"]),
    ("a stored field's type", "public float volume = 0.5f;", "public double volume = 0.5f;", ["layout"]),
    ("the order of stored fields", "public int count = 3; public float pause;", "public float pause; public int count = 3;", ["layout"]),
    ("a field of a stored class", "public float pause;", "public float pause; public int extra;", ["layout"]),
    ("a class that becomes storable", "public class Plain { public int a; }", "[Serializable] public class Plain { public int a; }", ["layout"]),
    ("a field that asks for its old data", "public float volume = 0.5f;", '[UnityEngine.Serialization.FormerlySerializedAs("pace")] public float volume = 0.5f;', ["layout"]),
    ("the size of a stored enum", "public enum Mood {", "public enum Mood : byte {", ["layout"]),
    ("the base class of a script", "public class Settings : ScriptableObject", "public class Between : ScriptableObject { } public class Settings : Between", ["layout", "added"]),
    ("the default of a stored field", "private float speed = 1f;", "private float speed = 2f;", ["defaults"]),
    ("the default of a field in a stored class", "public int count = 3;", "public int count = 4;", ["defaults"]),
    ("the default of a stored structure", "new Vector3(1, 2, 3)", "new Vector3(1, 2, 4)", ["defaults"]),
    ("a default taken from a static value", "Start = 10", "Start = 11", ["defaults"]),
    ("the default of a ScriptableObject's field", "volume = 0.5f", "volume = 0.6f", ["defaults"]),
    ("a removed script type", "public class Settings : ScriptableObject { public float volume = 0.5f; }", "", ["removed"]),
    ("a renamed storable class", "*Wave", "Surge", ["removed", "layout"]),
    ("OnValidate", "speed = Limit(speed);", "speed = Limit(speed) + 1;", ["editorHooks"]),
    ("a method OnValidate uses", "return v < 0 ? 0 : v;", "return v < 1 ? 1 : v;", ["editorHooks"]),
    ("a serialization callback", "keys = new int[1];", "keys = new int[2];", ["editorHooks"]),
    ("OnEnable of an [ExecuteAlways] script", 'Debug.Log("on")', 'Debug.Log("off")', ["editorHooks"]),
    ("a Burst job's body", "Curve.Of(weights.a)", "Curve.Of(weights.b)", ["burst"]),
    ("a method a Burst job uses, two steps away", "x * 2f; public static float Free", "x * 4f; public static float Free", ["burst"]),
    ("a structure a Burst job uses", "public struct Weights { public float a; public float b; }", "public struct Weights { public float b; public float a; }", ["burst"]),
    ("a table a Burst job reads", "{ 1f, 2f, 3f, 4f, 5f }", "{ 9f, 2f, 3f, 4f, 5f }", ["burst"]),
    ("the type a generic Burst job is made with", "x * 0.5f", "x * 0.25f", ["burst"]),
    ("a new Burst job", "public struct Weights", "[BurstCompile] public struct Turn : IJob { public void Execute() { } } public struct Weights", ["burst"]),
    ("a changed execution order", "DefaultExecutionOrder(5)", "DefaultExecutionOrder(6)", ["order"]),
    ("a new script with an order", "public static class Numbers", "[DefaultExecutionOrder(1)] public class Last : MonoBehaviour { } public static class Numbers", ["order", "added"]),
    ("a new script that inherits an order", "public static class Numbers", "public class Child : First { } public static class Numbers", ["order", "added"]),
    ("a method the build's engine does not hold", 'Debug.Log("open")', 'Debug.Draw("open")', ["missing"]),
    ("a type the build's engine does not hold", 'Debug.Log("open")', "new Extra()", ["missing"]),
    ("a library the build does not hold", 'Debug.Log("open")', "new Other.Thing()", ["missing"]),
]


def framework(ap):
    """The .NET libraries the tests compile against."""
    data = ap.dotnet_exe().parent / "packs"
    return list(data.glob("NETStandard.Library.Ref/*/ref/*/netstandard.dll"))[:1] or sorted(data.glob("Microsoft.NETCore.App.Ref/*/ref/net*/*.dll"))


@needs_dotnet
class Code(Project):
    """DllCheck on real assemblies (.NET)."""

    def compile(self, text, out, *references):
        source = out.with_suffix(".cs")
        source.write_text(text, encoding="utf-8")
        proc = subprocess.run([str(c) for c in [self.ap.dotnet_exe(), "exec", self.ap.csc_dll(), "/nologo", "/noconfig", "/nostdlib", "/target:library", "/shared:agentplay-tests", "/nowarn:0169,0414,0649",
                              "/langversion:9.0", "/deterministic", "/out:" + str(out), *("/r:" + str(r) for r in [*framework(self.ap), *references]), source]], capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout[-1500:])
        return out

    def test_every_rule(self):
        work = self.tmp / "dlls"
        (work / "build").mkdir(parents=True)
        (work / "editor").mkdir()
        for library in framework(self.ap):
            shutil.copy2(library, work / "build")  # a build brings the .NET libraries along
        engine = self.compile(ENGINE, work / "build" / "UnityEngine.dll")
        newer = self.compile(ENGINE.replace("public static void Log(object o) { }", "public static void Log(object o) { } public static void Draw(object o) { }").replace("public class Object { }", "public class Object { } public class Extra { }"), work / "editor" / "UnityEngine.dll")
        other = self.compile("namespace Other { public class Thing { } }", work / "editor" / "Other.dll")
        old = self.compile(GAME, work / "Game.dll", engine)
        check = self.ap.dllcheck_tool()
        keys = ("layout", "defaults", "added", "removed", "editorHooks", "burst", "order", "missing")

        def one(case):
            n, (what, before, after, expected) = case
            everywhere = before.startswith("*")
            before = before.lstrip("*")
            if before and not everywhere and GAME.count(before) != 1:
                return "%s: the test's text occurs %d times" % (what, GAME.count(before))
            folder = work / ("case%d" % n)
            folder.mkdir()
            try:
                new = self.compile(GAME.replace(before, after) if before else GAME, folder / "Game.dll", newer, other)
            except AssertionError as error:
                return "%s: the test's code does not compile: %s" % (what, str(error)[-300:])
            proc = subprocess.run([str(self.ap.dotnet_exe()), str(check), str(old), str(new), str(work / "build")], capture_output=True, text=True, timeout=120)
            if proc.returncode:
                return "%s: %s" % (what, proc.stderr[-600:])
            answer = json.loads(proc.stdout)
            found = [k for k in keys if answer[k]]
            return None if sorted(found) == sorted(expected) else "%s: expected %s, found %s" % (what, expected, {k: answer[k][:3] for k in found})

        with ThreadPoolExecutor(4) as pool:
            wrong = [w for w in pool.map(one, enumerate(CASES)) if w]
        self.assertEqual(wrong, [], "\n".join(wrong))

    def test_start_methods_and_same(self):
        work = self.tmp / "same"
        work.mkdir()
        engine = self.compile(ENGINE, work / "UnityEngine.dll")
        old = self.compile(GAME, work / "A.dll", engine)
        new = self.compile(GAME.replace("public static class Table", "public static class Late { public class In { [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)] static void Hey() { } } } public static class Table"), work / "B.dll", engine)
        run = lambda *a: subprocess.run([str(self.ap.dotnet_exe()), str(self.ap.dllcheck_tool()), *map(str, a)], capture_output=True, text=True, timeout=120)
        answer = json.loads(run(old, new).stdout)
        self.assertTrue(answer["runtimeInitChanged"])
        self.assertIn({"nameSpace": "", "className": "Late/In", "methodName": "Hey", "loadTypes": 1}, answer["runtimeInit"])
        self.assertIn({"nameSpace": "", "className": "Boot", "methodName": "Go", "loadTypes": 0}, answer["runtimeInit"])
        self.assertEqual(run("same", old, old).returncode, 0)
        differs = run("same", old, new)
        self.assertEqual(differs.returncode, 1)
        self.assertTrue(differs.stdout.startswith("DIFFERENT"))


@needs_dotnet
class Fit(Code):
    """agentplay_fit.py: a DLL of one's own in a copy of a build whose data was written with older code."""
    test_every_rule = test_start_methods_and_same = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.home = cls.ap.HOME
        cls.engine = cls.compile(cls(), ENGINE, cls.tmp / "UnityEngine.dll")
        cls.build = cls.home / "20260101-000000-aaaaaaaaaaaa"
        managed = cls.build / "AgentPlay_Data" / "Managed"
        managed.mkdir(parents=True)
        for name in ("globalgamemanagers", "resources.assets"):
            (cls.build / "AgentPlay_Data" / name).write_text("data of " + name)
        (cls.build / "AgentPlay_Data" / "RuntimeInitializeOnLoads.json").write_text('{"root":[{"assemblyName":"Other","nameSpace":"","className":"X","methodName":"Y","loadTypes":0,"isUnityClass":true}]}')
        (cls.build / cls.ap.EXE).write_text("exe")
        (cls.build / "build-info.json").write_text("{}")
        shutil.copy(cls.engine, managed)
        cls.dll(cls(), "old", GAME, managed)

    def runTest(self):
        pass

    def dll(self, name, text, folder=None):
        folder = folder or self.tmp / ("dll-" + name)
        folder.mkdir(exist_ok=True)
        return self.compile(text, folder / "Assembly-CSharp.dll", self.engine)

    def private(self, name):
        self.ap.link_tree(self.build, self.home / name)
        return self.home / name

    def fit(self, *args):
        proc = subprocess.run([sys.executable, "-B", str(self.root / "tools" / "agentplay" / "agentplay_fit.py"), *map(str, args)], capture_output=True, text=True, timeout=120)
        return proc.returncode, proc.stdout + proc.stderr

    def test_a_dll_with_other_stored_fields(self):
        changes = [(what, before, after) for what, before, after, found in CASES if "layout" in found]
        self.assertGreater(len(changes), 8)
        impossible = ("the size of a stored enum", "the base class of a script")
        self.fit(self.build)  # compiles the tools once
        original = self.ap.agentplay_fit.digest(self.ap.agentplay_fit.code_of(self.build))

        def one(n):
            what, before, after = changes[n]
            text = re.sub(r"\b%s\b" % before[1:], after, GAME) if before.startswith("*") else GAME.replace(before, after)
            new, folder = self.dll("case%d" % n, text), self.private("_private_%d" % n)
            return what, folder, new, self.fit(folder, new), self.fit(folder, new, "--make"), self.fit(folder)
        with ThreadPoolExecutor(4) as pool:
            for what, folder, new, (asked, said), (made, answer), (now, after) in pool.map(one, range(len(changes))):
                with self.subTest(what):
                    if what == "a field that asks for its old data":
                        self.assertEqual((asked, made, now), (0, 0, 0), "the data itself is the same: " + said + answer)
                        continue
                    self.assertEqual(asked, 3, said)
                    self.assertIn("DOES NOT FIT", said)
                    if what in impossible:
                        self.assertEqual(made, 3, answer)
                        self.assertIn("CANNOT BE MADE TO FIT", answer)
                        self.assertEqual(self.ap.agentplay_fit.digest(self.ap.agentplay_fit.code_of(folder)), original, "nothing was put in")
                        continue
                    self.assertEqual((made, now), (0, 0), answer + after)
                    self.assertIn("TEST VERSION", answer)
                    fit = self.ap.agentplay_fit
                    old, mine = fit.stored(fit.code_of(self.build), fit.code_of(folder))
                    for name, fields in old.items():
                        self.assertEqual(fit.bytes_of(fields), fit.bytes_of(mine.get(name, fields)), name)
                    self.assertIsNone(fit.problem(folder))
        self.assertEqual(self.ap.agentplay_fit.digest(self.ap.agentplay_fit.code_of(self.build)), original, "the build itself never changes")

    def test_start_refuses_what_would_crash(self):
        fit, folder = self.ap.agentplay_fit, self.private("_private_start")
        self.assertIsNone(fit.problem(folder))
        steps = self.dll("steps", GAME.replace("private float speed = 1f;", "private float speed = 1f; [SerializeField] private int steps;").replace('Debug.Log("boot");', 'Debug.Log("boot2");'))
        self.ap.replace_file(fit.code_of(folder), steps.read_bytes())  # by hand, as agents do it
        for how in ({"folder_of_build": str(folder)}, {}):
            said = io.StringIO()
            with mock.patch.object(self.ap, "latest_build", lambda: folder), self.assertRaises(SystemExit), contextlib.redirect_stderr(said):
                self.ap.start_player("me-1", **how)
            self.assertIn("Door (new: steps)", said.getvalue())
            self.assertIn("--make", said.getvalue())
        self.assertFalse((self.ap.RUNS / "me-1").exists(), "no player was started")
        self.assertEqual(self.fit(folder, steps, "--make")[0], 0)
        self.assertIsNone(fit.problem(folder))
        starts = json.loads((folder / "AgentPlay_Data" / "RuntimeInitializeOnLoads.json").read_text())["root"]
        self.assertEqual([e["className"] for e in starts], ["X", "Boot"], "the methods Unity calls at the start belong to the new DLL")
        self.assertEqual(self.fit(self.build, steps, "--make")[0], 2, "never into a shared build")

    def test_a_copy_outlives_its_build(self):
        fit, folder = self.ap.agentplay_fit, self.private("_private_old")
        fit.remember(self.build)
        hidden = self.home / "gone"
        os.rename(self.build, hidden)
        try:
            self.assertEqual(fit.digest(fit.original(folder)), fit.digest(fit.code_of(hidden)), "its first code was kept")
        finally:
            os.rename(hidden, self.build)
        lonely = self.home / "_private_lonely"
        shutil.copytree(self.build, lonely)
        (lonely / "AgentPlay_Data" / "resources.assets").write_text("other data")
        os.utime(lonely / "AgentPlay_Data" / "resources.assets", (1e9, 1e9))
        os.utime(lonely / "AgentPlay_Data" / "globalgamemanagers", (1e9, 1e9))
        code, said = self.fit(lonely)
        self.assertEqual(code, 2, said)
        self.assertIn("CANNOT TELL", said)
        self.assertIsNone(fit.problem(lonely), "unknown is no reason to refuse")

    def test_a_crash_is_one_line(self):
        fit, run = self.ap.agentplay_fit, self.tmp / "run"
        run.mkdir()
        self.assertIsNone(fit.crash_line(run))
        for log, word in (("all fine\n", None), ("The file 'C:/x/AgentPlay_Data/level10' is corrupted! Remove it\n[Position out of bounds!]\nCrash!!!\n", "does not fit its data, noticed in level10"),
                          ("Could not allocate memory\nCrash!!!\n0x1 (UnityEngine) ExecuteV2ReadStream (byte*)\n", "does not fit its data"), ("Crash!!!\n0x1 (UnityPlayer) UnityMain\n", "the player crashed; its log")):
            (run / "player.log").write_text(log)
            line = fit.crash_line(run)
            self.assertIn(word, line) if word else self.assertIsNone(line)

    def test_agents_own_scripts_still_find_what_they_use(self):
        self.put("Assets/Scripts/A.cs", "class A {}")
        self.put("Assets/Editor/B.cs", "class B {}")
        self.assertEqual(self.ap.player_sources(), ["Assets/Scripts/A.cs"])
        for name in ("compile_patch", "link_tree", "replace_file", "dllcheck_tool", "run_quiet", "dotnet_exe"):
            self.assertTrue(callable(getattr(self.ap, name)))


# ------------------------------------------------------------------ which files may go into a light copy

class Rules(Project):
    def sort(self, before, after):
        """Files before (what the build was made from) and after; returns (scripts, outside) or the reason why not."""
        for name in [p for p in (self.root / "Assets").rglob("*") if p.is_file()]:
            name.unlink()
        for name, text in {**before, **after}.items():
            if text is not None and name not in ("",):
                self.put(name, text)
        for name, text in before.items():
            if name not in after:
                self.put(name, text)
        sources = self.tmp / "sources"
        shutil.rmtree(sources, ignore_errors=True)
        for name, text in before.items():
            (sources / name).parent.mkdir(parents=True, exist_ok=True)
            (sources / name).write_text(text)
        for name, text in after.items():
            if text is None and (self.root / name).exists():
                self.drop(name)
        old = {n: "old:" + t for n, t in before.items()}
        now = {n: ("old:" if before.get(n) == t else "new:") + t for n, t in {**before, **after}.items() if t is not None}
        try:
            return self.copy.sort_changes(self.copy.changed(now, old), old, now, sources)
        except self.copy.Refused as why:
            return str(why)

    def test_what_goes_in(self):
        a = "Assets/Scripts/A.cs"
        self.assertEqual(self.sort({a: "1"}, {a: "2"}), ([a], []))
        self.assertEqual(self.sort({}, {a: "1", a + ".meta": "guid: 0"}), ([a, a + ".meta"], []), "a new script with its .meta")
        self.assertEqual(self.sort({a: "1", a + ".meta": "m"}, {a: None, a + ".meta": None}), ([a, a + ".meta"], []), "a deleted script")
        self.assertEqual(self.sort({}, {"Assets/Old~/B.cs": "1", "Assets/.hidden/C.cs": "1"}), ([], ["Assets/.hidden/C.cs", "Assets/Old~/B.cs"]), "folders Unity does not look into")
        self.assertEqual(self.sort({}, {"Assets/Scripts/Editor/Tool.cs": "class Tool {}"}), ([], ["Assets/Scripts/Editor/Tool.cs"]), "editor code is not in the game")

    def test_what_needs_a_full_build(self):
        a = "Assets/Scripts/A.cs"
        for what, before, after, word in [
            ("a prefab", {}, {"Assets/P.prefab": "x"}, "not a script"), ("a shader", {}, {"Assets/S.shader": "x"}, "not a script"), ("a scene", {"Assets/S.unity": "1"}, {"Assets/S.unity": "2"}, "not a script"),
            ("a package", {}, {"Packages/x/B.cs": "x"}, "packages"), ("a project setting", {}, {"ProjectSettings/X.asset": "x"}, "project settings"),
            ("an assembly definition", {}, {"Assets/Scripts/My.asmdef": "{}"}, "not a script"), ("compiler options", {}, {"Assets/csc.rsp": "-define:X"}, "not a script"),
            ("a script of another assembly", {"Assets/Lib/My.asmdef": "{}", "Assets/Lib/Deep/B.cs": "1"}, {"Assets/Lib/Deep/B.cs": "2"}, "another assembly"),
            ("a plugin script", {"Assets/Plugins/B.cs": "1"}, {"Assets/Plugins/B.cs": "2"}, "firstpass"),
            ("a script's import settings", {a: "1", a + ".meta": "m"}, {a + ".meta": "n"}, "execution order"),
            ("a new script with an execution order", {}, {a: "1", a + ".meta": "MonoImporter:\n  executionOrder: -50\n"}, "execution order"),
            ("editor code that changes imports", {}, {"Assets/Editor/I.cs": "class I : AssetPostprocessor {}"}, "takes part in a build"),
            ("editor code that changes built scenes", {}, {"Assets/Editor/I.cs": "class I : IProcessSceneWithReport {}"}, "takes part in a build"),
            ("OnValidate that only the editor compiles", {a: "#if UNITY_EDITOR\nvoid OnValidate() { x = 1; }\n#endif"}, {a: "#if UNITY_EDITOR\nvoid OnValidate() { x = 2; }\n#endif"}, "only the editor runs"),
        ]:
            answer = self.sort(before, after)
            self.assertIsInstance(answer, str, what)
            self.assertIn(word, answer, what)

    def test_editor_only_lines(self):
        text = "a\n#if UNITY_EDITOR\nb\n#if X\nc\n#endif\n#else\nd\n#endif\n#if !UNITY_EDITOR\ne\n#else\nf\n#endif\n#if UNITY_EDITOR || DEBUG\ng\n#elif Y\nh\n#endif"
        self.assertEqual(self.copy.editor_only(text).split(), ["b", "c", "f", "g"])
        self.assertEqual(self.sort({"Assets/A.cs": "#if UNITY_EDITOR\nvoid Gizmo() { }\n#endif"}, {"Assets/A.cs": "#if UNITY_EDITOR\nvoid Gizmo() { x(); }\n#endif"}), (["Assets/A.cs"], []), "drawing helpers do not change a build")


# ------------------------------------------------------------------ the whole way: build, copy, fallback

@needs_dotnet
class Copies(Project):
    """cmd_build with a stand-in for Unity that compiles the game code the same way (.NET)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ap = cls.ap
        cls.full = []
        cls.lib = cls.tmp / "lib"
        cls.lib.mkdir()
        Code.compile(cls("run_nothing"), ENGINE, cls.lib / "UnityEngine.dll")
        ap.CLONE.mkdir()
        cls.copy.builtin_processors = staticmethod(lambda: None)  # the stand-in runs no post-processing, as Unity before 6000.7

        def unity(timeout):
            extras, files = ap.scan_sources()
            shutil.rmtree(ap.CLONE / "Assets", ignore_errors=True)
            shutil.copytree(ap.ROOT / "Assets", ap.CLONE / "Assets")
            shutil.rmtree(ap.STAGE, ignore_errors=True)
            managed = ap.STAGE / "AgentPlay_Data" / "Managed"
            managed.mkdir(parents=True)
            shutil.copy2(cls.lib / "UnityEngine.dll", managed)
            (ap.STAGE / ap.EXE).write_text("player")
            (ap.STAGE / "big.dat").write_text("scenes")
            (ap.STAGE / "AgentPlay_Data" / "RuntimeInitializeOnLoads.json").write_text('{"root":[{"assemblyName":"Other","nameSpace":"","className":"O","methodName":"M","loadTypes":0,"isUnityClass":false}]}')
            refs = framework(ap)
            for library in refs:
                shutil.copy2(library, managed)
            compile_dir = ap.STAGE / ap.COMPILE_DIR
            compile_dir.mkdir()
            lines = ["-target:library", "-define:AGENT_PLAY", "-deterministic", "-nologo", "-nowarn:0169,0414,0649", *('-r:"%s"' % r for r in refs), '-r:"Library/Bee/artifacts/1P.dag/UnityEngine.ref.dll"']
            names = cls.copy.game_scripts(files)
            (compile_dir / "Assembly-CSharp.rsp").write_text("\n".join(lines + ['"%s"' % n for n in names]))
            real = [l.replace("Library/Bee/artifacts/1P.dag/UnityEngine.ref.dll", str(cls.lib / "UnityEngine.dll")) for l in lines] + ['-out:"%s"' % (managed / "Assembly-CSharp.dll")] + ['"%s"' % n for n in names]
            (cls.tmp / "unity.rsp").write_text("\n".join(real))
            proc = subprocess.run([str(c) for c in [ap.dotnet_exe(), "exec", ap.csc_dll(), "/nostdlib", "/noconfig", "/shared:agentplay-tests", "@" + str(cls.tmp / "unity.rsp")]], cwd=ap.CLONE, capture_output=True, text=True)
            if proc.returncode:
                return None, "compile", [l for l in proc.stdout.splitlines() if "error CS" in l], None
            cls.full.append(1)
            return ap.stamp_of(extras, files), "OK 1s 1MB", [], files

        ap.build_once, ap.save_compile_command = unity, lambda stage: None
        cls.names = iter("20200101-0000%02d" % i for i in range(60))
        clock = ap.time.strftime

        class Clock:  # a name per build even within one second
            def __getattr__(self, key):
                return (lambda f, *a: next(cls.names) if f == "%Y%m%d-%H%M%S" else clock(f, *a)) if key == "strftime" else getattr(time, key)
        ap.time = Clock()

    def run_nothing(self):
        pass

    def build(self, *mine, by="me", **more):
        args = argparse.Namespace(**dict(dict(pin=None, mine=list(mine) or None, force=False, full=False, by=by, timeout=60, retries=0, retry_wait=0), **more))
        self.ap.PIN_OVERRIDES.clear()
        before, out = len(self.full), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                self.ap.cmd_build(args)
            except SystemExit as stop:
                print("EXIT %s" % stop.code)
        self.assertFalse(self.ap.BUILD_LOCK.exists(), "the lock is always given back")
        return len(self.full) - before, out.getvalue()

    def code_of(self, folder):
        return (folder / "AgentPlay_Data" / "Managed" / "Assembly-CSharp.dll").read_bytes()

    def newest(self):
        return self.copy.all_copies()[0]

    def test_the_whole_way(self):
        ap, copy = self.ap, self.copy
        a, b, c = "Assets/Scripts/A.cs", "Assets/Scripts/B.cs", "Assets/Scripts/C.cs"
        self.put(a, 'using UnityEngine; public class A : MonoBehaviour { [SerializeField] int n = 1; void Update() { Debug.Log("a-old"); } }')
        self.put(b, 'using UnityEngine; public class B : MonoBehaviour { public void Do() { Debug.Log("b-old"); } }')
        self.put("Assets/Art/x.mat", "1")
        self.assertEqual(self.build()[0], 1, "the first build is a full one")
        base = ap.latest_build()
        before = {p.relative_to(base): p.read_bytes() for p in base.rglob("*") if p.is_file()}

        # one agent's script: a copy with exactly that change, the shared build and the lock untouched
        self.put(a, (self.root / a).read_text().replace("a-old", "a-new"))
        self.put(b, (self.root / b).read_text().replace("b-old", "b-half-done"))
        built, text = self.build(a, by="anna")
        self.assertEqual(built, 0, text)
        self.assertIn("LIGHT COPY", text)
        self.assertIn("B.cs", text, "it names what is not in it")
        self.assertEqual(ap.latest_build(), base, "nobody else gets it")
        path, info = self.newest()
        code = self.code_of(path)
        self.assertIn("a-new".encode("utf-16-le"), code)
        self.assertIn("b-old".encode("utf-16-le"), code, "another agent's unfinished work is not in it")
        self.assertNotIn("b-half-done".encode("utf-16-le"), code)
        self.assertEqual({k: v for k, v in before.items()}, {p.relative_to(base): p.read_bytes() for p in base.rglob("*") if p.is_file() and p.relative_to(base) in before}, "the shared build is never written to")
        self.assertTrue(os.path.samefile(path / "big.dat", base / "big.dat"), "it costs no disk space")

        # `start` finds it by name, by session and by files; somebody else gets the shared build
        _, files = ap.scan_sources()
        holds = lambda n: ap.share_problem(base, ap.scan_sources()[0], files, n) is None
        self.assertEqual(copy.choose("anna", [], files, base, holds)[0], path)
        self.assertEqual(copy.choose("whoever", [a], files, base, holds)[0], path)
        os.environ["AGENTPLAY_AGENT"] = "test:other"
        self.assertEqual(copy.choose("bert", [], files, base, holds)[0], base)
        os.environ["AGENTPLAY_AGENT"] = "test:me"

        # a second change of the same agent: the first, not named again, is still in it
        self.put(c, "using UnityEngine; public static class C { [RuntimeInitializeOnLoadMethod] static void Go() { Debug.Log(\"c-new\"); } }")
        built, text = self.build(c, by="anna")
        self.assertEqual(built, 0, text)
        self.assertIn("because you named them before: A.cs", text)
        path, info = self.newest()
        self.assertIn("a-new".encode("utf-16-le"), self.code_of(path))
        self.assertIn("c-new".encode("utf-16-le"), self.code_of(path))
        starts = json.loads((path / "AgentPlay_Data" / "RuntimeInitializeOnLoads.json").read_text())["root"]
        self.assertEqual({(e["assemblyName"], e["className"]) for e in starts}, {("Other", "O"), ("Assembly-CSharp", "C")}, "code that runs by itself at the start is listed")
        self.assertNotIn('"C"', (base / "AgentPlay_Data" / "RuntimeInitializeOnLoads.json").read_text())

        # code that needs what another agent has just changed takes exactly that file along
        self.put(b, (self.root / b).read_text().replace("public void Do()", "public void Fresh() { } public void Do()"))
        self.put("Assets/Scripts/D.cs", "using UnityEngine; public class D { void Go(B b) { b.Fresh(); } }")
        built, text = self.build("Assets/Scripts/D.cs", by="dora")
        self.assertEqual(built, 0, text)
        self.assertIn("of other agents that yours need(s) (B.cs)", text)
        self.assertEqual(self.newest()[1]["borrowed"], [b])

        # an error of his own is said at once, without a full build
        self.put("Assets/Scripts/E.cs", "public class E { int x = \"no\"; }")
        built, text = self.build("Assets/Scripts/E.cs", by="emil")
        self.assertEqual(built, 0)
        self.assertIn("EXIT 1", text)
        self.assertRegex(text, r"Assets.Scripts.E\.cs\(1,\d+\): error CS0029")
        note = copy.choose("emil", [], ap.scan_sources()[1], base, lambda n: ap.share_problem(base, ap.scan_sources()[0], ap.scan_sources()[1], n) is None)[2]
        self.assertIn("DOES NOT HOLD YOUR CHANGES in E.cs", note, "never silently the old code")
        self.drop("Assets/Scripts/E.cs")

        # what a copy can't do truthfully: a full build, with the reason
        for change, reason in ((("[SerializeField] int n = 1;", "[SerializeField] int n = 2;"), "the default of a stored field changed: A.n"), (("int n = 2;", "int n = 2; public int m;"), "stored fields changed in A")):
            self.put(a, (self.root / a).read_text().replace(*change))
            built, text = self.build(a, by="anna")
            self.assertEqual(built, 1, text)
            self.assertIn("a full build is needed: " + reason, text)
        base = ap.latest_build()
        self.assertIn("SHARED", self.build(a, by="anna")[1])
        self.put("Assets/Art/x.mat", "22")
        self.assertIn("x.mat is not a script", self.build("Assets/Art/x.mat")[1])

        # --now never waits and never builds: a test copy, which says what is not real in it
        plain = (self.root / a).read_text()
        self.put(a, plain.replace("int m;", "int m; [SerializeField] float fresh = 3f;").replace("a-new", "a-now"))
        self.put("Assets/Art/n.mat", "new")
        latest = ap.latest_build()
        built, text = self.build(a, "Assets/Art/n.mat", by="nora", now=True)
        self.assertEqual(built, 0, text)
        self.assertIn("TEST COPY", text)
        self.assertRegex(text, r"NOT IN IT, the old version is: \S*n\.mat")
        self.assertRegex(text, r"A \| only the code's default: fresh")
        path, info = self.newest()
        self.assertIn("a-now".encode("utf-16-le"), self.code_of(path))
        self.assertIsNone(ap.agentplay_fit.problem(path), "it reads the old data")
        found = copy.choose("nora", [a, "Assets/Art/n.mat"], ap.scan_sources()[1], latest, lambda n: False)
        self.assertEqual(found[0], path)
        self.assertIn("TEST COPY, not real in it", found[2], "start says it too")
        self.assertIn("EXIT 3", self.build("Assets/Art/n.mat", by="nils", now=True)[1], "nothing a copy could hold")
        self.assertEqual(ap.latest_build(), latest)
        self.drop("Assets/Art/n.mat")
        self.put(a, plain.replace("a-new", "a-true"))
        self.assertIn("LIGHT COPY", self.build(a, by="nora", now=True)[1], "a true one whenever that is possible")
        self.put(a, plain)

        # a new script that a changed prefab already uses: that prefab belongs to the change
        self.put("Assets/Scripts/F.cs", "using UnityEngine; public class F : MonoBehaviour { }")
        self.put("Assets/Scripts/F.cs.meta", "guid: 0123456789abcdef0123456789abcdef\n")
        built, text = self.build("Assets/Scripts/F.cs", by="finn")
        self.assertEqual(built, 0, text)
        self.put("Assets/Art/f.prefab", "m_Script: {guid: 0123456789abcdef0123456789abcdef}")
        self.put("Assets/Scripts/F.cs", "using UnityEngine; public class F : MonoBehaviour { void Start() { } }")
        built, text = self.build("Assets/Scripts/F.cs", by="finn")
        self.assertEqual(built, 1)
        self.assertIn("f.prefab already uses the new script F.cs", text)

        # an existing script whose prefab changed too: a copy, but it says what is missing. In binary files the guid is written otherwise
        self.put("Assets/Scripts/F.cs", "using UnityEngine; public class F : MonoBehaviour { void Start() { Debug.Log(1); } }")
        self.put("Assets/Art/g.prefab", "")
        (self.root / "Assets/Art/g.prefab").write_bytes(b"\0binary" + bytes.fromhex("1032547698badcfe1032547698badcfe") + b"\0")
        built, text = self.build("Assets/Scripts/F.cs", by="finn")
        self.assertEqual(built, 0, text)
        self.assertIn("NOT IN IT: g.prefab changed too", text)

        # a file named long ago whose change is in the build: somebody else's later edit of it is not this agent's
        self.put("Assets/Art/x.mat", "somebody else's")
        self.put(a, (self.root / a).read_text().replace("a-new", "a-newer"))
        built, text = self.build(a, by="me")
        self.assertEqual(built, 0, text)

        # a script's .meta that was only written again is no change
        self.put("Assets/Scripts/F.cs", "using UnityEngine; public class F : MonoBehaviour { void Start() { Debug.Log(2); } }")
        self.put("Assets/Scripts/F.cs.meta", (self.root / "Assets/Scripts/F.cs.meta").read_text())
        built, text = self.build("Assets/Scripts/F.cs", by="finn")
        self.assertEqual(built, 0, text)

        # while waiting for somebody else's full build, a base for a copy may appear that was not there before
        self.put(b, (self.root / b).read_text().replace("b-half-done", "b-waited"))
        older = ap.latest_build()
        self.assertEqual(self.build("Assets/Art/x.mat", force=True)[0], 1)
        self.put(b, (self.root / b).read_text().replace("b-waited", "b-third"))
        newer = ap.latest_build()
        lock = ap.acquire_build_lock
        ap.LATEST.write_text(older.name)

        def queue_behind():
            lock()
            ap.LATEST.write_text(newer.name)
        ap.acquire_build_lock = queue_behind
        real_sources = copy.save_sources
        copy.save_sources = lambda build, manifest: (_ for _ in ()).throw(copy.Refused("it is an old one")) if build == older else real_sources(build, manifest)
        built, text = self.build(b, by="ida")
        ap.acquire_build_lock, copy.save_sources = lock, real_sources
        self.assertEqual(built, 0, text)
        self.assertIn("it is an old one", text)
        self.assertIn("LIGHT COPY", text)
        self.put(b, (self.root / b).read_text().replace("b-third", "b-half-done"))

        # editor files alone need nothing; without --mine every saved script goes into the shared build
        self.put("Assets/Editor/Tool.cs", "class Tool { }")
        self.assertIn("NOTHING TO BUILD", self.build("Assets/Editor/Tool.cs", by="gus")[1])
        self.put(b, (self.root / b).read_text().replace("b-half-done", "b-done"))
        old = ap.latest_build()
        built, text = self.build()
        self.assertEqual(built, 0, text)
        self.assertIn("PATCHED", text)
        self.assertNotEqual(ap.latest_build(), old)
        self.assertIn("b-done".encode("utf-16-le"), self.code_of(ap.latest_build()))

        # a copy of a patched build works too; a build whose code can't be repeated is no base
        self.put(b, (self.root / b).read_text().replace("b-done", "b-after"))
        self.assertIn("LIGHT COPY", self.build(b, by="hugo")[1])
        shutil.rmtree(ap.latest_build() / ap.COMPILE_DIR / copy.SOURCES)
        (ap.latest_build() / ap.COMPILE_DIR / "selftest.txt").unlink()
        ap.replace_file(ap.latest_build() / "AgentPlay_Data" / "Managed" / "Assembly-CSharp.dll", self.code_of(old))
        self.put(b, (self.root / b).read_text().replace("b-after", "b-last"))
        built, text = self.build(b, by="hugo")
        self.assertEqual(built, 1)
        self.assertRegex(text, "does not keep its sources|can't be reproduced")

        # a compiler that did not run (a full PC) is no verdict on the build: once more without its server, and nothing is remembered
        (ap.latest_build() / ap.COMPILE_DIR / "selftest.txt").unlink(missing_ok=True)
        tool, calls = copy.tool, []

        def failing(all_of_them):
            def run(cmd, *a, **k):
                if "exec" in map(str, cmd) and (all_of_them or any("/shared:" in str(c) for c in cmd)):
                    calls.append(1)
                    return subprocess.CompletedProcess(cmd, 1, "", "no memory")
                return tool(cmd, *a, **k)
            return run
        self.put(b, (self.root / b).read_text().replace("b-last", "b-again"))
        copy.tool = failing(False)
        built, text = self.build(b, by="kim")
        self.assertEqual((built, bool(calls)), (0, True), text)
        self.put(b, (self.root / b).read_text().replace("b-again", "b-never"))
        (ap.latest_build() / ap.COMPILE_DIR / "selftest.txt").unlink()
        copy.tool = failing(True)
        built, text = self.build(b, by="kim")
        copy.tool = tool
        self.assertIn("the compiler did not run", text)
        self.assertEqual(built, 1, "then a full build, as without light copies")
        self.assertFalse(any((p / ap.COMPILE_DIR / "selftest.txt").exists() and "SAME" not in (p / ap.COMPILE_DIR / "selftest.txt").read_text() for p in ap.HOME.glob("2020*")))

        # many at once: every one gets a copy with only the own change
        for n in range(8):
            self.put("Assets/Scripts/P%d.cs" % n, 'public static class P%d { public static string S = "own-%d-end"; }' % (n, n))
        base, results, output = ap.latest_build(), {}, io.StringIO()

        def agent(n):
            info, nothing = copy.make(base, ["Assets/Scripts/P%d.cs" % n], files, "p%d" % n, time.time())
            results[n] = self.code_of(copy.copies_dir() / info["name"])
        files = ap.scan_sources()[1]
        with contextlib.redirect_stdout(output):
            threads = [threading.Thread(target=agent, args=(n,)) for n in range(8)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        for n in range(8):
            self.assertEqual([m for m in range(8) if ("own-%d-end" % m).encode("utf-16-le") in results[n]], [n])


# ------------------------------------------------------------------ choosing and removing copies

class Choice(Project):
    def fake(self, name, by, agent, hours=0.0, base="20200101-000000-x", own=None):
        path = self.copy.copies_dir() / name
        path.mkdir(parents=True)
        (path / self.ap.EXE).write_text("player")
        with gzip.open(path / "base-manifest.json.gz", "wt") as handle:
            json.dump({"Assets/A.cs": "old"}, handle)
        (path / "build-info.json").write_text(json.dumps({"name": name, "by": by, "agent": agent, "base": base, "own": own or {"Assets/A.cs": "new"}, "borrowed": [], "builtAtEpoch": time.time() - hours * 3600}))
        return path

    def setUp(self):
        shutil.rmtree(self.copy.copies_dir(), ignore_errors=True)
        (self.ap.HOME / "20200101-000000-x").mkdir(parents=True, exist_ok=True)

    def test_whose_copy(self):
        latest, never = self.ap.HOME / "20200101-000000-x", lambda names: False
        mine, other = self.fake("copy-1", "claude-door", "test:me"), self.fake("copy-2", "claude-lamp", "test:other")
        files = {"Assets/A.cs": "new"}
        pick = lambda player, names=(): self.copy.choose(player, list(names), files, latest, never)[0]
        self.assertEqual(pick("claude-door"), mine)
        self.assertEqual(pick("claude-door-2"), mine, "a second player of the same session")
        self.assertEqual(pick("anything"), mine, "this session made only one")
        self.assertEqual(pick("claude-lamp"), other, "the name it was made under")
        self.fake("copy-3", "claude-cat", "test:me")
        self.assertEqual(pick("claude-door"), mine)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()) as said:
            pick("anything")
        self.assertIn("say which", said.getvalue())
        self.assertIn(pick("anything", ["Assets/A.cs"]).name, ("copy-1", "copy-3"), "its files say which")
        self.assertIsNone(self.copy.choose("claude-door", [], files, latest, never)[2])
        self.assertIn("build --mine again", self.copy.choose("claude-door", [], {"Assets/A.cs": "newer"}, latest, never)[2])
        os.environ["AGENTPLAY_AGENT"] = "test:third"
        self.assertEqual(pick("claude"), latest, "a name that only begins alike is somebody else's")
        os.environ["AGENTPLAY_AGENT"] = "test:me"

    def test_the_longest_name_that_fits_is_meant(self):
        info = lambda by: (Path(by), {"by": by, "agent": self.copy.agent_id()})
        with mock.patch.object(self.copy, "all_copies", lambda: [info("me"), info("me-boss"), info("other")]), mock.patch.object(self.copy, "named_records", lambda: []):
            self.assertEqual([c[1]["by"] for c in self.copy.my_copies("me-boss-1")], ["me-boss"])
            self.assertEqual([c[1]["by"] for c in self.copy.my_copies("me-2")], ["me"])
            with self.assertRaises(self.copy.Refused):
                self.copy.my_copies("somebody")

    def test_a_newer_shared_build_wins_when_it_holds_the_files(self):
        self.fake("copy-1", "me", "test:me", hours=1)
        latest = self.ap.HOME / "20200101-000000-x"
        (latest / "build-info.json").write_text(json.dumps({"builtAtEpoch": time.time()}))
        choose = lambda holds: self.copy.choose("me", [], {"Assets/A.cs": "new"}, latest, lambda names: holds)[0]
        self.assertEqual(choose(True), latest)
        self.assertEqual(choose(False).name, "copy-1")
        (latest / "build-info.json").unlink()

    def test_unity_gets_no_more_workers_than_a_part_of_the_pc(self):
        with mock.patch.dict(os.environ), mock.patch.object(self.ap.os, "cpu_count", lambda: 24):
            os.environ.pop("AGENTPLAY_BUILD_WORKERS", None)
            for config, env, want in (({}, None, ["-job-worker-count", "8"]), ({"buildWorkers": 5}, None, ["-job-worker-count", "5"]), ({"buildWorkers": 0}, None, []), ({"buildWorkers": 5}, "3", ["-job-worker-count", "3"]), ({}, "0", [])):
                with mock.patch.object(self.ap, "CONFIG", config), mock.patch.dict(os.environ, {"AGENTPLAY_BUILD_WORKERS": env} if env else {}):
                    self.assertEqual(self.ap.worker_limit(), want)
        with mock.patch.object(self.ap.os, "cpu_count", lambda: 8), mock.patch.object(self.ap, "CONFIG", {}):
            self.assertEqual(self.ap.worker_limit(), [], "a small PC: Unity decides")

    def test_removal(self):
        kept = [self.fake("copy-%d" % n, "a", "test:me", hours=n / 10) for n in range(4)]
        old, orphan, busy = self.fake("copy-old", "b", "x", hours=7), self.fake("copy-orphan", "c", "x", hours=2, base="gone"), self.fake("copy-busy", "d", "x", hours=9)
        run = self.ap.RUNS / "player"
        run.mkdir(parents=True, exist_ok=True)
        (run / "build.txt").write_text("copy-busy")
        (run / "pid.txt").write_text("7")
        alive, self.ap.pid_alive = self.ap.pid_alive, lambda pid, program=None: pid == 7
        try:
            self.copy.prune()
        finally:
            self.ap.pid_alive = alive
            shutil.rmtree(run)
        self.assertEqual([p.exists() for p in kept], [True, True, False, False], "the two newest of an agent stay")
        self.assertEqual([old.exists(), orphan.exists(), busy.exists()], [False, False, True], "never one a game runs from")


# ------------------------------------------------------------------ room on the PC

class Room(Project):
    def setUp(self):
        self.saved = {n: getattr(self.room, n) for n in ("game_pids", "graphics", "running")}
        self.games = set()
        self.room.game_pids = lambda: set(self.games)
        self.room.running = lambda: []
        self.room.graphics = lambda: None
        self.ap.CONFIG.clear()

    def tearDown(self):
        for n, f in self.saved.items():
            setattr(self.room, n, f)
        self.ap.CONFIG.clear()

    def test_number_of_games(self):
        self.ap.CONFIG["maxPlayers"] = 3
        self.games = {1, 2}
        self.assertIsNone(self.room.problem(False)[0])
        self.games.add(3)
        self.assertIn("3 games run already", self.room.problem(True)[0])
        with self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()) as said:
            with self.room.for_one_game(False, wait=0.1):
                pass
        self.assertEqual(stop.exception.code, 5)
        self.assertIn("no room for another game", said.getvalue())

    def test_graphics_memory(self):
        card = {"totalMB": 16000, "usedMB": 15900, "games": {}}
        self.room.graphics = lambda: card
        self.games = {1, 2, 3}
        card["games"] = {1: 1000, 2: 1000, 3: 1000}
        self.assertIsNone(self.room.problem(False)[0], "what the desktop holds is no reason to stop all work")
        card["games"] = {1: 2300, 2: 2300, 3: 2000}
        self.assertIn("one more needs 2.5 GB, and all together may use 7.8", self.room.problem(False)[0], "a game of this project may need more than usual")
        self.assertIsNone(self.room.problem(True)[0], "a game without pictures needs none")
        self.ap.CONFIG["gamesGraphicsShare"] = 0.75
        self.assertIsNone(self.room.problem(False)[0])
        self.ap.CONFIG["gamesGraphicsShare"] = 0.01
        self.games, card["games"] = set(), {}
        self.assertIsNone(self.room.problem(False)[0], "one game may always run")

    def test_fifteen_at_the_same_moment_do_not_take_the_same_place(self):
        self.ap.CONFIG["maxPlayers"] = 30
        self.games = {1}
        self.room.graphics = lambda: {"totalMB": 16000, "usedMB": 9000, "games": {1: 200}}  # what a new game takes does not show yet
        inside, most, lock, until = [0], [0], threading.Lock(), time.time() + 30
        real = self.room.booking
        self.room.booking = lambda pid: self.room.folder() / ("start-%d.json" % threading.get_ident())
        self.ap.pid_alive, alive = (lambda pid, program=None: True), self.ap.pid_alive

        def start():
            with self.room.for_one_game(False, wait=60):
                with lock:
                    inside[0] += 1
                    most[0] = max(most[0], inside[0])
                while most[0] < 6 and time.time() < until:  # on a busy PC they come one after the other
                    time.sleep(0.02)
                time.sleep(0.3)  # time for a seventh to come in, if anything lets it
                with lock:
                    inside[0] -= 1
        try:
            threads = [threading.Thread(target=start) for _ in range(15)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        finally:
            self.room.booking, self.ap.pid_alive = real, alive
        self.assertEqual(list(self.room.folder().glob("start-*.json")), [], "every place is given back")
        self.assertEqual(most[0], 6, "7800 MB are left for games: six of them fit at a time")

    def test_forgotten_games_end(self):
        self.room.running = lambda: [(n, 1) for n in ("used", "idle", "asked", "person", "older-tool") if n not in ended]
        ended, now = [], time.time()
        for name, minutes, limit in (("used", 1, 30), ("idle", 45, 30), ("asked", 45, 30), ("person", 500, 0), ("older-tool", 500, None)):
            run = self.ap.RUNS / name
            (run / "inbox").mkdir(parents=True)
            if limit is not None:
                self.room.track(run, limit)
            for p in (run / "inbox", run / "keeper.json"):
                if p.exists():
                    os.utime(p, (now - minutes * 60,) * 2)
        (self.ap.RUNS / "asked" / "asked.txt").write_text("")  # a long command still runs
        stop, self.ap.stop_one = self.ap.stop_one, ended.append
        try:
            left = self.room.check_idle()
        finally:
            self.ap.stop_one = stop
        self.assertEqual(ended, ["idle"])
        self.assertEqual(left, 3)
        self.assertIn("45 minutes without a command", (self.ap.RUNS / "idle" / "closed.txt").read_text())

    def test_disk(self):
        self.assertIsNone(self.room.disk_problem(0))
        self.assertIn("disk space", self.room.disk_problem(10 ** 7))

    def test_full_card_is_noticed(self):
        run = self.tmp / "run"
        run.mkdir()
        (run / "player.log").write_text("d3d12: failed to create D3D12 device (0x887a0005).")
        self.assertTrue(self.ap.graphics_refused(run, {"graphics": "Direct3D11"}))
        self.assertFalse(self.ap.graphics_refused(run, {"graphics": "Direct3D12"}))
        self.assertFalse(self.ap.graphics_refused(run, {"graphics": "Null"}))

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_windows_answers(self):
        self.assertIn(os.getpid(), self.room.processes())
        self.assertEqual(self.room.processes()[os.getpid()][0], os.getppid())
        with self.room.locked(self.tmp / "x.lock") as one, self.room.locked(self.tmp / "x.lock", wait=False) as two:
            self.assertEqual((one, two), (True, False))
        os.environ.pop("AGENTPLAY_AGENT")
        saved = {n: os.environ.pop(n) for n in list(os.environ) if n in ("CLAUDE_CODE_SESSION_ID", "T3CODE_THREAD_ID", "CODEX_THREAD_ID", "CODEX_SESSION_ID", "CURSOR_TRACE_ID")}
        try:
            self.assertRegex(self.copy.agent_id(), r"^.+:\d+$|^$", "without a session variable: the program the shell belongs to")
        finally:
            os.environ.update(saved, AGENTPLAY_AGENT="test:me")


if __name__ == "__main__":
    unittest.main(verbosity=1)
