## Live check: determinism and recording (branch nt-determinism, 2026-11-30)

Built offline, not yet run in the game. Code: `fnv_mcp/fnv_determinism.py`, `fnv_mcp/fnv_replay.py` (verify), tool
wiring in `fnv_mcp/fnv_live_tools.py`, session switch in `fnv_mcp/fnv_session.py`. Every engine function and offset
these actions use is in `fnv_facts.DETERMINISM_FACTS` with `live: pending`; this check settles them. Unit tests:
`tests/test_determinism.py`.

### Setup

1. From `bridge`, with this branch checked out: the registered `fnv` server (it reloads from the checkout), or an
   in-process script (`Client(make_server(Project.load(...)))`) in the app's Terminal panel. Not both at once: the
   companion pipe has one instance.
2. A throwaway test save (never a real save) in an exterior with NPCs around, such as Goodsprings. The project's
   `fnv.engine_control` must be `full` (the timeline, draws and replay install hooks or step the gate).
3. `fnv_status` says the game is in game. `fnv_hooks action=list` shows no hook labelled `tl.*` or `fnvmcp_rng`.

Write down each answer's `verdict`, the fields named below and the frame numbers.

### 1. fnv_wait_for settled

| Step | Call | Pass |
|---|---|---|
| 1a | `fnv_wait_for settled=true` | `met: true` within a few seconds, `frames: 30`, `cells` 9 or more outside (1 inside), `referencesWithout3D.count` small and stable, `queuedReferences` a number or null. |
| 1b | `fnv_console command="coc GSProspectorSaloonInterior"` and at once `fnv_wait_for settled=true timeout=60` | `rounds` above 1 or `seconds` clearly longer than 1a; then `met: true`. A photo (`fnv_photo`) right after shows the room fully drawn. |
| 1c | `fnv_wait_for settled=true frames=600 timeout=3` | `WAIT_TIMEOUT` whose message names a condition ("ran out of time" at least) and data `notSettled`. |
| 1d | `fnv_wait_for settled=true seconds=2` | Refused: "settled takes frames (the quiet window) only". |

Settles: `IOManager in-flight count` (0x01202D98 +0x18: must read 0 when idle and above 0 during the coc in 1b; read it
with `fnv_mem_read address=0x01202D98` then +0x18 during a load), `TESObjectCELL.state` (+0x26 is 6 for every
attached cell in 1a), `TESObjectREFR::Get3D` slot 116 (no crash, references in view report 3D), `ModelLoader queued
reference map` (+0x3C count: only reported; note whether it falls to 0 after 1b, if not, the offset is wrong and stays
pending), `loading flag and menu mode`.

### 2. fnv_events timeline

| Step | Call | Pass |
|---|---|---|
| 2a | `fnv_session action=start` | Its result's `timeline.on` lists the 6 default kinds (stage_command, stage, quest_enabled, activate, death, cell_attach); `fnv_hooks action=list` shows 6 `tl.*` hooks. Then `fnv_selftest`: the `TESObjectREFR::Activate` hooks row is `ok` ("carries the companion's own hook tl.activate"), not degraded. |
| 2a2 | `fnv_events action=timeline_start kinds=["package","combat_start","combat_stop","combat_target","dialogue"]` (needed by 2d and the package rows) | `kinds` lists 11; `skipped` empty. |
| 2b | Walk to a door and open it: `fnv_ui_do` or `fnv_input key=E` facing it. Then `fnv_events action=timeline kinds=["activate"]` | One `activate` row: `subject` the player (form id 00000014), `object` the door. |
| 2c | `fnv_console command="setstage <a test quest of a test plugin> 10"`, then a quest script that runs `SetStage` (any test plugin with a stage set from a script, e.g. fnv_spec quest with a script). `fnv_events action=timeline quest=<its EditorID>` | A `stage` row with `value: 10` from the console (no `script`), and one from the script with `issuedBy: "script command SetStage"` and `script` naming the script and an offset. |
| 2d | `fnv_console command="<NPC ref>.kill"`; read `kinds=["death","combat_stop"]` | A `death` row whose subject is the NPC. |
| 2e | `fnv_events action=timeline_stop kinds=["package","combat_start","combat_stop","combat_target","dialogue"]` (back to the 6 defaults), then `fnv_profile action=frame seconds=5` | `notInstalled` is null (all 18 subsystems hooked) and `timelinePaused` is null: the default timeline leaves enough slots. Write down `msPerFrame` (A). `fnv_events action=timeline`: note `overhead.boundMicrosecondsPerFrame` (B). |
| 2e2 | `fnv_events action=timeline_stop`, then `fnv_profile action=frame seconds=5` | `msPerFrame` (C). Pass: A - C is at most about B / 1000 ms plus noise (run each twice; the spread of the two C runs is the noise), and under 1 percent of C. |
| 2e3 | `fnv_events action=timeline_start kinds=[<all 15 kinds>]`, then `fnv_profile action=frame` | `notInstalled` null; `timelinePaused` lists the kinds with `restored: true`; `fnv_hooks action=list` shows the 15 `tl.*` hooks again; `fnv_events action=timeline` has a `gaps` entry by "fnv_profile frame" with its from and to frames. Then `fnv_trace` on `TESObjectREFR::Activate`: refused ALREADY_HOOKED, and the message ends with `fnv_events action=timeline_stop kinds=[activate]`. |
| 2f | `fnv_events action=timeline_stop` | `fnv_hooks action=list` shows no `tl.*` hook; `fnv_events action=timeline` answers `TIMELINE_OFF`. |
| 2g | Set `"timeline": false` under `fnv` in the project file, `fnv_session action=start` | Result says the timeline is off because of the project; no `tl.*` hooks. Set it back afterwards. |

