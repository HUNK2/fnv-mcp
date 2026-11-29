# Live check: branch nt-physics (fnv_physics collide, world, water, ragdoll)

Task 7 of TOOL-BUILD-PLAN (items R8, R35, R40, R41). Nothing here has run in the game yet. Every fact the four
actions use is in `bridge/fnv_mcp/fnv_facts.py` under keys starting `physics.`, each with `'live': 'pending'`. When a
check below passes, change that fact's `live` to the date and the result (for example
`'live': '2026-12-01 passed: collide on a clutter item and the floor'`). When it fails, fix the code, or record what
the game showed and set `live` to `'failed: ...'`.

## Setup

- Drive the branch in-process (CLAUDE.md "Live testing"). All four actions are read actions, except `collide` with
  `allow_unproven=true`: it calls the rule (no proven name) in the engine, guarded, and is an act call, so steps 1.4
  to 1.6 need `fnv.engine_control` = `full`. Do not touch real saves.
- Load a test save or `coc GSDocMitchellHouse` (an interior with clutter, an NPC and a floor). Call `fnv_status`
  after the load.
- Keep `fnv_physics body` at hand: it shows the chain from a reference to its Havok body.

## 1. collide (R8)

Settles: `physics.collide_rule`, `physics.layer_masks`, `physics.part_masks`, `physics.filter_info_bits`,
`physics.hkpWorldObject.filterInfo`, `physics.hkpWorld.collisionFilter`, `physics.hkpRigidBody.fields` (world +0x08).

1. Look at a loose clutter item (a tin can, a bottle) so it is under the crosshair. Save it:
   `fnv_ref ref=crosshair` and note its form id `<CLUTTER>`.
2. Find a static under it: `fnv_raycast` down from the item, or look at the floor and `fnv_ref ref=crosshair` to get
   `<FLOOR>` (a STAT reference with collision; the landscape has no reference and cannot be used).
3. Call `fnv_physics action=collide ref=<CLUTTER> target=<FLOOR>`.
   Pass: `filterClass` is `bhkCollisionFilter`; `a.layerName` is `clutter` (or `props`), `b.layerName` is `static`
   (or `anim static`); `collide` is `true`; `sameWorld` is `true`; `engineCheck` says to pass allow_unproven.
4. Call the same with `allow_unproven=true`.
   Pass: in both rows of `orders` (`ab` and `ba`), `engine` equals `collide`, and `engineCheck` is `agrees`. A
   `CALL_FAULTED` error or `DIFFERS` is a fail: write down both filter infos (`a.filterInfo`, `b.filterInfo`) and the
   `layerRowA` and `layerRowB` values. If `orderDependent` is true, record the pair: the live layer table is not
   symmetric for it.
5. A trigger: find a trigger box reference (an activator with a primitive; `fnv_refs_near` lists them; layer
   `trigger`) and call collide with the clutter item, `allow_unproven=true`. Pass: `engineCheck` is `agrees`
   (whatever `collide` says; the proposal expected false through the layer table).
6. A ragdoll pair: kill an NPC (or use a dead body) so its ragdoll is live; from `fnv_physics action=ragdoll ref=<NPC>`
   note that every body has the same `group`. Two of its bodies have no reference of their own, so instead check
   the rule on their infos. For the first two body rows, compute the rule in Python with the live tables (from the
   bridge folder, with the game's tables read by `fnv_mem_read` at 0x01267F20, 1024 bytes, and 0x01268078, 128
   bytes):
   `from fnv_mcp.fnv_havok import bhk_rule; import struct; print(bhk_rule(A, B, list(struct.unpack('<128Q',
   LAYERS)), list(struct.unpack('<32I', PARTS))))` with A, B the two `filterInfo` values as ints and LAYERS, PARTS
   the bytes read. It must match `fnv_engine_call function=0x00C84740 args=[<infoA>, <infoB>] convention=cdecl
   allow_unproven=true` (low byte of eax; engine_control full). Pass: equal results; adjacent parts of a linked pair
   do not collide.

## 2. world (R35)

