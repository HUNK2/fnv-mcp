# Live check: branch nt-path-act (fnv_pathing goto, record, route, compare, queue)

Written 2026-11-30 by the task 2 build. Nothing here has run in the game yet. Run it with the branch's server, in
an in-process script or through the registered server (never both: the companion pipe has one instance).

## Setup

1. Project file with `fnv.engine_control = "full"` (every action here except `actor` is an act action).
2. `fnv_game launch start=coc:GoodspringsSaloon` (or a dev save in Goodsprings). Game on monitor 2, unpaused
   (`fnv_window unpause`). `fnv_status` must say `in_game`.
3. Pick an idle NPC near the player, for example `GSTrudyREF` (saloon) or `GSSunnySmilesREF`. Call
   `fnv_pathing action=actor actor=<npc>`: the mover must not be null (otherwise go nearer).
4. Keep `fnv_hooks action=list` handy: after every call below no hook labelled `fnvmcp_path_*` may be left.

## 1. goto (R13)

Calls:
- `fnv_pathing action=goto actor=<npc> position=[x+50, y, z]`, where x, y, z is the NPC position
  (`fnv_ref ref=<npc>`).
- `fnv_pathing action=actor actor=<npc>` right after, then again after 3 s.
- `fnv_pathing action=goto actor=<npc> to=player radius=100`.
- `fnv_undo` on the goto's `journalId` (runs `EvaluatePackage` on the NPC).
- Refusals: `actor=player` gives `NOT_AN_NPC`; an unloaded actor gives `NO_MOVER`; with `engine_control = "read"`
  any goto gives `CONTROL_DISABLED`.

Pass:
- `accepted: true`; the `actor` read shows mover state `building path`, `path received` or `moving`, and the
  request destination equals the goal (within 1 unit) for the position goal.
- The NPC walks (it does not teleport) and stops within the radius (`fnv_watch` on its position, or the second
  `actor` read shows state `done` / `goal reached`).
- In an interior the call passes world 0 and still works; in an exterior (Goodsprings outside) `goal.world` is the
  WastelandNV world space.

Settles (fnv_facts.PATH_ACT_FACTS): `Actor::SetPathfindingGoal(pos)`, `Actor::SetPathfindingGoal(ref)` (call
convention, argument order, al = accepted), `TESObjectREFR.parentCell`, `TESObjectCELL.interiorFlag`,
`TESObjectCELL.worldSpace`.

## 2. record (R15)

Calls:
- `fnv_pathing action=record seconds=10`. The call blocks for its window, so the paths must be asked for while it
  runs: in an in-process script, start `record` on a worker thread and, during the window, call `goto` three times
  (three NPCs, three goals, one goal unreachable: a point inside a closed room or on a roof). Without a script,
  record while NPCs walk on their own (packages) near the player.
- Same with `actor=<npc>` (the hooks get filters: mover in ecx, actor in arg0).
- Same with `allow_unproven=true`.

Pass:
- Without allow_unproven: rows of kind `goal` (or `goal_angle` for ref goals from packages) with the goal positions
  sent, `accepted`, radius; rows of kind `build` with `ms` and `ok`; `summary` per actor. The unreachable goal shows
  a build with `ok: false` or no build.
- With allow_unproven: rows of kind `request` (origin, destination positions match the goal) and `result` with a
  failure code 1 to 4 (`meaning`) for the unreachable one, 5 or 6 for the others.
- `fnv_profile action=frame` before and during a record: frame time within 1 percent.
- No `fnvmcp_path_*` hook left afterwards (`fnv_hooks action=list`).

Settles: `ActorMover::SetGoal`, `ActorMover::SetGoalAndAngle` (argument layout: snapshot of arg 0 = NiPoint3,
radius at arg 3 / arg 4), `PathBuilder::BuildDetailedPath` (arg 0 = Actor*, which thread), `ActorMover.actor`
(+0x28), and with allow_unproven `Pathing::BuildPath` (request snapshot: origin +0x10, destination +0x38, the
`PathingRequest snapshot` fact) and `ActorMover::HandlePathResult` (code in arg 0). If any of these hold, update
the fact's `live` to the date and what was seen.

## 3. route (R17)

Calls:
- Player inside the Goodsprings saloon: `fnv_pathing action=route to=<a ref inside the general store>` (for
  example its shopkeeper `GSChetREF`).
- `fnv_pathing action=route to=<a ref in the same room>`.
- A goal with no navmesh path: a ref in a sealed test cell with no navmesh (or a cell whose navmesh is not
  connected); also `to=<ref in another worldspace with no door chain>` for `No Path found.`

Pass:
- Saloon to store: `found: true`, segments = the saloon interior, the WastelandNV world space, the store interior,
  with the two doors (their form ids) in `doors`, a `totalDistance` and `travelHours`.
- Same room: one segment, no door.
- Broken: `verdict` "The route ... breaks" naming the door pair, or "No door path".
- `unparsed` is empty (every line the command printed was understood); if not, add the line form to `parse_route`.

Settles: `Cmd_CalcLowPathToPoint_Execute` (three integer parameters required, output through PrintToConsole is
captured by `live.console`), `BuildPathWithDoors` (only as called by the command).

## 4. compare (R25)

Calls:
- `fnv_pathing action=compare actor=<npc> to=player seconds=20` with the NPC about 500 units away in the same room.
- `fnv_pathing action=compare actor=<npc> position=<point across the room> seconds=20`, then the same call again
  with `expected=<walked from the first answer>` (the regression form).
- `fnv_pathing action=compare actor=<npc> position=<unreachable point> seconds=10`.

Pass:
- First call: `arrived: true`, `expectedSource: "engine solution"`, `maxDeviation` under 128, `repaths` 0 or 1,
  `route` filled (door route from the player), `walked` up to 50 points.
- Second call: `expectedSource: "expected"`, deviation small; the difference between the two runs is what the path
  random source explains (proposal P item 10).
- Unreachable: `arrived: false`, verdict "did not arrive", `moverState` "path failed" (or the NPC stays put).
- No hooks left.

Settles: nothing new beyond goto and record; it checks the composition (sampling REFR+0x30 positions,
engine solution points from `fnv_pathing actor`).

## 5. queue (R37)

Calls:
- `fnv_pathing action=queue seconds=10` in Goodsprings outside (many NPCs) and in an interior.
- Stress: in a script, goto 20 to 50 NPCs at once (spawned with `fnv_place`) during a `queue seconds=10`.

Pass:
- `builds` > 0 where NPCs move, `histogram` counts add up to `builds`, `slowest` names actors, `pathManager: null`
  with the note. Under the stress the longest build and the frame where each NPC starts to move (from `compare` or
  `fnv_watch`) tell whether the delay is the build or the queue.

Settles: `PathBuilder::BuildDetailedPath` timing on the pathing task thread (whether `ms` is per build, and the
`thread` column).
