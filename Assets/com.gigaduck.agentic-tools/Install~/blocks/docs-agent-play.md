# Agent play: test the game without the Unity editor

Agents test in their own standalone player, so several can run at once while the shared editor stays free. The policy (editor
Play Mode only under the claim, few big tests, local approval, one shared build) is in [`TESTING.md`]({{DOCS_TO_RULES}}/TESTING.md).
Everything goes through `python tools/agentplay/agentplay.py` (Windows, Python 3.9+, Unity installed by the Hub). The player side
comes from the Agentic Tools package: `AgentPlayBuild` (builds the player with the `AGENT_PLAY` define), `AgentPlayShaders`
(a dry-run shader variant report; the build keeps every variant) and the `AgentPlayHarness` command server compiled into that player.

## Coordinate tests

1. While finishing changes that will need testing, run `python tools/agentplay/agentplay.py plan --by NAME --minutes 3`
   with your estimate and a unique tool-task name. Run it again to update or use `plan --by NAME --cancel` if plans change.
   This command prints the shared schedule and never starts a build or game. Estimates expire at their announced time.
2. At test time use `coordination` for current policy, latest build time, plans, ready agents, active build, games and queue.
   Follow an explicit user decision. Otherwise ASK once per task unless PREAPPROVED for routine silent checks.
   Sound always needs separate permission. Editor access also requires idle Unity, project permission and an exclusive
   `editor claim --by NAME`. Pass the same `by` to MCP `fast_play` for play and stop. Always release afterwards.
3. When ready, use the ordinary `build --by NAME --mine PATH...`. This also clears your plan, as do starting a player and
   claiming the editor. If you need no build, cancel the estimate. Reuse and light copies can finish immediately.
   Only a full build waits for nearby estimates, until all are ready or the last eligible estimate expires. No nearby
   estimate means no delay. The cutoff is fixed at the first ready request plus the local window (default 300 seconds).
   A later estimate cannot push it back. Every joiner checks the published files before relying on that build.
4. Use `start NAME --mine PATH...` and stop your player when done. All launch paths use the same first-come queue,
   including jobs, learning, deep tests and Studio. The queue reports position, reason and timeout. Slot availability has
   no predictable time. For long waits use `--bg JOB` then `wait JOB`. To withdraw your own waiting job use `cancel JOB`.
   This leaves running builds and games alone. Never poll the lock.

### Local controls

Open **Tools > Agentic Tools > Agent Play** and press **Apply settings** after editing. The panel shows the schedule
for this checkout, including recent completion or failure, plus live players and their queue. The player cap defaults to
the project's `maxPlayers`. Lowering it leaves running games alone. The queue deadline defaults to 90 seconds from
arrival. Both apply to waiting requests. A build uses no player slot. Disabling batching releases a gathering build.
Disabling editor access blocks new claims and MCP entry, while the owner can still stop and release. Routine silent
test preapproval is off by default and changes the agent's ask-first instructions, never the user's explicit answer.

Preferences live in ignored `Builds/AgentPlay/_room/settings.json` at the main checkout. Standard linked worktrees
share these limits, player reservations and a full-build lock. Each checkout keeps its own plans, source verification
and output so work on a different branch cannot supply an unrelated player. No background coordinator is required.

## Quick recipes

One line of commands is the whole job: each command starts and stops its own standalone player (no editor claim, the editor
may be open), records one video and ends with a `VIEW` link (the report and video on the dashboard; the phone link when it is
shared). `NAME` is your own player name, `<tool>-<task>` (`claude-doors`), never another agent's. Changed files
yourself? Run `build --by NAME --mine <all your files>` first: `SHARED` at once when the newest build holds them, a `LIGHT COPY` of
your own in seconds when you changed only scripts, else a full build. Other agents' later changes are no reason to build. Changed nothing: play the newest build and say which
one it was. A full build takes as long as `info` says the last one took; a build in progress: the build command waits for it.

| The request | Run (`python tools/agentplay/agentplay.py ...`) |
| --- | --- |
| Play through chapter X (with video) | `kb brief --scope X`, then `playtest NAME --scope X` (`--learn` first learns what brief says is not mastered) |
| A perfect, clean play-through of X | `playtest NAME --scope X --until-perfect 6` (stops at the first perfect run) |
| Test every door (or any one kind of thing) in X | `deeptest NAME --scope X --only door` (a regex on name, path or prompt: `--only "drawer\|wardrobe"`) |
| Test everything in X, find bugs | `deeptest NAME --scope X` (`--states all`: also at later story states; `--exhaustive`: no smart skipping) |
| Walkthrough of X and test every door, recorded | `playtest NAME --scope X`, then `deeptest NAME --scope X --only door`: two videos, two `VIEW` links |
| Record your own check | `record NAME start --label "..."`, your `send`s, `record NAME mark "..."`, `record NAME stop` |

- **Scope words** (`--scope`): segment ids or prefixes, numbers and ranges (`3`, `0-5`), comma separated; a project adds its
  own (chapters by id or title, `chapter/checkpoint`). `segments --scope X` lists what a scope covers; `kb brief --scope X`
  says what is mastered.
