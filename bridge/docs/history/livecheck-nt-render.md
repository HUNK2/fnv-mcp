# Live check: nt-render (TOOL-BUILD-PLAN task 5)

Not run yet. Every fact in `fnv_facts.RENDER_STATE_FACTS` is `live: pending` until the step that names it passes;
then set it to `live: checked <date>` in `fnv_facts.py`.

Setup: a test save in an exterior (Goodsprings) and one in an interior with a portal graph (the Atrium of the
ClaudeAtrium mod, or any vault). `fnv_status` ready, `engine_control` full for the act steps. Run the calls one at a
time; the companion pipe has one client.

## 1. fnv_render sky (read)

1. Exterior, unpaused: `fnv_render action=sky`.
   Pass: `verdict` names the current weather (editor id), `mode` is `full`, `climate.weathers` lists the climate's
   weathers with chances that add to about 100, `regions` lists the Goodsprings region(s) with their weather lists,
   `fog.near < fog.far`.
2. Blend: `fnv_console "sw <a rain weather id>"` (SetWeather transitions), then `fnv_render action=sky` at once
   and again after ~10 s.
   Pass: `current` is the new weather; the first call says "blending from <old>" with `blend.weatherBlend`
   between 0 and 1; the second shows the blend at 1 and no "blending".
3. Override: `fnv_console "fw <another weather id>"`, then `fnv_render action=sky`.
   Pass: `weather.override` is the forced weather and the verdict says "(forced override)"; the blend is 1.0
   with no "blending" (`Sky::ForceWeather` 0x0063D0E0 clears previous and sets the blend to 1.0).
   `fnv_console "rw"` (ReleaseWeatherOverride) afterwards.
4. Interior: `fnv_render action=sky`. Pass: `mode` is `interior` (or `fake_exterior`), no error.

Settles: Sky.pInstance, Sky.weather, Sky.blend, Sky.mode, TESClimate.weatherList, TESRegion.dataList,
TESObjectCELL.extraHead.

## 2. fnv_render imagespace_state (read)

1. No effects running: `fnv_render action=imagespace_state`. Pass: `instances` empty or only weather IMODs.
2. `fnv_render action=imagespace name=<an IMOD editor id, e.g. a hit IMOD>`, then at once
   `fnv_render action=imagespace_state`.
   Pass: an instance row whose `modifier.editorId` is that IMOD, `strength` > 0, `age` small and growing on a
   second call; `activeEffects` is non-empty (bloom/hdr at least in an exterior); `manager` floats are finite.
   `winner` stays null with `winnerReason` (known gap).
3. `fnv_render action=imagespace name=<same> remove=true`; the row disappears.

Settles: TES.imageSpaceInstances, ImageSpaceModifierInstance.layout, ImageSpaceModifierInstance.time,
ImageSpaceManager.instance.

## 3. fnv_render lighting (read; act with allow_unproven)

1. Interior with a lamp: `fnv_render action=lighting`. Pass: `lights.rows` non-empty (`lights.total` the count,
   `lightsWalkCapped` false), each with a `position`, no `litGeometry` (walked only with ref);
   `shadowCasters` >= 0; `fog` has finite start/end.
2. `fnv_render action=lighting ref=player`. Pass: at least one light has `lightsRef: true` and they sort first;
   the call takes well under a second (lit lists are walked in step, one pipe read per step);
   `lightAtRef` null with the allow_unproven reason.
3. `fnv_render action=lighting ref=player allow_unproven=true` (journaled engine call).
   Pass: no crash, `lightAtRef.total` finite and > 0 in a lit room, `countAfterLit` a small integer.
   Repeat in a dark corner: `total` drops. If this passes, CalculateLightingAtPoint can be marked live-checked
   (still not fnvsym proven).

Settles: ShadowSceneLight.litGeometry, ShadowSceneNode.fog, ShadowSceneNode.CalculateLightingAtPoint (step 3).

## 4. fnv_visibility fade (read)

