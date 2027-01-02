# Changelog

## 1.20.3 - 2027-01-02

- Editors launched with `-agent` or `-runTests` mute Play Mode and restore the previous audio setting when it ends. Use offline audio rendering for test recordings.

## 1.20.2 - 2026-12-27

- A light start on a build from before light mode reserves a normal game's graphics memory.

## 1.20.1 - 2026-12-27

- Light players: the 3D picture at three quarters (measured: the same cost as half, and it shows more), textures two levels down.
- A sharp picture stops the game's clock except for the one frame it draws, so dialog on real time waits for it too.

## 1.20.0 - 2026-12-27

- **Light players are the default** of `start`: a 640x360 window, the 3D picture at three quarters of that under a sharp interface, smaller
  textures, no shadows or ambient occlusion, 30 pictures a second, four engine worker threads. `--quality normal|full|none`;
  `quality NAME light|normal|full` switches a running player; `status` and `list` show it; `agentplay.json` `"quality"` tunes it.
  `playtest`, `learn`, `deeptest` and studio renders run normal. Headless players are capped at 60 loops a second.
- **Sharp picture on demand:** `shot NAME --hq [--res 3840x2160]` (op `sharp`): one full-quality picture with the interface, the
  game's clock only crawling for it. `shot NAME --screen`: the screen as it is. `record NAME start --look full`.
- Agent builds keep their own settings store (product name plus " AgentPlay"): window size, quality level and PlayerPrefs of
  test players no longer land in the settings of the game a person plays.
- Content Studio pictures hold canvases marked `DontSave` (health bars, goal signs) too.

## 1.19.0 - 2026-12-26

- Test builds clean up after themselves. `private NAME` makes a build folder of an agent's own (`_private_NAME`: hard links, owner
  file); it is removed when its last player stops, unless `--keep-hours` asks otherwise, and by every `build`, `start` and `stop`
  after 4 hours without use. `cleanup [--by NAME] [--dry-run]` at the end of a task.
- Claims (`agentplay_clean.py`): `build`, `start` and `private` note who uses which build; one agent's "done" ends only its own
  note, and a crashed agent's runs out by itself. Never removed: the newest shared build, a folder a program runs from, a folder
  being made, anything behind a link or junction. `list` shows who needs each build and when it goes.
- Videos, run folders and `_originals` are never removed automatically; `list` and `cleanup` show their size.

## 1.18.0 - 2026-12-26

- Agent Play now gathers nearby requests for one full build and admits players in arrival order. Use `plan` while finishing and `coordination` for live status. Tools > Agentic Tools > Agent Play controls local limits, editor access and routine test approval. Fast Play agents pass their claim name as `by` for play and stop.

## 1.17.0 - 2026-12-24

- `build --mine PATH... --now`: an own playable copy at once, never waiting for a build and never starting Unity. A true light copy when that is
  possible, else a TEST copy: new stored fields, changed defaults or an asset among the files no longer mean waiting for the build lock. The
  output, and later `start`, list what is not real in it.
- `start` picks the copy with the longest name that fits instead of asking back.
- Skills `environment-design` and `unity-gameplay-workflow`: editor Fast Play is allowed under the claim, as the rules say.

## 1.16.0 - 2026-12-23

- Players that crash at the start ("The file 'level10' is corrupted ... Position out of bounds"): the cause was always a copy of a build with
  an own DLL whose stored fields differ from the data. New command `agentplay_fit.py FOLDER NEW.dll`: does it fit, or which classes changed;
  `--make` puts it in, as a test version that reads the old data when it has to (`FitDll.cs`).
- `start` refuses such a copy with one line instead of letting it crash, also when an agent's own script calls `start_player`. New:
  `start --folder PATH` starts from any player folder.
- A player that crashes all the same shows no window of its own or of Windows, and the answer to `start` names the reason.
- Agents' own scripts keep working: `compile_patch` and `player_sources` are back (1.15.0 had dropped them), and `start_player` never takes a
  light copy when such a script chose the folder.
- The compiled helpers are named after their version, so an update never replaces one that is just running.

## 1.15.0 - 2026-12-23

- Light copies: `build --mine` with only changed scripts gives that agent an own copy of the newest build in seconds, without Unity, without
  the build lock and without other agents' unfinished work (`agentplay_copy.py`). `start` finds it by files, name or session. Until now a
  script-only patch took every saved script of every agent, became the build for everybody, and one unfinished file stopped them all.
- Code is compiled from the sources the build was made from and post-processed as Unity does it (`Ilpp.cs`), and every build is tested once
  for giving the same code. Gaps closed in the old patch: post-processing did not run (new Burst jobs were not registered), changed Burst
  code silently ran as before, a changed `[DefaultExecutionOrder]` had no effect. Changed default values of stored fields, `OnValidate` and
  other editor hooks, and members a stripped build lacks are now noticed too. All of these lead to a full build with the reason.
- Fewer needless full builds: a new script type no longer needs one unless a changed scene, prefab or asset uses it, nor does a field
  in a class Unity never stores.
- `start` says when the build does not hold the files the agent named (`note`), instead of silently testing the old code.
- Room on the PC (`agentplay_room.py`): limits for the number of games, graphics memory and disk; a game that falls back to Direct3D 11 on a
  full card (black pictures) is started again; players without a command for 30 minutes end by themselves.
