"""Bounded multi-process tests. Real CLI, schedule, file locks and manifests. No Unity process or game."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

TOOL = Path(__file__).resolve().parents[2] / "files/tools/agentplay"

# Stand in only for Unity and hardware. One exclusive marker catches overlapping full builds.
WORKER = r'''
import agentplay as ap
import sys, time
root = ap.ROOT
room = ap.agentplay_room
room.game_pids = lambda: set()
room.disk_problem = lambda *a: None

def build(timeout):
    marker = root / "building"
    marker.touch(exist_ok=False)
    try:
        extras, files = ap.scan_sources()
        with (root/"builds.txt").open("a") as f:
            f.write("build\n")
        time.sleep(.45)
        if (root/"fail").exists():
            return None, "expected build failure", [], None
        ap.STAGE.mkdir(parents=True)
        (ap.STAGE/ap.EXE).write_text("stand-in")
        return ap.stamp_of(extras, files), "OK", [], files
    finally:
        marker.unlink()

ap.build_once = build
ap.git_state = lambda: {}
ap.save_compile_command = lambda *a: None
ap.agentplay_fit.remember = lambda *a: None
ap.agentplay_copy.save_sources = lambda *a: None
ap.try_patch = lambda *a: (None, "scene")
if sys.argv[1] == "slot":
    name = sys.argv[2]
    with room.for_one_game(True, None, name):
        with (root/"order").open("a") as log:
            log.write(name+"\n")
        until = time.monotonic()+25
        while not (root/("release-"+name)).exists():
            if time.monotonic()>until: raise TimeoutError(name)
            time.sleep(.05)
else:
    ap.main()
'''


@unittest.skipUnless(os.name == "nt", "Windows CLI, process probes and detached jobs")
class Coordination(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "Builds/AgentPlay"
        self.room = self.home / "_room"
        self.room.mkdir(parents=True)
        for name, value in (("ProjectSettings/ProjectVersion.txt", "test"), ("Assets/test.unity", "saved"),
                            ("Packages/manifest.json", "{}"), ("tools/agentplay/worker.py", WORKER)):
            p = self.root / name
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_text(value)
        shutil.copytree(TOOL, self.root / "tools/agentplay", dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / "tools/agentplay/agentplay.json").write_text('{"maxPlayers":24}')

    def settings(self, **kw):
        path = self.room / "settings.tmp"
        path.write_text(json.dumps(kw))
        # The real writer is AgentPlayPolicy.Save. Use the same byte lock as its FileStream.Lock(0, 1).
        import msvcrt
        with (self.room / "settings.lock").open("a+b") as handle:
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            os.replace(path, self.room / "settings.json")

    def start(self, *args):
        p = subprocess.Popen([sys.executable, "-B", "tools/agentplay/worker.py", *args], cwd=self.root,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        def cleanup():
            if p.poll() is None:
                p.kill()
            p.communicate(timeout=5)
        self.addCleanup(cleanup)
        return p

    def finish(self, proc, expected=0):
        out = proc.communicate(timeout=15)[0]
        self.assertEqual(proc.returncode, expected, out)
        return out

    def cmd(self, *args, expected=0):
        return self.finish(self.start(*args), expected)

    def until(self, predicate, seconds=10):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                if predicate():
                    return
            except (FileNotFoundError, PermissionError):
                pass
            time.sleep(.05)
        self.fail("deadline waiting for " + str(predicate))

    def queue(self):
        return [r["name"] for r in json.loads((self.room / "players.json").read_text())["queue"]]

    def release(self, name):
        (self.root / ("release-" + name)).touch()

    def order(self):
        return (self.root / "order").read_text().splitlines()

    def build(self, name):
        return self.start("build", "--by", name, "--mine", "Assets/test.unity")

    def plan(self, name, minutes="1"):
        return self.cmd("plan", "--by", name, "--minutes", minutes)

    def gathering(self):
        self.until(lambda: '"Gathering"' in (self.home / "schedule.json").read_text())

    def test_batch_coalescing_recheck_and_reuse(self):
        self.plan("next")
        self.plan("far", "15")
        lead = self.build("lead")
        self.gathering()
        state = self.cmd("coordination")
        self.assertIn("until", state)
        self.assertIn("for next", state)
        followers = [self.build("peer%d" % i) for i in range(6)]
        self.until(lambda: len(json.loads((self.home/"schedule.json").read_text())["queue"]) == 6)
        (self.root / "Assets/test.unity").write_text("finished together")
        followers.append(self.build("next"))
        self.assertIn("BUILT", self.finish(lead))
        for p in followers:
            self.assertIn("SHARED", self.finish(p))
        self.plan("soon")
        self.assertIn("SHARED", self.finish(self.build("again")))
        self.assertEqual((self.root / "builds.txt").read_text(), "build\n")
        self.assertIn("Latest:", self.cmd("coordination"))
        self.assertFalse((self.home / "build.lock").exists())

    def test_failed_batch_is_not_rebuilt_per_waiter(self):
        (self.root/"fail").touch()
        self.plan("near")
        lead = self.build("lead")
        self.gathering()
        joined = self.build("joined")
        self.until(lambda: '"joined"' in (self.home/"schedule.json").read_text())
        self.cmd("plan", "--by", "near", "--cancel")
        self.assertIn("expected build failure", self.finish(lead, 1))
        self.assertIn("shared build failed", self.finish(joined, 1))
        self.assertEqual((self.root/"builds.txt").read_text(), "build\n")
        (self.root/"fail").unlink()
        self.assertIn("BUILT", self.finish(self.build("retry")))

    def test_lone_far_update_and_cancel(self):
        self.assertIn("BUILT", self.finish(self.build("solo")))
        self.plan("far", "20")
        (self.root / "Assets/test.unity").write_text("far")
        self.assertIn("BUILT", self.finish(self.build("now")))
        for change in ("move", "cancel", "disable"):
            (self.root / "Assets/test.unity").write_text(change)
            self.plan("near")
            p = self.build(change)
            self.gathering()
            if change == "move":
                self.plan("near", "20")
            elif change == "cancel":
                self.cmd("plan", "--by", "near", "--cancel")
            else:
                self.settings(batching=False)
            self.assertIn("BUILT", self.finish(p))

    def test_dead_builder_stale_plan_and_deadline(self):
        self.settings(batchSeconds=4)
        self.plan("late", ".05")
        p = self.build("abandoned")
        self.gathering()
        p.kill()
        p.wait(timeout=5)
        q = self.build("survivor")
        self.assertIn("BUILT", self.finish(q))
        self.assertNotIn("Plan: late", self.cmd("coordination"))
        self.assertFalse((self.home / "build.lock").exists())

    def test_fifo_limit_changes_crash_and_timeout(self):
        self.settings(maxPlayers=1, playerWaitSeconds=22)
        first = self.start("slot", "one")
        self.until(lambda: self.order() == ["one"])
        # No player place is left, but a full build must still run.
        self.assertIn("BUILT", self.finish(self.build("independent")))
        queued = []
        for i in range(5):
            queued.append(self.start("slot", str(i)))
            self.until(lambda: len(self.queue()) == i + 1)
        queued[1].kill()
        queued[1].wait(timeout=5)
        self.settings(maxPlayers=2, playerWaitSeconds=22)
        self.until(lambda: self.order() == ["one", "0"])
        self.release("one")
        self.finish(first)
        self.until(lambda: self.order() == ["one", "0", "2"])
        self.assertIn("#1", self.finish_after_release(queued[0], "0"))
        self.until(lambda: self.order() == ["one", "0", "2", "3"])
        self.settings(maxPlayers=1, playerWaitSeconds=1)
        self.assertIn("limit 1s", self.finish(queued[4], 5))
        for i in (2, 3):
            self.finish_after_release(queued[i], str(i))
        self.assertEqual(self.queue(), [])
        self.assertEqual(list(self.room.glob("start-*.json")), [])

    def finish_after_release(self, proc, name):
        self.release(name)
        return self.finish(proc)

    def test_readiness_deadline_and_live_window(self):
        self.settings(batchSeconds=5)
        self.plan("revising", ".07")
        lead = self.build("bounded")
        self.gathering()
        self.settings(batchSeconds=300)
        self.plan("revising", "2")  # later than the original cutoff, so no longer eligible
        self.assertIn("BUILT", self.finish(lead))
        (self.root/"Assets/test.unity").write_text("updated")
        lead = self.build("shorten")
        self.gathering()
        self.settings(batchSeconds=1)
        self.assertIn("BUILT", self.finish(lead))

    def test_cancel_background_queue(self):
        self.settings(maxPlayers=1)
        first = self.start("slot", "taken")
        self.until(lambda: self.order() == ["taken"])
        self.cmd("--bg", "waiting", "start", "cancel-me", "--headless")
        self.until(lambda: self.queue() == ["cancel-me"])
        self.cmd("cancel", "waiting")
        self.assertIn("cancelled waiting job", self.cmd("wait", "waiting", "--max", "9", expected=5))
        self.assertEqual(self.queue(), [])
        self.finish_after_release(first, "taken")

    def test_linked_checkout_reads_main_preferences(self):
        admin = self.root / "main/.git/worktrees/linked"
        admin.mkdir(parents=True)
        (admin/"commondir").write_text("../..")
        (self.root/".git").write_text("gitdir: " + str(admin))
        self.room = self.root/"main/Builds/AgentPlay/_room"
        self.room.mkdir(parents=True)
        self.settings(maxPlayers=2, preapprove=True, allowEditor=False)
        state = self.cmd("coordination")
        for part in ("PREAPPROVED", "DISABLED", "players: 2"):
            self.assertIn(part, state)

    def test_claim_policy_and_jobs(self):
        self.assertIn("ASK", self.cmd("coordination"))
        self.assertIn("players: 24, wait 90s", self.cmd("coordination"))
        requests = [self.start("editor", "claim", "--by", str(i)) for i in range(8)]
        for p in requests:
            p.communicate(timeout=10)
        self.assertEqual(sorted(p.returncode for p in requests), [0] + [4]*7)
        owner = str(next(i for i, p in enumerate(requests) if p.returncode == 0))
        self.settings(allowEditor=False, preapprove=True)
        self.cmd("editor", "claim", "--by", owner, expected=4)
        self.cmd("editor", "release", "--by", owner)
        self.assertIn("DISABLED", self.cmd("editor", "status"))
        self.cmd("--bg", "policy", "coordination")
        self.assertIn("PREAPPROVED", self.cmd("wait", "policy", "--max", "8"))


if __name__ == "__main__":
    unittest.main()
