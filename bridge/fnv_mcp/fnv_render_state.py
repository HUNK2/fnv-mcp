"""Render, visibility and UI state (TOOL-BUILD-PLAN task 5).

fnv_render     sky: the Sky singleton (the static Sky::GetInstance 0x0046DD00 reads; never the call, which allocates
               a Sky when there is none): current, previous, queued and override weather, the blend, the climate and
               its weather list, the regions of the player's cell with theirs. imagespace_state: the live image-space
               modifier instances (TES +0x6C), the active image-space effects and the manager's blended values.
               lighting: the scene lights with shadow casters, which lights light a reference's geometry, fog, and
               (allow_unproven) the engine's own light value at the reference (CalculateLightingAtPoint).
fnv_visibility fade: a reference's BSFadeNode fade state against the engine's fade rule. draw: for some frames, the
               draw decision for the reference's main geometry, from observe-only hooks the companion filters to
               that geometry (the filter runs inside the hook: these functions run thousands of times a frame); the
               hooks are removed by the same call after the frames, and a run left behind by a crash is removed by
               the next one.
fnv_menu       bindings: what drives a tile trait (its action list: constants and the traits it copies), which
               traits read it (the reaction map), and the fades running on it.

Every address, offset and layout is in fnv_facts.RENDER_STATE_FACTS with its proof status and live status (checked
live 2026-11-30, bridge/docs/history/livecheck-nt-render.md); the answers' reasons read it from those facts.
"""
import math
import struct
import threading
import time
from collections import Counter

from .fnv_conv import ConvError, page, verdict
from .fnv_facts import live_status
from .fnv_deep import RING
from . import fnv_link
from .fnv_link import word

# ---------------------------------------------------------------------------------------------------------- sky
SKY_INSTANCE = 0x011CCB78          # Sky::pInstance (cmp [0x011CCB78], 0 in Sky::GetInstance 0x0046DD00)
SKY_SIZE = 0x138                   # new Sky: FormHeap_Allocate(0x138), sizeof(Sky) == 312
SKY_MODES = {0: 'none', 1: 'interior', 2: 'fake_exterior', 3: 'full'}
CLIMATE_WEATHERS = 0x30            # TESClimate::weatherList (BSSimpleList<WeatherEntry*>)
PLAYER = 0x011DEA3C
REF_CELL = 0x40                    # TESObjectREFR parent cell
CELL_EXTRA_HEAD = 0x2C             # TESObjectCELL extra data list (+0x28) head (+4)
EXTRA_REGION_LIST = 0x04
REGION_DATA_LIST, REGION_WEATHER, REGION_CHANCE = 0x18, 0x24, 0x28
REGION_DATA_WEATHERS = 0x08        # TESRegionDataWeather::weatherList

# ---------------------------------------------------------------------------------------------------- image space
TES = 0x011DEA10
TES_IMOD_LIST = 0x6C               # TES +0x6C BSSimpleList<NiPointer<ImageSpaceModifierInstance>> (0x0043B5D0)
IMOD_TIME = 0x011C96FC             # ImageSpaceModifierInstance::GetTime 0x00529990
IMAGE_SPACE_MANAGER = 0x011F91AC
ISM_EFFECTS, ISM_EFFECTS_MAX = 0x08, 0x0C  # pEffectList (NiTPrimitiveArray at +4): m_pBase +4, m_usMaxSize +8
EFFECTS = ('refraction bloom hdr cinematic depth_of_field depth_radial_blur radial_blur fullscreen_blur gethit sunbeams '
           'interface vats_scan motion_blur volumetric_fog map menubg blur3 blur5 blur7 blur9 blur11 blur13 blur15 '
           'brightpass_blur3 brightpass_blur5 brightpass_blur7 brightpass_blur9 brightpass_blur11 brightpass_blur13 '
           'brightpass_blur15 tv water_fft water_displacement noise').split()
ISM_FLOATS = {'fadeColorAlpha': 0x258, 'doubleVisionStrength': 0x25C, 'weatherBlurRadius': 0x260,
              'weatherDoubleVisionStrength': 0x264, 'radialBlurStrength': 0x26C, 'weatherRadialBlurStrength': 0x280,
              'depthOfFieldStrength': 0x2A4, 'depthOfFieldDistance': 0x2AC, 'blurRadius': 0x2D0,
              'menuBackgroundBlend': 0x2F0}
ISM_COLORS = {'modifierColor': 0x214, 'weatherFadeColor': 0x248}
ISM_READ = 0x300

# -------------------------------------------------------------------------------------------------------- lighting
SHADOW_SCENE_NODES = 0x011F91C8
SSN_LIGHTS, SSN_FOG = 0xB4, 0x134
LIGHT_GEOMETRY, LIGHT_SHADOW, LIGHT_SOURCE = 0xE0, 0xEC, 0xF8
NODE_WORLD_POS = 0x8C
CALCULATE_LIGHTING_AT_POINT = 0x00B5B4D0
LIGHTS_MAX, LIT_GEOMETRY_MAX = 512, 1024   # list walk bounds (one pipe read per step)
LIGHT_SCRATCH = 0xE80              # 12 bytes of the agent scratch (others: 0x200..0x800, 0xC00 navmesh, 0xC40 pathact, 0xF00)

# ------------------------------------------------------------------------------------------------------------ fade
REF_RENDER, RENDER_ROOT = 0x64, 0x14
NODE_BOUND, NODE_FLAGS, NODE_CHILDREN = 0x20, 0x30, 0xA0
FLAG_APP_CULLED, FLAG_FADE_VISIBLE, FLAG_IGNORE_FADE = 0x1, 0x4000, 0x8000
FADE_ENABLED = 0x011AD7B4          # BSFadeNode::GetFadeEnabled 0x0054F4B0 (proven)
FADE_MULTS = 0x011AD7B8            # float[11] by LOD mult type (GetFadeOutMultiplier 0x007D1D00)
FADE_IN, FADE_MIN_ALPHA, FADE_SCALE = 0x011AD7EC, 0x011AD7F0, 0x011AD7F4
CULL_FRAME = 0x011F9138            # the frame counter the cull visit 0x00B4E490 copies into BSFadeNode +0xC8
STALE_FRAMES = 20                  # the visit itself treats a node unvisited for 20 frames as new (bsfadenode.cpp)
VISIBLE_THRESHOLD = 0x01012060     # BSFadeNode::IsVisible compares the current fade with this float (tesscript.cpp:2127)
LOD_TYPES = ('none objects items actors trees landscape distant_lod actor_body_part rendered_menu invisible '
             'imposter').split()
SCENE_GRAPH, SG_CAMERA, CAM_POS, CAM_LOD_ADJUST = 0x011DEB7C, 0xAC, 0x8C, 0x110
FORM_VISIBLE_WHEN_DISTANT = 0x10000
CELL_PORTAL_GRAPH = 0xD4           # TESObjectCELL::GetPortalGraph 0x009D9F20 (proven) returns this+0xD4

# ------------------------------------------------------------------------------------------------------------ draw
BS_CULL_APPEND = 0x00C4F1D0        # BSCullingProcess::AppendVirtual(NiGeometry&), proven
DRAW_STATES = ('queued', 'reached_not_queued', 'reached', 'not_reached', 'unknown')
SHADER_PASS_ADD = 0x00BA9EE0       # BSShaderProperty::ShaderPassList::Add(geometry, pass, ...), decomp name only
GEOM_ALPHA, GEOM_SHADER = 0x9C, 0xA8
PP_NORMAL_MAPS, DEFAULT_NORMAL_MAP = 0xB0, 0x011F9510   # EnsureNormalMap 0x00B68D30
DRAW_PREFIX = 'draw:'
SEL_ARG0 = 2
_DRAW_LOCK = threading.Lock()