- An update of the tool no longer makes every build stale (`BUILD_RECIPE`); builds of 1.14.0 stay valid. Builds of older tools do not keep
  their sources: the first light copy after the update may need one full build.
- Full builds start Unity with a third of the PC's threads as workers (`buildWorkers` in `agentplay.json`). With one for every thread, a build
  that is held to a part of the processor read its stored shader variants a hundred times slower and seemed to compile them all again.
- New notes of the asset-sources package (`ProjectSettings/AssetSources/`) no longer make a build stale for everybody.
- The installer's tests write their project file themselves; it was missing in every checkout. Two of them always failed on Windows
  (the wrong encoding, Windows line endings, two folders that differ only in capitals).

## 1.14.0 - 2026-12-23

- An agent player's window is an ordinary one again: a click brings it to the front, its title bar moves it, the X ends the
  player. The game inside still gets no real click, key or gamepad, is never told that it has the focus, and so never locks or
  hides the pointer (`AgentPlayHandsOff` stands between Windows and Unity's window code; until now the window was disabled).
- Minimizing puts it behind the other windows, because a minimized game draws no picture; it cannot be resized. Moving it does not
  stop the game. A player that comes to the front by itself as it starts still gives the focus back.

## 1.13.0 - 2026-12-23

- Agent players ignore the person at the PC (`AgentPlayHandsOff`). Clicking one gave it the focus, the game locked the mouse
  pointer to it, and real mouse and keys moved the agent's player. Now its window takes no click or key from Windows, gives
  the focus and the pointer back when it is brought to the front, and the real devices (gamepads too, which work without
  focus) are switched off inside it. The agents' virtual keyboard and mouse work as before; the editor is not touched.
- `status` has `realInput`. `start --user-input` lets a person play an agent's build.

## 1.12.0 - 2026-12-23

- Agents share one build. `agentplay.py build --mine PATH...` (the files or folders you changed) answers `SHARED` when the
  newest build holds them as they are now, before queueing and again after a wait, whatever other agents changed since.
  `build` without `--mine` shares a build that started after it was asked for. Until now a waiting agent built again for any
  change by anybody, so agents working in parallel queued for full builds nobody needed.
- It still builds when the project settings (the scene list), the build tool or the `--pin` differ, and with `--force`/`--full`.
- `info --mine` tells whether the newest build holds your files; `start --mine` refuses one that does not.

## 1.11.0 - 2026-12-23

- Agent test runs are silent whatever the game does with its sound. The listener-filter silencer let through a source with
  `bypassListenerEffects`, and the whole mix when a source sat on the listener's object (the filter attached to it). Now the
  player mutes its own sound sessions in the Windows volume mixer, on every output device, before its first scene
  (`AgentPlaySilence`); `--audio` unmutes. Recordings still get their sound inside the game.
- `start` proves it from Windows' own state (`windowsSound` replaces `mutedInWindows`); a player that cannot be muted is
  ended. New: `agentplay.py sound`, the mute and peak of every running player, exit 1 when one can be heard.
- Editor Play Mode is muted while the editor claim is held, in batch-mode editors and through `fast_play`
  (`AgentEditorSilence`), and put back afterwards.

## 1.10.7 - 2026-12-20

- A player started without `--audio` is also muted in the Windows volume mixer, on every output device (`mutedInWindows` in the
  start record). The game's mix was already emptied inside the player; this second lock keeps the speakers quiet whatever the game
  does (a second listener, a scene load). Recordings with sound are unaffected: they hear the game inside the player.
- `{"text": ...}`: a wait for a text looks at every text in view. It read the first eight, and the signs standing about in the
  world could take all eight places: a run failed with the awaited subtitle on screen. Screen texts now come before world texts
  in `observe`, `screen` and the recording's captions too.

## 1.10.6 - 2026-12-20

- Attention: a route's `attention` step counts although the story has overtaken it, and every segment starts with `auto`. A
  skipped "look about again" left the player staring straight ahead for the next ten minutes of a recorded run.
- Recording: broken sound samples (NaN, from a faulty sound in the game) become silence. One of them used to cost the whole
  sound track ("remux failed").

## 1.10.5 - 2026-12-19

- Attention no longer looks at somebody behind a wall or on another floor, even while they speak. The player used to stare at
  the ceiling for as long as the person walked about upstairs.
- `interact {then, for}`: what the player looks at after the press, instead of staring at the spot it took something from.

## 1.10.4 - 2026-12-19

- `interact`: when somebody stands in front of the object, the player steps round to the nearest place it is in plain view from
  and tries again, as a person would. It used to give up ("could not get ... under the crosshair"), which made runs through
  rooms with characters fail at random.

## 1.10.3 - 2026-12-19

- A route's `until` step also ends when the segment's goal is reached. It used to sit out its whole timeout after the story
  had moved on: a minute of standing still in the middle of a recorded run.
- `kb route` and a verified draft bring a retired route with the same steps back. They said "added", but it stayed retired.

## 1.10.2 - 2026-12-19

- A new build no longer deletes an older one that a player still runs from. Windows kept only the files he had open, so the
  scenes he loaded later came up empty: a level without a floor, false failures in long tests.

## 1.10.1 - 2026-12-18

- Script-only patches work on Unity 6000.7 for real: 1.9.4 let DllCheck run on .NET 10 but still compiled it against .NET 8
  files, which 6000.7 does not bundle, so the first patch after the update failed. It now uses the .NET Unity bundles.

## 1.10.0 - 2026-12-18

- `agentplay.py record NAME start --sound` records the game's sound with the picture (AAC in the MP4). The player itself stays
  muted: the finished mix is copied before it is emptied, and kept to the picture's clock (silence while a scene loads).
- `agentplay.py wait JOB` no longer says "stopped from outside" about a job that is running: with Python from the Microsoft
  Store the process is called `python3.12.exe`, not `python.exe` as recorded.

## 1.9.4 - 2026-12-17

- The agent player build keeps every shader variant. Since Unity 6000.7 a player draws nothing for a material whose exact
  variant is missing, so the extra stripping (non-cascade main light shadows, LOD cross-fade, soft shadows off, cookies
  off) made every lit object invisible in scenes without realtime soft shadows or cookies: agent videos showed black rooms.
  `AgentPlayShaders` is now only the dry-run variant report.
- Script-only patches work with Unity 6000.7, which bundles only .NET 10: DllCheck runs with `rollForward: Major`.

## 1.9.3 - 2026-12-13

- Agent players are muted. The finished mix is emptied at the active AudioListener, so the game's own volume, fades and
  playback state stay as a player's. `agentplay.py start NAME --audio` plays the sound, for a check of the sound itself;
  a Content Studio take that records sound gets it back by itself while it runs.

## 1.9.2 - 2026-12-09

- The Virtual Commit picker reacts to keys at once. Records show immediately; drift, unlisted files, remote, version and
  a fetch load in small steps between key presses, and the commit plan of the current selection (with its review
  warnings) is built on a background thread as soon as the selection changes, so Enter shows the review and Y commits
  without waiting. A selection changed meanwhile restarts the build; Enter waits only for a build still running, with
  progress. Building a plan also runs far fewer git processes (one batched lookup per record instead of one per file):
  12 pending records plan in about 6 s instead of 31 s, and the picker opens in 0.5 s instead of 9 s.

## 1.9.1 - 2026-12-09

- Virtual commits no longer conflict when several agents' records touch the same files. Each file is merged on its own at
  commit time instead of applying a whole patch: two captures from the same folder keep the newer file whole (it already
  holds the older one's edits, which also stops a re-serialized line from being added twice); captures from different
  folders merge line by line, with the newer capture winning overlapping lines and binary files. A newer record committed
  before an older one, a file one record creates and another changes, and records based on a tree all commit now. Only a
  record whose saved snapshot is gone is skipped. Tests: `python Install~/tests/virtual-commit/test_virtual_commit.py`.

## 1.9.0 - 2026-11-30

- New module **Steam store page** (`steam-store`, off by default): `tools/steamstore/steamstore.py` and the `steam-store` skill.
  Steamworks has no API for store pages, so agents drive the partner site in a dedicated Chrome profile over its DevTools port.
  The person logs in once (`setup`), and the login is kept for every later change and every project on the computer.
  Commands: `status`, `open PAGE|URL` (shortcuts for every store editor tab, checked against a real account), `snapshot`
  (fields, buttons and links as numbered refs, with their values), `read`, `fill`, `paste` (Steam's rich text About editor,
  from BBCode), `select`, `check`, `click`, `upload`, `backup` (every field of the page, hidden languages too, as JSON),
  `shot`, `eval`, `page add`, `close`. `click` and `eval` refuse Publish, Revert, release and submit without
  `--allow-publish` (Revert Changes throws away all saved, unpublished work with no confirmation). The skill says what agents
  never touch (passwords, price, release, builds, payments) and `references/steamworks-pages.md` maps the pages.

## 1.8.9 - 2026-11-20

- Agent play attention no longer shakes or flips between two focus points. Turning is open loop: a virtual head eases toward
  the goal (critically damped) and only its movement is sent as mouse input, so the game's look smoothing and head bob cannot
  feed back into an oscillation (the old controller steered by the lagging, bobbing camera and overshot); the remaining error is
  corrected only once the view has settled, which also learns the real mouse gain and the game's pitch limits. Moving targets
  are low-passed with a small dead zone.
- Smarter choice: hotspots are tracked by what they point at (labels for one character merge), scores are smoothed with a
  grace period (a spot that blinks out of one sample is not dropped), a focus is held at least 1.6 s and given up only for a
  clearly better one, the point just left is not taken again for 4 s unless it became fresh, and boredom (instead of the fixed
  3 s rest that made it ping-pong on walks) makes it move on and stay away until something new happens there. The way it walks
  competes as a candidate. `observe`/`attention` report `held`, `switches` and a `jitter` count; tuning is in
  `AgentPlayAttention.Tuning`.
- Mouse calibration (`AgentPlayOps.Calibrate`) measures the nudge once the view has stopped turning, not 4 frames later: a game
  that smooths its look read short there (at 26 fps by 2-3x), so turns overshot. Attention also guards live: a view that turns
  clearly further than what was sent corrects the gain at once. Yaw is read from the view's right vector (`AgentPlayOps.ViewYaw`),
  defined even looking straight up or down.
- The point just left is taken again within 4 s only when it is critical (someone speaks, a live hazard) and became fresh since;
  fresh needs a weight jump of 0.3 (a new line from the one already looked at is not one).
- No more step-by-step turns: when the mouse gain was off, a turn fell short and was finished only after a fixed 0.45 s, in
  steps. Now the rest is corrected as soon as the view stops turning, and `attention` reports the `gain` it steers with.
- Calibration was spoiled by attention itself: `Calibrated` is true while calibrating, so attention steered during the
  measurement (a game read 2.7x the real pitch gain, so every turn upward covered a third and went up in steps). Attention now
  keeps off the mouse until calibration is done, a second caller (`aim`) waits for a running one, and each nudge is spread over 5
  frames and measured there and back after the view stops, accepted only when both agree (3 tries).
- Gain learning needs three agreeing readings: a single turn the game swallowed (a scripted look easing back ignores the mouse)
  or added to (a teleport, a stage reset) taught a wrong gain, which drifted 2.4x over two story sweeps and brought the steps
  back. The overshoot guard now only restarts the turn from where the view is.
- Hotspots at the same place (within 0.5 m: one head reached as a look target and as a head bone) count as one: they share
  boredom, are never switched to while looked at, and share the return block.

## 1.8.8 - 2026-11-16

- Skill `make-video-content`: a *Custom end screen (outro)* section (find what exists, copy the closest piece, size logos by the
  artwork inside the file, one layout per ratio, match an existing end card by measuring it, leave a trail in the project's
  marketing notes), and the intro says where to look for a project's marketing notes and art.

## 1.8.7 - 2026-11-16

- Agent play jobs: `agentplay.py --bg JOB <command>` runs any command detached (output in `Builds/AgentPlay/bg/JOB.txt`)
  and `agentplay.py wait JOB` blocks up to 9 min, prints only what is new and ends `RUNNING` (call again) or
  `ENDED JOB, exit N`. A full build or a full deep test outlasts an agent's tool time limit, and a sub-agent that ends its
  turn to wait is stopped; the docs, the `agent-playtest` skill and the testing rules say so.
- A build whose git package cannot be downloaded (a network or TLS hiccup) retries like a licensing timeout instead of
  failing at once.
- The docs no longer say a full build takes 2 to 3 min: as long as `info` says the last one took.

## 1.8.6 - 2026-11-16

- Agent play docs, the `agent-playtest` skill and AGENTS.md's testing line say when a `STALE` build needs a rebuild: only
  when the change list holds your files, code, scenes, prefabs or packages; other agents' lighting, textures or fonts
  alone do not (test the build as it is and say so), as TESTING.md already said. Saves a full build per test task.

## 1.8.5 - 2026-11-16

- AGENTS.md's testing line is shorter again (1.8.4 put a project's AGENTS.md over its 14000 byte budget); it still names
  the `agent-playtest` skill's path.

## 1.8.4 - 2026-11-16

- Agent play, from a sub-agent's first run of "walk through chapter X and test every door": the docs and the
  `agent-playtest` skill name the player `<tool>-<task>`, say every playtest and deep test runs its own standalone player,
  what to do when sections are not mastered (a plain playtest reports them), that knowledge base and coverage writes are
  expected test data, and real timings (`--only door` about 1 min a section); AGENTS.md gives the skill's path.
- Plain playtests pick a section's route by its chained record when it follows the section before (a route that wins
  alone but dies chained is no longer replayed).
