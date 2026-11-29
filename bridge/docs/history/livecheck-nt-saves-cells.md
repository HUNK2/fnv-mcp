# Live check: branch nt-saves-cells (TOOL-BUILD-PLAN task 4)

New actions: `fnv_script_instances why`, `fnv_test_save gate`, `fnv_cell_grid reset` / `stream`,
`fnv_form pending`, `fnv_form_live_diff plugin=`, `fnv_save_inspect check` and `fnv_save_inspect baseline`. Every fact these actions add to
`bridge/fnv_mcp/fnv_facts.py` is marked `live: pending`. When a check below passes, set `live` on the facts it names
to the date and the check number (for example `'live': '2026-12-01 check 3'`).

## Before you start

- Run this branch's server. Drive it in-process from `bridge`, in the app's Terminal panel, or use the registered
  server pointed at this worktree. Never use both at once, because the companion pipe has one instance.
- Use the **dev profile**. Saves: **only test saves made by `fnv_test_save`** (files named `fnvmcp_test_*`).
  Never load, check, overwrite or delete anything else in `Documents\My Games\FalloutNV\Saves`.
- `fnv_status` must say the game is in gameplay. The act checks (check 5) need `fnv.engine_control` set to `full` in
  the project file. Set it back to `read` afterwards.
- Start from a test save: run `fnv_test_save action=save name=lc_start`. The result must have a `baseline` field
  (see check 9). Its value is a dict, or null if the plugin index is not built.

## 1. `fnv_script_instances why`: a quest that runs

Call `fnv_script_instances action=why of=VMS01` (any quest with a script that the quest list shows running works
instead; pick one from `fnv_script_instances` without `of`).

Pass:
- `verdict` says it runs.
- `firstFailing` is null.
- `gates` lists, in order: scripts are on, quest is running, compiled code, delay. Each gate has a `value`.
- The delay `value` is a float, usually 0 or a few seconds.

Settles: `TES::RunScripts`, `Script::GetProcessScripts.flag`, `TESQuest.flags.enabled`, `Script.header.dataSize`,
`Script.header.isQuest`, `Script.delayLeft`.

## 2. `fnv_script_instances why`: gates that fail

1. Quest stopped: run `fnv_console line="StopQuest VMS01"`, then `fnv_script_instances action=why of=VMS01`.
   Pass: `firstFailing` names the "quest is running" gate.
   Then run `fnv_console line="StartQuest VMS01"`, or load `lc_start` (`fnv_test_save action=load name=lc_start`).
2. Scripts off: run `fnv_console line="ToggleScripts"` (TS), then call why again.
   Pass: `firstFailing` is the "scripts are on" gate. Then run `ToggleScripts` again, and check that a new why
   passes.
3. A ref in the loaded cells that has a script: pick one from `fnv_script_instances` (an entry with a `ref`), and
   call `fnv_script_instances action=why of=<that ref id>`.
   Pass: `target.kind` is `ref`, and `target.cell` is the cell that `fnv_ref` shows for it. Also,
   `firstFailing` is null.
4. The same ref after `fnv_console line="Disable" ref=<id>`, then why.
   Pass: the "has 3D or is disabled" gate still passes, which the decomp predicts: TESObjectCELL::RunScripts runs
   disabled refs. If it fails instead, record that, because it would contradict the decomp. Then run
   `Enable` on the ref.
5. A ref in a cell that is not attached: after moving two or more cells away (`fnv_move`, or `coc` to an
   interior), call why on the ref from step 3.
6. A dead NPC in low process: kill an NPC (`fnv_console line="Kill" ref=<id>`) that has an object script, move a
   cell or two away so that it leaves high process, and call why on it.
   Pass: the actor gate row is present, with `passed` null and a reason that says it is not modelled (log date,
   process level). The tool must report null, not a pass or a fail.
   Pass: `firstFailing` is the "in an attached cell" gate.

Settles: `TESObjectCELL.loadedData.scriptedRefs`, `TESObjectCELL.RunScripts.3dOrDisabled`,
`TESObjectREFR.parentCell`, `TESObjectCELL.IsAttached` and `TESObjectREFR::RunScript`.

## 3. `fnv_test_save gate`

1. Normal gameplay: call `fnv_test_save action=gate`.
   Pass: `allowed` is true and `firstFailing` is null. Each row of `conditions` has a value.
2. In dialogue: talk to any NPC (`fnv_dialogue` or `fnv_ui_do`), then call gate.
   Pass: `allowed` is false, `firstFailing` names the top-menu condition, and the stack value is the
   dialogue menu's id (1009).
3. Pause menu: open it (Escape, `fnv_input key=Escape`), then call gate.
   Pass: `allowed` is true, because the start menu flag lets the save through.
