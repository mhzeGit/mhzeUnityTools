"""Offline tests of agentplay's recording, learning and dashboard modules (no Unity needed).

A fake game answers the harness's file protocol (inbox/outbox) from a thread: a short cutscene per stage, stages that
need "use the hinted item, then walk to the hinted marker", a last stage with no hints (trial and error), a lamp that
does nothing and a trap that kills. The tests learn it to mastery, play it as a recorded playtest, check the report, the
video (ffmpeg if present, else the AVI writer) and the HTTP API.

  python Install~/tests/agentplay/test_agentplay.py      (Python 3.9+; Pillow and ffmpeg optional, more is tested with them)
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent.parent / "files" / "tools" / "agentplay"

try:
    from PIL import Image
except ImportError:
    Image = None


# ------------------------------------------------------------------ the fake game

class FakeGame:
    STAGES = 3
    INTRO = 0.3

    def __init__(self):
        self.deaths, self.stage, self.sub, self.held, self.finished, self.lamps = 0, 0, 0, None, False, 0
        self.t_stage = time.time()
        self.lock = threading.Lock()

    def running(self):
        if self.finished:
            return []
        if time.time() - self.t_stage < self.INTRO:
            return ["Intro%d" % self.stage]
        return ["Beat%d%s" % (self.stage, "ab"[self.sub])]

    def status(self):
        return {"scene": "Fake", "stage": self.stage, "running": self.running(), "deaths": self.deaths, "held": self.held,
                "finished": self.finished, "chapter": "Fake", "checkpoint": "c%d" % self.stage}

    def jump(self, n):
        self.stage, self.sub, self.held, self.t_stage = n, 0, None, time.time()

    def advance(self):
        if self.stage + 1 >= self.STAGES:
            self.finished = True
            self.stage += 1
        else:
            self.jump(self.stage + 1)

    def observe(self):
        objs = [{"name": "Trap", "path": "Room/Trap", "dist": 1.0, "usable": True, "inView": True},
                {"name": "Lamp", "path": "Room/Lamp", "dist": 2.0, "usable": True, "inView": True},
                {"name": "Item%d" % self.stage, "path": "Room/Item%d" % self.stage, "dist": 5.0, "usable": True}]
        beats, run = [], self.running()
        if run and run[0].startswith("Beat"):
            if self.stage == self.STAGES - 1:
                beats = [{"name": run[0], "type": "MysteryBeat", "fields": {}}]  # no hints: trial and error
            elif self.sub == 0:
                beats = [{"name": run[0], "type": "UseItemBeat", "fields": {"item": {"obj": "Item%d" % self.stage, "pos": [1, 0, 1], "active": True}}}]
            else:
                beats = [{"name": run[0], "type": "WaitForPlayerNearBeat", "fields": {"zone": {"obj": "Marker%d" % self.stage, "pos": [5, 0, 5], "active": True}}}]
        return {"status": self.status(), "objects": objs, "beats": beats, "texts": ["Stage %d" % self.stage], "crosshair": None}

    def interact(self, target):
        target = target.split("/")[-1]  # the harness finds an object by name or by the end of its path
        if target == "Trap":
            self.deaths += 1
            self.jump(self.stage)
            return {}
        if target == "Item%d" % self.stage and self.running() == ["Beat%da" % self.stage]:
            if self.stage == self.STAGES - 1:
                self.advance()
            else:
                self.sub = 1
            return {"targeted": True}
        if target == "Lamp":
            self.lamps += 1
            return {"targeted": True}
        if target.startswith("Item"):
            return {"targeted": True}
        raise KeyError("interact: no active object named '%s'" % target)

    def walk(self, pos):
        if self.sub == 1 and self.running() == ["Beat%db" % self.stage] and pos == [5, 0, 5]:
            self.advance()
        return {"reached": True}


def evaluate(cond, st, start, game):
    if isinstance(cond, list):
        return all(evaluate(c, st, start, game) for c in cond)
    ok = True
    for key, arg in cond.items():
        if key == "all":
            ok &= all(evaluate(c, st, start, game) for c in arg)
        elif key == "any":
            ok &= any(evaluate(c, st, start, game) for c in arg)
        elif key == "not":
            ok &= not evaluate(arg, st, start, game)
        elif key == "field":
            v = st.get(arg)
            if "eq" in cond:
                ok &= v == cond["eq"]
            if "gt" in cond:
                ok &= v is not None and v > cond["gt"]
            if "contains" in cond:
                ok &= v is not None and cond["contains"] in v
            if "changed" in cond:
                ok &= (v != start.get(arg)) == cond["changed"]
        elif key == "usable":
            ok &= True
        elif key in ("eq", "gt", "contains", "changed", "within"):
            pass
        else:
            raise KeyError("unknown condition key '%s'" % key)
    return ok


def fake_player(folder, game, stop):
    """Answers commands like the Unity harness: inbox/*.json -> outbox/<id>.json."""
    inbox, outbox = folder / "inbox", folder / "outbox"
    inbox.mkdir(parents=True, exist_ok=True)
    outbox.mkdir(parents=True, exist_ok=True)
    rec = {"id": None, "t0": 0, "keys": 0}
    while not stop.is_set():
        for path in sorted(inbox.glob("*.json")):
            try:
                cmd = json.loads(path.read_text(encoding="utf-8"))
                path.unlink()
            except (OSError, ValueError):
                continue
            r = {"id": cmd.get("id"), "ok": True}
            try:
                r.update(handle(cmd, game, folder, rec))
            except KeyError as e:
                r.update(ok=False, error=str(e).strip("'\""))
            tmp = outbox / (cmd["id"] + ".tmp")
            tmp.write_text(json.dumps(r), encoding="utf-8")
            os.replace(tmp, outbox / (cmd["id"] + ".json"))
        time.sleep(0.01)


def handle(cmd, game, folder, rec):
    op = cmd.get("op")
    with game.lock:
        if op == "status":
            return game.status()
        if op == "stage":
            game.jump(int(cmd["n"]))
            game.finished = False
            return game.status()
        if op == "observe":
            return game.observe()
        if op == "interact":
            return game.interact(cmd["target"])
        if op == "walk":
            return game.walk(cmd["pos"])
        if op in ("look", "wait", "key"):
            pass
        if op == "errors":  # a warning always, an error that grows with every lamp switched on
            return {"issues": ["WARN x3 @walk: fake noise"] + (["ERR x%d @interact: the lamp sparks" % game.lamps] if game.lamps else [])}
        if op == "perf":
            return {"fps": 60, "worstMs": 20, "p95Ms": 17, "frames": 100}
    if op == "wait":
        time.sleep(min(float(cmd.get("s", 1)), 0.2))
        return {}
    if op == "until":
        with game.lock:
            start = game.status()
        until = time.time() + min(float(cmd.get("timeout", 10)), 2.0)
        while True:
            with game.lock:
                st = game.status()
                met = evaluate(cmd["cond"], st, start, game)
            if met or time.time() >= until:
                break
            time.sleep(0.02)
        if not met and not cmd.get("soft"):
            raise KeyError("condition not met within %s s" % cmd.get("timeout"))
        return {"met": met, "status": st}
    if op == "record":
        return record(cmd, folder, rec, game)
    return {}


def record(cmd, folder, rec, game):
    action = cmd.get("action")
    if action == "start":
        rec.update(id=cmd["id"], t0=time.time(), frames=0)
        out = folder / "recordings" / rec["id"]
        (out / "keyframes").mkdir(parents=True, exist_ok=True)
        (out / "frames").mkdir(exist_ok=True)
        (out / "events.jsonl").write_text(json.dumps({"t": 0, "kind": "label", "text": cmd.get("label", "")}) + "\n", encoding="utf-8")
        snap(out, rec, game)
        return {"recording": True, "id": rec["id"], "sink": "jpeg"}
    out = folder / "recordings" / (rec["id"] or "none")
    if action == "mark":
        with open(out / "events.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(time.time() - rec["t0"], 3), "kind": cmd.get("kind", "mark"), "text": cmd.get("text")}) + "\n")
        snap(out, rec, game)
        return {}
    if action == "status":
        return {"recording": rec["id"] is not None, "elapsed": round(time.time() - rec["t0"], 3) if rec["id"] else None}
    if action == "stop":
        snap(out, rec, game)
        meta = {"id": rec["id"], "sink": "jpeg", "fps": 10, "width": 64, "height": 48, "duration": round(time.time() - rec["t0"], 3),
                "frames": rec["frames"], "captured": rec["frames"], "dropped": 0, "started": time.strftime("%Y-%m-%d %H:%M:%S")}
        (out / "recording.json").write_text(json.dumps(meta), encoding="utf-8")
        rec["id"] = None
        return meta
    return {}


def snap(out, rec, game):
    if Image is None:
        return
    t = time.time() - rec["t0"]
    color = (40 + 60 * (game.stage % 4), 90, 160)
    img = Image.new("RGB", (64, 48), color)
    img.save(out / "keyframes" / ("k_%07d.jpg" % int(t * 1000)), quality=80)
    img.save(out / "frames" / ("f_%06d.jpg" % rec["frames"]), quality=80)
    with open(out / "frames.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"i": rec["frames"], "t": round(t, 3)}) + "\n")
    rec["frames"] += 1


# ------------------------------------------------------------------ the tool in a temp project

def load_tool(root):
    """A throwaway project with this package's tools/agentplay; returns the loaded agentplay module."""
    (root / "ProjectSettings").mkdir(parents=True)
    (root / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: 6000.0.0f1\n")
    shutil.copytree(TOOL, root / "tools" / "agentplay", ignore=shutil.ignore_patterns("__pycache__"))
    for name in [m for m in list(sys.modules) if m.startswith("agentplay")]:
        del sys.modules[name]
    sys.path.insert(0, str(root / "tools" / "agentplay"))
    spec = importlib.util.spec_from_file_location("agentplay_main", root / "tools" / "agentplay" / "agentplay.py")
    ap = importlib.util.module_from_spec(spec)
    sys.modules["agentplay_main"] = ap
    spec.loader.exec_module(ap)
    import argparse
    sub = argparse.ArgumentParser().add_subparsers(dest="command")
    ap.load_modules(sub)
    ap.EXE = "python"  # the fake player is this process
    return ap


SEGMENTS = [{"id": "fake/s%d" % k, "label": "%02d Fake - s%d" % (k, k), "order": k, "setup": [{"op": "stage", "n": k}],
             "at": {"field": "stage", "eq": k}, "goal": {"any": [{"field": "stage", "gt": k}, {"field": "finished", "eq": True}]},
             "budget": 20} for k in range(FakeGame.STAGES)]


class AgentPlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="agentplay-test-"))
        cls.ap = load_tool(cls.tmp / "Proj")
        cls.ap.learn.set_segment_provider(lambda: SEGMENTS)
        cls.game = FakeGame()
        cls.stop = threading.Event()
        folder = cls.ap.run_dir("bot")
        folder.mkdir(parents=True)
        (folder / "pid.txt").write_text(str(os.getpid()))
        cls.thread = threading.Thread(target=fake_player, args=(folder, cls.game, cls.stop), daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.stop.set()
        cls.thread.join(2)
        sys.path[:] = [p for p in sys.path if "agentplay-test-" not in p]
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # --------------------------------------------------------- pure functions
    def test_01_conditions_state_and_gate(self):
        learn = self.ap.learn
        self.assertEqual(learn.state_key({"stage": 2, "running": ["b", "a"], "scene": "S"}), "scene=S|stage=2|running=a+b")
        gate = learn.gate_for({"stage": 1, "running": ["A", "B", "C"]}, ["A"])
        self.assertEqual(gate, {"all": [{"field": "running", "contains": "B"}, {"field": "running", "contains": "C"}]})
        self.assertEqual(learn.gate_for({"stage": 4}, []), {"all": [{"field": "stage", "eq": 4}]})

    def test_02_candidates_prefer_hints_and_learned_values(self):
        learn = self.ap.learn
        obs = {"objects": [{"name": "Trap", "dist": 1, "usable": True}, {"name": "Kettle", "dist": 6, "usable": True, "path": "K/Kettle"}],
               "beats": [{"name": "B", "type": "UseBeat", "fields": {"target": {"obj": "Kettle", "pos": [1, 0, 2]}}}]}
        acts = learn.candidates(obs, rng=__import__("random").Random(0))
        self.assertEqual(acts[0].key, "interact:Kettle")
        passive = learn.candidates({"objects": [], "beats": [], "playerFrozen": True})
        self.assertEqual(passive[0].key, "wait")
        q = {"interact:Kettle": {"n": 3, "value": -1.0}}
        self.assertNotEqual(learn.candidates(obs, q)[0].key, "interact:Kettle")

    def test_03_routes_stats_mastery_and_ucb(self):
        learn = self.ap.learn
        rec = learn.KB.blank("x/y")
        self.assertEqual(learn.mastery_of(rec), "unknown")
        a = learn.add_route(rec, [{"op": "wait", "s": 1}], "test", "me")
        self.assertEqual(learn.add_route(rec, [{"op": "wait", "s": 1}], "dup", "me"), a)
        b = learn.add_route(rec, [{"op": "key", "key": "E"}], "test", "me")
        self.assertEqual(learn.pick_route(rec, __import__("random").Random(0))["runs"], 0)
        win = {"outcome": "win", "time": 5.0, "at": "t", "by": "me", "id": "e", "steps": []}
        fail = {"outcome": "fail", "time": 9.0, "at": "t", "by": "me", "id": "e", "failKind": "blocked", "failStep": 0, "failDetail": "x",
                "steps": [{"kind": "blocked"}]}
        learn.apply_episode(rec, a, fail)
        self.assertEqual(learn.mastery_of(rec), "learning")
        for _ in range(3):
            learn.apply_episode(rec, a, win)
        self.assertEqual(learn.mastery_of(rec), "mastered")
        self.assertEqual(rec["stats"]["firstWinAfter"], 1)
        learn.apply_episode(rec, a, fail)
        self.assertEqual(learn.mastery_of(rec), "stale")
        for _ in range(4):
            learn.apply_episode(rec, b, fail)
        self.assertTrue(next(r for r in rec["routes"] if r["id"] == b)["retired"])
        self.assertEqual(learn.add_route(rec, [{"op": "key", "key": "E"}], "repair:x", "me"), b)
        self.assertTrue(next(r for r in rec["routes"] if r["id"] == b)["retired"], "the learner does not bring a loser back")
        self.assertEqual(learn.add_route(rec, [{"op": "key", "key": "E"}], "agent", "me"), b)
        self.assertFalse(next(r for r in rec["routes"] if r["id"] == b)["retired"], "an agent adding it again does")
        next(r for r in rec["routes"] if r["id"] == b)["retired"] = True
        fast = learn.add_route(rec, [{"op": "key", "key": "F"}], "optimize:x", "me")
        for _ in range(3):
            learn.apply_episode(rec, fast, dict(win, time=2.0))
        learn.apply_episode(rec, a, win)
        learn.apply_episode(rec, a, win)
        learn.apply_episode(rec, a, win)
        self.assertEqual(learn.best_route(rec)["id"], fast, "a faster mastered route wins")
        self.assertGreater(learn.friction(rec), 0)

    def test_04_repairs(self):
        learn = self.ap.learn
        route = {"steps": [{"op": "walk", "pos": [10, 0, 0], "when": {"field": "stage", "eq": 1}}]}
        ep = {"failStep": 0, "failKind": "blocked", "steps": [{"result": {"stoppedAt": [4, 0, 0]}}]}
        obs = {"objects": [{"name": "Door_Hall", "path": "House/Door_Hall", "usable": True, "dist": 1.5}]}
        origins = [o for o, _, _ in learn.repairs(route, ep, obs)]
        self.assertIn("repair:blocked:detour-left", origins)
        self.assertIn("repair:blocked:door", origins)
        door = next(s for o, s, _ in learn.repairs(route, ep, obs) if o == "repair:blocked:door")
        self.assertEqual(door[0]["when"], {"field": "stage", "eq": 1}, "inserted steps keep the gate")
        route2 = {"steps": [{"op": "interact", "target": "Cup"}]}
        origins = [o for o, _, _ in learn.repairs(route2, {"failStep": 0, "failKind": "no-target", "steps": []},
                                                 {"objects": [{"name": "Cup", "usable": False}]})]
        self.assertEqual(origins[0], "repair:no-target:until-usable")
        self.assertEqual(learn.repairs(route2, {"failStep": 0, "failKind": "crash"}, {}), [])

    def test_05_background_job_wait_and_fetch_retry(self):
        """--bg JOB runs a command detached (it outlives the agent's tool call); wait JOB blocks, prints only what is new and
        ends with the job's own exit code. A git package that cannot be downloaded is a retryable build error."""
        import subprocess
        tool = [sys.executable, str(self.tmp / "Proj" / "tools" / "agentplay" / "agentplay.py")]
        jobs = self.tmp / "Proj" / "Builds" / "AgentPlay" / "bg"
        jobs.mkdir(parents=True, exist_ok=True)
        (jobs / "endless.txt").write_text("never ends\n")  # a job file without a process: waiting on it blocks until --max

        def run(*a):
            return subprocess.run(tool + list(a), capture_output=True, text=True, timeout=60)
        r = run("--bg", "slow", "wait", "endless", "--max", "6")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STARTED job slow", r.stdout)
        r = run("wait", "slow", "--max", "1")
        self.assertEqual(r.returncode, 4, r.stdout)
        self.assertIn("RUNNING slow", r.stdout)
        r = run("wait", "slow", "--max", "30")
        self.assertEqual(r.returncode, 4, r.stdout)  # the job's own exit code: its wait on "endless" ran out
        self.assertIn("RUNNING endless", r.stdout)
        self.assertIn("ENDED slow, exit 4", r.stdout)
        r = run("wait", "slow", "--max", "1")
        self.assertNotIn("RUNNING endless", r.stdout)  # what was printed once is not printed again
        self.assertIn("ENDED slow", r.stdout)
        run("--bg", "broken", "wait", "nojob")
        r = run("wait", "broken", "--max", "30")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("ERROR: no job nojob", r.stdout)
        self.assertIn("ENDED broken, exit 1", r.stdout)
        log = self.tmp / "fetch.log"
        log.write_text("  com.gigaduck.agentic-tools: Error when executing git command. fatal: unable to access "
                       "'https://example.invalid/x.git/': schannel: next InitializeSecurityContext failed\n")
        self.assertIn("could not be downloaded", self.ap.compile_errors(log)[0])

    def test_06_prune_keeps_builds_in_use(self):
        """A new build deletes old ones, but never the one a running player loads his next scenes from."""
        ap = self.ap
        names = ["20200101-00000%d-x" % i for i in range(5)]
        for n in names:
            (ap.HOME / n).mkdir(parents=True)
        for player, build in (("prune-live", names[0]), ("prune-dead", names[1])):
            (ap.RUNS / player).mkdir(parents=True)
            (ap.RUNS / player / "build.txt").write_text(build)
            (ap.RUNS / player / "pid.txt").write_text("7" if player == "prune-live" else "8")
        alive, ap.pid_alive = ap.pid_alive, lambda pid, program=None: pid == 7
        try:
            ap.prune(keep=names[4])
        finally:
            ap.pid_alive = alive
        left = [n for n in names if (ap.HOME / n).exists()]
        for n in left:
            shutil.rmtree(ap.HOME / n)
        for player in ("prune-live", "prune-dead"):
            shutil.rmtree(ap.RUNS / player)
        self.assertEqual(left, [names[0], names[3], names[4]])

    def test_07_agents_share_one_build(self):
        """A build serves every agent whose own files are in it; only a change it does not hold makes a new one."""
        import contextlib, io
        tmp = Path(tempfile.mkdtemp(prefix="agentplay-share-"))
        saved = list(sys.path), {k: v for k, v in sys.modules.items() if k.startswith("agentplay")}
        try:
            ap = load_tool(tmp / "Proj")
            root = ap.ROOT
            builds, during = [], []

            def put(name, text):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text)

            def fake_unity(timeout):
                extras, files = ap.scan_sources()
                for change in during:
                    change()
                during.clear()
                shutil.rmtree(ap.STAGE, ignore_errors=True)
                ap.STAGE.mkdir(parents=True)
                (ap.STAGE / ap.EXE).write_text("player")
                builds.append(1)
                return "%s" % ap.stamp_of(extras, files), "OK", [], files

            ap.build_once, ap.save_compile_command = fake_unity, lambda stage: None
            ap.try_patch = lambda *a: (None, "not in this test")
            ap.git_state = lambda: {}
            names = iter("20200101-0000%02d" % i for i in range(60))
            clock = ap.time.strftime

            class Clock:  # a name per build even within one second
                def __getattr__(self, key):
                    return (lambda f, *a: next(names) if f == "%Y%m%d-%H%M%S" else clock(f, *a)) if key == "strftime" else getattr(time, key)
            ap.time = Clock()
            import argparse

            def build(mine=None, **more):
                args = argparse.Namespace(**dict(dict(pin=None, mine=mine, force=False, full=False, by="t", timeout=9, retries=0, retry_wait=0), **more))
                ap.PIN_OVERRIDES.clear()
                before, out = len(builds), io.StringIO()
                with contextlib.redirect_stdout(out):
                    ap.cmd_build(args)
                self.assertFalse(ap.BUILD_LOCK.exists(), "the lock is always given back")
                return len(builds) - before, out.getvalue()

            put("Packages/manifest.json", "{}")
            put("Assets/Mine/a.mat", "1"), put("Assets/Mine/a.mat.meta", "m"), put("Assets/Other/b.mat", "1")
            self.assertEqual(build()[0], 1, "no build yet")
            self.assertIn("UP TO DATE", build()[1])

            put("Assets/Other/b.mat", "22")
            built, text = build(["Assets/Mine"])
            self.assertEqual(built, 0, "another agent's change is no reason to build")
            self.assertIn("SHARED", text)
            self.assertEqual(build(["Assets\\Mine\\a.mat"])[0], 0)
            self.assertEqual(build(["Assets/Mine/a.mat", "Assets/Other/b.mat"])[0], 1, "one of his files is not in it")

            put("Assets/Mine/a.mat", "333")
            self.assertEqual(build(["Assets/Mine/a.mat"])[0], 1, "his own change always makes one")
            put("Assets/Mine/a.mat.meta", "changed")
            self.assertEqual(build(["Assets/Mine/a.mat"])[0], 1, "import settings are his change too")
            (root / "Assets/Mine/a.mat").unlink()
            self.assertEqual(build(["Assets/Mine/a.mat"])[0], 1, "so is a deleted file")
            self.assertEqual(build(["Assets/Mine/a.mat.meta"], force=True)[0], 1, "--force always builds")

            put("ProjectSettings/AssetSources/Links/x.json", "{}")
            self.assertEqual(build(["Assets/Other"])[0], 0, "a note about where art came from is no reason to build")
            put("ProjectSettings/EditorBuildSettings.asset", "a scene more")
            self.assertEqual(build(["Assets/Other"])[0], 1, "a changed scene list needs a build")
            put("Assets/Mine/c.mat", "1")
            self.assertEqual(build(["Assets/Other"], pin=["com.x=abc"])[0], 1, "other package pins need their own build")
            put("Assets/Mine/c.mat", "22")
            self.assertEqual(build(["Assets/Other"])[0], 1, "and are not served to somebody who did not ask for them")
            for wrong in (["Assets/Typo.mat"], ["Docs/x.md"]):
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    build(wrong)

            # No --mine: a build that started after he asked holds what he had saved; an older one may not.
            put("Assets/Mine/d.mat", "1")
            lock = ap.acquire_build_lock

            def queue_behind(started):
                def wait():  # somebody else builds while he waits, and a third agent saves a file during that build
                    lock()
                    during.append(lambda: put("Assets/Other/e.mat", str(time.time_ns())))
                    at = ap.time.time() + started
                    stamp, summary, _, files = fake_unity(9)
                    ap.promote(stamp, ap.make_info(stamp, summary, files, None, at, 1, "other", at), files)
                return wait
            ap.acquire_build_lock = queue_behind(+1)
            built, text = build()
            self.assertEqual(built, 1, "only the other agent's build ran")
            self.assertIn("Assets/Other/e.mat", text, "he is told what came after")
            put("Assets/Mine/d.mat", "22")
            ap.acquire_build_lock = queue_behind(-60)
            self.assertEqual(build()[0], 2, "a build from before he asked is not trusted")

            ap.acquire_build_lock = lock
            with self.assertRaises(SystemExit) as stop, contextlib.redirect_stdout(io.StringIO()):
                put("Assets/Mine/d.mat", "333")
                ap.cmd_info(argparse.Namespace(files=False, mine=["Assets/Mine/d.mat"]))
            self.assertEqual(stop.exception.code, 3)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                ap.cmd_info(argparse.Namespace(files=False, mine=["Assets/Mine/c.mat"]))
            self.assertIn("CURRENT FOR YOUR FILES", out.getvalue())
            with self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()):
                ap.start_player("x", mine=["Assets/Mine/d.mat"])
            self.assertEqual(stop.exception.code, 2, "start refuses a build without his files")
        finally:
            for name in [m for m in list(sys.modules) if m.startswith("agentplay")]:
                del sys.modules[name]
            sys.modules.update(saved[1])
            sys.path[:] = saved[0]
            shutil.rmtree(tmp, ignore_errors=True)

    # --------------------------------------------------------- with the fake player
    def test_10_explore_learns_and_avoids_the_trap(self):
        learn = self.ap.learn
        seg = SEGMENTS[2]  # no hints: trial and error
        res = learn.explore("bot", seg, budget=40, rng=__import__("random").Random(3))
        self.assertEqual(res["outcome"], "win", res)
        self.assertEqual([s["target"] for s in res["steps"]], ["Item2"])
        trap = [u for u in res["q"] if u[1] == "interact:Trap"]
        if trap:  # it tried the trap: it must have learned it kills
            self.assertTrue(all(u[2] < 0 and u[3] for u in trap))
        learn.record_exploration(seg["id"], seg, res, "test")
        q = learn.KB.load(seg["id"])["q"]
        state = next(k for k in q if "Beat2a" in k)
        self.assertEqual(learn.candidates({"objects": [{"name": "Trap", "dist": 1, "usable": True}], "beats": []},
                                          {"interact:Trap": {"n": 1, "value": -1.0}})[0].key == "interact:Trap", False)
        self.assertTrue(state)

    def test_11_learn_to_mastery_then_playtest_with_video(self):
        learn = self.ap.learn
        for seg in SEGMENTS:
            res = learn.learn_segment("bot", seg, attempts=10, streak=3, explore_budget=40, by="test", rng=__import__("random").Random(1))
            self.assertEqual(res["mastery"], "mastered", res)
        rec = learn.KB.load("fake/s0")
        best = learn.best_route(rec)
        self.assertEqual([s["op"] for s in best["steps"]], ["interact", "walk"])
        self.assertIn("when", best["steps"][0])
        self.assertTrue((learn.KB.root / "README.md").exists())
        report = learn.playtest("bot", SEGMENTS, record=Image is not None, by="test")
        self.assertEqual(report["passed"], 3, report)
        self.assertTrue(all(s["chained"] for s in report["segments"][1:]), "segments chain without jumps")
        self.assertEqual(report["quality"]["completion"], 1.0)
        folder = learn.PLAYTESTS / report["id"]
        html = (folder / "report.html").read_text(encoding="utf-8")
        self.assertNotIn("/*__REPORT_JSON__*/null", html)
        if Image is not None:
            meta = self.ap.video.find(report["videoId"])
            self.assertIn(meta["videoKind"], ("mp4", "avi"))
            self.assertTrue((self.ap.video.folder_of(meta) / meta["video"]).stat().st_size > 0)
            self.assertTrue((self.ap.video.folder_of(meta) / "captions.vtt").read_text(encoding="utf-8").startswith("WEBVTT"))
            self.assertTrue(any(c["title"].startswith("00 Fake") for c in meta["chapters"]), meta["chapters"])
            self.assertTrue(report["video"]["keyframes"][0]["url"].startswith("../../videos/"))
            type(self).playtest_video = meta["id"]

    def test_12_draft_to_route(self):
        learn, ap = self.ap.learn, self.ap
        seg = SEGMENTS[0]
        learn.send("bot", {"op": "stage", "n": 0}, 10)
        time.sleep(0.4)
        import argparse
        for cmd in ({"op": "interact", "target": "Lamp"}, {"op": "interact", "target": "Item0"}, {"op": "walk", "pos": [5, 0, 5]}):
            learn.cmd_step(argparse.Namespace(name="bot", json=json.dumps(cmd), why="test", segment=seg["id"]))
        lines = learn.draft_file("bot").read_text(encoding="utf-8").splitlines()
        ep = learn.run_episode("bot", seg, [{"op": "interact", "target": "Lamp"}], final_wait=1)
        self.assertEqual(ep["errors"], ["ERR @interact: the lamp sparks"], "new errors of the run are reported")
        self.assertEqual(len(lines), 3)
        self.assertFalse(json.loads(lines[0])["progressed"])
        learn.learn_from_draft("bot", seg, "test")
        rec = learn.KB.load(seg["id"])
        self.assertTrue(any(r["origin"] == "agent-draft" for r in rec["routes"]))

    def test_12b_a_wait_ends_with_the_segment(self):
        learn, send = self.ap.learn, self.ap.learn.send
        send("bot", {"op": "stage", "n": 0}, 10)

        def story_goes_on():
            with self.game.lock:
                self.game.advance()

        def spy(name, cmd, timeout=60):
            if cmd.get("op") == "until" and "never" in json.dumps(cmd):  # he waits for something that will not come
                threading.Timer(0.3, story_goes_on).start()
            return send(name, cmd, timeout)
        learn.send = spy
        try:
            ep = learn.run_episode("bot", SEGMENTS[0], [{"op": "until", "cond": {"field": "held", "eq": "never"}, "timeout": 30}], setup=False)
        finally:
            learn.send = send
        self.assertEqual(ep["outcome"], "win")
        self.assertIsNone(ep["steps"][0]["kind"], "the wait did not time out")
        self.assertEqual(ep["steps"][0]["cmd"]["cond"], {"field": "held", "eq": "never"}, "the record keeps the route's own step")

    def test_13_until_perfect(self):
        learn = self.ap.learn
        row = {"id": "s", "outcome": "pass", "chained": True, "deaths": 0, "errors": []}
        self.assertEqual(learn.imperfections({"segments": [dict(row, chained=False), row]}), [], "the first may be set up")
        why = learn.imperfections({"segments": [row, dict(row, chained=False), dict(row, deaths=1), dict(row, explored=True)]})
        self.assertEqual(len(why), 3, why)
        perfect, reports = learn.until_perfect("bot", SEGMENTS, runs=2, record=False, label="fake", by="test")
        self.assertIsNotNone(perfect, [r.get("imperfect") for r in reports])
        self.assertTrue(perfect["verdict"].startswith("PERFECT"), perfect["verdict"])
        self.assertEqual(perfect["series"]["run"], len(reports))
        # Hand-off repair: a chained death is first retried from where the segment starts when played alone.
        route = {"steps": [{"op": "walk", "pos": [0.3, 4.5, -8.7]}]}
        fix = learn.handoff_repair({"startPos": [0.0, 4.58, -3.3]}, route, {"failKind": "death", "statusEnd": {"player": "0,4.58,-3.3"}})
        self.assertEqual((fix[1][0]["op"], fix[1][0]["pos"], fix[1][1:]), ("walk", [0.0, 4.58, -3.3], route["steps"]))
        self.assertIsNone(learn.handoff_repair({}, route, {"failKind": "death"}), "nothing known about the start")
        self.assertEqual(learn.parse_pos("1.5,2,-3"), [1.5, 2.0, -3.0])
        untried = {"routes": [{"id": "a", "runs": 0, "wins": 0, "streak": 0, "steps": []},
                              {"id": "b", "runs": 0, "wins": 0, "streak": 0, "steps": [], "prior": 0.5}]}
        self.assertEqual(learn.pick_route(untried, __import__("random").Random(3))["id"], "b", "an untried route with a prior goes first")
        hot = {"routes": [{"id": "w", "runs": 5, "wins": 5, "streak": 5, "steps": []},
                          {"id": "e", "runs": 0, "wins": 0, "streak": 0, "steps": [], "prior": 1.0}]}
        self.assertEqual(learn.pick_route(hot, __import__("random").Random(3))["id"], "e", "a repair the next segment asked for beats a streak")
        solo = {"routes": [{"id": "s", "runs": 12, "wins": 11, "streak": 3, "steps": [], "chain": {"runs": 2, "wins": 0, "fails": 2}},
                           {"id": "c", "runs": 3, "wins": 2, "streak": 0, "steps": [], "chain": {"runs": 2, "wins": 2, "fails": 0}}]}
        self.assertEqual(learn.pick_route(solo, __import__("random").Random(3))["id"], "s", "alone: the solo record counts")
        self.assertEqual(learn.pick_route(solo, __import__("random").Random(3), chained=True)["id"], "c", "chained: chained proof counts")
        # A segment the story already went through (the one before ended past its start) is chained, not jumped back to.
        learn.send("bot", {"op": "stage", "n": 2}, 10)
        report = {"segments": [{"id": "fake/s0", "outcome": "pass", "chained": True}], "findings": []}
        row = learn.play_segment("bot", SEGMENTS[1], False, report, "test")
        self.assertEqual((row["outcome"], row["chained"]), ("pass", True), row)
        self.assertEqual(learn.status("bot")["stage"], 2, "no jump back to the segment's start")

    def test_14_deeptest_tries_everything_and_shares_coverage(self):
        import argparse
        deep = self.ap.deep
        args = argparse.Namespace(scope=None, segment="fake/s0", states="start", radius=12, max=40, combos=3, retest=False,
                                  no_moves=False, no_softlock=False, no_record=True, by="test", exhaustive=False)
        report = deep.deeptest("bot", [SEGMENTS[0]], args)
        got = {"interact " + a["label"].split(" (")[0].split("/")[-1]: a["outcome"] for a in report["actions"] if a["label"].startswith("interact")}
        self.assertEqual(got.get("interact Trap"), "death", got)
        self.assertEqual(got.get("interact Lamp"), "error", got)
        self.assertEqual(got.get("interact Item0"), "story", got)
        item = next(a for a in report["actions"] if a["label"].startswith("interact Room/Item0"))
        self.assertIn("normal path", item["detail"], "a story moving along the learned path needs no softlock check")
        self.assertTrue(any(f["sev"] == "BUG" and "Lamp" in f["text"] for f in report["findings"]), report["findings"])
        self.assertTrue(report["verdict"].startswith("DEEP:"), report["verdict"])
        self.assertTrue((deep.COVERAGE / "fake__s0.json").exists(), "coverage is shared in the knowledge base")
        again = deep.deeptest("bot", [SEGMENTS[0]], args)
        self.assertEqual(again["coverage"]["tried"], 0, "same build: nothing is tested twice")
        self.assertEqual(again["coverage"]["known"], report["coverage"]["tried"])
        # Smart: the effects memory now knows these kinds and this area; a third look at the same section tries nothing
        # new and says why (look-alikes, areas walked); --exhaustive would try them anyway.
        eff = deep.load_effects()
        self.assertTrue(eff["kinds"] and eff["probed"], eff)
        self.assertTrue(deep.ITEM_MOVES.search("Drop") and not deep.ITEM_MOVES.search("Jump") and not deep.ITEM_MOVES.search("Pause"))
        keep, _, skipped = deep.plan([{"key": "move:UseItem", "kind": "move", "label": "UseItem"},
                                      {"key": "move:Pause", "kind": "move", "label": "Pause"}], None, "Fake", [0, 0, 0], set(), False)
        self.assertEqual(([a["key"] for a in keep], len(skipped)), (["move:Pause"], 1), "UseItem needs an item; Pause does not")
        acts = [{"key": "move:Drop", "kind": "move", "label": "Drop"}, {"key": "move:Jump", "kind": "move", "label": "Jump"}]
        keep, _, skipped = deep.plan(acts, None, "Fake", [0, 0, 0], set(), False)
        self.assertEqual([a["key"] for a in keep], ["move:Jump"])
        self.assertIn("needs something in hand", skipped[0][1])
        objs = [{"name": "Handle", "path": "D%d/Handle" % i, "usable": True, "prompt": "to Open", "dist": i} for i in range(5)]
        keep, sib, _ = deep.plan(deep.object_actions(objs, 10), None, "Fake", [50, 0, 50], set(), False)
        self.assertEqual((len(keep), len(sib.get("handle|open", []))), (2, 3), "two look-alikes first, the rest held back")
        # --only: every match and nothing else, once per run (the second section's lamp is the same lamp, same prompt)
        only = argparse.Namespace(**dict(vars(args), only="lamp", moves=False, radius=None, retest=True))
        r3 = deep.deeptest("bot", [SEGMENTS[0], SEGMENTS[1]], only)
        tried = [a["label"] for a in r3["actions"] if a["outcome"] not in ("skipped", "repeat")]
        self.assertEqual(tried, ["interact Room/Lamp"], r3["actions"])
        self.assertTrue(any(a["outcome"] == "repeat" and "in this run" in a.get("detail", "") for a in r3["actions"]))
        self.assertIn("only lamp", r3["scope"])

    def test_20_video_finalize_and_avi(self):
        if Image is None:
            self.skipTest("Pillow missing")
        video = self.ap.video
        src = self.tmp / "rec" / "manual-rec"
        (src / "frames").mkdir(parents=True)
        (src / "keyframes").mkdir()
        times = [0.0, 0.1, 0.2, 0.9, 1.0]
        for i, t in enumerate(times):
            img = Image.new("RGB", (64, 48), (20 * i, 100, 200))
            img.save(src / "frames" / ("f_%06d.jpg" % i))
            img.save(src / "keyframes" / ("k_%07d.jpg" % int(t * 1000)))
        (src / "frames.jsonl").write_text("".join(json.dumps({"i": i, "t": t}) + "\n" for i, t in enumerate(times)))
        (src / "events.jsonl").write_text(json.dumps({"t": 0.1, "kind": "op", "text": "walk pos=[1,2,3]"}) + "\n" +
                                          json.dumps({"t": 0.5, "kind": "result", "text": "walk FAILED: blocked"}) + "\n")
        (src / "recording.json").write_text(json.dumps({"id": "manual-rec", "sink": "jpeg", "fps": 10, "width": 64, "height": 48, "duration": 1.1}))
        meta = video.finalize(src, player="t")
        self.assertIn(meta["videoKind"], ("mp4", "avi"))
        vtt = (video.VIDEOS / meta["id"] / "captions.vtt").read_text(encoding="utf-8")
        self.assertIn("✖ walk FAILED", vtt)
        self.assertIn("▶ walk", vtt)
        avi = self.tmp / "t.avi"
        frames = sorted((video.VIDEOS / meta["id"] / "keyframes").glob("*.jpg"))
        video.write_avi(avi, frames, times, 10, 64, 48)
        data = avi.read_bytes()
        self.assertEqual(data[:4], b"RIFF")
        self.assertEqual(data[8:12], b"AVI ")
        self.assertEqual(int.from_bytes(data[4:8], "little"), len(data) - 8)
        if video.ffmpeg():
            probe = video.run([video.ffmpeg(), "-v", "error", "-i", avi, "-f", "null", "-"], 60)
            self.assertEqual(probe.returncode, 0, probe.stderr)
            mp4 = video.VIDEOS / meta["id"] / "video.mp4"
            probe = video.run([video.ffmpeg(), "-v", "error", "-i", mp4, "-f", "null", "-"], 60)
            self.assertEqual(probe.returncode, 0, probe.stderr)

    def test_21_raw_pipe_like_the_recorder(self):
        """The exact ffmpeg arguments the Unity recorder uses, fed raw RGBA frames, then finalize's remux."""
        video = self.ap.video
        ff = video.ffmpeg()
        if not ff:
            self.skipTest("no ffmpeg")
        out = self.tmp / "pipe" / "pipe-rec"
        out.mkdir(parents=True)
        w, h, fps = 64, 48, 15
        args = [ff, "-hide_banner", "-loglevel", "error", "-nostats", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", "%dx%d" % (w, h),
                "-r", str(fps), "-i", "-", "-c:v", video.encoder(), *(["-preset", "veryfast", "-crf", "26", "-tune", "zerolatency"]
                                                                    if video.encoder() == "libx264" else ["-q:v", "5"]),
                "-pix_fmt", "yuv420p", "-g", str(fps * 2), "-movflags", "+frag_keyframe+empty_moov+default_base_moof", str(out / "video.mp4")]
        import subprocess
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        for i in range(30):
            proc.stdin.write(bytes([i * 8 % 256, 80, 160, 255]) * (w * h))
        proc.stdin.close()
        self.assertEqual(proc.wait(60), 0, proc.stderr.read())
        (out / "events.jsonl").write_text(json.dumps({"t": 0.5, "kind": "mark", "text": "hello"}) + "\n")
        (out / "recording.json").write_text(json.dumps({"id": "pipe-rec", "sink": "ffmpeg", "fps": fps, "width": w, "height": h, "duration": 2.0}))
        meta = video.finalize(out, player="t")
        self.assertEqual(meta["videoKind"], "mp4")
        probe = video.run([ff, "-hide_banner", "-i", video.VIDEOS / meta["id"] / "video.mp4"], 60)
        self.assertNotIn("Subtitle", probe.stderr, "the video is clean: the events stay in captions.vtt beside it")
        self.assertFalse(meta["notes"], meta["notes"])

    def test_30_http_api(self):
        from http.server import ThreadingHTTPServer
        web = self.ap.web
        server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % server.server_address[1]
        try:
            def get(path, headers=None):
                req = urllib.request.Request(base + path, headers=headers or {})
                with urllib.request.urlopen(req, timeout=20) as r:
                    return r.status, r.headers, r.read()
            status, _, body = get("/api/status")
            self.assertEqual(json.loads(body)["tool"], "agentplay")
            segs = json.loads(get("/api/knowledge")[2])["segments"]
            self.assertEqual(len(segs), 3)
            full = json.loads(get("/api/knowledge/fake%2Fs0")[2])
            self.assertTrue(full["routeList"])
            players = json.loads(get("/api/players")[2])["players"]
            self.assertEqual(players[0]["state"], "running")
            req = urllib.request.Request(base + "/api/players/bot/send", data=json.dumps({"op": "status"}).encode(), method="POST")
            with urllib.request.urlopen(req, timeout=20) as r:
                self.assertIn("stage", json.loads(r.read()))
            self.assertIn(b"<html", get("/")[2][:200].lower())
            vid = getattr(type(self), "playtest_video", None)
            if vid:
                meta = json.loads(get("/api/videos/" + vid)[2])
                self.assertTrue(meta["keyframes"][0]["url"].startswith("/media/videos/"))
                if meta["videoUrl"]:
                    status, headers, body = get(meta["videoUrl"], {"Range": "bytes=0-99"})
                    self.assertEqual(status, 206)
                    self.assertEqual(len(body), 100)
                self.assertTrue(json.loads(get("/api/playtests")[2])["playtests"])
            with self.assertRaises(urllib.error.HTTPError) as caught:
                get("/media/videos/../../secret.txt")
            self.assertIn(caught.exception.code, (403, 404))
            with self.assertRaises(urllib.error.HTTPError) as caught:
                get("/api/status", {"Host": "evil.example"})
            self.assertEqual(caught.exception.code, 403)
        finally:
            server.shutdown()

    def test_31_share_link_is_keyed_and_view_only(self):
        """Through a tunnel (another Host, forwarding headers) the key is needed once, then a cookie; POST stays local."""
        from http.server import ThreadingHTTPServer
        import http.client
        web = self.ap.web
        web.SHARE.update(token="s3cret-key", control=False)
        server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        remote = {"Host": "abc.trycloudflare.com", "Cf-Connecting-Ip": "203.0.113.9", "Cf-Visitor": '{"scheme":"https"}'}

        def call(method, path, headers, body=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
            c.request(method, path, body=body, headers=headers)
            r = c.getresponse()
            data = r.read()
            c.close()
            return r.status, r.getheader("Set-Cookie"), r.getheader("Location"), data
        try:
            self.assertEqual(call("GET", "/api/status", remote)[0], 401, "no key, no entry")
            self.assertEqual(call("GET", "/?key=wrong", remote)[0], 401)
            status, cookie, location, _ = call("GET", "/media/x?key=s3cret-key&t=1", remote)
            self.assertEqual(status, 302)
            self.assertEqual(location, "/media/x?t=1", "the key leaves the address bar")
            self.assertIn("HttpOnly", cookie)
            self.assertIn("Secure", cookie)
            keyed = dict(remote, Cookie=cookie.split(";")[0])
            status, _, _, body = call("GET", "/api/status", keyed)
            self.assertEqual((status, json.loads(body)["tool"]), (200, "agentplay"))
            status, _, _, body = call("POST", "/api/players/bot/send", dict(keyed, **{"Content-Type": "application/json"}), b'{"op":"status"}')
            self.assertEqual(status, 403, "a share link is view only")
            self.assertEqual(json.loads(call("GET", "/api/status", keyed)[3])["viewer"], "remote")
            local = {"Host": "127.0.0.1:%d" % port}
            self.assertEqual(json.loads(call("GET", "/api/status", local)[3])["viewer"], "local")
            phone = dict(keyed, **{"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148 Safari/604.1"})
            self.assertIn(b'The phone app of the agentplay dashboard', call("GET", "/", phone)[3], "a phone gets the phone app")
            self.assertNotIn(b'The phone app of the agentplay dashboard', call("GET", "/?desktop=1", phone)[3], "?desktop=1 asks for the desktop page")
            self.assertIn(b'The phone app of the agentplay dashboard', call("GET", "/m", keyed)[3])
            self.assertEqual(call("GET", "/api/status", local)[0], 200, "the local user needs no key")
            web.SHARE["token"] = None
            self.assertEqual(call("GET", "/api/status", remote)[0], 403, "without sharing, remote requests are refused")
        finally:
            web.SHARE.update(token=None, control=False)
            server.shutdown()


if __name__ == "__main__":
    unittest.main(verbosity=2)