- Deep tests: actions are named by the object's parent and name (doors told apart); an object already tried in the run is
  a `repeat`, reported apart from `skipped` (not worth it); a section whose story has already moved on is skipped with a
  note; sections without a player are skipped; reports and coverage record the build the player runs; the printout ends
  with the section notes and the held-back actions. The phone lists `repeat` under Skipped.
- `agentplay.py` prints line by line also into a file (background runs show progress).

## 1.8.3 - 2026-11-16

- Content Studio never drops a frame: every finished GPU readback is copied out in the frame it completes (its data
  expires after that frame; a strict in-order queue let some expire, so a take lost 2-3 frames and its layers drifted),
  then frames are written in order; a readback that fails repeats the layer's previous frame. Frame buffers are pooled.

## 1.8.2 - 2026-11-16

- Content Studio, after its first real use: the UI layer is matted from renders over black and white (exact straight
  alpha; URP writes camera alpha opaque); `probe` reports a character's bone, facing and size for framing; a take with a
  length stops on its last frame; per-format overrides for piece layouts (`formats`) and shot cameras (`cameraByFormat`);
  exports and publish normalise loudness to `defaults.loudness` (-14 LUFS); captions merge typewriter partials and drop
  `captionDrop` prompts; take metadata keeps its camera and canvases; image `pop` animates relative to the element's size.

