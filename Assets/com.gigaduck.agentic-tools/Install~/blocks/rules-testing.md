# Testing rules: how agents test (editor Play Mode when alone, else the standalone player)

Read before you test, play, build or move the player. Entry point: [AGENTS.md]({{RULES_TO_ROOT}}/AGENTS.md). Player commands:
[`AGENT_PLAY.md`]({{RULES_TO_DOCS}}/AGENT_PLAY.md).

This policy overrides any older line in a module doc, skill or package doc that tells an agent to "Fast Play" or to use an
editor-only test tool: an agent may do that only under rule 1 below, otherwise it uses the standalone-player route.

## Tests are silent

The person hears every test on their own speakers. No agent test makes a sound: never `start --audio` / `-agent-audio` unless
the check is of the sound itself and the person agreed; start players only with `agentplay.py` (never `AgentPlay.exe` by hand);
use editor Play Mode only under the claim, which mutes it. In doubt, ask Windows: `agentplay.py sound` must list every player
as muted. A check of the sound records it (`record --sound`, a Content Studio take, `AudioRenderer`), it never plays it.

## Coordinate before you test

When your changes will need a player, announce a realistic estimate while finishing with
`python tools/agentplay/agentplay.py plan --by NAME --minutes N`. Use the same unique tool-task name throughout.
Repeat to revise, or `plan --by NAME --cancel` if you stop, hand off or will not build. This only announces intent.
When ready, check `agentplay.py coordination` for the current policy and schedule. Apply rule 3 before building or playing.
The ordinary `build --by NAME --mine PATH...` signals readiness and withdraws your plan. Let the command wait for you.

## Policy: four rules

### 1. Editor Play Mode when Unity is free; otherwise the standalone player

The shared editor's Play Mode (entered only with `fast_play`, see *Editor Play Mode* below, then the project's editor-only
test tools) is open to **one agent at a time**, and only when both checks below pass. Other agent sessions that are open,
editing or finished do not matter: only an agent that is testing in the editor right now does, and it holds the claim. Check,
right before you test, only if `coordination` allows the editor and project rules permit it:

1. **Unity is not busy.** `fast_play` with `action: "status"` (always specify the action) says not
   playing; the editor is not compiling or importing (`mcpforunity://editor/state`); and no person is at the controls (no
   keyboard or mouse input in the last minute: [`UNITY_PITFALLS.md`](UNITY_PITFALLS.md); a person playing always wins).
2. **No other agent is testing in the editor: you get the claim.** `python tools/agentplay/agentplay.py editor claim --by <tool>-<task-slug> --why "<what you test>"`.
   It fails (exit 4) when disabled or held by another agent: then use the standalone player, do not wait for it.
   An agent that finished testing has released its claim, so it never blocks you; a claim nobody renews (a crashed or stopped
   agent) expires after 15 minutes by itself. Run the same command again to renew it during a long test.

If any condition fails, test in **your own standalone player** (rule 4). While you hold the claim: one batched test session, as
in rule 2; never save a scene or prefab from Play Mode; then stop Play Mode (`fast_play` with `action: "stop", by: "NAME"`), undo test side
effects (saves, counters, settings the test changed), and **always** run `agentplay.py editor release --by <same name>` as
soon as the test session ends, also when it failed, so you never block another agent. Hold the claim only while you test,
never while you implement or fix: a retest claims again (rule 1 checks again).

Interactive authoring that needs Play Mode (tuning poses or audio live) stays with the user. Name it under **Not run** in your
final message. Edit-mode checks (compile, validators, edit-mode tests) are fine and cheap at any time: do them before the test.

**No Unity on this machine** (a cloud session, or any machine without Windows and Unity): `agentplay.py` cannot build or run. Do not
ask whether to test and do not pretend: write the check list you would have run under **Not run** in the final message.

### 2. Few big tests, never none

- Implement the whole task first. While you implement, write the check list (what must be true in the game). Then build once, start
  one player and run every check in that session. Do not make a small feature, test it, make the next one, test again. A warm
  player is cheap (scene changes and teleports need no restart); a build is not.
