"""What the clean-up removes and what it never removes: claims, private builds, links, two cleaners at once.

No Unity and no game: build folders are made up in a temporary project; a "running player" is a copy of Windows' ping.exe named
AgentPlay.exe, so that the tool asks Windows about a real program.

  timeout 600 python Install~/tests/agentplay/test_cleanup.py
"""
import _winapi
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
from test_light_copies import load_tool  # noqa: E402

HOUR = 3600
OLD, NEW, NEWEST = "20200101-000000-aaa", "20200102-000000-bbb", "20200103-000000-ccc"

# The real command line, with a stand-in for the hardware and for asking a player to quit.
WORKER = r'''
import os, signal, sys
import agentplay as ap
ap.agentplay_room.disk_problem = lambda *a: None
ap.send = lambda name, command, timeout: os.kill(ap.instance_pid(ap.RUNS / name), signal.SIGTERM)
ap.main()
'''


@unittest.skipUnless(os.name == "nt", "Windows programs, junctions and process paths")
class Cleanup(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agentplay-clean-"))
        self.ap = load_tool(self.tmp / "Proj")
        self.clean, self.home = self.ap.agentplay_clean, self.ap.HOME
        self.ap.git_state = lambda: {}
        self.ap.agentplay_room.disk_problem = lambda *a: None
        self.games = []
        self.agent("a")
        for name in (OLD, NEW, NEWEST):
            self.build(name)
        (self.home / "latest.txt").write_text(NEWEST)

    def tearDown(self):
        for game in self.games:
            game.kill()
            game.wait(10)
        os.environ.pop("AGENTPLAY_AGENT", None)
        sys.path[:] = [p for p in sys.path if "agentplay-clean-" not in p]
        for link in self.tmp.rglob("*"):
            if self.clean.is_link(link):
                os.rmdir(link)
        for _ in range(20):
            shutil.rmtree(self.tmp, ignore_errors=True)
            if not self.tmp.exists():
                break
            time.sleep(.1)

    # -------------------------------------------------------------- helpers

    def agent(self, name):
        os.environ["AGENTPLAY_AGENT"] = "test:" + name

    def build(self, name):
        folder = self.home / name
        (folder / "AgentPlay_Data" / "Managed").mkdir(parents=True)
        shutil.copy2(Path(os.environ["SystemRoot"]) / "System32" / "PING.EXE", folder / "AgentPlay.exe")
        (folder / "AgentPlay_Data" / "Managed" / "Assembly-CSharp.dll").write_bytes(b"code of " + name.encode())
        (folder / "AgentPlay_Data" / "level0").write_bytes(b"level" * 1000)
        return folder

    def run_game(self, folder, name=None):
        """A program that runs from the folder; with `name` also the record that `start` writes."""
        game = subprocess.Popen([str(folder / "AgentPlay.exe"), "-n", "120", "127.0.0.1"], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        self.games.append(game)
        if name:
            run = self.ap.RUNS / name
            run.mkdir(parents=True, exist_ok=True)
            (run / "build.txt").write_text(folder.name)
            (run / "pid.txt").write_text(str(game.pid))
        return game

    def start(self, folder, name, agent="a"):
        """What `start` does to the folder, then the game."""
        self.agent(agent)
        self.ap.hold(folder, name)
        return self.run_game(folder, name)

    def stop(self, name, keep=None, everybody=False, agent=None):
        if agent:
            self.agent(agent)
        args = mock.Mock(all=everybody, keep_hours=keep)
        args.name = name
        game = {str(g.pid): g for g in self.games}

        def quit_game(player, command, timeout):
            running = game[(self.ap.RUNS / player / "pid.txt").read_text()]
            running.kill()
            running.wait(10)

        with mock.patch.object(self.ap, "send", quit_game), contextlib.redirect_stdout(io.StringIO()) as said:
            self.ap.cmd_stop(args)
        return said.getvalue()

    def kill(self, game):
        game.kill()
        game.wait(10)
        time.sleep(.3)

    def private(self, name, agent="a", keep=None, by=None):
        self.agent(agent)
        args = mock.Mock(by=by, source=None, keep_hours=keep)
        args.name = name
        with contextlib.redirect_stdout(io.StringIO()):
            self.clean.cmd_private(args)
        return self.home / ("_private_" + name)

    def later(self, hours):
        self.clean.sweep(now=time.time() + hours * HOUR)

    def cli(self, *args, agent="a", expected=0, wait=True):
        worker = self.tmp / "Proj" / "tools" / "agentplay" / "worker.py"
        worker.write_text(WORKER)
        proc = subprocess.Popen([sys.executable, "-B", str(worker), *args], cwd=self.tmp / "Proj", stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, env=dict(os.environ, AGENTPLAY_AGENT="test:" + agent))
        if not wait:
            return proc
        out = proc.communicate(timeout=60)[0]
        self.assertEqual(proc.returncode, expected, out)
        return out

    def listed(self):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.clean.print_list()
        return said.getvalue()

    # -------------------------------------------------------------- one agent's done is not the build's end

    def test_done_while_another_plays_then_crash(self):
        folder = self.private("both")
        first = self.start(folder, "one", "a")
        second = self.start(folder, "two", "b")
        out = self.stop("one", agent="a")
        self.assertIsNotNone(first.poll())
        self.assertTrue(folder.exists(), "B still plays from it\n" + out)
        self.later(100)
        self.assertTrue(folder.exists(), "a game runs from it, however long ago its claim was renewed")
        self.kill(second)  # B crashes: no stop
        self.clean.sweep()
        self.assertTrue(folder.exists(), "a crashed agent's claim holds for some hours")
        self.assertIn("needed by: two", self.listed())
        self.later(3)
        self.assertTrue(folder.exists())
        self.later(5)
        self.assertFalse(folder.exists(), "no sign of life: the claim has run out")

    def test_shared_build_waits_for_the_last_claim(self):
        folder = self.home / OLD
        (self.home / NEW).rename(self.home / "20200104-000000-ddd")  # OLD is no longer one of the two newest
        (self.home / "latest.txt").write_text("20200104-000000-ddd")
        self.start(folder, "one", "a")
        second = self.start(folder, "two", "b")
        self.stop("one", agent="a")
        self.assertTrue(folder.exists())
        self.kill(second)
        self.clean.sweep()
        self.assertTrue(folder.exists(), "B has not said done")
        self.assertRegex(self.listed(), OLD + r": needed by two until \d\d:\d\d")
        self.later(5)
        self.assertFalse(folder.exists())

    def test_last_stop_removes_a_private_build_at_once(self):
        folder = self.private("solo")
        self.start(folder, "solo")
        out = self.stop("solo")
        self.assertFalse(folder.exists(), out)
        self.assertIn("removed _private_solo (its test is done)", out)
        self.assertEqual((self.home / NEWEST / "AgentPlay_Data" / "level0").read_bytes(), b"level" * 1000)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()) as said:
            self.ap.hold(folder, "solo")
        self.assertIn("a private build is removed when its last player stops", said.getvalue())

    def test_two_players_of_one_agent(self):
        folder = self.private("pair")
        self.start(folder, "pair-1")
        self.start(folder, "pair-2")
        self.stop("pair-1")
        self.assertTrue(folder.exists())
        self.stop("pair-2")
        self.assertFalse(folder.exists())

    def test_stop_of_a_game_that_does_not_run_gives_nothing_back(self):
        folder = self.private("again")
        game = self.start(folder, "again")
        self.kill(game)
        self.stop("again")
        self.assertTrue(folder.exists(), "it had crashed, or the script stops before it starts: not a done test")

    def test_stop_all_leaves_others_their_builds(self):
        mine, theirs = self.private("mine", "a"), self.private("theirs", "b")
        self.start(mine, "m", "a")
        self.start(theirs, "t", "b")
        self.agent("a")
        self.stop(None, everybody=True)
        self.assertEqual([mine.exists(), theirs.exists()], [False, True])

    def test_the_real_start_keeps_what_it_starts_from(self):
        hand = self.build("_private_byhand")  # made by hand, and as old as can be
        with mock.patch.object(self.clean, "last_change", lambda folder: 0), mock.patch.object(self.ap.agentplay_room, "ensure_keeper"), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            record = self.ap.start_player("starter", headless=True, folder_of_build=str(hand), timeout=20)
        self.assertEqual(record["build"], hand.name)  # ping.exe ends at once on a player's arguments: that is all right here
        self.assertTrue(hand.exists())
        self.assertEqual(json.loads((hand / "owner.json").read_text())["by"], "starter", "made by hand: now this agent's")
        self.assertIn("needed by: starter", self.listed())

    def test_a_name_prefix_of_another_session_is_not_mine(self):
        theirs = self.private("team-boss", "b")
        self.cli("cleanup", "--by", "team", agent="a")
        self.assertTrue(theirs.exists())
        self.cli("cleanup", "--by", "team", agent="b")
        self.assertFalse(theirs.exists())

    def test_keep(self):
        folder = self.private("kept")
        self.start(folder, "kept")
        self.stop("kept", keep=6)
        self.assertTrue(folder.exists())
        self.later(5)
        self.assertTrue(folder.exists(), "kept longer than a claim lives")
        self.later(7)
        self.assertFalse(folder.exists())
        folder = self.private("kept2", keep=48)
        self.start(folder, "kept2")
        self.stop("kept2")
        self.assertTrue(folder.exists())
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.clean.check_keep(1000)

    def test_cleanup_gives_back_only_its_own(self):
        mine = self.private("x-private", "a", keep=48, by="x")
        theirs = self.private("y-private", "b", by="y")
        shared_copy = self.private("both", "a", by="x")
        self.agent("b")
        self.ap.hold(shared_copy, "y-1")
        out = self.cli("cleanup", "--by", "x", "--dry-run")
        self.assertIn("would remove 1 build folder(s)", out)
        self.assertEqual([mine.exists(), theirs.exists(), shared_copy.exists()], [True, True, True])
        out = self.cli("cleanup", "--by", "x")
        self.assertEqual([mine.exists(), theirs.exists(), shared_copy.exists()], [False, True, True], out)
        self.assertRegex(out, r"_private_both: needed by y-1")
        out = self.cli("cleanup", "--by", "y", agent="b")
        self.assertEqual([theirs.exists(), shared_copy.exists()], [False, False], out)

    def test_cleanup_without_a_name_is_this_session(self):
        mine, theirs = self.private("m", "a"), self.private("t", "b")
        self.cli("cleanup", agent="a")
        self.assertEqual([mine.exists(), theirs.exists()], [False, True])

    def test_a_running_game_stays_through_cleanup(self):
        folder = self.private("live")
        self.start(folder, "live")
        out = self.cli("cleanup", "--by", "live")
        self.assertTrue(folder.exists())
        self.assertIn("Still running, so their builds stay: live", out)

    # -------------------------------------------------------------- folders nobody claimed, and folders in the making

    def test_made_by_hand(self):
        hand = self.build("_private_hand")
        self.clean.sweep()
        self.later(3)
        self.assertTrue(hand.exists(), "new: may still be in the making")
        self.later(5)
        self.assertFalse(hand.exists())

    def test_a_program_started_by_nobody_known(self):
        hand = self.build("_private_unknown")
        game = self.run_game(hand)  # an agent's own script: no record, no claim
        self.later(100)
        self.assertTrue(hand.exists())
        self.assertIn("a game runs from it (agentplay.exe)", self.listed())
        self.kill(game)
        self.later(100)
        self.assertFalse(hand.exists())

    def test_use_renews_a_claim_and_age(self):
        folder = self.private("used")
        game = self.start(folder, "used")
        self.kill(game)
        later = time.time() + 3 * HOUR
        os.utime(self.ap.RUNS / "used" / "pid.txt")
        (self.ap.RUNS / "used" / "inbox").mkdir()
        os.utime(self.ap.RUNS / "used" / "inbox", (later, later))  # the last command it got
        self.later(6)
        self.assertTrue(folder.exists(), "three hours after the last command")
        self.later(8)
        self.assertFalse(folder.exists())

    def test_half_made(self):
        making = self.home / "_making" / "_private_slow-1"
        making.mkdir(parents=True)
        (making / "AgentPlay.exe").write_bytes(b"half")
        self.clean.sweep()
        self.assertTrue(making.exists(), "somebody is copying it")
        self.later(2)
        self.assertFalse(making.exists(), "left over from a killed command")
        with mock.patch.object(self.clean.os, "link", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.private("broken")
        self.assertFalse((self.home / "_private_broken").exists(), "only a whole folder gets the name")
        self.assertEqual(list((self.home / "_making").glob("*")), [])

    def test_lost_claim_file_protects_by_age(self):
        folder = self.private("lost")
        (self.home / "claims.json").write_text("{ half")
        self.clean.sweep()
        self.assertTrue(folder.exists())

    # -------------------------------------------------------------- hard links and junctions

    def test_hard_links_leave_the_shared_build_whole(self):
        shared = self.home / NEWEST
        before = {p.relative_to(shared).as_posix(): p.read_bytes() for p in shared.rglob("*") if p.is_file()}
        folder = self.private("linked")
        self.assertTrue(os.path.samefile(folder / "AgentPlay_Data" / "level0", shared / "AgentPlay_Data" / "level0"))
        dll = folder / "AgentPlay_Data" / "Managed" / "Assembly-CSharp.dll"
        dll.write_bytes(b"my own code")  # written in place, as a plain copy command does
        game = self.run_game(shared)  # the very program file the private build links to is running
        self.agent("a")
        self.cli("cleanup", "--by", "linked")
        self.assertFalse(folder.exists())
        self.assertEqual(list(self.home.glob("_gone-*")), [], "deleting a link of a running program file works")
        self.assertIsNone(game.poll())
        self.assertEqual(before, {p.relative_to(shared).as_posix(): p.read_bytes() for p in shared.rglob("*") if p.is_file()})

    def test_never_through_a_junction(self):
        outside = self.tmp / "precious"
        outside.mkdir()
        (outside / "work.txt").write_text("keep me")
        folder = self.private("j")
        _winapi.CreateJunction(str(outside), str(folder / "AgentPlay_Data" / "Library"))
        whole = self.home / "_private_wholelink"
        _winapi.CreateJunction(str(outside), str(whole))
        inside_link = self.home / "_making" / "_private_dead-1"
        inside_link.mkdir(parents=True)
        _winapi.CreateJunction(str(outside), str(inside_link / "Assets"))
        self.cli("cleanup", "--by", "j")
        self.later(100)
        self.assertFalse(folder.exists())
        self.assertFalse(inside_link.exists())
        self.assertTrue(whole.exists(), "a build folder that is a link is never touched")
        self.assertEqual((outside / "work.txt").read_text(), "keep me")
        self.assertEqual([p.name for p in outside.iterdir()], ["work.txt"])

    # -------------------------------------------------------------- light copies, the queue, two cleaners

    def test_a_light_copy_holds_its_base(self):
        (self.home / NEW).rename(self.home / "20200104-000000-ddd")
        (self.home / "latest.txt").write_text("20200104-000000-ddd")
        copy = self.home / "copies" / "copy-1-me"
        copy.parent.mkdir()
        shutil.copytree(self.home / OLD, copy)
        (copy / "build-info.json").write_text(json.dumps({"name": copy.name, "base": OLD, "by": "me", "agent": "test:a", "own": {},
                                                          "borrowed": [], "builtAtEpoch": time.time()}))
        self.clean.claim(copy, "me")
        self.clean.sweep()
        self.assertTrue((self.home / OLD).exists())
        self.assertIn("copy-1-me was made from it", self.listed())
        self.cli("cleanup", "--by", "me")
        self.assertEqual([copy.exists(), (self.home / OLD).exists()], [False, False])

    def test_who_waits_for_a_build_is_listed_and_the_newest_stays(self):
        board = self.ap.agentplay_schedule
        with board.state(board.board()) as data:
            data["queue"].append(dict(board.ticket("waiting-c"), cutoff=time.time() + 60, shader=False))
        self.agent("a")
        self.ap.hold(self.home / NEWEST, "a")
        self.cli("cleanup", "--by", "a")
        self.later(100)
        self.assertTrue((self.home / NEWEST).exists() and (self.home / NEW).exists())
        self.assertRegex(self.listed(), NEWEST + r": the newest shared build always stays \| needed by: waiting-c \(waiting for a build\)")

    def test_cleaners_at_the_same_moment(self):
        folders = [self.private("p%d" % n, by="many") for n in range(12)]
        kept = self.private("kept", "b")
        procs = [self.cli("cleanup", "--by", "many", wait=False) for _ in range(5)]
        for proc in procs:
            out = proc.communicate(timeout=60)[0]
            self.assertEqual(proc.returncode, 0, out)
        self.assertEqual([f.exists() for f in folders], [False] * 12)
        self.assertTrue((kept / "AgentPlay.exe").exists())
        self.assertEqual(list(self.home.glob("_gone-*")), [])
        self.assertFalse(self.clean.claim(folders[0], "late"), "a start that comes too late is told so")

    def test_videos_and_runs_are_only_shown(self):
        for name in ("videos/film.mp4", "runs/old-player/shots/a.png", "_originals/x.dll"):
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x" * 100)
            os.utime(path, (0, 0))
        claims = (self.home / "claims.json")
        self.private("d")
        before = claims.read_bytes()
        out = self.cli("cleanup", "--by", "d", "--dry-run")
        self.assertEqual(claims.read_bytes(), before)
        self.assertRegex(out, r"videos +1 files")
        self.assertIn("would remove", out)
        self.cli("cleanup", "--by", "d")
        self.later(1000)
        for name in ("videos/film.mp4", "runs/old-player/shots/a.png", "_originals/x.dll"):
            self.assertTrue((self.home / name).exists(), name)
        self.assertIn("videos", self.cli("list"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