## 1.8.1 - 2026-11-16

- Routes keep their chained record apart (`chain`: runs, wins, failures in a row): a segment played right after the one
  before prefers routes that won chained, and a route proven alone that failed chained is not picked for its solo record (a
  "stand still" chandelier route with 11 solo wins died twice chained before a route that walks out was tried).
- Help texts for the player name and `--no-record` of `playtest` and `deeptest`.

## 1.8.0 - 2026-11-16

- **Content Studio** (new module `content-studio`, off by default): agents make marketing video from the game.
  `tools/studio/studio.py` keeps shot recipes (where the game starts, camera, actions, length) and renders them from an agent
  player on fixed time steps at any size and aspect ratio, as layers: clean picture, UI with alpha (overlay canvases laid out
  for that aspect), game sound rendered offline in step, optional stem passes, events. Studio cameras: player, pose, face
  close-up, follow, keyframed path, hand-held shake. Quick ffmpeg exports (UI and sound as switches, platform sizes, outro),
  stills, contact sheets; reusable pieces (outro, sting, intro, overlay, lower third) placed by role; edit plans built into
  Blender video-editing projects (hand edits are never replaced silently) and rendered as they are; per-platform publish
  files with thumbnail, captions and post text. Player side: `ContentStudio` (`studio` op). Guide `CONTENT_STUDIO.md`, skill
  `make-video-content`, tests `Install~/tests/studio`.