- Tests are not optional. A task that changes what the player sees or does, or gameplay, story or player code, gets at least one
  verified player run, unless the user chose to test it (rule 3). A task with nothing to play (docs, index, tools, editor-only code,
  an asset move) needs no test.
- One exception: an early probe before you build a lot on an engine behaviour that reading the code cannot settle. One build, and
  say that it was a probe.
- A failed run: read all of it (summary, console, pictures), fix everything it showed, retest once. After two failed rounds on the
  same problem, stop and report with the evidence.
- **Scope every test to what your change can affect, and stop there.** Never run the whole game by default: test the levels,
  stages or scenes your change touches (plus the one just before when what happens on entry matters), and stop as soon as every
  check in your list has its answer. A whole-game run only when the user asked for it, or the change is a system every part of
  the game uses and you say so.
- Keep a test cheap in tokens: one summary, a contact `sheet` instead of many single pictures, and never poll a build in a
  loop (`build` is one blocking command that prints one result; when it outlasts your tool's time limit, run it as a job:
  `agentplay.py --bg JOB build ...`, then `agentplay.py wait JOB`, which blocks up to 9 min a call).

**Look like a player.** Agent players look where they walk and turn to what matters when something happens (attention, on by
default; [`AGENT_PLAY.md`](../AGENT_PLAY.md)). Keep it on while you test, so the video shows what a player would see; aim it
with `attention {focus: ...}` at what your check is about; turn it off only for fixed-camera pictures, and back on after.

### 3. Check approval once per task

- Follow the user's explicit answer first. If `coordination` reports PREAPPROVED, run routine scoped silent checks without
  asking. This never authorizes sound, broader scope, unsafe editor use or changing preferences. Agents must leave the user's
  controls alone. Otherwise follow the ask-first default below. Cancel the plan when the user chooses to test personally.

- When the implementation is done and before you build, ask once whether to test: say what you would check and what it costs (the
  newest build is `CURRENT` so no wait, or a rebuild of about the time the last record shows). Offer: test everything, test only X,
  or "I test it myself". Many things the user can check by hand faster than an agent can.
- The answer holds for the whole task. Fixing what a failed run found, retesting, extra checks of the same work: no new question.
  Ask again only when you start fixing a **new, different issue** that the earlier answer did not cover.
- If the task text already says to test, or not to, that is the answer: do not ask.
- If the user tests it, say so in your final message and in the virtual commit description ("tests: user tests manually"). If you need approval and cannot ask, report the pending checks under **Not run**.

### 4. Your light copy or the shared build, one player each

1. Use the latest record in `coordination` for timing. For an exact diff use `info --mine PATH...`. It prints when
   the newest build was made and how long it took, its Git commit, the uncommitted paths and what changed against the previous
   build, then `CURRENT` (it matches the working tree) or `STALE` with the exact files that changed since it was built.
2. Build with `build --by <your name> --mine <every file or folder you changed>`, then `start NAME --mine <the same>`. It picks the
   quickest way that is right and says which in one line. You changed nothing: start the newest build. Never `build --force` or
   `--full` "to be sure".
   - `SHARED`: the newest build holds your files as they are now.
   - `LIGHT COPY`: you changed only scripts. In seconds, without Unity and without waiting for anybody, you get your own copy of the
     newest build with **only your changes**; nobody else's unfinished work is in it. Fix, run the same `build` again, `start` again.
     What you test depends on another agent's change: name that file too.
   - `no light copy, a full build is needed: <reason>`: a scene, prefab, asset, package or setting changed, or code whose effect a
     full build stores elsewhere (a stored field or its default value, Burst code, an execution order, `OnValidate`). It then makes
     the full build by itself. That is correct; do not work around it.
   - In a hurry, or somebody else is building: add `--now`. You always get an own copy at once; when it is a `TEST COPY`, it lists what is
     not real in it (new stored fields, assets). Say so in your report.
   - A start record with a `note` that the build does not hold your changes: you would test the old code. Build first.
   - **Players are light by default** (small picture, 3D at three quarters, 30 pictures a second; [`AGENT_PLAY.md`](../AGENT_PLAY.md),
     *Light players*). Keep it for story and logic checks. Start with `--quality normal` (or `full`) when what you test is
     timing (fights, jumps, key presses, a reaction), frame times, looks or compared pictures (flicker, camera snaps), or a film.
     One picture that must be sharp needs no switch: `shot NAME --hq`.
   - Never start a full build per small change, never run several builds in parallel or poll `Builds/AgentPlay/build.lock`, and
     never kill a build or player you did not start. `build` blocks once and prints one result; while it waits on another
     agent's build it says so once.
