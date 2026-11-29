# Live check: branch nt-path-read (pathing, reading and drawing)

Task 1 of the tool build plan (R2, R5, R6, R7, R9, R26, R27, R33, R34). Nothing here has been run in the game yet.
Every fact the new code uses is in `fnv_mcp/fnv_facts.py`, `PATHING_FACTS`, with `live: 'pending'`. Each check below
says which facts it settles. When a check passes, change that fact's `live` to the date and the check name.

## Setup

- Drive this branch's working tree in process (CLAUDE.md, "Live testing"): use `Client(make_server(Project.load(...)))`
  in the app's Terminal panel. Do not use the registered `fnv` MCP server at the same time.
- Set `fnv.engine_control` to `full` for the `fnv_render` checks. The `fnv_pathing` and `fnv_warnings` checks are
  reads.
- Start the game with `fnv_game launch start=coc:GSProspectorSaloonInterior` (an interior with a navmesh and doors).
  For the exterior checks, start with `coc:Goodsprings`.
- Before the warnings check, turn on the warning log: `fnv_warnings action=enable`, then `fnv_game restart`.
- Call `fnv_status` after each launch.

## R2: fnv_render toggle navmesh, pathing_info, obstacles

1. `fnv_photo action=view`, then `fnv_render action=toggle name=navmesh`, then `fnv_photo action=view`.
   - Pass: the reply says `ToggleNavMesh: accepted (now on)`, `flagBefore` 0 and `flagAfter` 1. The second photo
     shows the navmesh overlay and the first does not.
   - Then `fnv_render action=toggle name=navmesh arg=2`. Pass: the overlay turns transparent and the flag stays 1.
   - Then `fnv_render action=toggle name=navmesh arg=0`. Pass: the flag is 0 and the overlay is gone.
   - Settles: `Cmd_ToggleNavMesh_Execute`, `navmesh_draw_flag`.
2. `fnv_render action=toggle name=pathing_info`.
   - Pass: the reply says `accepted`, the flag goes 0 to 1, and the debug text layer shows pathing lines once an NPC
     walks. Run the same call again: the flag goes back to 0.
   - If the console refuses the command name `TogglePathingInfoFunction`, find the short name with
     `fnv_command_info name=TogglePathingInfo` and change `TOGGLES['pathing_info']` in `fnv_render.py`.
   - Settles: `Cmd_TogglePathingInfoFunction_Execute`, `pathing_info_flag`.
3. `fnv_render action=toggle name=obstacles`.
   - Pass: the call is refused with `UNPROVEN_FUNCTION`.
   - Then `fnv_render action=toggle name=obstacles arg=on allow_unproven=true` in Goodsprings, near crates.
   - Pass: `flagBefore` 0, `flagAfter` 1, no `CALL_FAULTED`, and `fnv_photo` shows magenta boxes on the obstacles.
   - Then the same call with `arg=off`. Pass: `flagAfter` 0 and the boxes are gone.
   - Settles: `NavMeshObstacleManager::GetInstance`, `NavMeshObstacleManager::DrawObstacles`,
     `NavMeshObstacleManager.bDrawObstacles`.

## R5: fnv_warnings preset=pathing

1. Send an NPC to a point 600 units above its navmesh. Use `fnv_actor_control` with an added travel package, or the
   Task 2 `fnv_pathing action=goto` once it is merged. Wait 10 seconds.
2. `fnv_warnings action=capture mode=start`, repeat step 1, then `fnv_warnings action=read preset=pathing`.
   - Pass: one row holds "failed pathing due to goal Z difference" with the NPC's name. Its `answer` names
     `fnv_pathing action=actor`. No row is unrelated to pathing or navmeshes.
3. `fnv_warnings action=summary preset=pathing`. Pass: the counts cover only those rows.
- This check settles no engine fact: it is a text filter.

## R6 and R34: fnv_pathing action=navmesh

1. Stand inside the saloon. Call `fnv_pathing action=navmesh`; with no argument it uses the player's position.
   - Pass: the verdict reads "On navmesh <id>, triangle N". Compare the triangle's `height` with
     `fnv_raycast ground_at={x, y}` at the player's x and y: they must agree within 5 units.
   - `engineAgrees` must be true, which settles `NavMesh::FindTriangleForLocation` and the triangle lookup.
   - `navmesh.triangles` and `navmesh.vertices` must be non-zero. A wrong layout gives 0 or nonsense, which settles
     `NavMesh.layout` and `TESObjectCELL.navMeshArray`.
2. Call `fnv_pathing action=navmesh position=[x, y, z]` at 20 points around the room, taken with `fnv_player` while
   walking.
   - Pass: `height` agrees with `fnv_raycast ground_at` within 5 units at each point, and `engineAgrees` is true at
     every point.
3. Call `fnv_pathing action=navmesh ref=<the saloon front door ref>`.
   - Pass: `triangle.doorPortal` names the door, or a nearby triangle does. Edges at the mesh border have
     `connected: false`. Settles `NavMeshTriangle.layout` and `NavMeshTriangle::EdgeHasExtraInfo`.
4. In Goodsprings, stand at the edge of a cell. Call `fnv_pathing action=navmesh`.
   - Pass: an edge has a `link` of type `portal` to another navmesh info.
5. Stand next to a wall, then call `fnv_pathing action=navmesh radius=300`.
   - Pass: `cover.rows` lists edges along the wall with a level above 0. Settles
     `NavMeshTriangle::GetEdgeCoverData`.