## 1.7.0 - 2026-11-16

- **Documentation for agents, recipes first.** `AGENT_PLAY.md` and the `agent-playtest` skill open with a table that maps a
  request to its commands (play through chapter X, a perfect run, test every door, test everything, a walkthrough plus every
  door, a recorded check), the scope words, timings, and what to report (the printed verdict, findings and `VIEW` link; no
  opening of videos or files to check). New *Deep tests* section: what a deep test does, the control, every outcome, the smart
  skipping, coverage and the effects memory. Outdated passages fixed (aim, approach, the recorder, the dashboard). The skill's
  description names deep tests and "test every door" so agents find it.
- `deeptest --only REGEX`: every interactable whose name, path or prompt matches (`door`), and nothing else; each once per
  prompt per run (a door locked in one section and open in a later one is tried in both); moves and probes only with
  `--moves`; radius 30 m by default. A segment with `"deep": false` is skipped.
- Every playtest and deep test ends with a `VIEW` link to its report (the phone link when the dashboard is shared).
- `record start --source camera` (default `screen`).
- A proven route (3 or more wins, 70% or more) that fails once is played again before any repair; setup commands can carry
  `"unless": <condition>` (skipped when the game is already there).

## 1.6.3 - 2026-11-16

- A click, key, point or interact whose expected effect does not happen is pressed once more before the step fails (the game
  was not listening yet, e.g. a menu still fading in), as a player would.
- A playtest no longer crashes on a segment whose setup failed (no duration).

## 1.6.2 - 2026-11-16

- **Aiming like a hand.** `aim` (and `interact`) calibrates the mouse once per session (a small nudge per axis, measured),
  then steers a little every frame toward the point (at most 220 degrees a second, easing in, gentler after an overshoot)
  instead of large jumps from a gain re-learned every step, which whipped the camera around (a door interaction swung it
  between the door, the floor and the walls for 13 s). It stops the moment the object is under the crosshair. Attention uses
  the same calibration.
- Deep tests: a test point is the first quiet moment (a scene that plays by itself is let finish, as a player would); what
  happens anyway no longer forces a reset; item moves are matched as whole words (Pause is not "use"), CamelCase split
  (UseItem).
- `build --pin NAME=committed|REV`: builds one git package at another revision in the build copy only, when the working
  tree pins a commit that cannot be fetched (another agent's unpublished work); the build record and `info` say so.

## 1.6.1 - 2026-11-16

- Deep tests measure against a control: at each test point they first watch what happens when the player does nothing (the
  story moving on by itself, standing still being deadly), let the story settle before each action, and credit an action
  only with what does not happen anyway ("anyway" outcomes, which the effects memory does not learn from). Without it, a
  section whose scenes play on a timer credited every action with the story moving and every death.

## 1.6.0 - 2026-11-16

- **Clean videos.** Nothing is drawn over the video any more: the MP4 holds the picture only (the events stay in
  `captions.vtt` beside it), the dashboard and reports show no caption track and switch off subtitles inside older files, and
  a live panel under the player shows the section, the action and its result, the text on screen, where the player looks and
  findings at the playhead. `video recaption` strips the subtitles out of an older MP4.
- **A steady camera.** `aim` (and `interact`) waits while the game has the view (a scripted look, a dialog turning the view
  to the speaker) instead of fighting it, and turns at most 25 degrees a step; the mouse-gain learning ignores turns the game
  made (an inverted axis is accepted after three readings in a row); during an op's walk (an interact's approach) attention
  looks along the way; walking keys keep their direction until the way is clearly elsewhere (no flicker between W and W+D,
  which made a strafing camera lean back and forth).
- **Smart deep tests.** A shared effects memory (`coverage/_effects.json`: what each move did in which context, how each kind
  of object behaved, which areas were walked around; seeded from earlier deep tests) and a planner: item moves only with an
  item in hand; a move that did nothing twice in a context, or the same harmless thing in three sections, is not repeated;
  two of each kind of look-alike object, the rest only if those differ; kinds that behaved the same three times elsewhere
  are not retried; objects the running story points at go first; areas walked around are not probed again. Every skip has
  its reason (a Skipped tab on the phone); `--exhaustive` tries everything.

## 1.5.4 - 2026-11-16