3. Every agent runs **its own instance** of that build: `start <tool>-<task-slug>`, a name nobody else uses. Never `send` to,
   `stop` or kill another agent's player; never `stop --all`. When your test is done, clean up: `stop` your player, then
   `cleanup --by <your name>`. `start` waits when the PC has no
   room for one more game (number of games, graphics memory) and gives up with exit 5: stop your idle players, try later or use
   `--headless`. A player nobody uses for 30 minutes ends by itself.
4. Builds are tracked automatically ([`AGENT_PLAY.md`]({{RULES_TO_DOCS}}/AGENT_PLAY.md) "Build records"): time, duration, who asked,
   commit, changes since the previous build. You do not write them.

## Test runs always have a deadline

A hanging test wastes more time than a failing one, and a run that a deadline killed is **not** a failed test.

1. **Always impose a deadline.** Never start a test command without a hard timeout that will terminate it: set the shell tool's
   timeout *and* a matching in-command guard (`timeout 300 dotnet test ...` on POSIX, or PowerShell `Start-Process` +
   `WaitForExit(timeout)` / `Wait-Job -Timeout`). A few minutes is right for a normal suite; raise it deliberately for a heavy
   run, never leave it unlimited. `dotnet test --blame-hang-timeout 5m` also dumps the hung test's stack. Unity batch runs
   (`-runTests`, `-executeMethod`) get the same deadline.
2. **Never run watch/continuous modes** (`dotnet watch test`, `--watch`, `--serve`): they never exit by design. Prefer the narrowest
   run that proves the change (one test class or fixture, or a filter) over the whole suite.
3. **Give potentially blocking tests their own timeout.** Anything that waits on I/O, network, UI, a timer or another thread uses the
   framework's timeout attribute (`[Timeout(...)]` in NUnit / Unity Test Framework, `[Fact(Timeout = ...)]` in xUnit).
4. **Distinguish "timed out" from "failed".** Report a deadline-killed run as a timeout and investigate the cause (deadlock, waiting
   on input, a listener that never fires, an unbounded loop) before running again. Without a fix it will just hang again. If the
   deadline was your own limit rather than a real hang, say so.
5. **Clean up after a timeout.** Terminate the whole process tree, not just the parent, so the abandoned run stops using the
   machine while other agents work. Remove the test artifacts you generated once you have read them.

## Editor Play Mode: always Fast Play

The **Fast Play Button** package (mhzeUnityTools) enters Play Mode with **Domain Reload and Scene Reload
disabled**, which is dramatically faster, and restores the original Enter Play Mode settings on exit.

- **Never start Play Mode the default way**: not the Unity Play button (Ctrl/Cmd+P), not the MCP `manage_editor` `play` action,
  and not `EditorApplication.isPlaying = true` with default settings. That path does a full domain and scene reload.
- **Do it one of these ways instead:**
  - **An agent holding the rule 1 claim:** the MCP custom tool **`fast_play`** (from this package, `Gigaduck.AgenticTools.Mcp`,
    compiled in when MCP for Unity is installed) with `action: "play", by: "NAME"` to enter, `action: "stop", by: "NAME"` to exit and `action: "status"`
    to inspect. It sets the fast options, mirrors the Fast Play toolbar state, and restores the originals on exit.
  - The toolbar Fast button is for the person using Unity. Agents must use the claimed MCP path above.

- If the Fast button is unavailable (something already started Play Mode the normal way), stop Play Mode, return to Edit Mode,
  and re-enter with Fast Play before testing. Stop Fast Play and confirm the original Enter Play Mode settings are restored when
  testing is done.
- Play Mode only advances while the editor ticks: with the editor window unfocused the game barely advances unless
  `Application.runInBackground` is true. An agent testing through MCP may set it at runtime with `execute_code`; never change the
  project setting for this.