# ---------------------------------------------------------------------------------------------------------- menus
MENU_ARRAY, INTERFACE_MANAGER = 0x011F3508, 0x011D8A80
REACTION_MAP = 0x011F3358          # BSMap<Tile::Value*, reaction list>
FADE_LIST = 0x011F3348             # BSSimpleList<TileFade*> (Tile 0x00A07ED0 / 0x00A07FC0 walk it)
TILE_VALUES, TILE_NAME, TILE_PARENT = 0x14, 0x20, 0x28
VALUE_ACTIONS = 0x10
REACTION_CHAIN_MAX = 2048          # items per reaction-map bucket walked (a live HUD bucket held ~180)
ACTION_OPS = ('copy add sub mult div min max mod floor ceil abs round gt gte eq neq lt lte and or not onlyif '
              'onlyifnot ref lparen rparen').split()      # Tile::VALUE_ACTION 2000..2025


def _f(raw, off):
    return struct.unpack_from('<f', raw, off)[0] if raw and len(raw) >= off + 4 else None


def _u(raw, off):
    return struct.unpack_from('<I', raw, off)[0] if raw and len(raw) >= off + 4 else None


def _r(v, n=3):
    return None if v is None or not math.isfinite(v) else round(v, n)


def _hex(p):
    return '0x%08X' % p if p else None