- Deep tests: a softlock is a story that stops moving. The check waits for the story while it still moves (a slow scene,
  someone in the way) and retries the learned route from there; it only runs when the story went somewhere the learned
  routes and recent episodes never go (a story moving along its normal path needs no check), which made deep tests of
  sections whose start triggers a scene much faster.

## 1.5.3 - 2026-11-16

- Deep tests: an action the game interrupts (a scene starts on the way and takes the controls) is "busy", not a failure,
  and is tried once more from a clean start; the softlock check walks back to the section start and tries the learned route
  again before it reports a possible softlock (a warning to check in the video, not a confirmed bug).

## 1.5.2 - 2026-11-16

- Deep tests wait until the player has control before each action (a scripted look or placement after a reset made the
  interact fail where a player would simply wait), and only usable objects (and the target) count as changed: what the
  player carries sways with every step.

## 1.5.1 - 2026-11-16

- The harness `wait` waits in real time: game time stops while a game is paused, so a wait with the pause menu open never
  ended and every command after it hung.
- Deep tests: an action that leaves the game paused is a finding (`paused`), and the menu is closed before going on; the
  pause test waits on the tool's side.

## 1.5.0 - 2026-11-16

- **Deep tests** (`agentplay.py deeptest NAME --scope S`): the second kind of play-testing. A playtest finishes the game; a
  deep test tries everything in each section with real inputs: every interactable in reach, an item in hand on the other
  interactables, every move of the project's input map (`Assets/**/*.inputactions`; held while walking for sprint and
  crouch; pause opened and closed), walking probes in 8 directions; `--states all` also at each story state of the learned
  route. Each action is classified (error, death, fell, story, held, changed, moved, blocked, failed, nothing); a story change
  gets a softlock check (the learned route must still finish the section). It resets to the section start after anything
  that changes the story, the item in hand or the player's life. Coverage is shared in `<knowledgeDir>/coverage/` (skipped on
  the same build, retested on a new one). Report with one video (a caption per action) in the Playtests list; the phone shows
  every action, filtered by problems, each one tap away in the video. `agentplay.json` `"deepMoves"` adds moves.

## 1.4.6 - 2026-11-16

- **Walking keys follow the body.** `KeyWalk` picks W/A/S/D relative to the player's body (first-person controllers move
  relative to it), not the camera: while the game turns the camera itself (a reveal, a scripted look) camera-relative keys
  walked the wrong way. `AgentPlayOps.MoveForward` overrides it for a game whose keys follow the camera.
- `AgentPlayOps.Dying` (project hook): a walk stops with "the player died" instead of walking on from the respawn; walk
  results carry `frozenSpan` (when, within the walk, the game held the player).
- **Learning "earlier".** Episodes record the story states after their last step (`states`); a playtest row says how its
  segment ended (`lastRunning`). When a chained segment dies, the segment before gets a variant that walks to where the
  dying segment starts when played alone, during that last story state: tried on the next run even over a winning route
  (`prior` 1.0). A hazard that is already falling when its segment starts can only be escaped earlier.
- Episodes keep the start and the end of each walk's trail.

## 1.4.5 - 2026-11-16

- An attempt in which the player died fails even when the story went on after the respawn (it used to count as a win, so
  a route that got the player killed could be mastered and nothing was learned from the death).

## 1.4.4 - 2026-11-16

- Walks measure progress as getting closer to the next corner, so jittering against a wall or a door frame reports
  "blocked" after 2 s instead of using up the timeout.
- Episodes keep the end of each walk's trail and its corners (they were cut off with the rest of long results).

## 1.4.3 - 2026-11-16

- A walk stops with a reason when the player is moved away (a death, a teleport) instead of walking on from the respawn.
- `walk {direct: true}`: the straight line instead of the shortest path (a project walker honours it): a player keeps to a
  lane beside a hazard; the shortest path can cut through it.
- Learning: a death on a walk makes a "walk the straight line" repair, tried first; when a segment's live routes are full,
  routes that never won after two runs retire to make room for new repairs (they used to block learning).

## 1.4.2 - 2026-11-16

- Walk results carry `path` (the corners walked) and `trail` (where the player was every half second), so a death or a
  block can be placed exactly.

## 1.4.1 - 2026-11-16

- **Agent players run in a real window by default** (opened without taking the keyboard focus): batch mode presents no
  screen, so overlay UI was never drawn and pictures and videos could not show it. `start --batchmode` keeps the old
  windowless mode for quick logic checks.
- Agent players keep the game's own frame pacing (its vSync and target frame rate) instead of a forced 30 fps;
  `start --fps N` caps it when an agent needs to (many players at once).
- `KeyWalk` keeps to the line between path corners (pure pursuit), so the 8 key directions never drift it off a narrow
  lane while the view looks elsewhere (a hammer beside the side lane).

## 1.4.0 - 2026-11-15

- **Recordings show what the player sees.** The recorder captures the finished screen at the end of each frame: every
  camera, the overlay UI (dialog boxes, prompts, menus, loading screens), zooms and effects. It used to re-render the player
  camera alone, so overlay UI never appeared and a view the game changed could differ. `record {source: "camera"}` keeps
  the old way for a picture of one camera; recording.json says which (`source`).