Settles: `physics.GetbhkWorld`, `physics.bhkWorld.collisionEnabled`, `physics.hkpWorld.fields`,
`physics.hkpSimulation.time`, `physics.island.entities`.

1. Unpaused game, interior loaded: `fnv_physics action=world`.
   Pass: `worldClass` names an hkpWorld class (`hkpWorld` or `ahkpWorld`); `filterClass` is `bhkCollisionFilter`;
   `collisionEnabled` is `true`; `stepping` is `true`; `entities` is above 0 and `islands.active.biggest` is not null
   when something is moving (drop an item first: `fnv_physics action=set` gives it a velocity); gravity z is about
   -68 (Havok -9.8 shown in game units).
2. Run the console command `tcl` (ToggleCollision) with `fnv_console`, call world again: `collisionEnabled` is now
   `false`. Run `tcl` again to restore it.
3. Pause the game (open the Pip-Boy, or `fnv_time` pause) and call world: `stepping` is `false`.
4. Outdoors (`coc GoodspringsExterior` or walk out): `bhkWorld` differs from the interior one and `stepping` is true.
5. If `islands.*.entities` is always 0 while bodies exist, the island entity offset (+0x48) is wrong: record it.

## 3. water (R40)

Settles: `physics.GetWaterHeight`, `physics.cell.hasWater`, `physics.ref.water`.

1. In an interior with no water: `fnv_physics action=water ref=player`. Pass: `surface` null, `depth` null,
   `cellHasWater` false, `underwaterCount` 0, `swimming` false.
2. Outdoors, stand in or next to water (Lake Mead shore, or any pond; `fnv_player` shows `swimming`). Call
   `fnv_physics action=water ref=player` while wading, then while swimming.
   Pass: `surface` is the water plane z (compare with `GetParentCell` water height in the GECK or the console
   `GetPos Z` when the player floats at the surface); `depth` is positive under water; `swimming` is true while
   swimming; `underwaterCount` is at least 1 while the player is in the water; `cameraUnderwater` true only with the
   camera below the surface.
3. `fnv_physics action=water position=[<x>, <y>, <z under the surface>]` at the same spot gives the same `surface`.
4. A position far from water (a desert spot): `surface` null.
5. An interior with placeable water (a flooded vault, if one is handy): `surface` follows the water reference.

## 4. ragdoll (R41)

Settles: `physics.Actor.ragdollController`, `physics.bhkRagdollController.fields`, `physics.hkaRagdollInstance`,
`physics.constraint_limits`, `physics.hkpRigidBody.fields` (name +0x74, motion +0xE8).

1. A living NPC close by (Doc Mitchell in his house): `fnv_physics action=ragdoll ref=<NPC>`.
   Pass: `controller.class` is `bhkRagdollController`; `instance` is not null; `bodies.total` is about 10 to 20;
   every row has a `bone` like `Bip01 ...` and the same `group`, `layerName` `biped`; the `part` numbers differ;
   `constraints.total` is `bodies.total - 1`; most constraints have type `hkpRagdollConstraintData` (or a
   malleable wrapper opened to it) with `twist`, `cone` and `plane` limits inside plus or minus 180 degrees; the
   knees and elbows are `hkpLimitedHingeConstraintData` with a `hinge` limit.
2. Kill the NPC (or `fnv_actor_control`) and call again while the body falls: `fullyDynamic` true, `motion`
   `dynamic`, `speed` above 0, `layerName` `dead biped` on some rows.
3. The player in third person: `ref=player` works the same way.
4. If `instance` is null (the RTTI check failed), the controller +0x48 offset is wrong: record the class found. If the
   limits are all null, the atom offsets are wrong: record the constraint data class and dump 0x140 bytes of it with
   `fnv_mem_read`.

## Not covered (gaps)

- collide on an actor: an actor moves by its character controller, whose body this branch does not reach; the action
  refuses with NO_BODY and points to ragdoll.
- world memory use: not read (`memory` is null); hkpWorld::calcContentStatistics has no proven entry point.
- water zones (ExtraWaterZoneMap, type 0x7E) are not listed: their NiTMap content was not checked.