6. Call `fnv_pathing action=navmesh ref=GSProspectorSaloonInterior` (a cell given as ref).
   - Pass: one or more navmeshes, each with triangles, `disabled: false`, and doors listed.
   - Then run the console line `DisableNavMesh <navmesh id>` with `fnv_console`, and call again.
   - Pass: `disabled: true`. Settles `NavMeshInfo.layout` and `NavMeshInfo::GetDisabled`. Undo the change with
     `EnableNavMesh`.
7. Call `fnv_pathing action=navmesh position=[x, y, z+2000]`.
   - Pass: "No navmesh triangle under the point" and a `nearest` entry.
8. Avoid nodes: in a cell with static avoid nodes, `avoidNodes` lists them with sensible radii. This settles
   `NavMeshStaticAvoidNode.layout`. If no such cell is known, leave it pending.

## R7: richer fnv_pathing action=actor reasons

1. Lock a door with `fnv_console` (`<doorref>.Lock 100`), then send an NPC through it: give it a travel package to
   the other side.
   - Call `fnv_pathing action=actor actor=<npc>` a few times.
   - Pass: `handler.door.state` becomes `refused`, `wantedDoor` is the door's form id, and the reason names
     `fnv_pathing action=door`. Settles `DetailedActorPathHandler.doorState` and `ActorMover.doorFormId`.
2. Do the same with the door unlocked. Pass: the state passes through `waiting for the door to open`, then `idle`.
3. Put an NPC on another NPC's goal. Pass: `handler.avoidance` is waiting or failed, and `avoidDetect` is above 0 while
   it avoids. Settles `DetailedActorPathHandler.avoidDetect`.
4. Do the goal-600-units-up case from R5.
   - Pass: `request.goalZTolerance` is a small positive number and `goalZDifference` is about 600.
   - A reason names failure code 2, and the R5 warning appears at the same time. Settles
     `PathingRequest.goalZTolerance`.
5. Check `request.type` on a flee or combat NPC. Pass: `{3, flee}` while fleeing, `{0, location}` on a plain travel.
   Settles `PathingRequest::CreateRequestForType`, which is used only for the class-to-type map.

## R9: fnv_pathing action=scan

1. Use `fnv_place` to put two NPCs face to face in a one-wide corridor. Give both a goal on the other side.
2. Call `fnv_pathing action=scan radius=1500 wait=2`.
   - Pass: both NPCs are `stuck`, and `pairs` lists them together.
   - Idle NPCs are not stuck. A walking NPC is not flagged "not moving".
- Settles no new fact: it reuses the actor action.

## R26: fnv_pathing action=door

1. Call `fnv_pathing action=door ref=<a normal Goodsprings door ref>`.
   - Pass: "nothing stops actors using it", and `navmeshes` lists the mesh with `doorPortalTriangles`.
2. Lock the door (`Lock 50`), then call it again.
   - Pass: `locked: true`, `lockLevel` 50, and a Locked reason. Unlock it afterwards.
3. Disable the door's navmesh (see R6 step 6), then call it again. Pass: there is a "disabled" problem.
4. Call it on a door whose base has the minimal-use flag, if one is known. Pass: `minimalUse: true`.
   - Settles `TESObjectDOOR.flags`. To check the offset, read the flags byte with
     `fnv_mem_read target=<door base form> offset=0x84` and compare it with the DOOR record's FNAM in xEdit.
- Also settles `Cmd_CalcLowPathToPoint_Execute`: these are the same per-door checks that function makes.

## R27: fnv_pathing action=virtual

1. Pick an NPC with a patrol or travel package in a distant cell. `fnv_actor_ai` shows the package, and
   `fnv_cell_grid` shows the cell is not loaded.
2. Call `fnv_pathing action=virtual actor=<npc>`.
   - Pass: `processLevel` is `low` or `middle low`, and the handler class is `VirtualActorPathHandler` with a
     changing `pathPointIndex`.
   - The verdict is "Teleports" when neither `cellBuffered` nor `targetCellBuffered` is true.
   - Compare the verdict with positions from `fnv_watch`: the NPC must jump between markers.
3. Walk near the NPC's cell so that it is buffered, then call again. Pass: the verdict is "Walks (virtually)" or
   "Walks: high-process actor".
4. Call it on an essential NPC. Pass: the verdict is "Walks (essential)".
- Settles `VirtualActorPathHandler.layout`, `TESActorBaseData.flags` and `LowProcess::RunProcessUpdate`. The
  teleport rule counts as checked only if the jump is seen.

## R33: fnv_pathing action=obstacles

1. In Goodsprings, place a large crate in the street with `fnv_place action=at`. Wait 2 seconds.
2. Call `fnv_pathing action=obstacles ref=<the crate>`.
   - Pass: the verdict says it cuts N triangles, and `rows[0].active` is true.
   - Call `fnv_pathing action=navmesh` at a point under the crate. Pass: the triangle there is in the list.
   - Settles `ObstacleData.layout`, `ReferenceObstacleArray.layout` and `NiTMap.layout`.
3. Place a small object (a tin can). Call `fnv_pathing action=obstacles ref=<can> allow_unproven=true`.
   - Pass: "cuts no navmesh triangle".
   - `manager` either says the can is not registered, or lists obstacles with `active: false`.
   - Settles `NavMeshObstacleManager.FormIDMap` and `NavMeshObstacleManager::GetInstance`.
4. Call `fnv_pathing action=obstacles` with no argument. Pass: it lists the cutting obstacles of the loaded cells,
   the crate among them.
5. Remove the placed objects with `fnv_place action=remove`.