- **Report** what the command printed: the verdict line, the findings (severity, text, `@m:ss` in the video) and the `VIEW`
  link. That printed summary is the result: do not open videos, `report.json` or knowledge files to check it. Look at a
  moment only when a finding needs it: `video sheet <id> --from T-5 --to T+10` (a picture of keyframes).
- **Not mastered** (`kb brief` says `needs-agent`, `unexplored` or `stale`): a plain playtest still plays the whole scope; a
  section without a learned route waits for its goal and is reported `unlearned`, a stale one as `fail`: report that, it is
  the answer. Add `--learn` (minutes per section) or use `--until-perfect N` (learns between runs) only when the user wants
  the stretch played to the end; teaching a `needs-agent` section by hand is skill `agent-playtest` section 3.
- **Test data is written by every run**: route statistics and lessons in the knowledge base (`AgentPlayKnowledge/`
  segments), deep-test results in its `coverage/`. That is expected in any test task, also one that changes nothing else:
  leave the files, list them in the report and the commit (the next agent starts from them).
- **Time**: a playtest about 20 to 60 s per section; `--until-perfect` one playtest per run; a deep test about 10 s per test
  point plus 5 to 20 s per action (a full section of 40 actions 10 to 15 min; `--only door` about 1 min a section); learning
  minutes per section; a full build as long as `info` says the last one took (minutes to half an hour), a light copy (only
  scripts changed) seconds.
- **Long commands** (a full build, a full deep test, `--until-perfect`) outlast an agent's tool time limit: run them as a job.
  `agentplay.py --bg JOB <command ...>` (JOB = your NAME plus what it is: `claude-doors-build`) returns at once; then
  `agentplay.py wait JOB` blocks up to 9 min (give that call a 10 min timeout), prints only what is new and ends with
  `RUNNING` (call it again) or `ENDED JOB, exit N` below the command's result. Never end your turn to wait for a command: a
  sub-agent that does is stopped. The job's whole output stays in `Builds/AgentPlay/bg/JOB.txt`.
- If a build cannot resolve a package (another agent pinned an unpublished commit), `build --pin PACKAGE=committed` builds that
  one package at the last commit's revision, in the build copy only (the record and `info` say so).

## Use

```
python tools/agentplay/agentplay.py info --mine PATH...   # is the newest build good for your files? exit 0 yes / 3 no / 2 = none; without --mine: all changes
python tools/agentplay/agentplay.py build --by me --mine PATH...  # your changed files or folders: SHARED, a LIGHT COPY in seconds (only scripts changed), or a full build
python tools/agentplay/agentplay.py --bg me-build build --by me --mine PATH...   # the same as a job (a full build outlasts a tool call), then:
python tools/agentplay/agentplay.py wait me-build         # blocks up to 9 min, prints what is new: RUNNING (call again) or ENDED
python tools/agentplay/agentplay.py start NAME --mine PATH... [--quality light|normal|full|none] [--scene SCENE] # unique name per agent; default light
python tools/agentplay/agentplay.py send NAME '{"op":"status"}'
python tools/agentplay/agentplay.py shot NAME --as hall --pos=-6,2,-14 --look=-6,1,-8   # the camera's picture, no interface, in the player's present quality
python tools/agentplay/agentplay.py shot NAME --screen       # the screen as it is, interface included (what a light player sees)
python tools/agentplay/agentplay.py shot NAME --hq [--res 3840x2160]   # one sharp picture: full quality, interface included
python tools/agentplay/agentplay.py quality NAME normal      # switch a running player: light | normal | full
python tools/agentplay/agentplay.py sheet NAME               # pack the pictures into labelled contact sheets (needs Pillow)
python tools/agentplay/agentplay.py stop NAME                # always stop your own player; never `stop --all` (it stops other agents')
python tools/agentplay/agentplay.py cleanup --by me           # when your test is done: give your builds back, remove what nobody needs (--dry-run first shows it)
python tools/agentplay/agentplay.py private me-probe          # a build folder of your own (_private_me-probe) for what a light copy cannot do
python tools/agentplay/agentplay.py editor claim --by NAME --why "what you test"  # Unity not busy + claim free: test in editor Fast Play instead (TESTING.md rule 1); then: editor release --by NAME
```

One build serves every agent: build only when `info` says it is stale, then everyone starts their **own instance** of it
(own name, own folder, own save). Never send to, stop or kill a player you did not start.