class RenderStateTools:
    def __init__(self, live, agent=None, engine_ai=None, world=None, eyes=None, sleep=time.sleep, clock=time.monotonic):
        self.live = live
        self.agent = agent
        self.engine_ai = engine_ai
        self.world = world
        self.eyes = eyes
        self.sleep = sleep
        self.clock = clock

    # ================================================================================================== helpers
    def _describe(self, pointers):
        pointers = [p for p in pointers if p]
        if not pointers or self.agent is None:
            return {}
        d = self.agent.describe_pointers(pointers)
        return {p: {k: v for k, v in (d.get(p) or {}).items() if k in ('formId', 'editorId', 'name')} or None
                for p in pointers}

    def _class(self, pointers):
        pointers = [p for p in pointers if p]
        if not pointers:
            return {}
        if self.world is not None:
            return self.world._classes(pointers)
        return {p: (c or {}).get('class') for p, c in self.live.rtti(pointers).items()}

    def _list(self, head, limit=256):
        """NiTPointerList at an address: head pointer, then nodes {next, prev, data}."""
        node = self.live.u32s([head])[0] if head else 0
        out, seen = [], set()
        while node and node not in seen and len(out) < limit:
            seen.add(node)
            raw = self.live.reads([(node, 12)])[0]
            if not raw:
                break
            nxt, _prev, data = struct.unpack('<III', raw)
            if data:
                out.append(data)
            node = nxt
        return out

    def _root(self, ptr):
        render = self.live.u32s([ptr + REF_RENDER])[0]
        return self.live.u32s([render + RENDER_ROOT])[0] if render else 0

    def _tree(self, root, max_nodes=400):
        """[(ptr, class, parent, depth)] of a scene graph, breadth first."""
        out, level, seen = [], [(root, None, 0)], {root}
        while level and len(out) < max_nodes:
            ptrs = [n for n, _, _ in level]
            classes = self._class(ptrs)
            raws = self.live.reads([(n, 0xA8) for n in ptrs])
            nxt = []
            for (n, parent, d), raw in zip(level, raws):
                cls = classes.get(n) or ''
                out.append((n, cls, parent, d))
                if raw and 'Node' in cls:
                    data, _cap, size = struct.unpack_from('<IHH', raw, NODE_CHILDREN)
                    kids = self.live.reads([(data, 4 * min(size, 128))])[0] if data and size else b''
                    for c in struct.unpack('<%dI' % (len(kids or b'') // 4), kids or b''):
                        if c and c not in seen:
                            seen.add(c)
                            nxt.append((c, n, d + 1))
            level = nxt
        return out

    @staticmethod
    def _is_geometry(cls):
        return any(k in (cls or '') for k in ('TriShape', 'TriStrips', 'Geometry', 'Particles', 'Lines'))

    def _geometries(self, root):
        """[{ptr, class, radius, path flags}] of the geometry under a root, largest bound first."""
        tree = self._tree(root)
        parents = {n: p for n, _, p, _ in tree}
        geos = [(n, cls) for n, cls, _, _ in tree if self._is_geometry(cls)]
        if not geos:
            return []
        bounds = self.live.u32s([n + NODE_BOUND for n, _ in geos])
        radii = self.live.reads([(b + 12, 4) if b else (0, 0) for b in bounds])
        rows = []
        for (n, cls), raw in zip(geos, radii):
            chain, p = [], n
            while p and len(chain) < 64:
                chain.append(p)
                p = parents.get(p)
            flags = self.live.u32s([c + NODE_FLAGS for c in chain])
            culled = [_hex(c) for c, f in zip(chain, flags) if f is not None and f & FLAG_APP_CULLED]
            rows.append({'ptr': n, 'class': cls, 'radius': _f(raw, 0) if raw else None, 'appCulledOnPath': culled})
        rows.sort(key=lambda g: -(g['radius'] or 0.0))
        return rows

    # ====================================================================================================== sky
    def sky(self):
        self.live.in_game()
        sky = self.live.u32s([SKY_INSTANCE])[0]
        if not sky:
            raise ConvError('NOT_READY', 'There is no Sky object yet (it is made at the first world load). Next: load '
                            'a game, then call again.')
        raw = self.live.reads([(sky, SKY_SIZE)])[0]
        if not raw:
            raise ConvError('NOT_READY', 'The Sky object at 0x%08X cannot be read.' % sky)
        climate, region, previous, queued, override = struct.unpack_from('<5I', raw, 0x0C)
        mode = _u(raw, 0xF8)
        imods = struct.unpack_from('<4I', raw, 0x11C)
        climate_rows = []
        for entry in self.live.walk_list(climate + CLIMATE_WEATHERS, 64) if climate else []:
            e = self.live.reads([(entry, 12)])[0]
            if e:
                w, chance, glob = struct.unpack('<III', e)
                climate_rows.append({'weather': w, 'chance': chance, 'chanceGlobal': glob or None})
        regions = self._regions()
        ptrs = [climate, region, previous, queued, override] + [r['weather'] for r in climate_rows] + \
            [r.get('chanceGlobal') or 0 for r in climate_rows] + [p for g in regions for p in g['_ptrs']]
        names = self._describe(ptrs)
        for row in climate_rows:
            row['weather'] = names.get(row['weather']) or _hex(row['weather'])
            row['chanceGlobal'] = names.get(row['chanceGlobal']) if row['chanceGlobal'] else None
        for g in regions:
            g.pop('_ptrs')
            g['region'] = names.get(g['region']) or _hex(g['region'])
            g['regionWeather'] = names.get(g['regionWeather']) if g['regionWeather'] else None
            for w in g['weathers']:
                w['weather'] = names.get(w['weather']) or _hex(w['weather'])
        active = override or region
        blend = _f(raw, 0xF4)
        hour, changed = _f(raw, 0xEC), _f(raw, 0xF0)
        since = None
        if hour is not None and changed is not None:
            since = hour - changed + (24.0 if hour < changed else 0.0)    # FUN_0063d1d0: the same wrap at midnight
        fog = self._scene_fog()
        if fog is not None:
            fog['power'] = _r(_f(raw, 0xE8))
        mode_name = SKY_MODES.get(mode, mode)
        if not active:
            text = 'No weather is set (sky mode %s).' % mode_name
        else:
            name = (names.get(active) or {}).get('editorId') or _hex(active)
            text = 'Weather %s%s' % (name, ' (forced override)' if override else '')
            if previous and blend is not None and blend < 0.999:
                text += ', blending from %s at %d%%' % ((names.get(previous) or {}).get('editorId') or _hex(previous),
                                                        round(blend * 100))
        return verdict(text + '.',
                       'The Sky singleton (Sky::pInstance 0x011CCB78) read with the decomp layout (sky_SkyMatch.h); '
                       'weather blend is m_fWeatherBlend +0xF4 (1 = the current weather fully in). Offsets: %s.'
                       % live_status('Sky.pInstance', 'Sky.weather', 'Sky.blend', 'Sky.mode'),
                       sky=_hex(sky), mode=mode_name,
                       weather={'current': names.get(region), 'previous': names.get(previous) if previous else None,
                                'queued': names.get(queued) if queued else None,
                                'override': names.get(override) if override else None},
                       blend={'weatherBlend': _r(blend), 'currentWeatherBlend': _r(_f(raw, 0xCC)),
                              'targetWeatherBlend': _r(_f(raw, 0xD0)), 'weatherFade': _r(_f(raw, 0x100)),
                              'gameHour': _r(hour), 'weatherChangedHour': _r(changed),
                              'hoursSinceChange': _r(since)},
                       fog=fog,
                       climate={'form': names.get(climate) if climate else None, 'weathers': climate_rows},
                       regions=regions, weatherImagespace=[_hex(p) for p in imods],
                       flags='0x%X' % (_u(raw, 0x118) or 0),
                       uses=['Sky::pInstance 0x011CCB78 (read; Sky::GetInstance 0x0046DD00 allocates and is not '
                             'called)', 'Sky +0x0C climate, +0x10 region weather, +0x14 previous, +0x18 queued, +0x1C '
                             'override, +0xE8 fog power, +0xEC game hour, +0xF0 hour of the last weather change, '
                             '+0xF4 blend, +0xF8 mode (Sky::GetMode 0x00476C90, proven)',
                             'fog start/end: the shadow scene node fog property (ShadowSceneNode *0x011F91C8 +0x134)',
                             'TESClimate +0x30 weather list {weather, chance, global}',
                             'player cell extra RegionList (0x04) -> TESRegion +0x18 data list, +0x24 weather; '
                             'TESRegionDataWeather +0x08 weather list'])

    def _regions(self):
        """The regions of the player's cell (its ExtraRegionList) with each one's weather list."""
        player = self.live.u32s([PLAYER])[0]
        cell = self.live.u32s([player + REF_CELL])[0] if player else 0
        node = self.live.u32s([cell + CELL_EXTRA_HEAD])[0] if cell else 0
        region_list, seen = 0, set()
        while node and node not in seen and len(seen) < 128:
            seen.add(node)
            raw = self.live.reads([(node, 0x10)])[0]
            if not raw:
                break
            if raw[4] == EXTRA_REGION_LIST:
                region_list = _u(raw, 0x0C)
                break
            node = _u(raw, 0x08)
        out = []
        for region in self.live.walk_list(region_list + 4, 32) if region_list else []:
            raw = self.live.reads([(region, 0x2C)])[0]
            if not raw:
                continue
            data = self.live.walk_list(_u(raw, REGION_DATA_LIST), 32) if _u(raw, REGION_DATA_LIST) else []
            classes = self._class(data)
            weathers = []
            for d in data:
                if 'Weather' not in (classes.get(d) or ''):
                    continue
                for entry in self.live.walk_list(d + REGION_DATA_WEATHERS, 64):
                    e = self.live.reads([(entry, 12)])[0]
                    if e:
                        w, chance, glob = struct.unpack('<III', e)
                        weathers.append({'weather': w, 'chance': chance})
            out.append({'region': region, 'regionWeather': _u(raw, REGION_WEATHER) or None,
                        'weatherChance': _r(_f(raw, REGION_CHANCE)), 'weathers': weathers,
                        '_ptrs': [region, _u(raw, REGION_WEATHER) or 0] + [w['weather'] for w in weathers]})
        return out

    # ========================================================================================= imagespace state
    def imagespace_state(self):
        self.live.in_game()
        tes = self.live.u32s([TES])[0]
        if not tes:
            raise ConvError('NOT_READY', 'No TES object (no world loaded). Next: load a game.')
        now = _f(self.live.reads([(IMOD_TIME, 4)])[0], 0)
        instances = self.live.walk_list(tes + TES_IMOD_LIST, 128)
        raws = self.live.reads([(p, 0x30) for p in instances]) if instances else []
        classes = self._class(instances)
        rows, form_ptrs = [], []
        for p, raw in zip(instances, raws):
            if not raw:
                continue
            cls = classes.get(p) or ''
            start = _f(raw, 0x14)
            row = {'instance': _hex(p), 'class': cls or None, 'strength': _r(_f(raw, 0x0C)),
                   'applied': bool(raw[8]), 'hidden': bool(_u(raw, 0x18) & 1),
                   'age': _r(now - start, 2) if now is not None and start is not None and start > -10000 else None,
                   'target': _hex(_u(raw, 0x10)), 'modifier': None, 'blendingFrom': None, 'blendWeight': None}
            if 'Form' in cls:
                row.update(modifier=_u(raw, 0x1C) or None, blendingFrom=_u(raw, 0x20) or None,
                           blendWeight=_r(_f(raw, 0x24)))
                form_ptrs += [_u(raw, 0x1C), _u(raw, 0x20)]
            rows.append(row)
        names = self._describe(form_ptrs)
        for row in rows:
            for key in ('modifier', 'blendingFrom'):
                if row[key]:
                    row[key] = names.get(row[key]) or _hex(row[key])
        ism = self.live.u32s([IMAGE_SPACE_MANAGER])[0]
        effects, values = [], {}
        if ism:
            mraw = self.live.reads([(ism, ISM_READ)])[0]
            base = _u(mraw, ISM_EFFECTS)
            size = struct.unpack_from('<H', mraw, ISM_EFFECTS_MAX)[0] if mraw else 0
            n = min(size, len(EFFECTS))
            ptrs = list(struct.unpack('<%dI' % n, self.live.reads([(base, 4 * n)])[0] or b'\0' * 4 * n)) if base and n \
                else []
            effects = [EFFECTS[i] for i, e in enumerate(ptrs) if e]
            values = {k: _r(_f(mraw, off)) for k, off in ISM_FLOATS.items()}
            values.update({k: [_r(v) for v in struct.unpack_from('<4f', mraw, off)] for k, off in ISM_COLORS.items()})
        live_rows = [r for r in rows if not r['hidden'] and (r['strength'] or 0) > 0]
        strongest = max(live_rows, key=lambda r: r['strength'] or 0) if live_rows else None
        if not rows and not effects:
            text = 'No image-space modifier is running and no image-space effect is active.'
        else:
            text = '%d image-space modifier instance(s)' % len(rows)
            if strongest and isinstance(strongest['modifier'], dict):
                text += '; strongest %s at %s' % (strongest['modifier'].get('editorId') or
                                                  strongest['modifier'].get('formId'), strongest['strength'])
        return verdict(text + '.',
                       'The live modifier instances (TES +0x6C, the list SaveImageSpaceModifierInstances walks) and '
                       "ImageSpaceManager's effect array and blended values (decomp layouts: %s)."
                       % live_status('TES.imageSpaceInstances', 'ImageSpaceModifierInstance.layout',
                                     'ImageSpaceModifierInstance.time', 'ImageSpaceManager.instance'),
                       instances=rows, effects=effects, activeEffects=None,
                       activeEffectsReason=('ImageSpaceEffect::IsActive is virtual (slot +0x18) and each effect '
                                            'overrides it with its own test (settings globals, parameters), so '
                                            'the +0x04 flag is not the answer (live check 2026-11-30: 0 on every '
                                            'effect in an exterior). effects lists the effects that exist.'),
                       manager=values or None,
                       time=_r(now, 2),
                       winner=None,
                       winnerReason=('The per-type priority requests (SetIfHigherPriority 0x00B8B060) are made and '
                                     'used within a frame; the frame they are stored in is not located yet. The '
                                     'strongest instance and the blended manager values are what the screen shows.'),
                       uses=['TES *0x011DEA10 +0x6C instance list', 'ImageSpaceModifierInstance +0x0C strength, '
                             '+0x10 target, +0x14 start time, +0x18 flags; Form +0x1C modifier, +0x20 blending from, '
                             '+0x24 blend weight', 'ImageSpaceManager *0x011F91AC effect array +0x08 (IsEffectActive '
                             '0x00B8B390 calls the virtual IsActive)'])

    # ================================================================================================= lighting
    def _walk_many(self, heads, limit):
        """Several NiTPointerLists at once: one read per step for all of them (not one per node).
        Returns ([data pointers] per head, [capped] per head)."""
        nodes = self.live.u32s(heads) if heads else []
        out = [[] for _ in heads]
        capped = [False] * len(heads)
        seen = [set() for _ in heads]
        active = [(i, n) for i, n in enumerate(nodes) if n]
        steps = 0
        while active:
            if steps >= limit:
                for i, _ in active:
                    capped[i] = True
                break
            raws = self.live.reads([(n, 12) for _, n in active])
            nxt = []
            for (i, n), raw in zip(active, raws):
                seen[i].add(n)
                if not raw or len(raw) < 12:
                    continue
                link, _prev, data = struct.unpack('<III', raw)
                if data:
                    out[i].append(data)
                if link and link not in seen[i]:
                    nxt.append((i, link))
            active = nxt
            steps += 1
        return out, capped

    def lighting(self, ref=None, allow_unproven=False, limit=64, offset=0):
        self.live.in_game()
        # The walks run as one read scope even when the call is an act (allow_unproven): an act call's reads are
        # otherwise paced one per game frame, so walking the lit lists took seconds and read lists that changed
        # between frames (live check 2026-11-30: 5.6 s and stale lightsRef rows).
        with fnv_link.read_call():
            ssn = self.live.u32s([SHADOW_SCENE_NODES])[0]
            if not ssn:
                raise ConvError('NOT_READY', 'No shadow scene node (no world loaded). Next: load a game.')
            (scene_lights,), (lights_capped,) = self._walk_many([ssn + SSN_LIGHTS], LIGHTS_MAX)
            raws = self.live.reads([(p, 0xFC) for p in scene_lights]) if scene_lights else []
            sources = [_u(raw, LIGHT_SOURCE) if raw else 0 for raw in raws]
            classes = self._class(sources)
            pos_raw = self.live.reads([(s + NODE_WORLD_POS, 12) if s else (0, 0) for s in sources]) if sources else []
            target, geos, centre = None, set(), None
            lits, lit_capped = [None] * len(scene_lights), [False] * len(scene_lights)
            if ref:
                r = self.live.resolve_ref(ref)
                target = r
                root = self._root(r['ptr'])
                geos = {g['ptr'] for g in self._geometries(root)} if root else set()
                if self.eyes is not None:
                    c, _radius, _ = self.eyes.ref_bound(ref)
                    centre = tuple(c) if c else None
                # the lit-geometry lists are walked only for a ref, all lights in step (one read per step), bounded
                lits, lit_capped = self._walk_many([p + LIGHT_GEOMETRY for p in scene_lights], LIT_GEOMETRY_MAX)
            rows = []
            for p, raw, src, praw, lit, cap in zip(scene_lights, raws, sources, pos_raw, lits, lit_capped):
                if not raw:
                    continue
                position = [_r(v, 1) for v in struct.unpack('<3f', praw)] if praw and len(praw) == 12 else None
                row = {'sceneLight': _hex(p), 'light': _hex(src), 'class': classes.get(src), 'position': position,
                       'castsShadows': bool(raw[LIGHT_SHADOW])}
                if ref:
                    hit = bool(geos & set(lit))
                    row['litGeometry'] = len(lit)
                    row['litGeometryCapped'] = cap
                    row['lightsRef'] = True if hit else (None if cap else False)
                    if centre and position:
                        row['distance'] = _r(math.dist(centre, position), 1)
                rows.append(row)
            if ref:
                rows.sort(key=lambda x: (x['lightsRef'] is not True, x.get('distance') or 0.0))
            fog = self._scene_fog(ssn)
        point = None
        point_reason = None
        if ref and centre and allow_unproven:
            point = self._light_at(ssn, centre)
        elif ref and allow_unproven:
            point_reason = 'The reference has no bound centre (no 3D, or no bound reader here): no point to light.'
        elif ref:
            point_reason = ('CalculateLightingAtPoint 0x00B5B4D0 is a decomp name, not proven: pass '
                            'allow_unproven=true to run it (guarded) at the reference.')
        else:
            point_reason = 'Give ref to get the light value at it.'
        touching = [x for x in rows if x.get('lightsRef') is True]
        casters = [x for x in rows if x['castsShadows']]
        text = '%d scene lights, %d cast shadows' % (len(rows), len(casters))
        if ref:
            text += '; %d light %s' % (len(touching), target['formId'])
        return verdict(text + '.',
                       "The world's shadow scene node lights (+0xB4); each scene light's lit-geometry list (+0xE0, "
                       'filled by ShadowSceneLight::AddGeometry 0x00B9F480) tells whether it lights the '
                       "reference's geometry; shadow flag +0xEC as AppendLightStats 0x00B5C7D0 counts it. Decomp "
                       'layouts, %s. The lit-geometry lists are walked only with ref (at most %d '
                       'nodes each; lightsRef is null when a capped list did not hold it).'
                       % (live_status('ShadowSceneLight.litGeometry', 'ShadowSceneNode.fog'), LIT_GEOMETRY_MAX),
                       lights=page(rows, limit, offset), lightsWalkCapped=lights_capped, shadowCasters=len(casters), fog=fog, lightAtRef=point, lightAtRefReason=point_reason,
                       uses=['ShadowSceneNode *0x011F91C8 +0xB4 lights, +0x134 BSFogProperty (+0x2C start, +0x30 '
                             'end, +0x54 color, +0x60 alpha)', 'ShadowSceneLight +0xE0 lit geometry, +0xEC shadow, '
                             '+0xF8 NiLight (checked live)'])

    def _scene_fog(self, ssn=None):
        """The fog the scene is drawn with: the shadow scene node's BSFogProperty (start, end, colour)."""
        ssn = ssn or self.live.u32s([SHADOW_SCENE_NODES])[0]
        fog_ptr = self.live.u32s([ssn + SSN_FOG])[0] if ssn else 0
        f = self.live.reads([(fog_ptr, 0x64)])[0] if fog_ptr else None
        if not f:
            return None
        return {'start': _r(_f(f, 0x2C), 1), 'end': _r(_f(f, 0x30), 1),
                'color': [_r(v) for v in struct.unpack_from('<3f', f, 0x54)], 'alpha': _r(_f(f, 0x60))}

    def _light_at(self, ssn, centre):
        buf = self.agent._buffer() + LIGHT_SCRATCH
        self.live.link.one('wr', word(buf), bytes(12).hex())
        out = self.live.engine_call('0x%08X' % CALCULATE_LIGHTING_AT_POINT, '0x%08X' % ssn,
                                    [{'type': 'float', 'value': centre[0]}, {'type': 'float', 'value': centre[1]},
                                     {'type': 'float', 'value': centre[2]}, {'type': 'ptr', 'value': '0x%08X' % buf},
                                     {'type': 'ptr', 'value': '0x%08X' % (buf + 4)},
                                     {'type': 'ptr', 'value': '0x%08X' % (buf + 8)}, {'type': 'ptr', 'value': '0x0'}],
                                    'float', 'thiscall', True)
        raw = self.live.reads([(buf, 12)])[0] or bytes(12)
        count, ambient, diffuse = struct.unpack('<iff', raw)
        return {'point': [_r(v, 1) for v in centre], 'total': _r(out.get('result')), 'countAfterLit': count,
                'ambient': _r(ambient), 'directional': _r(diffuse),
                'countAfterLit_is': 'the int& out argument: lights processed after the running total became > 0 '
                                    '(not the number of lights reaching the point)',
                'function': 'ShadowSceneNode::CalculateLightingAtPoint 0x00B5B4D0 (decomp name, guarded call)'}

    # ===================================================================================================== fade
    def fade(self, ref):
        self.live.in_game()
        r = self.live.resolve_ref(ref)
        root = self._root(r['ptr'])
        form_flags = self.live.u32s([r['ptr'] + 8])[0] or 0
        vwd = bool(form_flags & FORM_VISIBLE_WHEN_DISTANT)
        if not root:
            return verdict('%s has no 3D loaded: there is nothing to fade.' % r['formId'],
                           'Its cell is not attached, it is disabled, or its model failed to load. Next: '
                           'fnv_visibility (check), fnv_cell_grid.', ref=r['formId'], fade=None,
                           visibleWhenDistant=vwd)
        state = self._fade_state(r['ptr'], root)
        state['visibleWhenDistant'] = vwd
        return verdict(state.pop('_verdict'), state.pop('_reason'), ref=r['formId'], **state)

    def _fade_state(self, ptr, root):
        cls = self._class([root]).get(root) or ''
        raw = self.live.reads([(root, 0xE4)])[0] or b''
        flags = _u(raw, NODE_FLAGS) or 0
        g = self.live.reads([(FADE_ENABLED, 1), (FADE_MULTS, 44), (FADE_IN, 12), (CULL_FRAME, 4)])
        enabled = bool(g[0] and g[0][0])
        mults = struct.unpack('<11f', g[1]) if g[1] else (None,) * 11
        fade_in, min_alpha, scale = (struct.unpack('<3f', g[2]) if g[2] else (None, None, None))
        frame_now = _u(g[3], 0) if g[3] else None
        sg = self.live.u32s([SCENE_GRAPH])[0]
        cam = self.live.u32s([sg + SG_CAMERA])[0] if sg else 0
        craw = self.live.reads([(cam + CAM_POS, 12), (cam + CAM_LOD_ADJUST, 4)]) if cam else [None, None]
        cam_pos = struct.unpack('<3f', craw[0]) if craw[0] else None
        lod_adjust = _f(craw[1], 0) if craw[1] else None
        node_pos = struct.unpack_from('<3f', raw, NODE_WORLD_POS) if len(raw) >= NODE_WORLD_POS + 12 else None
        distance = math.dist(cam_pos, node_pos) if cam_pos and node_pos else None
        uses = ['BSFadeNode +0xAC near, +0xB0 far, +0xB4 last fade, +0xB8 current fade, +0xC4 LOD mult type, '
                '+0xCC reference, +0xD4 rooms, +0xDC portals (decomp bsfadenode_decls.h)',
                'BSFadeNode::IsVisible 0x005AA8C0 (proven): flags 0x8000 or fading off (0x011AD7B4) or current '
                'fade > 0', 'fade rule of the per-frame cull visit 0x00B4E490 (decomp FadeNodeObj, '
                'bsfadenode.cpp:951): distance x camera LOD adjust (+0x110) / type multiplier (0x011AD7B8) against '
                'near/far x 0x011AD7F4; fades in over 0x011AD7EC, out under 0x011AD7F0; it stamps the frame '
                '(0x011F9138) at +0xC8. Fade::UpdateFade 0x00B4EB10 runs only when the 3D is attached '
                '(TESObjectCELL::AttachReference3D)']
        if 'Fade' not in cls and 'Tree' not in cls:
            return {'_verdict': 'The 3D root is a %s, not a fade node: it does not fade by distance.' % (cls or '?'),
                    '_reason': 'Only BSFadeNode roots (and subclasses) fade; this object draws while its cell is '
                               'attached and the culler keeps it.', 'node': {'ptr': _hex(root), 'class': cls or None},
                    'fade': None, 'uses': uses}
        near, far, last, current = struct.unpack_from('<4f', raw, 0xAC)
        mult_type = _u(raw, 0xC4)
        mult = mults[mult_type] if mult_type is not None and 0 < mult_type < 11 else 1.0
        rooms = len(self.live.walk_list(root + 0xD4, 64))
        portals = len(self.live.walk_list(root + 0xDC, 64))
        threshold = _f(self.live.reads([(VISIBLE_THRESHOLD, 4)])[0], 0)
        visible_now = bool(flags & FLAG_IGNORE_FADE) or not enabled or current > (threshold or 0.0)
        predicted, why = self._fade_rule(distance, lod_adjust, mults, mult_type, near, far, scale, min_alpha, enabled,
                                         fade_in, current)
        visited = _u(raw, 0xC8)
        since = frame_now - visited if frame_now is not None and visited is not None else None
        stale = since is not None and since > STALE_FRAMES
        fade = {'near': _r(near, 1), 'far': _r(far, 1), 'currentFade': _r(current), 'lastFade': _r(last),
                'lodMultType': LOD_TYPES[mult_type] if mult_type is not None and 0 <= mult_type < 11 else mult_type,
                'typeMultiplier': _r(mult), 'ignoresFade': bool(flags & FLAG_IGNORE_FADE),
                'fadeVisibleFlag': bool(flags & FLAG_FADE_VISIBLE), 'frameCounter': visited,
                'framesSinceCullVisit': since, 'stale': stale,
                'rooms': rooms, 'portals': portals}
        engine = {'fadingEnabled': enabled, 'distanceScale': _r(scale), 'fadeInThreshold': _r(fade_in),
                  'minimumAlpha': _r(min_alpha),
                  'cameraLodAdjust': _r(lod_adjust), 'visibleThreshold': _r(threshold)}
        if bool(flags & FLAG_IGNORE_FADE):
            text = 'It never fades: its fade node ignores fading (flag 0x8000).'
        elif not enabled:
            text = 'Distance fading is off in the engine: it draws at any distance.'
        elif visible_now:
            text = 'Faded in (current fade %s) at %s units.' % (_r(current), _r(distance, 0))
        else:
            text = 'Faded out (current fade %s) at %s units: %s' % (_r(current), _r(distance, 0), why)
        if stale and enabled and not bool(flags & FLAG_IGNORE_FADE):
            text = ('Not visited by the culler for %d frames (out of view, or culled before its fade test), so '
                    'the stored fade %s is from then; in view at %s units the rule gives %s.'
                    % (since, _r(current), _r(distance, 0), _r(predicted)))
        return {'_verdict': text,
                '_reason': 'The fade node state against the engine rule (predicted fade %s: %s). Decomp layouts, '
                           '%s.' % (_r(predicted), why, live_status(
                               'BSFadeNode.layout', 'BSFadeNode.IsVisible', 'BSFadeNode.globals', 'NiCamera.lodAdjust',
                               'BSFadeNode.fadeRule', 'BSFadeNode.visibleThreshold')),
                'node': {'ptr': _hex(root), 'class': cls}, 'distance': _r(distance, 1), 'visibleNow': visible_now,
                'predictedFade': _r(predicted), 'fade': fade, 'engine': engine, 'uses': uses}

    @staticmethod
    def _fade_rule(distance, lod_adjust, mults, mult_type, near, far, scale, min_alpha, enabled, fade_in=None,
                   current=None):
        """(predicted fade or None, why) by the per-frame cull visit 0x00B4E490 (fnv_decomp
        src/bsshader/bsfadenode.cpp:951, FadeNodeObj). Live check 2026-11-30: Fade::UpdateFade 0x00B4EB10 (the
        older rule here) has one caller, TESObjectCELL::AttachReference3D, so it sets the fade once at attach;
        the visit is what runs every frame the node is in view. None = the rule does not settle the fade."""
        if not enabled:                                                   # line 953: no fade test at all
            return 1.0, 'fading is off: the culler draws it without a fade test'
        if mult_type == 6:                                                # lines 959-972
            return 1.0, 'type 6 (distant LOD) fades in over time, whatever the distance'
        if mult_type == 10:                                               # lines 999-1004
            return None, 'type 10 (imposter): 1.0 or 0.0 by its always-fade flag (not read)'
        mult = mults[mult_type] if (mult_type is not None and 0 <= mult_type < 11 and mults) else None
        if mult is None or distance is None or lod_adjust is None or scale is None or near is None or far is None:
            return None, 'a value the rule needs could not be read'
        if mult <= 0.0:                                                   # lines 978-984
            return 1.0, 'its type multiplier is %s: always faded in' % _r(mult)
        d = max(distance, 0.0) * (lod_adjust / mult)                      # lines 975-977, 987-988
        near_limit, far_limit = near * scale, far * scale                 # lines 990-994
        amount = 1.0
        if d > near_limit:
            amount = 1.0 - (d - near_limit) / (far_limit - near_limit) if far_limit > near_limit else 0.0
        where = 'scaled distance %s against near %s, far %s: amount %s' % (_r(d, 0), _r(near_limit, 0),
                                                                          _r(far_limit, 0), _r(amount))
        if fade_in is not None and amount > fade_in:                      # lines 1026-1034: fades (or stays) in
            return 1.0, where + ' over the fade-in threshold %s' % _r(fade_in)
        if min_alpha is not None and amount < min_alpha:                  # lines 1035-1043: fades (or stays) out
            return 0.0, where + ' under the minimum alpha %s' % _r(min_alpha)
        if current is not None and current in (0.0, 1.0):                # between the two: it holds where it is
            return current, where + ': between the thresholds, so it stays %s' % ('in' if current else 'out')
        return None, where + ': between the thresholds; it holds its current fade'

    def _stage_hooks(self, allow_unproven):
        # Live check 2026-11-30: NiDX9Renderer::Do_RenderShapeAlt 0x00E745A0 is not the per-shape draw of world
        # geometry (about one call a frame, all from FUN_00A74600; 0 calls for the visible player's shapes), so it is
        # not a stage. The shader pass list (passes) is the evidence that a shape was queued for drawing.
        stages = [('culler', BS_CULL_APPEND, 1, 'BSCullingProcess::AppendVirtual (proven)')]
        if allow_unproven:
            stages.append(('passes', SHADER_PASS_ADD, 2, 'BSShaderProperty::ShaderPassList::Add (decomp name)'))
        return stages

    def _place(self, address, label, nargs, geometry):
        raw = self.live.reads([(address, 16)])[0]
        clean = self.agent.deep._clean_bytes(address, 16) if self.agent is not None else None
        if raw and clean is not None and raw[:8] != clean[:8] and raw[0] != 0xE9:
            raise ConvError('PATCHED_ELSEWHERE', 'Another module changed the start of 0x%08X. Next: fnv_patch_map.'
                            % address)
        return self.engine_ai._hook(address, label, nargs, filt=(SEL_ARG0, geometry))

    def _remove_leftovers(self):
        removed = []
        for h in self.agent.deep.hooks():
            if h['label'].startswith(DRAW_PREFIX):
                self.agent.deep.remove(h['id'])
                removed.append(h['label'])
        return removed

    def draw(self, ref, frames=60, allow_unproven=False):
        self.live.in_game()
        if self.engine_ai is None or self.agent is None:
            raise ConvError('NOT_AVAILABLE', 'draw needs the hook machinery.')
        frames = int(frames)
        if not 1 <= frames <= 600:
            raise ConvError('BAD_ARGUMENTS', 'frames is 1..600.')
        r = self.live.resolve_ref(ref)
        root = self._root(r['ptr'])
        if not root:
            return verdict('%s has no 3D loaded: nothing is drawn.' % r['formId'],
                           'Next: fnv_visibility (check) for why, fnv_cell_grid for its cell.', ref=r['formId'],
                           frames=None, groups=[])
        geos = self._geometries(root)
        if not geos:
            return verdict('%s has no geometry under its 3D root.' % r['formId'],
                           'The model has nodes but no shapes. Next: fnv_scene_graph.', ref=r['formId'], groups=[])
        geo = geos[0]                                   # the largest geometry (by bound radius)
        static = self._draw_static(r['ptr'], root, geo)
        with _DRAW_LOCK:
            leftovers = self._remove_leftovers()
            hooks, failed = [], []
            try:
                for name, address, nargs, what in self._stage_hooks(allow_unproven):
                    try:
                        h = self._place(address, DRAW_PREFIX + name, nargs, geo['ptr'])
                    except Exception as e:  # noqa: BLE001 - one stage held by another tool must not stop the rest
                        failed.append({'stage': name, 'function': what, 'error': str(e)})
                        continue
                    hooks.append({'name': name, 'what': what, 'h': h, 'since': self.engine_ai._seq(h), 'recs': [],
                                  'lost': 0})
                if not hooks:
                    raise ConvError('HOOK_REFUSED', 'No draw stage could be hooked: %s. Next: fnv_hooks list; remove '
                                    'what holds the functions.' % '; '.join(f['error'] for f in failed))
                start = self.live.link.ping().get('frame') or 0
                unknown = set()
                end = self._wait_frames(start, frames, hooks, unknown)
            finally:
                for st in hooks:
                    self.engine_ai._unhook(st['h'])
        if not allow_unproven:
            failed.append({'stage': 'passes', 'function': 'BSShaderProperty::ShaderPassList::Add (decomp name)',
                           'error': 'not traced: pass allow_unproven=true to see whether the shape is queued for '
                                    'drawing (without it, frames are only reached or not reached)'})
        return self._draw_result(r, geo, geos, static, hooks, failed, start, end, frames, leftovers, unknown)

    def _drain(self, hooks, prev, frame, unknown):
        """Read the new records of every stage now, so the 4096-record ring cannot wrap over a long window. Records
        overwritten before they were read (or torn while read) are counted, and the frames since the last drain
        become unknown instead of not reached."""
        for st in hooks:
            seq, recs, torn = self.agent.deep.records(st['h'], st['since'], limit=RING)
            missed = max(0, (seq - RING + 1) - (st['since'] + 1))
            st['since'] = max(st['since'], seq)
            st['recs'].extend(recs)
            if missed or torn:
                st['lost'] += missed + torn
                unknown.update(range(prev, frame + 1))

    def _wait_frames(self, start, frames, hooks=(), unknown=None):
        unknown = set() if unknown is None else unknown
        deadline = self.clock() + min(60.0, 5.0 + frames / 15.0)
        frame = prev = start
        while self.clock() < deadline:
            frame = self.live.link.ping().get('frame') or frame
            self._drain(hooks, prev, frame, unknown)
            prev = frame
            if frame >= start + frames:
                return frame
            self.sleep(0.05)
        self._drain(hooks, prev, frame, unknown)
        return frame

    def _draw_result(self, r, geo, geos, static, hooks, failed, start, end, frames, leftovers, unknown=()):
        window = list(range(start + 1, end + 1))
        records = {st['name']: st['recs'] for st in hooks}
        seen = {name: {rec[22] for rec in recs} for name, recs in records.items()}
        hooked = set(records)
        states = []
        for f in window:
            if 'passes' in hooked and f in seen['passes']:
                states.append('queued')                  # its shader passes were added: it is drawn this frame
            elif f in unknown:
                states.append('unknown')                 # records of this frame may have been lost
            elif 'culler' in hooked and f in seen['culler']:
                # without the pass stage there is no evidence it was not drawn
                states.append('reached_not_queued' if 'passes' in hooked else 'reached')
            elif 'culler' in hooked:
                states.append('not_reached')
            else:
                states.append('unknown')
        groups = []
        for state in DRAW_STATES:
            idx = [f for f, s in zip(window, states) if s == state]
            if idx:
                runs, first, prev = [], idx[0], idx[0]
                for f in idx[1:] + [None]:
                    if f is None or f != prev + 1:
                        runs.append([first, prev])
                        if f is not None:
                            first = f
                    if f is not None:
                        prev = f
                groups.append({'state': state, 'frames': len(idx), 'runs': runs[:10], 'moreRuns': len(runs) > 10})
        stages = []
        for st in hooks:
            name, what, recs = st['name'], st['what'], st['recs']
            row = {'stage': name, 'function': what, 'calls': len(recs), 'frames': len(seen[name]),
                   'recordsLost': st['lost']}
            callers = Counter(rec[5] for rec in recs)
            row['byCaller'] = [{'caller': self.agent._name_of(a) if hasattr(self.agent, '_name_of') else _hex(a),
                                'count': n} for a, n in callers.most_common(5)]
            if name == 'passes':
                row['passEnums'] = [{'pass': p, 'count': n} for p, n in Counter(rec[13] & 0xFFFF for rec in recs)
                                    .most_common(12)]
            stages.append(row)
        if not window:
            text = 'The game drew no frames during the window (paused, in a menu, or loading).'
        else:
            counts = {g['state']: g['frames'] for g in groups}
            parts = ['%s %d' % (s.replace('_', ' '), counts[s])
                     for s in DRAW_STATES if s in counts]
            text = 'Over %d frames: %s.' % (len(window), ', '.join(parts))
        causes = self._draw_causes(static, groups)
        return verdict(text,
                       'Observe-only hooks filtered in the companion to the geometry %s (the largest of %d under the '
                       'root): culler = it passed culling and was appended to the visible set; queued = its '
                       'shader passes were added (allow_unproven), so it is drawn. The hooks were removed after %d frames.' % (_hex(geo['ptr']), len(geos),
                                                                                    frames),
                       ref=r['formId'], geometry={'ptr': _hex(geo['ptr']), 'class': geo['class'],
                                                  'radius': _r(geo['radius'], 1)},
                       otherGeometry=[_hex(g['ptr']) for g in geos[1:16]], window=[start + 1, end],
                       framesAsked=frames, groups=groups, stages=stages, stagesNotHooked=failed,
                       likelyCauses=causes, static=static, leftoverHooksRemoved=leftovers or None,
                       notChecked=['textures rejected for missing mips are refused at load (BSShaderManager::'
                                   'GetTexture 0x00B55840): fnv_warnings', 'room and portal tests run inline in the '
                                   'cull: the rooms and portals the fade node belongs to are listed instead'],
                       uses=['BSCullingProcess::AppendVirtual 0x00C4F1D0 (proven), filtered on argument 0',
                             'ShaderPassList::Add 0x00BA9EE0 (allow_unproven), filtered on argument 0',
                             'record frame word 22'])

    def _draw_static(self, ptr, root, geo):
        state = self._fade_state(ptr, root)
        shader = self.live.u32s([geo['ptr'] + GEOM_SHADER])[0]
        alpha = self.live.u32s([geo['ptr'] + GEOM_ALPHA])[0]
        shader_cls = self._class([shader]).get(shader) if shader else None
        fallback = None
        if shader and 'PPLighting' in (shader_cls or ''):
            maps = self.live.u32s([shader + PP_NORMAL_MAPS])[0]
            first = self.live.u32s([maps])[0] if maps else None
            default = self.live.u32s([DEFAULT_NORMAL_MAP])[0]
            fallback = bool(default and first == default) if first is not None else None
        cell = self.live.u32s([ptr + REF_CELL])[0]
        graph = self.live.u32s([cell + CELL_PORTAL_GRAPH])[0] if cell else 0
        return {'fade': {k: state.get(k) for k in ('visibleNow', 'distance', 'predictedFade')},
                'fadeVerdict': state.get('_verdict'), 'appCulledOnPath': geo['appCulledOnPath'],
                'shader': shader_cls, 'alphaProperty': bool(alpha), 'fallbackNormalMap': fallback,
                'cellPortalGraph': bool(graph), 'rooms': (state.get('fade') or {}).get('rooms')}

    @staticmethod
    def _draw_causes(static, groups):
        states = {g['state'] for g in groups}
        if not states & {'reached_not_queued', 'not_reached'}:
            return []           # queued, reached (passes not traced) or unknown frames give no evidence of a cause
        out = []
        if static['appCulledOnPath']:
            out.append('A node on its path is app-culled (hidden on purpose): %s.' % ', '.join(static['appCulledOnPath']))
        if static['fade'].get('visibleNow') is False:
            out.append('Its fade node is faded out: %s' % static['fadeVerdict'])
        if static['cellPortalGraph']:
            out.append('Its cell has a portal graph: rooms and portals cull what is not in a visible room '
                       '(rooms on its fade node: %s).' % static['rooms'])
        if static['fallbackNormalMap']:
            out.append('Its shader uses the default normal map (its own was missing): it may draw flat or black.')
        if any(g['state'] == 'reached_not_queued' for g in groups):
            out.append('It passed culling but no shader pass was added for it in those frames (its shader or alpha '
                       'skipped it, or it draws through another path).')
        if not out and 'not_reached' in states:
            out.append('Not reached by the culler: outside the view, behind the camera, or culled by a parent.')
        return out

    # ================================================================================================ bindings
    def _menu_root(self, menu):
        from .fnv_world import MENU_IDS
        key = str(menu).lower().replace(' ', '').replace('menu', '') if not str(menu).isdigit() else int(menu)
        if key == 'root':
            im = self.live.u32s([INTERFACE_MANAGER])[0]
            return self.live.u32s([im + 0x9C])[0] if im else 0
        menu_id = key if isinstance(key, int) else MENU_IDS.get(key)
        if not menu_id:
            raise ConvError('BAD_ARGUMENTS', 'menu is a menu name (%s), an id 1001..1084, or root.'
                            % ', '.join(sorted(MENU_IDS)))
        raw = self.live.reads([(MENU_ARRAY + 4, 8)])[0]
        data, _, size = struct.unpack('<IHH', raw)
        idx = menu_id - 0x3E9
        return self.live.u32s([data + 4 * idx])[0] if data and 0 <= idx < size else 0

    def _tile_path(self, tile):
        chain, t = [], tile
        while t and len(chain) < 24:
            chain.append(t)
            t = self.live.u32s([t + TILE_PARENT])[0]
        names = self.agent._tile_name(chain)
        return '/'.join(names.get(t) or '?' for t in reversed(chain))

    def _find_tile(self, root, path, limit=3000):
        want = path.lower().strip('/')
        level, total, matches = [(root, '')], 0, []
        while level and total < limit:
            ptrs = [t for t, _ in level]
            names = self.agent._tile_name(ptrs)
            nxt = []
            for t, parent in level:
                total += 1
                full = (parent + '/' + (names.get(t) or '?')) if parent else (names.get(t) or '?')
                low = full.lower()
                if low == want or low.endswith('/' + want):
                    return t, full, 1
                if want in low:
                    matches.append((t, full))
                nxt += [(c, full) for c in self.agent._children(t)]
            level = nxt
        return (matches[0][0], matches[0][1], len(matches)) if matches else (None, None, 0)

    def _values(self, tile):
        head = self.live.reads([(tile + TILE_VALUES, 8)])[0]
        data, size = struct.unpack('<II', head) if head else (0, 0)
        if not data or not size:
            return []
        raw = self.live.reads([(data, 4 * min(size, 120))])[0] or b''
        ptrs = [p for p in struct.unpack('<%dI' % (len(raw) // 4), raw) if p]
        out = []
        for p, v in zip(ptrs, self.live.reads([(p, 0x14) for p in ptrs])):
            if v:
                trait, parent, num, string, action = struct.unpack('<IIfII', v)
                out.append({'ptr': p, 'trait': trait, 'parent': parent, 'num': num, 'string': string,
                            'action': action})
        return out

    def _reactions(self, values):
        """{value: [values that read it]} from the reaction map (BSMap: size +4, buckets +8; item next +0, key +4,
        list +8; bucket = key % size, the map's hash 0x00A0D260). Live check 2026-11-30: the HUD map holds about
        6,700 entries in 37 buckets, so a bucket chain is ~180 items long: the needed buckets are walked in step
        (one batched read per step, not one read per item), up to REACTION_CHAIN_MAX items each."""
        raw = self.live.reads([(REACTION_MAP, 0x10)])[0]
        if not raw:
            return None
        size, table = struct.unpack_from('<II', raw, 4)
        if not size or not table or not values:
            return {}
        want = set(values)
        heads = self.live.u32s([table + 4 * (v % size) for v in values])
        found = {}
        active = {h for h in heads if h}
        seen = set()
        steps = 0
        while active and steps < REACTION_CHAIN_MAX and len(found) < len(want):
            items = sorted(active - seen)
            seen.update(items)
            raws = self.live.reads([(i, 12) for i in items])
            active = set()
            for i, r in zip(items, raws):
                if not r or len(r) < 12:
                    continue
                nxt, key, lst = struct.unpack('<III', r)
                if key in want and key not in found:
                    found[key] = lst
                if nxt and nxt not in seen:
                    active.add(nxt)
            steps += 1
        out = {v: [] for v in values}
        lists = {v: found[v] for v in values if found.get(v)}
        nodes = dict(lists)
        guard = 0
        while nodes and guard < 64:
            keys = list(nodes)
            raws = self.live.reads([(nodes[k], 8) for k in keys])
            nxt = {}
            for k, r in zip(keys, raws):
                if not r:
                    continue
                dep, node = struct.unpack('<II', r)
                if dep:
                    out[k].append(dep)
                if node and len(out[k]) < 64:
                    nxt[k] = node
            nodes = nxt
            guard += 1
        return out

    def _fades(self):
        out = []
        for item in self.live.walk_list(FADE_LIST, 256):
            raw = self.live.reads([(item, 0x1C)])[0]
            if raw:
                start, end, started, duration, trait, tile, kind = struct.unpack('<ffIfIIi', raw)
                out.append({'from': _r(start), 'to': _r(end), 'startedMs': started, 'seconds': _r(duration / 1000.0)
                            if duration and duration > 1 else _r(duration), 'trait': trait, 'tile': tile, 'type': kind})
        return out

    def bindings(self, menu='hud', path=None, traits=None):
        self.live.ready()
        if self.agent is None or self.world is None:
            raise ConvError('NOT_AVAILABLE', 'bindings needs the menu readers.')
        if not path:
            raise ConvError('BAD_ARGUMENTS', 'bindings needs path: a tile path or the end of one, as fnv_menu tiles '
                            'prints it. Next: fnv_menu action=tiles menu=%s to see the paths.' % menu)
        root = self._menu_root(menu)
        if not root:
            return verdict('That menu has no tile tree now.', 'It is not open or not created. Next: open it, or '
                           'fnv_menu state.', menu=menu, tile=None, bindings=[])
        tile, full, matches = self._find_tile(root, path)
        if not tile:
            raise ConvError('NOT_FOUND', 'No tile path in %s contains %r. Next: fnv_menu action=tiles menu=%s.'
                            % (menu, path, menu))
        names = self.world._trait_names()
        by_name = {v.lower(): k for k, v in names.items()}
        wanted = {by_name.get(t.lower(), t) for t in traits} if traits else None
        values = self._values(tile)
        fades = [f for f in self._fades() if f['tile'] == tile]
        text_ptrs = [v['string'] for v in values if v['string']]
        texts = dict(zip(text_ptrs, self.agent.social._texts(text_ptrs, 200))) if text_ptrs else {}
        reactions = self._reactions([v['ptr'] for v in values]) or {}
        rows = []
        for v in values:
            tname = names.get(v['trait'], '0x%X' % v['trait'])
            if wanted is not None and v['trait'] not in wanted and tname not in wanted:
                continue
            actions = self._actions(v['action'], names)
            readers = []
            for dep in reactions.get(v['ptr']) or []:
                d = self.live.reads([(dep, 8)])[0]
                if d:
                    dtrait, dtile = struct.unpack('<II', d)
                    readers.append({'tile': self._tile_path(dtile) if dtile else None,
                                    'trait': names.get(dtrait, '0x%X' % dtrait)})
            mine = [dict((k, x) for k, x in f.items() if k != 'tile') for f in fades if f['trait'] == v['trait']]
            if wanted is None and not (actions or readers or mine):
                continue
            rows.append({'trait': tname, 'value': texts.get(v['string']) if v['string'] else _r(v['num']),
                         'drivenBy': actions, 'readBy': readers, 'fades': mine})
        cls = self._class([tile]).get(tile)
        if rows:
            driven = sum(1 for x in rows if x['drivenBy'])
            text = '%s: %d trait(s) with bindings, %d driven by an action list.' % (full, len(rows), driven)
        else:
            text = '%s: no trait has an action list, a reader or a running fade.' % full
        return verdict(text,
                       "Each trait value's action list (Tile::Value +0x10: copy/add/... with a constant or another "
                       "trait), the traits that read it (the reaction map 0x011F3358) and running fades (0x011F3348). "
                       'Decomp layouts, %s.' % live_status('Tile.Value.actions', 'Tile.reactionMap', 'Tile.fadeList'),
                       menu=menu, tile={'path': full, 'class': cls, 'ptr': _hex(tile), 'otherMatches': max(0, matches - 1)},
                       bindings=rows, template=None,
                       templateReason=('A built tile keeps no link to its XML file or template: templates are looked '
                                       'up by name (FindTemplateByName 0x00A0AF10) only while a menu file is parsed.'),
                       uses=['Tile values +0x14 (array) +0x18 (count); Value: trait +0, tile +4, number +8, string '
                             '+0xC, actions +0x10', 'Tile::Action: type +4 (2000 copy .. 2025), next +8; FloatAction '
                             'value +0xC; RefValueAction referenced value +0xC',
                             'reaction map (NiTPointerMap: size +4, buckets +8; item next, key, list)'])

    def _actions(self, head, names):
        out, node, seen = [], head, set()
        chain = []
        while node and node not in seen and len(chain) < 32:
            seen.add(node)
            raw = self.live.reads([(node, 0x10)])[0]
            if not raw:
                break
            chain.append((node, raw))
            node = _u(raw, 8)
        classes = self._class([n for n, _ in chain])
        for n, raw in chain:
            op = _u(raw, 4)
            name = ACTION_OPS[op - 2000] if op is not None and 2000 <= op <= 2025 else op
            cls = classes.get(n) or ''
            row = {'op': name}
            if 'Ref' in cls:
                src = _u(raw, 0x0C)
                s = self.live.reads([(src, 0x0C)])[0] if src else None
                if s:
                    strait, stile, snum = struct.unpack('<IIf', s)
                    row['source'] = {'tile': self._tile_path(stile) if stile else None,
                                     'trait': names.get(strait, '0x%X' % strait), 'value': _r(snum)}
                else:
                    row['source'] = None
            else:
                c = _f(raw, 0x0C)
                if name in ('lparen', 'rparen') and c is not None and 2000 <= c <= 2023 and c == int(c):
                    row['groupOp'] = ACTION_OPS[int(c) - 2000]       # the operator applied to the group's result
                else:
                    row['constant'] = _r(c)
            out.append(row)
        return out
