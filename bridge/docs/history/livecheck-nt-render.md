# Live check: nt-render (TOOL-BUILD-PLAN task 5)

Run 2026-11-30 (Goodsprings exterior, Doc Mitchell's house, a placed tin can). Every fact in
`fnv_facts.RENDER_STATE_FACTS` now carries its live result; the steps below are the corrected ones, each with what
was seen. Run the calls one at a time; the companion pipe has one client.

Do not use the console command `rw`: it is RevertWorld, not ReleaseWeatherOverride, and it crashed the game
(`~ExtraContainerChanges` / `BaseExtraList::RemoveAll`). Avoid teleports of 16,000+ units with `tai` on: one
crashed in `HighProcessWorker::ProcessDetectionStateLists` (a mine projectile), not in a tool.

## 1. fnv_render sky (read)

1. Exterior, unpaused: `fnv_render action=sky`. Pass: `verdict` names the weather, `mode` full,
   `climate.weathers` with chances (NVDefaultClimate: Clear 100, ClearNight 100 with global VNight), `regions`
   listed, `fog.start < fog.end` (the ShadowSceneNode fog property, not the Sky fields).
   Seen: PASS. `blend.gameHour` matched the GameHour global (12.90).
2. Blend: `fnv_console "sw <weather id>"`, then `fnv_render action=sky` several times.
   Pass: `previous` set, "blending from <old>", `blend.weatherBlend` rising. Seen: 0 -> 50% over 21 s.
   The blend is (gameHour - weatherChangedHour) / transition (FUN_0063D1D0); +0xF0 is the change hour, not a chance.
3. Override: `fnv_console "sw <id> 1"`. Pass: verdict "(forced override)". `fw <id>` applies at once (previous
   null, blend 1) but does not set the override. Clear with `ReleaseWeatherOverride`. Seen: PASS.
4. Interior: `mode` interior. Seen: PASS.

## 2. fnv_render imagespace_state (read)

1. No effects: only weather IMODs. Seen: PASS.
2. `fnv_render action=imagespace name=CatEyeISFX`, then `imagespace_state`. Pass: a row with strength 1.0 and a
   small growing `age`. Seen: age 0 -> 0.14. During a weather change the weather IMOD strengths shift.
   A Jet showed no IMAD row.
3. `remove=true`: the row disappears. Seen: PASS.
`activeEffects` is null with `activeEffectsReason`: ImageSpaceEffect::IsActive is virtual (vtable +0x18) and
overridden per effect; the +0x04 byte was 0 on every effect. `effects` lists the effects that exist.

## 3. fnv_render lighting (read; act with allow_unproven)

1. Interior: `fnv_render action=lighting`. Seen: 27 lights, paging by `offset` works.
2. `ref=player`: lightsRef rows first, 0.12 s.
3. `ref=player allow_unproven=true`: before the fix it took 5.6 s and gave stale lightsRef rows (reads in an act call
   are paced one per frame); the walks now share one read scope (0.17 s). `lightAtRef.total` 1.39 near lamps,
   0.33 in a dark spot, 1.063 twice at one point; no crash.

## 4. fnv_visibility fade (read)

The per-frame rule is the cull visit 0x00B4E490 (bsfadenode.cpp:951), not Fade::UpdateFade (attach only). It fades
in over 0x011AD7EC, out under the minimum alpha 0x011AD7F0, has no 2600 clamp and no early return for types 1/4/5,
and stamps the frame 0x011F9138 into +0xC8.

1. Place a can (items) in view, `fnv_visibility action=fade`, walk away along its line of sight.
   Seen: visited every frame at fade 1.0 to 11,880 units, as predicted (items x15, 500/1000).
2. Farther (13,880 / 15,880): the culler stops visiting; `fade.stale` true, the verdict says "Not visited by the
   culler for N frames" and gives the rule's 0.0. Seen: PASS.

## 5. fnv_visibility draw (act: observe-only hooks, removed by the call)

NiDX9Renderer::Do_RenderShapeAlt is not the per-shape draw (about one call a frame, from FUN_00A74600), so it is no
longer a stage. States: `queued` (shader passes added, allow_unproven), `reached_not_queued`, `reached` (without
allow_unproven), `not_reached`, `unknown`.

1. Player, `allow_unproven=true frames=300`. Seen: queued 301/301; fps 60.2 before, 59.1 during, 59.4 after;
   `fnv_hooks list` empty afterwards.
2. A door in view: queued 63/63. A small item behind the third-person camera: reached_not_queued 30.
   A clean "camera turned away" -> not_reached run was not done (third-person camera in a corridor).
3. Atrium water: NOT DONE (the ClaudeAtrium plugin stays off in the Dev profile).
4. Paused (StartMenu open by Escape): the frame counter keeps running and the world is not culled:
   "not reached 30", hooks removed. There is no "drew no frames" verdict while a menu is open.
5. Kill test (leftoverHooksRemoved): not done.
6. `static.fallbackNormalMap` false was seen; a mesh missing its normal map was not tried.

## 6. fnv_menu bindings (read)

1. `fnv_menu action=bindings menu=hud path=<HK_Item tile>`. Seen: HK_Item_7 x drivenBy decodes to 320 - 60 = 260;
   readBy works (hotkey_selector width is read by HK_Item x). Before the fix readBy was always empty: the reaction
   map holds ~6,700 entries in 37 buckets (chains ~180 long), more than the old 64-item walk.
   Ops 2024/2025 (lparen/rparen) carry the group's operator as `groupOp`.
2. Fades: after `player.additem 0000000F 1`, HUDMainMenu/Messages/message_bracket alpha 0 -> 255 over 0.35 s.
3. Missing path: BAD_ARGUMENTS; a wrong path: NOT_FOUND. Seen: PASS.