Shared `send` ops (the package's harness): `status`, `scene {name}`, `teleport {pos, yaw}` (the object tagged `Player`),
`key {key, s}`, `hold`/`release {key}`, `click {s}`, `look {dx, dy, frames}` (keys and mouse need the Input System package; `key`
uses Input System key names: `W`, `E`, `Space`), `shot {name, pos, look_at|euler, fov, w, h, hide, settle}`/`shots {list}`,
`find {name}`, `wait {s}`, `scale {value}`, `errors`, `summary`, `quit`, `quality {set, res, fps}` and `sharp {...}` (*Light players*;
`shot {hq: true}` is the same as `sharp`). A project adds its own ops (see *Project extensions*).
Results live in `Builds/AgentPlay/runs/<name>/` (`shots/`, `sheets/`, `summary.txt`, `console.txt`, `player.log`, its own `save/`
folder for a game that supports a save override).

Players run in a real window (it does not take the keyboard focus), so the game draws and presents its frames exactly as
for a player: overlay UI, zooms, effects, frame pacing. `--batchmode` runs without a window (overlay UI is never drawn, so
pictures and videos miss it; only for quick logic checks); `--headless` (`--quality none`) has no GPU: lightest, for logic only; it
cannot take pictures. A player ignores the person at the PC: real mouse, keyboard and gamepads do nothing in it, and it never holds the
mouse pointer (`realInput` in `status`; `AgentPlayHandsOff`). Its window is an ordinary one: a click brings it to the front, its
title bar moves it, the X ends the player; minimizing puts it behind the others, because a minimized game draws nothing. Only the
agent's virtual keyboard and mouse reach the game. `start --user-input` lets a person play it, only when the user asks for
that. Players are muted in the Windows volume mixer: the player mutes itself before its first scene, and `start` proves
it from Windows' own state (`windowsSound` in the start record; a player that cannot be muted is ended). The game and
recordings are not touched: they take the sound inside the game, before that mute. `start --audio` plays the sound, only
for a check of the sound itself. `agentplay.py sound` lists what Windows says about every running player (muted, and the
peak, which is read before the mute) and exits 1 when one can be heard. Start players only with `agentplay.py`. Editor
Play Mode is muted while the editor claim is held, in batch-mode editors and through `fast_play`. Recordings capture the finished screen (what the player sees, UI included); walking ops press the movement keys,
so the game's speed, collisions and movement locks apply. A walk result has `path` (the corners walked) and `trail`
(where the player was every half second), and stops with a reason when the player is moved away (a death, a teleport);
`walk {direct: true}` keeps to the straight line instead of the shortest path (a lane beside a hazard). Keys are pressed
relative to the player's body (what first-person controllers move along; `AgentPlayOps.MoveForward` changes it), and a
project's `AgentPlayOps.Dying` hook stops a walk when the player dies. Count deaths from the game's own death event in the
harness: a save's counter can be restored with the checkpoint on a death, so a status after the respawn would miss it.

## Light players and sharp pictures

An agent does not need a player's picture to test. So every player started with a picture is **light** unless told otherwise,
and costs a fraction of a normal one. An agent that must see more takes one sharp picture, or switches for a while.

| `--quality` | What it draws | For |
| --- | --- | --- |
| `light` (default of `start`) | 640x360 window, 3D picture at three quarters of that (the interface stays at full window size, so text reads), textures at a quarter size, no shadows or ambient occlusion, 30 pictures a second, few engine worker threads | story and logic checks, walking around, looking where things are, reading screen text |
| `normal` | the game's own quality and pacing (uncapped), 640x360 window | anything with timing or looks in it (below) |
| `full` | the game's own quality in a 1920x1080 window | judging looks on the screen, footage |
| `none` (= `--headless`) | no picture; capped at 60 loops a second | logic only |

`--res` and `--fps` override the preset. **Say `normal` or `full`** (`start --quality normal`, or `quality NAME normal` on a
running player) when the test measures: a frame cap changes the timing of fights, jumps and key presses; frame times
(`perf`, frame judges); pictures that are compared (flicker, camera snaps, before and after, lighting); films. The tool's own
runs that film or time the game (`playtest`, `learn`, `deeptest`, studio renders) switch a light player to normal by
themselves. A project's story checks may cap a light player further (20 pictures a second).

**Sharp picture on demand:** `shot NAME --hq` (op `sharp {res, pos, look_at|euler, fov, name, ui, arms, hide}`) takes one
picture in full quality at 1920x1080, or any size up to 7680x4320, from the player's eye or a free camera, with the interface
laid over it. The game does not notice: its clock stops and the sound is paused for the picture (about 2 seconds), then
everything is as it was; the window, the view, held keys and the story are not touched. The answer says how long it took and
by how much the game's clock moved (two ordinary frames). Not in it: IMGUI (`OnGUI`) text. A game timer on real (unscaled)
time that does not look at the stopped clock goes on during those seconds. Time passes between two commands, subtitles too:
to take the light and the sharp picture of one moment, first `scale {value: 0}`, then both, then `scale {value: 1}`.

**What a light picture does not show well:** thin outlines, small things far away, fine detail in the dark, lamp glow. Text
and the interface are as sharp as the window.
`record NAME start --look full` films a light player in full quality and puts it back at `stop`; without it a light player's
film is as small as its window.

Nothing of this is stored on the PC: a preset changes only the running process, never the quality level or a saved option,
and agent builds keep their own settings store (product name plus " AgentPlay"), apart from the game a person plays. A project
tunes the presets in `agentplay.json`: `"quality": {"level": "<the level a new player gets>", "lightRes": "640x360",
"lightFps": 30, "light": {"scale": 0.75, "mip": 2, "shadows": 0, "ssao": 0, "msaa": 1, "aniso": 0, "workers": 4}}`.
`status` answers with `quality`, and `list` shows it per player. A build made before light mode starts as normal and says so.

## Play like a person (shared ops)

Every harness (the package's and a project's own) also answers these, from `AgentPlayOps`:

| Op | What it does |
| --- | --- |
| `observe {radius, max}` | What the player can see and use: status, view, the object under the crosshair, text on screen, objects near (with `usable`, `hold`, `prompt` from the project), and project parts such as `beats` (what the running story steps reference). `agentplay.py observe NAME` prints it with suggested actions. |
| `aim {target \| point, tolerance}` | Turns the view onto an object with real mouse movement like a hand: the mouse is calibrated once per session (a small nudge per axis), then the view is steered a little every frame (at most 220 degrees a second, gentler after an overshoot); a scripted look by the game is waited out, never fought. |
| `interact {target, key, hold, reach, approach, then, for}` | Walks close if needed, aims (stopping the moment the object is under the crosshair; the project's interactor decides), presses the interact key (held for the object's hold time). Fails with what is under the crosshair instead. `then` names what it looks at afterwards, `for` seconds (4): a person looks up from what they took. A target can be a name or the end of a path (`Doors/Door01 (9) Hall1_Door01/Door`). |
| `approach {target \| pos, dist}` | Walks to a point near an object (the project's walker, e.g. NavMesh corners; default: a straight line), with the movement keys. |
| `until {cond, timeout, soft}` | Waits for a condition: `{"field":"stage","gt":4}` (eq ne gt gte lt lte contains in changed exists), `near`, `exists`/`active`/`gone`, `crosshair`, `text`, `log`, `all`/`any`/`not`, plus project keys. `soft` answers `met:false` instead of failing. |
| `record {action: start\|stop\|mark\|snap\|status}` | The recorder (below). |
| `studio {action: start\|stop\|wait\|mark\|camera\|hide\|still\|stems\|status}` | Content Studio takes and stills (marketing footage in layers, any size): see `CONTENT_STUDIO.md` and `tools/studio/studio.py`. |
| `screen`, `perf {reset}` | Visible UI text; frame times since the last reset (fps, worst, 95th percentile). |
| `point {target \| world:[x,y,z] \| x, y, click: n, interval: s}` | The mouse pointer, for menus and pointer UIs: glides it over an object as the camera sees it (a UI element where it is drawn; x, y are 0..1 of the screen from the bottom left) so hover fires, then clicks n times. Without a player it uses the camera that draws the menu. |
| `attention {mode: auto\|movement\|off}`, `{focus: name, for: s}`, `{clear: true}` | Where the player looks (below): its mode, a pinned focus, and the hotspots it sees with their scores. |

**Where agents look.** Every agent player looks like a person plays (`AgentPlayAttention`, on by default): along the way it
walks, and when something happens at the most important hotspot the project names (who speaks, a hazard that is live, what
a story step that just began points at), then back at the way. It ignores what is behind a wall, and what is behind the walk unless
it is critical, and never fights the game: while the game drives the view (a scripted look, a look lock, look input off), while an
op aims or takes a picture itself, or when the view stops answering, it waits. It is steady: it eases a virtual head toward
the goal and sends only that movement as mouse input (the game's look smoothing and head bob are never fed back, so it cannot
oscillate), ignores small sway of a moving target, and learns the game's mouse gain and pitch limits once the view has settled.
It chooses with memory: hotspots are tracked by what they point at (several labels on one character are one hotspot) with
smoothed scores, a focus is held at least 1.6 s and given up only for a clearly better one, looking at a hotspot bores it
(boredom recovers slowly, so it never ping-pongs between two points), the point just left waits 4 s unless it is critical and
became fresh (a new line, a live hazard), and something that becomes clearly more important again is fresh at once. `status` has `looking`; `observe` and `attention` have the focus, `held` seconds, the ranked `hotspots`, `switches`
(last 30 s) and `jitter` (reversals of the view's turn in the last 10 s; more than a few means it shakes: report it).
Recordings caption each change ("looks at ..."). Its numbers are in `AgentPlayAttention.Tuning`. Keep it on when you test; point it with
`attention {focus: "Kettle", for: 5}` at what your check is about; `off` only for fixed-camera pictures; every segment of a run starts with `auto` again. A project gives the
hotspots with `AgentPlayAttention.Hotspots` and says when the game has the view with `AgentPlayAttention.GameHasView`.

## Record video

```
python tools/agentplay/agentplay.py record NAME start --label "what this shows"   # --fps 15 --res 960x540 (light player: its window) --look full --sound
python tools/agentplay/agentplay.py record NAME mark "the door should open now"     # a caption at this moment
python tools/agentplay/agentplay.py record NAME stop                                # encodes and stores it; prints the paths
python tools/agentplay/agentplay.py video sheet last --from 30 --to 60             # what an agent looks at instead of the video
python tools/agentplay/agentplay.py video list | info ID | frame ID --at 42.5 [--exact] | events ID | open ID | recaption ID | prune --keep 30
```

The player captures the finished screen at the end of each frame (every camera, overlay UI, zooms; `record start --source
camera` re-renders one camera instead), reads it back from the GPU without stalling and streams frames into ffmpeg on a worker
thread (H.264 at a constant frame rate: a hitch repeats the last frame, so the video keeps real time). `--sound` adds the
game's finished mix, kept to the same clock, while the player stays muted. It also
saves a JPEG keyframe every 2 s and logs events: every op the agent sends and its result, marks, the project's stage label and
on-screen text when they change. `stop` makes a clean fast-start MP4 (the picture only: nothing is drawn over it), the events
as `captions.vtt` beside it, chapters from the labels and an overview contact sheet, in `Builds/AgentPlay/videos/<id>/`
(`video.mp4`, `captions.vtt`,
`keyframes/`, `sheet_*.png`, `meta.json`). Videos survive `start` (a crashed player's recording is kept too). ffmpeg comes from
`AGENTPLAY_FFMPEG`, `agentplay.json` `"ffmpeg"`, `PATH`, or `python -m pip install imageio-ffmpeg`; without it frames are JPEGs
and the video is an MJPEG AVI (VLC, Windows Media Player; the dashboard plays the keyframes). The picture is the finished screen
(UI included); the dashboard, reports and phone show the section, the action, the text on screen and where the player looks
in a live panel beside the video, never over it. Agents never watch videos: they read `video sheet`/`video events` and look at
frames.

## Learning playtests and the knowledge base

Agents learn to play the game, keep what they learned in a shared knowledge base, and play whole chunks with it. Skill
`agent-playtest` has the workflow; the commands:

```
python tools/agentplay/agentplay.py kb brief [--scope S]               # START HERE: mastery, what needs an agent, lessons, next step
python tools/agentplay/agentplay.py learn NAME --scope S [--workers 2]  # learn segments until mastered (starts its own players)
python tools/agentplay/agentplay.py playtest NAME --scope S [--learn]   # play the scope with the learned routes, record, report
python tools/agentplay/agentplay.py playtest NAME --scope S --until-perfect 8   # chained runs, learning between them, until one is perfect
python tools/agentplay/agentplay.py deeptest NAME --scope S [--states all]        # try everything in each section: what breaks
python tools/agentplay/agentplay.py observe NAME                        # what the bot sees, what the story waits for, suggestions
python tools/agentplay/agentplay.py step NAME '{"op":"interact","target":"Kettle"}' --why "..." --segment S   # explore by hand
python tools/agentplay/agentplay.py learn NAME --segment S --from-draft  # your draft -> a verified route
python tools/agentplay/agentplay.py kb status|show S|lesson S|global "text" --kind tip|pitfall|bug|fix|route S --file steps.json
```

- **Segments** (the project defines them): a stretch of play with setup commands that put the game at its start, a goal
  condition, a time budget and optionally `at` (the game is at its start already, so a playtest can chain segments).
- **Routes**: replayable step lists. A learned step has `when` (wait until the story is in the state the step was learned in),
  and may have `expect`, `optional`, `why`. **Explore**: the autopilot reads `observe` (what the running story steps point at,
  usable objects, text) and tries actions scored by a value table per story state; an action that moves the story on is kept, one
  that does nothing or kills the player is remembered as bad there, so a mistake is made once. **Replay** with human-like noise
  (reaction delays, look jitter), choosing among route variants by UCB1. **Repair** a failed step into variants (detours, the door
  in the way, approach first, wait until usable, longer timeouts, drop the step, wait out a hazard). **Mastered** = the best route
  won `--streak` (3) times in a row; then faster variants compete. A mastered route that fails later marks the segment **stale**
  (the game changed: a regression or an outdated route). What the autopilot cannot solve becomes **needs-agent** with a diagnosis.
- **Knowledge base**: `agentplay.json` `"knowledgeDir"` (default `AgentPlayKnowledge/`), one JSON per segment plus `global.json`
  and a README; commit it, so every agent and machine starts from it. Writes are locked and merged per segment, so parallel
  agents and `--workers` share it safely. Episodes (every run, step by step) are in `Builds/AgentPlay/episodes/`.
- **Playtest report** `Builds/AgentPlay/playtests/<id>/report.html` (+ `report.json`): verdict; completion, stability, performance,
  pacing and friction; per segment outcome, chained or jumped, time, deaths, new errors, worst frame, blocked walks, how much was
  waiting; findings with their time in the video, which plays embedded.
- **Chained runs** (`playtest --until-perfect N`): routes keep a separate record of their chained runs (`chain`); a chained
  segment prefers routes that won chained and does not trust a solo record for one that failed chained. A proven route (3 or
  more wins, 70% or more) that fails once is played again before any repair (one failure can be chance); a segment that wins alone but fails chained is retried from where it
  starts alone (hand-off repair), and when it dies chained, the segment before gets a variant that ends there earlier (a
  hazard that already falls when its segment starts can only be escaped earlier). A click or key whose expected effect does
  not happen is pressed once more (the game was not listening yet). A death fails the attempt even when the story goes on.
- **Setup commands** may carry `"unless": <condition>` and are skipped when the game is already there (load the scene unless
  it is loaded).
- Learning takes real time (minutes per segment). Scope it like any test; a whole-game run only when the user asked for one.

## Deep tests: try everything a section offers

A playtest finishes the game; a deep test tries what a player could do in each section, to find what breaks:

```
python tools/agentplay/agentplay.py deeptest NAME --scope S                 # everything: interactables, item combinations, moves, walking probes
python tools/agentplay/agentplay.py deeptest NAME --scope S --only door     # every door (name, path or prompt matches), nothing else
python tools/agentplay/agentplay.py deeptest NAME --scope S --states all    # also at each story state the learned route goes through
```

In each section it goes to the start (the segment's setup), lets a scene that plays by itself finish (the first quiet moment),
and first watches for about 10 s with no input: the **control** (does the story move on by itself, does standing still kill).
Then it tries, from that point: every usable interactable within `--radius` (12 m; 30 m with `--only`): walk there, aim,
press or hold the interact key; with an item in hand, that item on the other interactables, then Drop and Attack; every move
of the project's input map (`Assets/**/*.inputactions`: a tap each; sprint and crouch held while walking; pause opened and
closed); and walking probes in 8 directions. After anything that changes the story, the item in hand or the player's life,
it resets to that point. A story change that the learned routes never go through gets a softlock check (the story must keep
moving and the section must still be finishable).

| Outcome | Meaning |
| --- | --- |
| `error` | New errors in the player log (BUG) |
| `fell` | The player dropped 3 m or more (BUG) |
| `paused` | The game was left paused afterwards (BUG) |
| `softlock` | The story stopped moving and the section could not be finished after it (a warning: check the video) |
| `death` | The player died, and doing nothing there does not kill |
| `failed` | It could not be done (e.g. never under the crosshair: a usable object out of reach) (WARN) |
| `story`, `held`, `changed`, `moved` | It did something: moved the story, picked up or dropped, changed a prompt, an object, the text on screen, the player |
| `nothing`, `blocked` | No effect; a walking probe stopped by geometry |
| `anyway` | What followed happens without the action too (the control showed it): not credited to it |
| `busy` | The game had the controls (a scene started on the way); tried once more from a clean start |
| `skipped` | Not worth trying (the reason is given): see below |
| `repeat` | With `--only`: the same object with the same prompt was already tried in this run (in another section or state) |

It is smart about what it tries (`--exhaustive` turns that off; `--only` turns it off for the matches): moves for an item
(Drop, Use, Next...) only with an item in hand; a move that did nothing twice in a context, or the same harmless thing in three
sections, is not repeated; of look-alike objects (a dresser's drawers: same name without numbers, same prompt verb) two are
tried and the rest only if those differ; kinds that behaved the same three times are not retried; objects the running story
points at go first; areas already walked around are not probed again. With `--only`, each matching object is tried once per
prompt in a run (a door locked in one section and open in a later one is tried twice). The memory behind it is
`<knowledgeDir>/coverage/_effects.json`; every action's outcome per section and build is in `<knowledgeDir>/coverage/<segment>.json`
(commit both): actions tested on the same build (the build the player runs) are reported as known, not repeated (`--retest`
redoes them). A segment with `"deep": false` is skipped (nothing to try there, e.g. a menu without a player), and so is a
section whose story has already moved on by itself when it is reached (its goal holds: testing there would test the next
section). Actions are named by the object's parent and name (`interact Hall1_Door01/Door (to Open)`), so look-alike objects
are told apart. The printout ends with each section's note and the list of `skipped` and `repeat` actions. Moves come from
the input map; `agentplay.json` `"deepMoves"` adds others (`[{"action": "Lean", "binding": "<Keyboard>/q", "cmd": {"op": "key",
"key": "Q"}}]`). The report (`kind: deep`) is in the playtests list: the verdict counts bugs, deaths and warnings; every action
is listed with its outcome and video time (the phone filters Problems, Did something, Nothing, Skipped).

## Dashboard and HTTP API

`python tools/agentplay/agentplay.py serve --detach --open` (`--stop` ends it) serves a dashboard on `http://127.0.0.1:8765/`:
playtests and deep tests (report, embedded video, segment timeline, every deep-test action), videos (a clean player with a
live panel beside it: section, action, text on screen, where the player looks; clickable event timeline, keyframes),
knowledge (mastery, routes, lessons, values) and players (record, mark, stop, send). The same data is an API for agents and tools:
`GET /api/videos`, `/api/videos/<id>` (with `videoUrl`, `captionsUrl`, `keyframes[].url`), `/api/videos/<id>/frame?t=S`,
`/api/playtests[/<id>]`, `/api/knowledge[/<segment>]`, `/api/players`, `POST /api/players/<name>/send` (a command) and
`/api/players/<name>/record` (`{"action":"start|mark|stop"}`; stop returns the video). Localhost only, unless shared:
`serve --detach --tunnel` adds a Cloudflare quick tunnel (no account; cloudflared is downloaded once into `Builds/AgentPlay/_tools`)
and prints a secret share link that works from anywhere, a phone too, while the computer is on: remote viewers need its key
(then a cookie) and can only look (`--allow-control` lets them act). `serve --status` prints the link again; `serve --stop`
closes it. Phones get a phone app at the same address (also `/m`; `?desktop=1` for the desktop page): tabs at the bottom,
the playtest video pinned on top with a tappable segment strip and cards that jump to each segment. After a tools update,
`serve --restart` reloads the server and keeps the tunnel, so the link stays valid.

## Build records

Every build writes its own record, so an agent can judge in one read whether it needs a new build.

| File | What it holds |
| --- | --- |
| `Builds/AgentPlay/latest.json` | The newest build: name, time (`builtAt`, `builtAtEpoch`), duration, who asked (`--by`), attempts, Git commit, branch, number of uncommitted paths under `Assets`/`Packages`/`ProjectSettings`, `git diff --shortstat HEAD`, and `sinceBuild`: files added/modified/deleted against the previous build, by kind (code, scene, prefab, shader, assets, settings, packages), with the first 60 paths. Small; read it without running anything. |
| `Builds/AgentPlay/history.jsonl` | One short line per build, oldest first. |
| `<build folder>/build-info.json`, `source-manifest.json.gz` | The same record, and the file map the next build and `info` diff against. Pruned with the build folder. |

`agentplay.py info` reads that record and scans the working tree once (the same scan `build` does), so it also tells you whether the build is
still current: `CURRENT` (exit 0), or `STALE` (exit 3) with the files that changed since it was built (`--files` lists all). The change list
works on uncommitted work, because it compares file maps, not Git commits. The Git fields only say which commit the work was based on.

## How the build works

`build` mirrors `Assets`, `Packages` and `ProjectSettings` to `..\<project>_AgentBuild` (a private copy with its own Library, opened only
in batch mode), so the editor may stay open. Only one build runs at a time; others wait, then share it when it serves them:

- `build --mine PATH...` (the files or folders you changed): `SHARED` when the newest build holds them exactly as they are now, asked
  before queueing and again when the running build ends. A folder counts as a whole, so name files where other agents work in it too.
- `build --mine` when only scripts changed: a light copy (below), without queueing.
- `build` without `--mine`: `SHARED` when a build that started after you asked is ready (all you had saved is in it).
- It still builds when the project settings (the scene list), the build tool or the `--pin` differ, and with `--force` or `--full`.

`info --mine` asks the same without building, and `start --mine` refuses a build without your files. It retries compile errors from another agent's edit
in progress and licensing timeouts. The first build seeds the copy's Library from the project's (once) and compiles every shader; later
builds only re-import what changed.

**Light copies (only scripts changed, no Unity).** `build --by NAME --mine PATH...` makes one when everything you named that differs
from the newest build is a script of `Assembly-CSharp`. It takes the sources that build was made from (`<build>/_compile/sources`), puts
only your scripts in, compiles them as Unity's player build did (the build's own command, libraries and code post-processing), and
swaps that one DLL into a folder of hard links to the build (`Builds/AgentPlay/copies/`): no disk space, no lock, any number of agents at
once. The shared build is never written to and `latest.txt` does not change.

- **Yours only.** Files you named before in this session and that still differ go in again and are listed. When your code needs
  something another agent has just changed, exactly those files go in too, and the line says so. The second line names changed
  scripts that are not in it: if one is yours, add it to `--mine`.
- **`start`** takes your copy: with `--mine` the one that holds these files as they are now, without it the newest one made under this
  name or by this session. The start record has `lightCopy`; a `note` warns when you changed a file after the copy was made, or when
  the build does not hold your changes at all.
- **Refused, so a full build runs** (`agentplay_copy.py`, `DllCheck.cs`), whenever a full build stores something outside that DLL: any
  other file; stored fields, their order, type or default value; a removed script type; `[DefaultExecutionOrder]` and script `.meta`
  settings; Burst code or anything it uses; `OnValidate`, serialization callbacks and start code of `[ExecuteAlways]` scripts; editor
  code that takes part in a build; a library, type or member the build does not hold; a new script that a changed prefab, scene or
  asset already uses. Once per build its unchanged sources must also compile to the very code it holds (`_compile/selftest.txt`).
- **`--now`** (`build --by NAME --mine PATH... --now`) never waits for the build lock and never starts Unity: a true light copy when that is
  possible, else a TEST copy with your scripts on the old data. New stored fields have only the code's default in it, files that are no scripts
  stay the old ones, and the output (later also the start record's `note`) lists all of it. Good for trying and measuring code; what you
  report as tested from an asset, scene or stored value needs a full build. Exit 3: nothing of yours can be in a copy.
- **A copy of a build with a DLL of your own** (for a test a light copy refuses): make it with `private NAME` (below); scenes and assets in it are plain bytes in the order of the
  old stored fields, so other stored fields crash it. `python tools/agentplay/agentplay_fit.py FOLDER NEW.dll` says whether it fits and which
  classes changed; `--make` puts it in, as a test version that fits when it has to: new stored fields have only the code's default there, for
  values from scenes or assets make a full build. Start it with `start NAME --folder FOLDER`; one that would crash is refused. Give the
  compiler the scripts in the order of the build's own list, or the fields of a class in several files change places.
- **Cleaned up by itself** (below): the two newest of an agent stay, for at most six hours unless still claimed.

`build` without `--mine` still patches the shared build when every change since then is a script, with the same checks. `build --full`
skips both.

## Cleaning up build folders

**When your test is done, clean up:** `stop NAME`, then `cleanup --by NAME`.

**Private builds.** `private NAME [--from FOLDER] [--keep-hours 4]` makes `Builds/AgentPlay/_private_NAME`: hard links to the
newest shared build (next to no disk space), real copies of `AgentPlay_Data/Managed` and the start-up lists, and `owner.json` (whose
it is). Delete any other file before you write a new one, or you change the shared build. Start it with `start PLAYER --folder
<that folder>`. A folder `_private_<name>` made by hand or by a script of yours is the same thing: `private NAME` takes it over, and
so does the first `start` from it. **It is removed when its last player stops**; to fix and start again, `stop NAME --keep-hours 4`
or `private NAME --keep-hours 4` (at most 72). Never write a test that only it can repeat.

**Claims** (`agentplay_clean.py`, `Builds/AgentPlay/claims.json`). `build`, `start` and `private` note that your session uses a
folder. `stop` and `cleanup` give back your own note only, never another agent's. A note without a command to its player for 4
hours (`claimHours`) no longer counts, so a crashed agent holds nothing for ever. A folder is removed when no program runs from it
and no note counts, renamed first and then deleted, never through a link or junction:

| Folder | Removed by `build`, `start`, `stop` or `cleanup` when |
| --- | --- |
| `_private_*` | its last user said done; or nothing used or changed it for 4 hours |
| `copies/copy-*` | its agent ran `cleanup`, or has two newer ones, or it is 6 hours old |
| a shared build | it is not one of the two newest, and no copy or private build was made from it (the newest always stays) |

`list` shows every build folder, who needs it and when it goes. **Videos, run folders and `_originals` are never removed by
itself:** `list` and `cleanup` only show their size, and the user decides.

**Room on the PC** (`agentplay_room.py`). `start` waits up to the local timeout (90 s by default, `--room-wait` can shorten it) for room and ends with exit 5 without it: at most
`maxPlayers` games at once, which together use at most `gamesGraphicsShare` of the graphics card; the rest stays for the person at the PC. A game that Windows refuses
Direct3D 12 because the card is full would draw only black: it is ended and started again. A player without a command for `idleMinutes`
ends by itself (`start --idle-minutes N`, 0 = never; never with `--user-input`), and `send` then says so. Compiling light copies never uses
more than a quarter of the processor. Limits in `tools/agentplay/agentplay.json`: `maxPlayers`, `playerGraphicsMB` (1300),
`gamesGraphicsShare` (0.5), `diskReserveGB` (15), `idleMinutes` (30), `buildWorkers` (Unity's worker threads in a full build: a third of the PC's; 0 = Unity decides). `list` shows the light copies and the room left.

The build compares the source and copied fingerprints before compiling. The fingerprint includes the build options and
locked package revisions; an update of this tool alone does not make a build stale. `start` reports `sourceMatches`. Use `--require-current` for verification and omit it when deliberately
inspecting an existing build.

It is a normal (non-Development) build with the `AGENT_PLAY` define, which compiles the harness in. A Development build opens a
player-connection port for the profiler: Windows Firewall then asks about every new build folder, and in Connect mode the player
attaches to the open editor. So the player opens no network port, and `player.log` stack traces have no line numbers. The player
uses DX12 only and keeps every shader variant: since Unity 6000.7 a player draws nothing for a material whose exact variant
was stripped (no nearest-variant fallback), so the extra stripping earlier versions did left whole scenes black or empty.

## Project extensions

- **Settings**: `tools/agentplay/agentplay.json` (optional, the project's own file): `defaultScene` (scene `start` loads; empty =
  the first build scene), `buildMethod` (the `-executeMethod` that builds the player), `unityEditorRoot` (where the Hub installs
  editors). The `UNITY_EXE` environment variable overrides the editor path.
- **Commands**: `tools/agentplay/agentplay_project.py` (optional, the project's own file) defines `register(sub, ap)`: it adds
  subcommands to the argument parser `sub` and uses the tool's functions through `ap` (`ap.send(name, command, timeout)`,
  `ap.finish(answer)`, `ap.fail(text)`, `ap.ROOT`), for example scoped story sweeps.
- **Player ops**: a runtime script registers more harness ops with
  `Gigaduck.AgenticTools.AgentPlay.AgentPlayHarness.RegisterOp("name", (command, result, fail) => ...)` (an `IEnumerator`), and can
  add status fields with `AgentPlayHarness.StatusExtras += r => ...`. A project that ships its own complete harness instead marks
  its assembly with `[assembly: Gigaduck.AgenticTools.AgentPlay.CustomAgentPlayHarness]`, and the package harness stays off;
  it calls `AgentPlayOps.Init(outFolder)`, sends unknown ops to `AgentPlayOps.Run` (`Handles(op)`), reports each command to
  `AgentPlayOps.CommandStarted`/`CommandFinished` (recording captions), adds `AgentPlayOps.AddStatus(r)` to its status, and uses
  `AgentPlayInput` for keys and mouse (one virtual keyboard and mouse for everything).
- **The game's hands** (`AgentPlayOps` hooks): `Status`, `ViewCamera`, `Player`, `Walker` (e.g. NavMesh walking),
  `CrosshairTarget` (what an interact press would use), `HoldSeconds`, `Interactables`, `DescribeObject` (usable, prompt...),
  `ObserveExtras` (e.g. what the running story steps wait for: `AgentPlayOps.Fields(component)` turns serialized fields into
  hints), `AgentPlayRecorder.LabelProvider` (the stage label in captions), and `AgentPlayConditions.Register("key", ...)` for
  project conditions.
- **Segments**: `agentplay_project.py` calls `ap.learn.set_segment_provider(segments, scope, validate)` in `register()`
  (or the project writes `tools/agentplay/segments.json`), so `learn` and `playtest` know the game's segments.

## Limits

- A player only contains what was built: `info --mine <your files>` must say `CURRENT FOR YOUR FILES`, or you are testing old code.
- Compile new scripts offline before they enter the shared tree: one broken file stops the shared editor for everybody.
- Editor-only test tools (validators that need Play Mode, authoring in Play Mode) need the editor: run them under the rule 1 claim
  or list them as **Not run**.
