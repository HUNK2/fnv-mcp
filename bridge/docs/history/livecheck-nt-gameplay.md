# Live check list: branch nt-gameplay (tool build task 6, gameplay AI)

Nothing on this branch was run in the game. This list checks each new action in the running game and settles the
`live: 'pending'` entries of `fnv_mcp/fnv_facts.py` `GAMEPLAY_FACTS`. Change an entry's `live` to the date and the
check that passed (or fix the offset) as you go.

## Setup

- Run the branch's server in-process (CLAUDE.md "Live testing"), or point the registered server at this worktree.
  Never use the MCP tools and an in-process script at the same time.
- Project with `fnv.engine_control: full` (the hook actions need it).
- `fnv_game launch start=coc:GoodspringsSaloon` (or a dev save in Goodsprings), then `fnv_status`.
- After each hook check, `fnv_hooks action=list` must show no `fnvmcp_fx_*` / `fnvmcp_cplan` hook left.

## R18 `fnv_effects log`

Facts: `MagicTarget::AddActiveEffect`, `MagicTarget::StackActiveEffect`, `ActiveEffect.layout`, `EffectSetting.flags`.

1. `fnv_effects action=log mode=start` -> `started: true`; `fnv_hooks action=list` shows `fnvmcp_fx_add` on
   0x00823210 and `fnvmcp_fx_stack` on 0x00824C00. A refusal `HOOK_REFUSED`/`UNREADABLE` means the prologue did not
   decode: stop and record it.
2. Use a stimpak: `fnv_console line="player.equipitem 00015169"` (or `player.additem 00015169 2` first).
3. `fnv_effects action=log` -> a row with `call: AddActiveEffect`, `target` the player (formId 00000014), `item`
   Stimpak, `itemType: potion`, `outcome: added`, `magnitude` and `duration` equal to what
   `fnv_effects ref=player` lists for the stimpak effect. Pass: target/item/magnitude match (settles
   ActiveEffect.layout offsets +0x08/+0x0C/+0x1C/+0x20/+0x2C).
4. Use a second stimpak at once -> a `StackActiveEffect` row (`stacked` or `not stacked`) and/or a second
   AddActiveEffect row. Pass: rows appear in frame order.
5. Fully resisted: pick an NPC (`GSSunnySmilesREF`), `fnv_console line="GSSunnySmilesREF.setav PoisonResist 100"`,
   `fnv_effects action=log mode=start ref=GSSunnySmilesREF`, then cast a poison on her
   (`fnv_console line="GSSunnySmilesREF.cios <poison ingestible id>"`, e.g. a Bark Scorpion poison item).
   `fnv_effects action=log` -> `outcome: refused`, `resist: {actorValue: PoisonResist, value: 100}`,
   reason "Fully resisted". Pass settles `EffectSetting.flags` (+0x58 hostile bit, +0x68 resist AV) and the
   ecx filter (no player rows while filtered). Reset with `setav PoisonResist 0`.
6. `fnv_effects action=log mode=stop` -> `stopped: 2`; hooks gone.

## R23 `fnv_systems reputation / challenges / stats`

Facts: `TESDataHandler.reputations`, `TESReputation.values`, `TESReputation::GetReputationLevel` (its rule only,
re-done in Python with the three threshold settings; fix round 1 calls nothing), `TESChallenge.progress`,
`MiscStats.table`.

1. `fnv_systems action=reputation` -> about 13-20 rows (RepNVGoodsprings, RepNVNCR...), `maximum` > 0. Compare one
   with the script: `fnv_run_script source="GetReputation RepNVGoodsprings 1"` (fame) and `... 0` (infamy; live check: 1 is fame). Pass:
   equal values, and `skipped` is 0 (every pointer of the list is a TESReputation; more than 0 means the +0x90
   offset is wrong). Then `fnv_run_script source="AddReputation RepNVGoodsprings 0 3"` (or the console) and read again:
   fame grows, and `fameRank` matches what the Pip-Boy shows (ranks are fame / maximum against the settings
   0x011CBA7C, 0x011CBC70, 0x011CBD68, value at +4).
2. `fnv_systems action=challenges` -> about 100+ rows; a fresh character has `completed: false` almost everywhere.
   Compare one with `fnv_run_script source="GetChallengeCompleted <CHAL id>"`. Pass: same completed flag, `progress`
   rises after a kill for a kill challenge.
3. `fnv_systems action=stats` -> 43 rows with game names ("Quests Completed"...); compare `Locations Discovered` with
   `fnv_run_script source="GetPCMiscStat \"Locations Discovered\""`. Pass: equal. If names come back as the fallback
   list only, the name table 0x01189280 is wrong.

## R24 `fnv_reaction crimes`

Facts: `ProcessLists.crimeLists`, `Crime.layout`, `ExtraPlayerCrimeList.crimes`; `ProcessLists::FindCrime` stays
unused.