Settles: `TESQuest::SetStage` 0x0060D510 (still only probable: a row per stage change proves the entry and that ecx is
the quest and arg 1 the stage), `Cmd_SetStage_Execute` argument layout (script = arg 4, offset = *arg 7),
`TESObjectREFR::Activate` (ecx object, arg 1 the activator), `BaseProcess::SetCurrentPackageAndTarget`,
`CombatController::*`, `Actor::Kill` (probable), `TESObjectCELL::AttachToWorld`/`Detach`, `Actor::InitiateDialogue`,
the quest flag setters, and the per-call cost bound `COST_US_BOUND` (2 us).

### 3. fnv_rng draws

| Step | Call | Pass |
|---|---|---|
| 3a | `fnv_rng action=draws frames=120` while NPCs are near | `draws` above 0; `byCaller` names engine functions (AI, combat, leveled lists...); `instances` holds the BSRandom instance; `coverage.live` says pending. |
| 3b | `fnv_rng action=draws frames=60` while the player opens a container that holds a leveled list (first time) | A leveled list function among `byCaller`. |
| 3c | `fnv_rng action=state` before and after 3a | The index (mti) moved by `draws` modulo 624 (plus 624 per regeneration). |
| 3d | `fnv_hooks action=list` after 3a | No `fnvmcp_rng` hook left. |

Settles: `MersenneTwister::GetRandomUInt` 0x00AA5230 (decomp name only), that every draw goes through it (3c: the
index moves exactly by the counted draws, else a draw path is missed), `MersenneTwister.mti` (+0x9C8), `BSRandom::
QInstance`, `second MersenneTwister pointer` 0x011C57F8 (whether draws come from it), `RNG helpers that reach
0x00AA5230` (each helper seen in `byCaller` stack walks is confirmed; the others stay pending).

### 4. fnv_replay verify

| Step | Call | Pass |
|---|---|---|
| 4a | `fnv_replay action=record name=lc seed=1234`; then three `fnv_input` moves and an activation over about 5 s; `fnv_replay action=stop` | Answer has `fingerprintRun: "record"`. |
| 4b | `fnv_replay action=verify name=lc` | Two plays; `same: true` or a named `firstFrame` / `firstEntity`. Without NPC combat nearby a match is expected. |
| 4c | `fnv_replay action=verify name=lc against=record` | Compares one play with the record run; `drawsAtFrame.complete` may be false (record ring). |
| 4d | Edit the replay so one job moves 30 frames later, `verify name=lc` against record | `firstFrame.offset` near that job's frame; `drawsAtFrame.differ` lists callers. |
| 4e | `fnv_time action=release` | The game runs freely again. |

Settles: the fingerprint sampler program (`fingerprint_program`: Calendar 0x011DE7B8 +16/+12/+0x24, player position
+0x30, ProcessLists 0x011E0E80 heads/tails, mti), `ProcessLists object array` (+0x08), and whether seeded replay is
frame-exact in this game (if 4b never matches with no NPCs, write down the first field that differs).

### Afterwards

Run `fnv_hooks action=list` (nothing from this check left), `fnv_time action=status` (gate released). Move each fact
that passed from `live: pending` to `live: seen <date>` in `fnv_facts.DETERMINISM_FACTS`.

## Live results (2026-11-30, MO2 Dev profile, Doc Mitchell's house, Goodsprings, GSProspectorSaloonInterior, GSGeneralStore)

- `fnv_console` takes `line`, not `command` (steps 1b, 2c, 2d). A ref command is `line="kill" ref=<form id>`.
- 1: settled met after every coc (rounds 2-4 for a new exterior, 25 cells, 200 references checked). A coc from an
  exterior into an interior waited 60 s on "cells not attached": the old exterior grid stays in TES, detached. Fixed:
  inside, only the interior counts. The answer now has `referencesChecked`. IOManager +0x18 read 0 idle, 1 (interior)
  and up to 6 (exterior) during a coc. `queuedReferences` read 0 always, during loads too: still pending.
- 2: all PASS after two fixes: `quest=`/`ref=` given as an EditorID matched nothing (plugin quests decode with a form
  id only; the filter now resolves the name), and overhead read across server processes counted all calls as one
  frame (now `notMeasured`). Frame time cannot show the timeline's cost (vsync: 16.1 ms on and off); a record hook on
  ScriptRunner::EvaluateLine (430 calls a frame) cost 0.13-0.16 us a call. Combat kinds were not seen (startcombat
  did not start combat).
- 3b: a container's leveled list is rolled when its cell loads, not when it opens. Use `player.additem <LVLI>` during
  draws: rolls show as TESLeveledList::CalculateCurrentForm once 0x00487F50 is a helper (it was charged as
  "DialogueRandom"). 3c is exact only under the frame gate (index moved by the counted draws for up to 120 frames).
- 4: record's stop hung (the sampler read loop never ended while the game ran): fixed. verify now plays with a fixed
  60 fps step and holds the gate before seeding. Two plays in Goodsprings still differ from frame 1 (actor positions
  differ at offset 0, game time at frame 1): the frames between the end of the load and the gate hold are not
  controlled. 4c/4d run, but with that early difference a shifted job cannot be seen.