4. Run `fnv_test_save action=save name=lc_refused` while in dialogue (step 2).
   Pass: the error is SAVE_FAILED, it holds the gate evidence, and its Next line says `fnv_test_save action=gate`.

Settles: `TESSaveLoadGame::GetSavingAllowed`, `Actor.lifeState`, `PlayerCharacter.underAIControl`,
`StartMenu.flags` and `InterfaceManager.enterStack`.

## 4. `fnv_cell_grid reset` (read)

1. Go into an interior (`fnv_console line="coc GSDocMitchellHouse"`), come back out, and call
   `fnv_cell_grid action=reset cell=GSDocMitchellHouse`.
   Pass:
   - `detachTime` is a whole number near `floor(GameDaysPassed * 24)` (`fnv_globals` GameDaysPassed).
   - `iHoursToRespawnCell` is the setting (default 72).
   - `rule.resets` is false.
2. Call `fnv_console line="Set GameDaysPassed to <current + 4>"`, then reset again.
   Pass: `rule.resets` is true, and `hoursSinceDetach` is more than 72.
3. A cell whose encounter zone never resets (if one is known), or any exterior cell.
   Pass: `encounterZone` is filled in, and `rule.why` names the zone rule.

Settles: `TESObjectCELL::HandleExpiredReferences`, `TESObjectCELL.extraList`, `ExtraDetachTime.hours`,
`iHoursToRespawnCell`, `TESObjectCELL.worldspace` and `BGSEncounterZone`.

## 5. `fnv_cell_grid reset force=true` (act)

This needs `engine_control full`.

1. Call `fnv_cell_grid action=reset cell=GSDocMitchellHouse force=true`.
   Pass:
   - `detachTimeAfter` is 4294967295 (0xFFFFFFFF).
   - `fnv_journal` shows a `cell_reset` entry, state done, with an undo of op `cell_detach`.