- **Agents walk with real keys.** `AgentPlayOps.KeyWalk`: W, A, S and D for the way to the next corner, relative to where
  the camera looks, so the game's own movement applies (speed, collisions, movement locks). While the game holds the player
  still (a hook says so) the walk waits like a person instead of moving them anyway; `frozen` in the result says how long.
  `run: true` holds Left Shift. The default walker uses it; the old mouse-steering walker is `MouseSteerWalk`.
- Attention looks along the way the walker is about to go (`AgentPlayAttention.Heading`), so the player faces where it
  walks before it moves.
- Learning: a segment that wins alone but fails or dies chained is first retried from where it starts when played alone
  (hand-off repair, tried before the other repairs); segments remember that start (`startPos`). No repairs are made from a
  failure right after a story jump in a run (the game may still be in a death screen).

## 1.3.8 - 2026-11-15

- Playtests: a segment the story already went through by itself (the segment before ended past its start, e.g. a checkpoint
  that resolves at once) counts as played and chained, instead of jumping the story back to replay it out of order.

## 1.3.7 - 2026-11-15

- **Perfect play-throughs**: `playtest --until-perfect N` plays the scope chained from its first segment, again and again,
  every run recorded; between runs it learns from what failed in the chain (win-stay/UCB route choice, lessons, repair
  variants, exploring on from where the run left the game) and stops at the first perfect run: every segment passed on a
  learned route, chained, no deaths, no new errors. Reports get `perfect`, `imperfect` (the reasons) and `series` (run n of
  N); the verdict reads `PERFECT: ...`; the phone app marks perfect runs and numbers the runs.
- **`point` op** for menus and pointer UIs: glides the virtual mouse over an object as the camera sees it (or a UI element,
  or a screen point), then clicks n times, aiming again before each click. Without a player, ops use the main camera, else
  the camera that draws last, and object lookups prefer what is nearest that camera.
- `explore(..., setup=False)` explores from wherever the game is (used by chained runs).

## 1.3.6 - 2026-11-15

- Attention captions read naturally: "looks where it walks", "the game has the view", "looks at Niko (speaking)".

## 1.3.5 - 2026-11-15

- **Agents look like players** (`AgentPlayAttention`, on by default in every agent player): along the way they walk, and when
  something happens at the most important hotspot (the project's `AgentPlayAttention.Hotspots`: who speaks, a hazard that is
  live, what a story step that just began points at), then back at the way. Real mouse movement, smooth turns, a minimum dwell,
  glances back at the way on long walks, nothing behind walls or behind the walk unless critical; it waits while the game drives
  the view (`AgentPlayAttention.GameHasView`), while an op aims or takes a picture, or when the view stops answering. New op
  `attention` (mode auto|movement|off, focus an object for a while, clear); `status.looking`, `observe.attention`, and a "look"
  caption in recordings ("looks at ..."). `-agent-attention off|movement|auto` on the player command line. Rule in TESTING.md.

## 1.3.4 - 2026-11-15

- **A phone app for the dashboard** (`agentplay_mobile.html`): phones opening the dashboard (or `/m`) get a phone-first app instead
  of the desktop page (`?desktop=1` still asks for it): bottom tab bar, list-to-detail screens, normal page scrolling, large tap
  targets, nothing wider than the screen. A playtest pins its video at the top with the segment "tape" under it (tap anywhere to
  jump) and a line that says what the bot does or what the screen shows at that moment (captions stay off on the small video);
  every segment is a card with a thumbnail of its start that plays from there and lights up while it plays; findings jump to
  their time. Learning shows mastery per chapter, each segment's route steps, the needs-agent diagnosis, lessons and runs.
  Checked as an iPhone 13 (Playwright): every screen, seeking from cards and the tape, no sideways overflow, no console errors.
- `serve --restart` restarts the background server (after a tools update) and keeps the tunnel, so a shared link stays valid.
  `/api/status` tells the page whether the viewer is local or remote.

## 1.3.3 - 2026-11-15

- **See it from a phone.** `agentplay.py serve --detach --tunnel` also opens a Cloudflare quick tunnel (no account; cloudflared
  is downloaded once into `Builds/AgentPlay/_tools`) and prints a secret share link. Requests from elsewhere need its key
  (once, then an HttpOnly cookie) and are view only (`--allow-control` lets them record and send commands); the computer
  itself needs no key. `serve --status` prints the link again; `serve --stop` closes the server and the tunnel. `--share`
  alone keys remote requests for your own tunnel or proxy.
- Dashboard and report fit a phone: the header wraps with scrollable tabs, segment blocks shrink to slivers.

## 1.3.2 - 2026-11-15