1. `fnv_reaction action=crimes` in a fresh save -> `total: 0` (or old crimes).
2. In Goodsprings in view of a resident, steal an owned item (`fnv_console line="player.additem ..."` is not a crime:
   pick it up with `fnv_ui_do`/activate on an owned item in Doc Mitchell's house while he watches), or attack a
   resident once (`fnv_actor_control action=start_combat` is not a crime either: hit them).
3. `fnv_reaction action=crimes` -> a row `list: steal` (or `attack`), `criminal` the player, `witnesses` naming the
   resident, `reported` / `guardsResponding` as the game shows. Pass: criminal/target/witness names are right
   (settles +0x08/+0x0C/+0x1C).
4. `fnv_reaction action=crimes actor=<witness>` -> the same row and `actorCrimeList.count` >= 1 when that NPC is angry
   (`fnv_reaction actor=<witness>` says `angryWithPlayerFromCrime: true`). Pass settles ExtraPlayerCrimeList.

## R30 `fnv_combat plan`

Facts: `CombatPlanner::ExpandNode` (hook only).

1. `fnv_combat action=plan mode=start` -> hook `fnvmcp_cplan` on 0x009950C0.
2. Start a fight: `fnv_actor_control action=start_combat ref=<raider or GSSunnySmilesREF> target=player`, wait 3 s
   (`fnv_wait_for seconds=3`).
3. `fnv_combat action=plan actor=<that NPC>` -> one row with `nodesExpanded` > 0, `actor` that NPC (if `actor` is
   null and `ownerClass` is not CombatController, the planner owner +0x2058 is not the controller: record the
   class), `cheapestCost` finite; `currentPlan` names a goal/action like `fnv_combat`. Pass: rows grow while the
   fight goes on and stop when it ends.
4. `fnv_combat action=plan mode=stop` -> hook gone. The game keeps running (watch `fnv_status` frame count).

## R31 `fnv_actor_ai barks`

Facts: `FollowerBarks.queue`, `PlayerCharacter.teammates`. (`FollowerBarkEntry::Trigger` is not used: fix round 1
dropped the test trigger.)

1. Recruit or force a teammate: `fnv_console line="<npc>.SetPlayerTeammate 1"` (e.g. `GSSunnySmilesREF`).
2. `fnv_actor_ai action=barks` -> `teammates` lists her and `teammateCount` 1. Pass settles +0x5FC / +0xD68.
3. Get her hurt (`<npc>.damageav health 60`) -> `queue` gains a `minor health warning` / `major health warning`
   entry within a few seconds (or empties after she spoke). Pass settles the queue address and entry layout.
4. No trigger: the reply has `trigger: null` and a `triggerReason`. Pass: nothing is called (follow-up: a test
   trigger needs an engine-allocated entry with a safe lifetime).
5. `SetPlayerTeammate 0` afterwards.

## R32 `fnv_combat threat`

Facts: `CombatManager.pointer`, `CombatThreat.layout`, `CombatGroup.strategy`.

1. Before any fight: `fnv_combat action=threat` -> "No combat manager" or 0 threats, 0 groups.
2. Start a fight with two hostiles, throw a frag grenade near one
   (`fnv_console line="player.additem 0004330B 3"`, equip, throw) and call `fnv_combat action=threat actor=<npc>`
   while it is in flight / just after it lands -> a threat row (the grenade or explosion), `radius` > 0,
   `distance` and `actorInside`. `groups` has the NPC's group with a `strategy` among fall back / advance / flank /
   ambush and `strategyClass` CombatGroupStrategy*. Pass: strategyClass agrees with strategy (settles +0x28/+4).

## R38 `fnv_actor_ai census`

Facts: `ProcessLists.levels`.

1. `fnv_actor_ai action=census` in Goodsprings -> most nearby NPCs in `high`, distant ones lower; `processLevel`
   equals `list` for each row. Compare with `fnv_actor_ai ref=<npc>` process level.
2. `fnv_actor_ai action=census ref=<an NPC in another worldspace cell>` -> `list: null` and the "In no process list"
   reason. Pass: counts match `fnv_memory` high/middle/low counts.

## R39 `fnv_vats_odds queue`

Facts: `VATS.singleton`.

1. Outside VATS: `fnv_vats_odds action=queue` -> `mode: none`, 0 commands. (Mode values 0..4 per CommonLibNV.)
2. Open VATS on a target (`fnv_input` vats), queue two shots on the head; `fnv_vats_odds action=queue` ->
   `mode: target select` (or menu), two rows with the target, `limb: PerceptionCondition`, `actionPoints` the AP
   cost the menu shows. Pass settles the command layout.
3. Confirm the queue; during playback `mode: playback` and the queue empties.

## Result of the live check (2026-11-30)

Run in-process on `new-tools`, MO2 Dev profile, `coc GSDocMitchellHouse` (no save loaded or written).

- R18 effects log: FIXED. Stimpak and BarkScorpionPoison rows as expected; the item argument is a MagicItem
  subobject (now named through RTTI); a poison item is resisted by PoisonResist on every effect (reason fixed);
  the verdict counts every attempt. Filter on Doc kept player rows out. Hooks removed.
- R23 reputation PASS (5 factions: Python rank = GetReputationLevel 0x00616950 = Pip-Boy title; AddReputation's
  value is a size index: use AddReputationExact); challenges FIXED (types 12 craft and 13 scripted; progress rises
  on kills); stats PASS (game names, values = GetPCMiscStat).
- R24 crimes PASS: an owned Stimpak activated by the player in front of Doc gave steal rows with the right criminal,
  witness, stolen item and owner; Doc's ExtraPlayerCrimeList count 2. SendAssaultAlarm made no crime.
- R30 combat plan SMALLER: hooks and counts work in a real fight without disturbing it; the planner is a temporary
  object, so rows carry no actor (`actorReason`).
- R31 barks PASS (teammate list and count; a major health warning entry after DamageAV).
- R32 threat PASS for the threat map (a fired frag grenade, radius 881.8, damage 125); group strategy not reached
  (one-member group, no strategy object).
- R38 census FIXED: high count = CountHighActors; the alive list is empty after a coc start (inAliveList now null),
  reasons for the player and non-actors.
- R39 VATS queue: only the outside-VATS read (mode none); injected input does not open VATS.