2. Move an item in that cell, leave it, call force, and enter the cell again (`coc`).
   Pass: the cell resets (a trace on TESObjectCELL::HandleExpiredReferences 0x0054DF30 returns true on the attach).
   An item moved by hand is **not** put back: the reset respawns actors, doors and the containers that respawn,
   not a moved clutter item (2026-11-30: a hammer moved in Doc Mitchell's house stayed where it was).
3. Call force again, then run `fnv_undo` on the new journal entry **before** leaving the cell. Then call reset
   (read).
   Pass: `detachTime` is the old value again.
4. Call force, leave the cell and enter it again (it resets), then run `fnv_undo` on that entry.
   Pass: the undo is refused with a reason ("already reset" or "another object"), nothing is written, and the game
   keeps running.
5. Call force, load the test save `lc_start` (`fnv_test_save action=load name=lc_start`), then run `fnv_undo` on that
   entry.
   Pass: the undo is refused (another game state, or the cell is another object). Nothing is written.

Settles: `Cmd_ResetInterior_Execute` (that the detach time becomes -1).

## 6. `fnv_cell_grid stream`

1. Standing still in an exterior: call `fnv_cell_grid action=stream`.
   Pass: the result has a verdict and `rows` (it may be empty) with `countsByClass`.
2. Call `fnv_cell_grid action=stream limit=2 offset=1`.
   Pass: the result has at most 2 rows, `offset` is 1, and `total` equals the total of step 1.
3. Right after a long move (`fnv_console line="coc GoodspringsExterior"`, or `player.moveto` to a far marker), call
   stream at once.
   Pass:
   - The rows include ExteriorCellLoaderTask entries labelled `ExteriorCellLoaderTask for cell ( x, y )`, whose
     x and y are near the player's new grid cell (`fnv_cell_grid` grid).
   - Some rows have `pending` set to true.
   - A call a few seconds later shows fewer rows, or none.
   - `truncatedClasses` lists any class that hit the 300-object scan cap. `countsByClass` is null for a class the
     scan cannot read.

Settles: `ExteriorCellLoaderTask` (the layout of the load data, and the task state field at +0x0C). If `pending`
never changes, record it: the state field is the weakest fact here.

2026-11-30: no ExteriorCellLoaderTask row was seen after coc and long SetPos moves (count 0 each time; a scan takes
about 2.6 s, so short-lived tasks may be gone before it runs). The fact stays pending. Do not repeat long
`player.SetPos` jumps with hostile actors near: the game crashed once in
HighProcessWorker::ProcessDetectionStateLists 0x008F6434 after them.

## 7. `fnv_form pending`

1. Call `fnv_form action=pending form=<a MISC base form that nothing has changed>`.
   Pass: `writtenAtNextSave` is false.
2. Change the form so that the engine flags it. A base edit through NVSE (`SetValue`) sets no change flag
   (2026-11-30: pending stayed false), so use a ref instead: `fnv_console line="SetPos X <x+50>" ref=<a clutter
   ref>`, then call pending on the ref.
   Pass: `changed` includes `moved` (flag 0x2), and `writtenAtNextSave` is true.
3. Run `fnv_test_save action=save name=lc_pending`, then call
   `fnv_save_inspect save=<path of fnvmcp_test_lc_pending.fos> forms=[<that form id>]`.
   Pass: the form is in the changed-form table, with the same flag names.

Settles: `BGSSaveLoadGame.formChanges` (the location of the map and the flags in the record at +0).

## 8. `fnv_form_live_diff plugin=`

1. Call `fnv_form_live_diff plugin=<a small plugin with refs in the current cell>`, for example a test plugin built
   with fnv_spec and installed in the dev profile.
   Pass:
   - `rows` is sorted missing, changed, overridden, not loaded, not compared, same.
   - Its refs in the loaded cells show `same`.
   - Its refs in cells that are not loaded show `not loaded`, never `missing`. Only a persistent ref that is not
     in memory is `missing`.
   - NPCs placed by the plugin that have walked show `same` (or overridden), with a `walked` field.
   - `truncated` is false, and `limit=2 offset=2` gives at most 2 rows of the same total.
2. Move one of its refs (`fnv_console line="SetPos X <x+100>" ref=<id>`), then diff again.
   Pass: that ref is `changed`, with a `position` field.
3. Disable one ref.
   Pass: it shows a changed enabled state, or as missing if it is no longer resolved.
4. Call `fnv_form_live_diff plugin=FalloutNV.esm limit=10`.
   Pass: it returns within the call timeout with `truncated` true, `recordsCompared` 2000, and a Next line in
   `reason`.

Settles: none of the new facts (it reuses `form_live_diff` and the record index). This check confirms only the
output shape.

## 9. `fnv_save_inspect check` (test saves only)

The saves used here must be `fnvmcp_test_*` files made in steps above or below. Never use any other save.

1. Run `fnv_test_save action=save name=lc_check` with a test plugin whose quest script has variables
   `a`, `b` (float), for example a plugin built with fnv_spec, with a quest that sets them.
   Pass: the result's `baseline` has `origin` "at save", and lists that quest with variables `{"1": "a", "2": "b"}`.
   The stored file is `state/fnv/save-baselines/fnvmcp_test_lc_check.fos.json`.
2. Call `fnv_save_inspect action=check save=<path of fnvmcp_test_lc_check.fos>`.
   Pass:
   - `errors` is 0.
   - `baseline` starts with `used (at save`.
   - `perPlugin` lists the test plugin.
3. Quit the game. Rebuild the plugin with a new variable `inserted` declared before `a`, and install it. Run check
   again on the same save (no game needed). The new script must be compiled: `fnv_spec build` reuses only the
   compiled-script cache, so load the new build once, run `fnv_scripts_compile`, quit, build and install again. An
   uncompiled build has no variables, and check then reports every saved value as `dropped`.
   Pass: there is a `shifted` problem with `savedAs: a`, `loadsInto: inserted` and `nowAtIndex: 2`.
4. Launch the game and load `lc_check` (`fnv_test_save action=load name=lc_check`). Read the quest variables
   (`fnv_script_instances of=<quest>`).
   Pass: `inserted` holds the value that was saved for `a`, which is what check predicted. This settles
   `ScriptLocals::LoadGame` in the game.
5. Disable the test plugin in the dev profile and check again.
   Pass: its forms appear as `plugin missing` warnings.
6. No baseline: make `fnv_test_save action=save name=lc_nobase`. Delete its file in
   `state/fnv/save-baselines/`, and run check on it.
   Pass: `baselineOrigin` is null, `baseline` starts with `none` and holds a Next line, the verdict says that
   shifted variables were not checked, and no baseline file is written.
7. Touch the test plugin, so that it is newer than `lc_nobase` (rebuild it), then call
   `fnv_save_inspect action=baseline save=<path of fnvmcp_test_lc_nobase.fos>`.
   Pass: the error is BASELINE_UNSAFE and names the plugin, and no file is written. Make a new save,
   `fnv_test_save action=save name=lc_nobase2`, then delete its baseline file and call baseline on it.
   Pass: the verdict is "Baseline recorded", with origin "baseline action".

Settles: `ScriptLocals::LoadGame` (restore by index).

## Clean up

- Run `fnv_test_save action=delete` for each of: lc_start, lc_refused (if one was written), lc_pending, lc_check,
  lc_nobase and lc_nobase2.
- Set `engine_control` back to `read`.
- Re-enable the test plugin if step 9.5 disabled it.