- Playtest pacing is judged only on segments the bot played (an unlearned segment's wait is not a pacing problem); the
  "mostly waiting" finding is no longer raised for them. `agentplay.py playtest-report ID` recomputes scores and findings.
- Captions leave out the learner's own zero-wait checks (`until ... timeout=0`); `agentplay.py video recaption ID` rebuilds an
  existing video's captions and swaps its subtitle track.

## 1.3.1 - 2026-11-15

Fixes from the first real learning runs (a whole game, 39 segments):
- Replays treat a route as story-state -> action pairs: a step waits for its learned state, but when the story is already in a
  later step's state it jumps there instead of waiting for the past. A step whose op reports failure while the story moves on
  (walking into the NPC it had to reach) counts as done.
- Win-stay, lose-shift route choice: a route on a winning streak is replayed until mastered; UCB only after a loss or while
  faster variants are tried. Every failure kind also offers a "drop the step" variant (ablation of steps that only looked
  useful); repairs stop at 6 live routes and the oldest retired routes are forgotten beyond 16.
- The explorer reads the screen ("Click LMB to continue" -> click, "Press E" -> key) and no longer counts interaction prompt
  text as progress; steps that only changed a detail or failed while the story moved are learned as optional.
- `learn --from-draft` keeps every deliberate, successful agent step (a sidestep out of a hazard shows no effect) and writes
  each mistake as a lesson with what the agent was trying.
- Dashboard: the needs-agent diagnosis on a segment's page; routes in the server's best-first order; no stray "null".

## 1.3.0 - 2026-11-15

- **Gameplay video.** `agentplay.py record NAME start|mark|snap|status|stop`: the new `AgentPlayRecorder` renders the player's
  camera, reads it back from the GPU without a stall and streams it into ffmpeg on a worker thread (constant frame rate, so a
  hitch keeps real time), with a JPEG keyframe every 2 s and an event log (every op, its result, marks, stage labels, on-screen
  text). `stop` stores a fast-start MP4 with those events as a captions track, WebVTT, chapters and a contact sheet in
  `Builds/AgentPlay/videos/<id>/`. `agentplay.py video list|info|sheet|frame|events|open|prune`. Without ffmpeg: JPEG frames and
  an MJPEG AVI. A crashed player's recording is kept when its folder is reused.
- **Shared ops for every harness** (`AgentPlayOps`): `observe` (objects near, crosshair target, screen text, project hints),
  `aim` (closed-loop mouse aim), `interact` (walk close, aim, check the crosshair target, press or hold), `approach`, `until`
  (condition language `AgentPlayConditions`, extensible), `record`, `screen`, `perf`. `AgentPlayInput` is the one virtual keyboard
  and mouse. A project with its own harness plugs them in with a few calls and gives them its hands (walker, interactor,
  interactables, hints).
- **Learning playtests** (`agentplay.py learn`, `playtest`, `observe`, `step`, `draft`, `kb`, `segments`): bots learn segments
  by exploring (hint-driven autopilot with a value table per story state, so a mistake is made once), replaying with
  human-like noise, repairing failed steps into route variants chosen by UCB1, and optimizing mastered routes. Everything goes
  into a shared, committed knowledge base (`AgentPlayKnowledge/`, locked and merged per segment) that later agents start from.
  `playtest` chains the learned routes through a scope, records one video and writes `report.html`/`report.json` with a verdict,
  quality scores and findings at their video times. Parallel worker players (`--workers`).
- **Dashboard and HTTP API**: `agentplay.py serve [--detach] [--open]` on localhost: playtests, videos (captions, event timeline,
  keyframes), knowledge and players (record, send); JSON API for agents and tools.
- New skill `agent-playtest`; `AGENT_PLAY.md` documents video, shared ops, learning and the API.

## 1.2.1 - 2026-11-12

- **Virtual commits no longer keep their patch files forever.** Each record stored a full binary patch of every file in it under
  `.git/agent-commits/patches/`, and nothing ever deleted it; one project's store grew to 14 GB. The patch is only read while a
  record is pending, so it is now deleted when the record is committed (finalize) or discarded (command or picker), and every
  `prepare` also sweeps the patches of already applied or discarded records (leftovers from older versions or a crash). Pending
  records are never touched. Records, commits and history are unchanged.

## 1.2.0 - 2026-11-12

- New opt-in module **Production planner skill** (`planner`): the `do-task` skill. Give an agent a card id or title from the
  production plan and it reads the card (definition of done, steps, why, estimate), moves it to its board's Now or Doing
  column (`pm begin`, planner 2026-11-12 or later), does and verifies the work under the project's rules, ticks its steps,
  reports, and ticks the card off with `pm done` once you confirm. Installed
  into the same skill folders as the other skills; enable it with `install.py --enable planner` or in Tools ▸ Agentic Tools.

## 1.1.0 - 2026-11-09

- Tools ▸ Agent Task Board ▸ Open Board: one click opens the task board in the browser, starting the board server hidden in
  the background if it is not running (a server already open from a terminal, `task-board.bat` or another project is reused).
  Also **Stop Board Server** (stops a server started from the menu) and **Show Task Board Folder**. Needs the Agent Task Board
  module installed and Python 3.9+; without the module it offers to open Tools ▸ Agentic Tools.

## 1.0.1 - 2026-11-08

- Virtual commits: `agent-commit.ps1` builds file paths with the platform's separator, so `prepare` also registers new files
  on Linux and macOS (cloud sessions); Windows is unchanged.

## 1.0.0 - 2026-11-08

- First release, gathered from BlahBlahFamilyV6 (rules, virtual commits, agent play, MCP tools, skills) and Graphmat (Agent Task Board).
- Tools ▸ Agentic Tools window and `Install~/install.py`: modules, rule blocks injected next to a project's own rules, conflict
  detection for hand edits, automatic update on editor load when the package version changes, uninstall.
- Generic `AgentPlayHarness` with project ops (`RegisterOp`), status extras and a save-folder hook; `agentplay.py` reads
  `agentplay.json` and loads project commands from `agentplay_project.py`.