1. Exterior: pick a reference ~1500 units away whose `lodMultType` is `items` or `actors` (types 2/3,
   or 0/7/8: the ones Fade::UpdateFade tests by distance; `objects` (1), `trees` (4), `landscape` (5) and `distant_lod` (6, zeroed) return early; 1, 4, 5 give
   `predictedFade: null` with the reason). `fnv_visibility action=fade ref=<id>`.
   Pass: `fade.near < fade.far`, `visibleNow` true, `predictedFade` 1.0 and `fade.currentFade` 1.0 (UpdateFade
   writes 1.0 when it keeps the node). Also call it on an `objects` static: `predictedFade` null, reason cites
   line 656.
2. `fnv_move` the player beyond its far fade (or 2600 when far is larger: the clamp) and repeat.
   Pass: verdict "Faded out", `visibleNow` false, `predictedFade` 0; `engine.visibleThreshold` is a finite float
   (expected 0.0).
3. A reference whose root is not a fade node (an actor): verdict says it does not fade by distance.

Settles: BSFadeNode.layout, BSFadeNode.IsVisible, BSFadeNode.globals, NiCamera.lodAdjust, BSFadeNode.fadeRule,
BSFadeNode.visibleThreshold.

## 5. fnv_visibility draw (act: observe-only hooks, removed by the call)

1. Control: a static in front of the camera, unpaused. `fnv_visibility action=draw ref=<id> frames=60`.
   Pass: `groups` has `drawn` for (nearly) all 60 frames; `stages` culler and submitted each ~1 call per frame,
   `recordsLost` 0; `fnv_hooks list` afterwards shows no `draw:` hook. A model with only NiTriStrips gives
   `reached` (not `reached_not_drawn`) and `stagesNotHooked` names submitted as not traced.
2. Turn the camera away (`fnv_camera`) and repeat. Pass: mostly `not_reached` (frustum-culled before the append),
   no `drawn`.
3. Atrium water, no actor in view: `fnv_visibility action=draw ref=<water ref> frames=120`. Then with an actor in
   view (the case where the water vanishes). Pass: the first is `drawn`; the second shows the frames where it is
   `reached_not_drawn` or `not_reached`, with `likelyCauses` and `static` (portal graph, rooms, shader). This is the
   diagnostic the action exists for: record the result in this file.
4. `allow_unproven=true` on the control static. Pass: a `passes` stage with `passEnums` listed, no crash.
5. Paused (menu open): Pass: verdict "drew no frames", hooks removed.
6. Kill test: start a 600-frame draw, quit the bridge mid-call; the next `fnv_visibility action=draw` lists the
   old hooks in `leftoverHooksRemoved`.
7. Frame rate: during step 1 the frame rate (fnv_profile) stays within a few percent of the rate without the hooks
   (the filter runs in the companion).

Settles: draw.BSCullingProcess::AppendVirtual, draw.NiDX9Renderer::Do_RenderShapeAlt, draw.ShaderPassList::Add
(step 4), draw.defaultNormalMap (static.fallbackNormalMap on a mesh with no normal map).

## 6. fnv_menu bindings (read)

1. HUD showing: `fnv_menu action=bindings menu=hud path=<a HUDMainMenu tile path, e.g. the
   compass or the HP meter, from `fnv_menu action=tiles menu=hud`>`.
   Pass: `tile.path` matches; traits such as `_x`/`_y`/`_alpha` have `drivenBy` lists whose `copy` sources name
   real tiles and traits (compare with the HUD XML in `menus/main/hud_main_menu.xml`), `add`/`sub` constants
   match the XML; at least one trait has `readBy`. `template` null with its reason (known gap).
2. Take damage so the HP meter fades: call again at once. Pass: a `fades` entry on that tile's alpha.
3. `path` missing: BAD_ARGUMENTS; a path that does not exist: NOT_FOUND with a Next line.

Settles: Tile.Value.actions, Tile.reactionMap (including the bucket = key modulo size assumption), Tile.fadeList.
