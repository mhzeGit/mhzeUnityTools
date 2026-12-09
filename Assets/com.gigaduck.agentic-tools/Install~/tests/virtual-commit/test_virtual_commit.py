"""Tests of the virtual-commit tool (tools/git/agent-commit.ps1) on throwaway git repositories.

Several agents register records that touch the same files, in one shared folder and in a linked worktree, and
`finalize` must commit every record without a conflict and without losing anyone's edits: overlapping lines, lines
re-serialized elsewhere in the file, binary files, a newer record committed before an older one, a file created by
one record and changed by another.

  python Install~/tests/virtual-commit/test_virtual_commit.py      (needs git and pwsh or powershell)
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = Path(os.environ.get("VC_TOOL") or HERE.parent.parent / "files" / "tools" / "git")  # VC_TOOL: test another copy
PS = os.environ.get("VC_PS") or shutil.which("pwsh") or shutil.which("powershell")  # VC_PS: e.g. powershell for 5.1


class Repo:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "core.autocrlf", "false")
        shutil.copytree(TOOL, root / "tools" / "git")
        self.write("version.json", '{\n  "version": "1.0.0"\n}\n')
        self.write("doc.md", "".join(f"line {i}\n" for i in range(1, 21)))
        self.write("data.bin", b"\0BIN-original")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "initial")

    def git(self, *args, cwd=None):
        r = subprocess.run(["git", *args], cwd=cwd or self.root, capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise AssertionError(f"git {' '.join(args)} failed: {r.stderr}")
        return r.stdout

    def write(self, name, content, folder=None):
        path = Path(folder or self.root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            content = content.encode()
        path.write_bytes(content)

    def read(self, name, folder=None):
        return (Path(folder or self.root) / name).read_bytes()

    def edit(self, name, old, new, folder=None):
        text = self.read(name, folder).decode()
        assert old in text, (old, text)
        self.write(name, text.replace(old, new, 1), folder)

    def tool(self, *args, cwd=None):
        cmd = [PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.root / "tools" / "git" / "agent-commit.ps1"), *args]
        r = subprocess.run(cmd, cwd=cwd or self.root, capture_output=True, text=True, timeout=180, encoding="utf-8")
        return r.returncode, r.stdout + r.stderr

    def prepare(self, task, files, title=None, cwd=None, bump="patch"):
        code, out = self.tool("prepare", "-Agent", "Test", "-Task", task, "-Bump", bump, "-Title", title or f"Do {task}",
                              "-Description", f"{task}.", "-Files", ",".join(files), cwd=cwd)
        assert code == 0 and "READY" in out, out
        return int(out.split("Record #")[1].split()[0])

    def picker(self, keys):
        # The interactive picker with scripted keys (one per line, as Read-UiKey takes them).
        cmd = [PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.root / "tools" / "git" / "agent-commit.ps1"), "menu"]
        r = subprocess.run(cmd, cwd=self.root, input="\n".join(keys) + "\n", capture_output=True, text=True, timeout=180, encoding="utf-8")
        return r.returncode, r.stdout + r.stderr

    def finalize(self, *ids):
        args = ["finalize", "-NoPush"] + (["-Ids", ",".join(map(str, ids))] if ids else ["-All"])
        return self.tool(*args)

    def head(self, name):
        r = subprocess.run(["git", "show", f"HEAD:{name}"], cwd=self.root, capture_output=True, timeout=60)
        return r.stdout if r.returncode == 0 else None

    def records(self):
        folder = self.root / ".git" / "agent-commits" / "records"
        return {int(p.stem): json.loads(p.read_text(encoding="utf-8-sig")) for p in folder.glob("*.json")}

    def version(self):
        return json.loads(self.head("version.json"))["version"]


class VirtualCommitMerge(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="vc-test-"))
        self.repo = Repo(self.tmp / "repo")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def assertCommitted(self, code, out, *ids):
        self.assertEqual(code, 0, out)
        self.assertNotIn("skip ", out)
        records = self.repo.records()
        for i in ids:
            self.assertEqual(records[i]["status"], "applied", f"#{i} not committed:\n{out}")

    def test_two_agents_same_lines_in_one_folder(self):
        r = self.repo
        r.edit("doc.md", "line 5\n", "line 5 by A\n")
        a = r.prepare("a", ["doc.md"])
        r.edit("doc.md", "line 5 by A\n", "line 5 by A\nline 5b by B\n")
        r.edit("doc.md", "line 6\n", "line 6 by B\n")
        b = r.prepare("b", ["doc.md"])
        code, out = r.finalize()
        self.assertCommitted(code, out, a, b)
        self.assertEqual(r.head("doc.md"), r.read("doc.md"))
        self.assertEqual(r.version(), "1.0.2")
        self.assertEqual(r.git("log", "--format=%s", "-3").split("\n")[:2], ["Do b", "Do a"])

    def test_newer_record_committed_before_older(self):
        r = self.repo
        r.edit("doc.md", "line 5\n", "line 5 by A\n")
        a = r.prepare("a", ["doc.md"])
        r.edit("doc.md", "line 5 by A\n", "line 5 by A and B\n")
        b = r.prepare("b", ["doc.md"])
        code, out = r.finalize(b)
        self.assertCommitted(code, out, b)
        code, out = r.finalize(a)
        self.assertCommitted(code, out, a)
        self.assertEqual(r.head("doc.md"), r.read("doc.md"))

    def test_binary_file_changed_by_two_records(self):
        r = self.repo
        r.write("data.bin", b"\0BIN-A")
        a = r.prepare("a", ["data.bin"])
        r.write("data.bin", b"\0BIN-A-then-B")
        b = r.prepare("b", ["data.bin"])
        code, out = r.finalize()
        self.assertCommitted(code, out, a, b)
        self.assertEqual(r.head("data.bin"), b"\0BIN-A-then-B")

    def test_binary_older_record_after_newer(self):
        r = self.repo
        r.write("data.bin", b"\0BIN-A")
        a = r.prepare("a", ["data.bin"])
        r.write("data.bin", b"\0BIN-B")
        b = r.prepare("b", ["data.bin"])
        self.assertCommitted(*r.finalize(b), b)
        self.assertCommitted(*r.finalize(a), a)
        self.assertEqual(r.head("data.bin"), b"\0BIN-B")

    def test_line_moved_by_a_later_capture_is_not_duplicated(self):
        # A appends a field; the editor later re-serializes the file with the field in its own place, and that
        # version is committed first. A's old snapshot must not add the field a second time.
        r = self.repo
        r.edit("doc.md", "line 20\n", "line 20\nfield: 1\n")
        a = r.prepare("a", ["doc.md"])
        text = r.read("doc.md").decode().replace("line 20\nfield: 1\n", "line 20\n").replace("line 3\n", "line 3\nfield: 1\n")
        r.write("doc.md", text.replace("line 10\n", "line 10 changed\n"))
        b = r.prepare("b", ["doc.md"])
        self.assertCommitted(*r.finalize(b), b)
        code, out = r.finalize(a)
        self.assertCommitted(code, out, a)
        self.assertEqual(r.head("doc.md").count(b"field: 1"), 1)
        self.assertEqual(r.head("doc.md"), r.read("doc.md"))

    def test_file_created_then_changed_and_creator_reprepared(self):
        r = self.repo
        r.write("new.txt", "one\ntwo\n")
        r.prepare("a", ["new.txt"])
        r.write("new.txt", "one\ntwo by B\n")
        b = r.prepare("b", ["new.txt"])
        r.write("new.txt", "zero\none\ntwo by B\n")
        a = r.prepare("a", ["new.txt"])  # same task: replaces A's record, now newer than B's
        code, out = r.finalize()
        self.assertCommitted(code, out, a, b)
        self.assertEqual(r.head("new.txt"), r.read("new.txt"))

    def test_deleted_by_one_changed_by_other(self):
        r = self.repo
        r.edit("doc.md", "line 2\n", "line 2 by A\n")
        a = r.prepare("a", ["doc.md"])
        (r.root / "doc.md").unlink()
        b = r.prepare("b", ["doc.md"])
        code, out = r.finalize()
        self.assertCommitted(code, out, a, b)
        self.assertIsNone(r.head("doc.md"))

    def test_two_folders_change_different_parts(self):
        r = self.repo
        side = self.tmp / "side"
        r.git("worktree", "add", "-q", "-b", "side", str(side))
        r.edit("doc.md", "line 2\n", "line 2 main\n")
        a = r.prepare("a", ["doc.md"])
        r.edit("doc.md", "line 18\n", "line 18 side\n", folder=side)
        b = r.prepare("b", ["doc.md"], cwd=side)
        code, out = r.finalize()
        self.assertCommitted(code, out, a, b)
        head = r.head("doc.md").decode()
        self.assertIn("line 2 main\n", head)
        self.assertIn("line 18 side\n", head)

    def test_two_folders_change_the_same_line(self):
        r = self.repo
        side = self.tmp / "side"
        r.git("worktree", "add", "-q", "-b", "side", str(side))
        r.edit("doc.md", "line 9\n", "line 9 main\n")
        r.edit("doc.md", "line 2\n", "line 2 main\n")
        a = r.prepare("a", ["doc.md"])
        r.edit("doc.md", "line 9\n", "line 9 side\n", folder=side)
        b = r.prepare("b", ["doc.md"], cwd=side)
        code, out = r.finalize()
        self.assertCommitted(code, out, a, b)
        head = r.head("doc.md").decode()
        self.assertIn("line 9 side\n", head)  # the newer capture wins the overlapping line
        self.assertIn("line 2 main\n", head)  # and the older record's other edits stay
        self.assertIn("another folder", out)

    def test_many_agents_interleaved(self):
        r = self.repo
        r.edit("doc.md", "line 1\n", "line 1 A\n")
        r.write("data.bin", b"\0A")
        a = r.prepare("a", ["doc.md", "data.bin"])
        r.edit("doc.md", "line 2\n", "line 2 B\n")
        r.write("b.txt", "b\n")
        b = r.prepare("b", ["doc.md", "b.txt"])
        r.edit("doc.md", "line 1 A\n", "line 1 A C\n")
        r.write("data.bin", b"\0AC")
        r.edit("b.txt", "b\n", "b c\n")
        c = r.prepare("c", ["doc.md", "data.bin", "b.txt"], bump="minor")
        code, out = r.finalize()
        self.assertCommitted(code, out, a, b, c)
        for name in ("doc.md", "data.bin", "b.txt"):
            self.assertEqual(r.head(name), r.read(name), name)
        self.assertEqual(r.version(), "1.1.0")

    def test_picker_select_all_review_and_commit(self):
        # A, Enter, C in the picker: the plan built in the background before Enter is the one committed.
        r = self.repo
        r.edit("doc.md", "line 5\n", "line 5 by A\n")
        a = r.prepare("a", ["doc.md"])
        r.edit("doc.md", "line 5 by A\n", "line 5 by A\nline 5b by B\n")
        r.write("data.bin", b"\0B")
        b = r.prepare("b", ["doc.md", "data.bin"])
        code, out = r.picker(["a", "enter", "c", "", "q"])
        self.assertEqual(code, 0, out)
        self.assertIn("Review: 2 commit(s)", out)
        self.assertIn("Committed locally", out)
        records = r.records()
        self.assertEqual((records[a]["status"], records[b]["status"]), ("applied", "applied"), out)
        self.assertEqual(r.head("doc.md"), r.read("doc.md"))
        self.assertEqual(r.head("data.bin"), b"\0B")
        self.assertEqual(r.version(), "1.0.2")

    def test_picker_review_sees_a_record_reprepared_after_selection(self):
        # The selection's plan is built in the background; a record re-prepared before Enter must not
        # commit its old snapshot.
        r = self.repo
        r.edit("doc.md", "line 5\n", "line 5 v1\n")
        a = r.prepare("a", ["doc.md"])
        cmd = [PS, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(r.root / "tools" / "git" / "agent-commit.ps1"), "menu"]
        proc = subprocess.Popen(cmd, cwd=r.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8")
        try:
            proc.stdin.write("space\n")  # select #a; its plan (v1) is built before the next key is read
            proc.stdin.flush()
            r.edit("doc.md", "line 5 v1\n", "line 5 v2\n")
            r.prepare("a", ["doc.md"])
            out, _ = proc.communicate("enter\nc\n\nq\n", timeout=180)
        finally:
            proc.kill()
        self.assertEqual(proc.returncode, 0, out)
        self.assertEqual(r.records()[a]["status"], "applied", out)
        self.assertIn(b"line 5 v2", r.head("doc.md"))


if __name__ == "__main__":
    if not PS:
        raise SystemExit("pwsh or powershell is required")
    unittest.main()
