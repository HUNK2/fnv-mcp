"""Task 5 (nt-render): fnv_render sky / imagespace_state / lighting, fnv_visibility fade / draw, fnv_menu bindings.
A fake memory and fake hook machinery; no game."""
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fnv_mcp import fnv_render_state as rs  # noqa: E402
from fnv_mcp.fnv_conv import ConvError  # noqa: E402
from fnv_mcp.fnv_render import RenderTools  # noqa: E402


class Mem:
    def __init__(self):
        self.mem = {}
        self.classes = {}

    def put(self, addr, data):
        for k, b in enumerate(data):
            self.mem[addr + k] = b

    def u32(self, addr, value):
        self.put(addr, struct.pack('<I', value))

    def f32(self, addr, *values):
        self.put(addr, struct.pack('<%df' % len(values), *values))


class FakeLink:
    def __init__(self, mem):
        self.m = mem
        self.frame = 1000
        self.step = 1
        self.writes = []

    def ping(self):
        self.frame += self.step
        return {'frame': self.frame}

    def one(self, op, *args):
        if op == 'wr':
            self.writes.append(args)
            self.m.put(int(args[0], 16), bytes.fromhex(args[1]))
        return {'ok': True}


class FakeLive:
    def __init__(self):
        self.m = Mem()
        self.link = FakeLink(self.m)
        self.calls = []

    def in_game(self):
        return {'loaded': True}

    ready = in_game

    def u32s(self, addresses):
        return [struct.unpack('<I', bytes(self.m.mem.get(a + k, 0) for k in range(4)))[0] if a else None
                for a in addresses]

    def reads(self, spans):
        return [bytes(self.m.mem.get(a + k, 0) for k in range(n)) if a else None for a, n in spans]

    def walk_list(self, head, limit=500):
        out, node, seen = [], head, set()
        while node and node not in seen and len(out) < limit:
            seen.add(node)
            data, nxt = struct.unpack('<II', self.reads([(node, 8)])[0])
            if data:
                out.append(data)
            node = nxt
        return out

    def rtti(self, pointers):
        return {p: {'class': self.m.classes.get(p)} for p in pointers}

    def resolve_ref(self, ref):
        return {'ptr': int(ref, 16), 'formId': ref.upper()}

    def engine_call(self, function, this=None, args=None, returns='int', convention=None, allow_unproven=False):
        self.calls.append((function, this, args, allow_unproven))
        buf = int(args[3]['value'], 16)
        self.m.put(buf, struct.pack('<iff', 2, 0.25, 0.5))
        return {'result': 1.75}


class FakeAgent:
    def __init__(self, live):
        self.live = live
        self.deep = FakeDeep(live)
        self.social = self

    def describe_pointers(self, pointers):
        return {p: {'formId': '%08X' % p, 'editorId': 'Form%X' % p} for p in pointers}

    def _buffer(self):
        return 0x90000

    def _tile_name(self, tiles):
        return {t: self.live.m.classes.get(('name', t)) for t in tiles}

    def _children(self, tile):
        return self.live.m.classes.get(('kids', tile), [])

    def _texts(self, ptrs, limit=400):
        return [self.live.m.classes.get(('text', p)) for p in ptrs]


class FakeDeep:
    def __init__(self, live):
        self.live = live
        self.installed = []
        self.removed = []
        self.recs = {}
        self.bump = {}

    def hooks(self):
        return list(self.installed)

    def remove(self, hid):
        self.removed.append(hid)
        self.installed = [h for h in self.installed if h['id'] != hid]

    def records(self, h, since=0, limit=4096):
        """Sequence numbers 1..n (plus `bump`: records already overwritten in the ring before the first read)."""
        recs, bump = self.recs.get(h['label'], []), self.bump.get(h['label'], 0)
        seq = len(recs) + bump
        return seq, (recs[max(0, since - bump):] if since < seq else []), 0

    def _clean_bytes(self, address, length):
        return None


class FakeEngineAI:
    def __init__(self, deep):
        self.deep = deep
        self.placed = []

    def _hook(self, address, label, nargs, deref=(0, 0), snap=(0, 0), filt=(0, 0)):
        h = {'id': str(len(self.placed) + 1), 'label': label, 'target': '0x%08X' % address}
        self.placed.append((address, label, nargs, filt))
        self.deep.installed.append(h)
        return h

    def _seq(self, h):
        return 0

    def _unhook(self, h):
        self.deep.remove(h['id'])
        return True


class FakeWorld:
    def __init__(self, live):
        self.live = live

    def _classes(self, pointers):
        return {p: self.live.m.classes.get(p) for p in pointers}

    def _trait_names(self):
        return {0x0FA0: '_x', 0x0FA1: '_y', 0x0FAA: '_alpha', 0x07D0: 'user0'}


def tools(live=None, sleep=None):
    live = live or FakeLive()
    agent = FakeAgent(live)
    return live, agent, rs.RenderStateTools(live, agent=agent, engine_ai=FakeEngineAI(agent.deep),
                                            world=FakeWorld(live), sleep=sleep or (lambda s: None))


def record(frame, caller=0x00401234, arg1=0):
    r = [0] * 48
    r[5], r[13], r[22] = caller, arg1, frame
    return r


class SkyTests(unittest.TestCase):
    def build(self, override=0, blend=0.4):
        live, agent, t = tools()
        m = live.m
        sky, climate = 0x1000, 0x2000
        m.u32(rs.SKY_INSTANCE, sky)
        m.u32(sky + 0x0C, climate)
        m.u32(sky + 0x10, 0x3000)
        m.u32(sky + 0x14, 0x3100)
        m.u32(sky + 0x1C, override)
        m.f32(sky + 0xF4, blend)
        m.f32(sky + 0xE8, 1.5, 23.5, 22.5)          # fog power, game hour, hour of the last weather change
        ssn, fog = 0x6000, 0x6100                    # the scene fog property gives start and end
        m.u32(rs.SHADOW_SCENE_NODES, ssn)
        m.u32(ssn + rs.SSN_FOG, fog)
        m.f32(fog + 0x2C, 100.0, 9000.0)
        m.u32(sky + 0xF8, 3)
        # climate weather list: inline first node {entry, next}
        m.u32(climate + 0x30, 0x2100)
        m.u32(climate + 0x34, 0x2200)
        m.u32(0x2200, 0x2110)
        m.put(0x2100, struct.pack('<III', 0x3000, 60, 0))
        m.put(0x2110, struct.pack('<III', 0x3100, 40, 0))
        # player cell with a region list holding one region with a weather data entry
        player, cell, extra, rlist, region, dlist, wdata = 0x5000, 0x5100, 0x5200, 0x5300, 0x5400, 0x5500, 0x5600
        m.u32(rs.PLAYER, player)
        m.u32(player + rs.REF_CELL, cell)
        m.u32(cell + rs.CELL_EXTRA_HEAD, extra)
        m.mem[extra + 4] = rs.EXTRA_REGION_LIST
        m.u32(extra + 0x0C, rlist)
        m.u32(rlist + 4, region)
        m.u32(region + rs.REGION_DATA_LIST, dlist)
        m.u32(region + rs.REGION_WEATHER, 0x3000)
        m.u32(dlist, wdata)
        m.classes[wdata] = 'TESRegionDataWeather'
        m.u32(wdata + rs.REGION_DATA_WEATHERS, 0x5700)
        m.put(0x5700, struct.pack('<III', 0x3200, 100, 0))
        return t

    def test_weather_blend_climate_and_regions(self):
        out = self.build().sky()
        self.assertEqual(list(out)[:2], ['verdict', 'reason'])
        self.assertIn('Form3000', out['verdict'])
        self.assertIn('blending from Form3100 at 40%', out['verdict'])
        self.assertEqual(out['mode'], 'full')
        self.assertEqual(out['blend']['weatherBlend'], 0.4)
        self.assertEqual((out['fog']['start'], out['fog']['end'], out['fog']['power']), (100.0, 9000.0, 1.5))
        self.assertEqual((out['blend']['gameHour'], out['blend']['hoursSinceChange']), (23.5, 1.0))
        self.assertNotIn('weatherChance', out['blend'])     # +0xF0 is the hour of the change (live 2026-11-30)
        self.assertEqual([w['chance'] for w in out['climate']['weathers']], [60, 40])
        self.assertIsNone(out['weather']['override'])
        [region] = out['regions']
        self.assertEqual(region['weathers'][0]['weather']['editorId'], 'Form3200')
        self.assertEqual(region['regionWeather']['editorId'], 'Form3000')

    def test_override_is_named(self):
        out = self.build(override=0x3300, blend=1.0).sky()
        self.assertIn('Form3300 (forced override)', out['verdict'])
        self.assertNotIn('blending', out['verdict'])

    def test_no_sky_is_not_ready(self):
        _, _, t = tools()
        with self.assertRaises(ConvError) as e:
            t.sky()
        self.assertEqual(e.exception.code, 'NOT_READY')

    def test_render_tools_dispatch(self):
        t = self.build()
        render = RenderTools(t.live)
        render.state = t
        self.assertIn('verdict', render.run('sky'))
        with self.assertRaises(ConvError):
            RenderTools(t.live).run('sky')       # without the state tools: still an unknown action


class ImageSpaceTests(unittest.TestCase):
    def test_instances_effects_and_manager(self):
        live, _, t = tools()
        m = live.m
        tes, inst, ism, effects = 0x1000, 0x2000, 0x3000, 0x3400
        m.u32(rs.TES, tes)
        m.u32(tes + rs.TES_IMOD_LIST, inst)
        m.f32(rs.IMOD_TIME, 50.0)
        m.classes[inst] = 'ImageSpaceModifierInstanceForm'
        m.mem[inst + 8] = 1
        m.f32(inst + 0x0C, 0.8)
        m.f32(inst + 0x14, 45.0)
        m.u32(inst + 0x1C, 0x4000)
        m.f32(inst + 0x24, 0.5)
        m.u32(rs.IMAGE_SPACE_MANAGER, ism)
        m.u32(ism + rs.ISM_EFFECTS, effects)
        m.put(ism + rs.ISM_EFFECTS_MAX, struct.pack('<H', 34))
        m.u32(effects + 4 * 1, 0x3500)          # bloom
        m.u32(effects + 4 * 7, 0x3600)          # fullscreen blur
        m.mem[0x3500 + 4] = 1
        m.mem[0x3600 + 4] = 0
        m.f32(ism + 0x258, 0.25)
        out = t.imagespace_state()
        [row] = out['instances']
        self.assertEqual(row['strength'], 0.8)
        self.assertEqual(row['age'], 5.0)
        self.assertEqual(row['modifier']['editorId'], 'Form4000')
        # IsActive is virtual per effect: the +0x04 byte is not read as "active" (live check 2026-11-30)
        self.assertIsNone(out['activeEffects'])
        self.assertTrue(out['activeEffectsReason'])
        self.assertEqual(out['effects'], ['bloom', 'fullscreen_blur'])
        self.assertEqual(out['manager']['fadeColorAlpha'], 0.25)
        self.assertIsNone(out['winner'])
        self.assertTrue(out['winnerReason'])
        self.assertIn('strongest Form4000', out['verdict'])


class ImageSpaceEmptyTests(unittest.TestCase):
    def test_nothing_running(self):
        live, _, t = tools()
        live.m.u32(rs.TES, 0x1000)
        out = t.imagespace_state()
        self.assertEqual(list(out)[:2], ['verdict', 'reason'])
        self.assertEqual(out['instances'], [])
        self.assertIsNone(out['activeEffects'])
        self.assertEqual(out['effects'], [])


def scene(live, ref=0x7000, root=0x7100, geo=0x7200, geo2=0x7300):
    """A reference whose root node has two geometries; geo is the larger."""
    m = live.m
    m.u32(ref + rs.REF_RENDER, 0x7A00)
    m.u32(0x7A00 + rs.RENDER_ROOT, root)
    m.classes.update({root: 'BSFadeNode', geo: 'NiTriShape', geo2: 'NiTriStrips'})
    m.u32(root + rs.NODE_CHILDREN, 0x7400)
    m.put(root + rs.NODE_CHILDREN + 4, struct.pack('<HH', 2, 2))
    m.u32(0x7400, geo2)
    m.u32(0x7404, geo)
    for g, radius in ((geo, 300.0), (geo2, 20.0)):
        m.u32(g + rs.NODE_BOUND, g + 0x500)
        m.f32(g + 0x500 + 12, radius)
    return ref, root, geo


class LightingTests(unittest.TestCase):
    def build(self):
        live, agent, t = tools()
        m = live.m
        ref, root, geo = scene(live)
        ssn = 0x1000
        m.u32(rs.SHADOW_SCENE_NODES, ssn)
        m.u32(ssn + rs.SSN_LIGHTS, 0x1100)                 # node {next, prev, data}
        m.put(0x1100, struct.pack('<III', 0x1110, 0, 0x2000))
        m.put(0x1110, struct.pack('<III', 0, 0, 0x3000))
        for light, src, pos, shadow in ((0x2000, 0x2500, (0.0, 0.0, 0.0), 1), (0x3000, 0x3500, (500.0, 0.0, 0.0), 0)):
            m.u32(light + rs.LIGHT_SOURCE, src)
            m.mem[light + rs.LIGHT_SHADOW] = shadow
            m.classes[src] = 'NiPointLight'
            m.f32(src + rs.NODE_WORLD_POS, *pos)
        m.u32(0x3000 + rs.LIGHT_GEOMETRY, 0x3800)          # the second light lists the ref's geometry
        m.put(0x3800, struct.pack('<III', 0, 0, geo))
        m.u32(ssn + rs.SSN_FOG, 0x4000)
        m.f32(0x4000 + 0x2C, 200.0, 8000.0)
        m.f32(0x4000 + 0x54, 0.5, 0.6, 0.7, 1.0)

        class Eyes:
            def ref_bound(self, r):
                return (490.0, 0.0, 0.0), 50.0, None
        t.eyes = Eyes()
        return live, t, ref

    def test_lighting_pages_with_offset(self):
        live, t, ref = self.build()
        out = t.lighting('%X' % ref, offset=1)
        self.assertEqual((out['lights']['total'], out['lights']['offset'], out['lights']['count']), (2, 1, 1))
        self.assertEqual(out['lights']['rows'][0]['sceneLight'], t.lighting('%X' % ref)['lights']['rows'][1]['sceneLight'])

    def test_render_run_passes_offset_to_lighting(self):
        from fnv_mcp.fnv_render import RenderTools
        seen = {}

        class State:
            def lighting(self, ref, allow_unproven, offset=0):
                seen.update(ref=ref, allow_unproven=allow_unproven, offset=offset)
                return {}
        tools = RenderTools.__new__(RenderTools)
        tools.state = State()
        tools.run('lighting', ref='player', allow_unproven=False, offset=64)
        self.assertEqual(seen, {'ref': 'player', 'allow_unproven': False, 'offset': 64})

    def test_lights_on_ref_shadows_and_fog(self):
        live, t, ref = self.build()
        out = t.lighting('%X' % ref)
        self.assertEqual(out['shadowCasters'], 1)
        rows = out['lights']['rows']
        self.assertEqual(out['lights']['total'], 2)
        self.assertFalse(out['lights']['more'])
        self.assertEqual(rows[0]['sceneLight'], '0x00003000')
        self.assertTrue(rows[0]['lightsRef'])
        self.assertFalse(rows[1]['lightsRef'])
        self.assertEqual(rows[0]['litGeometry'], 1)
        self.assertEqual(out['fog']['end'], 8000.0)
        self.assertIsNone(out['lightAtRef'])
        self.assertIn('allow_unproven', out['lightAtRefReason'])
        self.assertEqual(live.calls, [])

    def test_light_value_only_with_allow_unproven(self):
        live, t, ref = self.build()
        out = t.lighting('%X' % ref, allow_unproven=True)
        [(fn, this, args, allowed)] = live.calls
        self.assertEqual(fn, '0x00B5B4D0')
        self.assertTrue(allowed)
        self.assertEqual([a['value'] for a in args[:3]], [490.0, 0.0, 0.0])
        self.assertEqual(out['lightAtRef']['countAfterLit'], 2)
        self.assertEqual(out['lightAtRef']['directional'], 0.5)

    def test_walks_are_one_read_scope_even_as_act(self):
        # live check 2026-11-30: with allow_unproven the call is an act, whose reads were paced one per frame
        # (5.6 s, and lit lists that changed between frames); the walks must run inside fnv_link.read_call()
        from fnv_mcp import fnv_link
        live, t, ref = self.build()
        scopes = []
        real = live.reads

        def scoped(spans):
            scopes.append(getattr(fnv_link._scope, 'reads', 0))
            return real(spans)
        live.reads = scoped
        t.lighting('%X' % ref, allow_unproven=True)
        self.assertTrue(scopes)
        walk_reads = scopes[:-1]           # the last read is the light value scratch, after the engine call
        self.assertTrue(all(s > 0 for s in walk_reads), scopes)

    def test_without_ref_no_lit_walk_and_no_call(self):
        live, t, ref = self.build()
        before = []
        real = live.reads

        def counting(spans):
            before.append(spans)
            return real(spans)
        live.reads = counting
        out = t.lighting(allow_unproven=True)
        self.assertEqual(live.calls, [])
        self.assertNotIn('litGeometry', out['lights']['rows'][0])
        self.assertIn('Give ref', out['lightAtRefReason'])
        self.assertFalse(any(a == 0x3800 for spans in before for a, _ in spans))   # lit list node never read

    def test_lit_lists_walked_in_step(self):
        live, t, ref = self.build()
        calls = []
        real = live.reads

        def counting(spans):
            calls.append(len(spans))
            return real(spans)
        live.reads = counting
        t._walk_many([0x2000 + rs.LIGHT_GEOMETRY, 0x3000 + rs.LIGHT_GEOMETRY], 10)
        self.assertEqual(calls, [1])        # one read for both lists' first (and only) nodes

    def test_capped_list_gives_null_not_false(self):
        live, t, ref = self.build()
        m = live.m
        m.u32(0x2000 + rs.LIGHT_GEOMETRY, 0x3900)                   # a self-long list on the first light
        for k in range(5):
            m.put(0x3900 + 16 * k, struct.pack('<III', 0x3900 + 16 * (k + 1), 0, 0x8800 + k))
        old = rs.LIT_GEOMETRY_MAX
        rs.LIT_GEOMETRY_MAX = 3
        try:
            out = t.lighting('%X' % ref)
        finally:
            rs.LIT_GEOMETRY_MAX = old
        row = next(r for r in out['lights']['rows'] if r['sceneLight'] == '0x00002000')
        self.assertTrue(row['litGeometryCapped'])
        self.assertIsNone(row['lightsRef'])

    def test_no_bound_centre_reason(self):
        live, t, ref = self.build()
        t.eyes = None
        out = t.lighting('%X' % ref, allow_unproven=True)
        self.assertEqual(live.calls, [])
        self.assertIn('no bound centre', out['lightAtRefReason'])


class FadeTests(unittest.TestCase):
    def build(self, distance, current=1.0, flags=0, mult_type=3, stale=0):
        live, _, t = tools()
        m = live.m
        ref, root, _ = scene(live)
        m.u32(root + rs.NODE_FLAGS, flags)
        m.f32(root + 0xAC, 1000.0, 3000.0, current, current)
        m.u32(root + 0xC4, mult_type)
        m.f32(root + rs.NODE_WORLD_POS, distance, 0.0, 0.0)
        m.mem[rs.FADE_ENABLED] = 1
        m.f32(rs.FADE_MULTS, *([0.0] + [1.0] * 10))
        m.f32(rs.FADE_IN, 0.9, 0.3, 1.0)                # fade-in threshold, minimum alpha, distance scale
        m.u32(rs.CULL_FRAME, 1000)
        m.u32(root + 0xC8, 1000 - stale)              # the frame the culler last visited the node
        m.u32(rs.SCENE_GRAPH, 0x9000)
        m.u32(0x9000 + rs.SG_CAMERA, 0x9100)
        m.f32(0x9100 + rs.CAM_LOD_ADJUST, 1.0)
        return t, ref

    def test_faded_out_beyond_far(self):
        t, ref = self.build(4000.0, current=0.0)
        out = t.fade('%X' % ref)
        self.assertTrue(out['verdict'].startswith('Faded out'))
        self.assertFalse(out['visibleNow'])
        self.assertEqual(out['predictedFade'], 0.0)
        self.assertEqual(out['fade']['lodMultType'], 'actors')
        self.assertIn('under the minimum alpha', out['reason'])        # no 2600 clamp per frame (attach only)
        self.assertFalse(out['fade']['stale'])

    def test_between_near_and_far_holds(self):
        t, ref = self.build(2000.0, current=1.0)            # amount 0.5: between 0.3 and 0.9, it stays in
        out = t.fade('%X' % ref)
        self.assertTrue(out['visibleNow'])
        self.assertEqual(out['predictedFade'], 1.0)
        self.assertIn('stays in', out['reason'])

    def test_objects_type_is_predicted_per_frame(self):
        # live check 2026-11-30: UpdateFade (with its early return for objects) runs only at attach
        t, ref = self.build(500.0, mult_type=1)
        out = t.fade('%X' % ref)
        self.assertEqual(out['predictedFade'], 1.0)

    def test_stale_node_says_so(self):
        # live check 2026-11-30: a can out of view kept fade 1.0 and an old +0xC8 frame at 15,000 units
        t, ref = self.build(9000.0, current=1.0, stale=500)
        out = t.fade('%X' % ref)
        self.assertTrue(out['fade']['stale'])
        self.assertEqual(out['fade']['framesSinceCullVisit'], 500)
        self.assertIn('Not visited by the culler for 500 frames', out['verdict'])
        self.assertEqual(out['predictedFade'], 0.0)

    def test_visible_threshold_is_read(self):
        t, ref = self.build(2000.0, current=0.2)
        t.live.m.f32(rs.VISIBLE_THRESHOLD, 0.5)
        out = t.fade('%X' % ref)
        self.assertFalse(out['visibleNow'])
        self.assertEqual(out['engine']['visibleThreshold'], 0.5)

    def test_not_a_fade_node(self):
        t, ref = self.build(2000.0)
        root = t.live.u32s([0x7A00 + rs.RENDER_ROOT])[0]
        t.live.m.classes[root] = 'NiNode'
        out = t.fade('%X' % ref)
        self.assertIsNone(out['fade'])
        self.assertIn('not a fade node', out['verdict'])

    def test_ignore_fade_flag(self):
        t, ref = self.build(9000.0, current=0.0, flags=rs.FLAG_IGNORE_FADE)
        out = t.fade('%X' % ref)
        self.assertIn('never fades', out['verdict'])
        self.assertTrue(out['visibleNow'])

    def test_rule_edges(self):
        rule = rs.RenderStateTools._fade_rule
        ones = [1.0] * 11
        zero3 = [1.0, 1.0, 1.0, 0.0] + [1.0] * 7
        args = (1.0, 0.3, True, 0.9)
        self.assertEqual(rule(5000, 1.0, zero3, 3, 1000, 3000, *args)[0], 1.0)     # multiplier 0: always in
        self.assertIsNone(rule(5000, 1.0, ones, 10, 1000, 3000, *args)[0])         # imposter: by its flag
        for t in (1, 4, 5):
            self.assertEqual(rule(500, 1.0, ones, t, 1000, 3000, *args)[0], 1.0)  # no early return per frame
        self.assertEqual(rule(9000, 1.0, ones, 6, 1000, 3000, *args)[0], 1.0)     # type 6 fades in over time
        self.assertEqual(rule(1500, 1.0, ones, 0, 1000, 9000, *args)[0], 1.0)     # no 2600 clamp (attach only)
        self.assertEqual(rule(2800, 1.0, ones, 3, 1000, 3000, *args)[0], 0.0)     # under minimum alpha
        self.assertEqual(rule(1100, 1.0, ones, 3, 1000, 3000, *args)[0], 1.0)     # over the fade-in threshold
        self.assertIsNone(rule(2000, 1.0, ones, 3, 1000, 3000, *args)[0])         # between, current unknown
        self.assertEqual(rule(2000, 1.0, ones, 3, 1000, 3000, *args, 0.0)[0], 0.0)  # between: stays out
        self.assertEqual(rule(30000, 1.0, [15.0] * 11, 2, 500, 1000, *args)[0], 0.0)  # items x15: out at 15,000+
        self.assertEqual(rule(1.0, 1.0, ones, 3, 1000, 3000, 1.0, 0.3, False)[0], 1.0)  # fading off
        self.assertIsNone(rule(None, 1.0, ones, 3, 1000, 3000, *args)[0])

    def test_no_3d(self):
        _, _, t = tools()
        out = t.fade('7000')
        self.assertIsNone(out['fade'])
        self.assertIn('no 3D', out['verdict'])


class DrawTests(unittest.TestCase):
    def build(self, step=1):
        live, agent, t = tools()
        live.link.step = step
        ref, root, geo = scene(live)
        return live, agent, t, ref, geo

    def test_filtered_hooks_frames_grouped_and_removed(self):
        live, agent, t, ref, geo = self.build()
        deep = agent.deep
        start = live.link.frame + 1        # the first ping inside draw
        deep.recs['draw:culler'] = [record(start + f) for f in range(1, 9)]
        deep.recs['draw:passes'] = [record(start + f) for f in range(1, 6)]
        out = t.draw('%X' % ref, frames=10, allow_unproven=True)
        # every hook filters on stack argument 0 = the larger geometry, inside the companion; no renderer stage
        # (live check 2026-11-30: Do_RenderShapeAlt is not the per-shape draw)
        self.assertEqual([(a, f) for a, _, _, f in t.engine_ai.placed],
                         [(rs.BS_CULL_APPEND, (rs.SEL_ARG0, geo)), (rs.SHADER_PASS_ADD, (rs.SEL_ARG0, geo))])
        self.assertEqual(deep.installed, [])                         # removed by the same call
        counts = {g['state']: g['frames'] for g in out['groups']}
        self.assertEqual(counts, {'queued': 5, 'reached_not_queued': 3, 'not_reached': 2})
        self.assertEqual(out['geometry']['ptr'], '0x%08X' % geo)
        self.assertIn('queued 5', out['verdict'])
        self.assertEqual(next(g for g in out['groups'] if g['state'] == 'queued')['runs'], [[start + 1, start + 5]])
        self.assertTrue(out['likelyCauses'])

    def test_without_allow_unproven_frames_are_only_reached(self):
        live, agent, t, ref, geo = self.build()
        start = live.link.frame + 1
        agent.deep.recs['draw:culler'] = [record(start + f) for f in range(1, 4)]
        out = t.draw('%X' % ref, frames=3)
        self.assertEqual([a for a, _, _, _ in t.engine_ai.placed], [rs.BS_CULL_APPEND])
        self.assertEqual({g['state'] for g in out['groups']}, {'reached'})
        self.assertEqual(out['stagesNotHooked'][0]['stage'], 'passes')
        self.assertIn('not traced', out['stagesNotHooked'][0]['error'])
        self.assertEqual(out['likelyCauses'], [])

    def test_unproven_pass_hook_only_when_allowed(self):
        live, agent, t, ref, geo = self.build()
        agent.deep.recs['draw:passes'] = [record(live.link.frame + 2, arg1=7)]
        out = t.draw('%X' % ref, frames=3, allow_unproven=True)
        self.assertEqual([a for a, _, _, _ in t.engine_ai.placed][-1], rs.SHADER_PASS_ADD)
        passes = next(s for s in out['stages'] if s['stage'] == 'passes')
        self.assertEqual(passes['passEnums'], [{'pass': 7, 'count': 1}])

    def test_leftover_hooks_are_removed_first(self):
        live, agent, t, ref, geo = self.build()
        agent.deep.installed.append({'id': 'old', 'label': 'draw:culler', 'target': '0x0'})
        out = t.draw('%X' % ref, frames=2)
        self.assertIn('old', agent.deep.removed)
        self.assertEqual(out['leftoverHooksRemoved'], ['draw:culler'])

    def test_hooks_removed_when_reading_fails(self):
        live, agent, t, ref, geo = self.build()

        def boom(*a, **k):
            raise RuntimeError('pipe closed')
        agent.deep.records = boom
        with self.assertRaises(RuntimeError):
            t.draw('%X' % ref, frames=2)
        self.assertEqual(agent.deep.installed, [])

    def test_a_paused_game_says_so(self):
        live, agent, t, ref, geo = self.build(step=0)
        clock = iter(range(0, 1000, 10))
        t.clock = lambda: next(clock)
        out = t.draw('%X' % ref, frames=5)
        self.assertIn('no frames', out['verdict'])
        self.assertEqual(agent.deep.installed, [])

    def test_largest_geometry_of_any_class_is_followed(self):
        live, agent, t, ref, geo = self.build()
        live.m.classes[geo] = 'NiTriStrips'                          # strips are culled and passed like shapes
        t.draw('%X' % ref, frames=1)
        self.assertEqual({f for _, _, _, f in t.engine_ai.placed}, {(rs.SEL_ARG0, geo)})

    def test_ring_overflow_makes_frames_unknown(self):
        live, agent, t, ref, geo = self.build()
        start = live.link.frame + 1
        agent.deep.bump['draw:culler'] = 5000                       # records overwritten before the first drain
        agent.deep.recs['draw:culler'] = [record(start + 1)]
        out = t.draw('%X' % ref, frames=4)
        culler = next(s for s in out['stages'] if s['stage'] == 'culler')
        self.assertGreater(culler['recordsLost'], 0)
        unknown = next(g for g in out['groups'] if g['state'] == 'unknown')
        self.assertEqual(unknown['runs'], [[start + 1, start + 1]])   # the frames of the lossy drain, not not_reached

    def test_frames_bounds(self):
        _, _, t, ref, _ = self.build()
        with self.assertRaises(ConvError):
            t.draw('%X' % ref, frames=0)


class BindingsTests(unittest.TestCase):
    def build(self):
        live, agent, t = tools()
        m = live.m
        root, tile, src_tile = 0x1000, 0x1100, 0x1200
        data, size = 0x1C0000, 4
        m.u32(rs.MENU_ARRAY + 4, data)
        m.put(rs.MENU_ARRAY + 8, struct.pack('<HH', 0, 200))
        m.u32(data + 4 * (1004 - 0x3E9), root)                    # hud
        m.classes.update({('name', root): 'HUDMainMenu', ('name', tile): 'Bar', ('name', src_tile): 'Src',
                          ('kids', root): [tile, src_tile], tile: 'TileRect'})
        m.u32(tile + rs.TILE_PARENT, root)
        m.u32(src_tile + rs.TILE_PARENT, root)
        # tile values: _x (copy from Src._y, then add 5) and _alpha (no actions, read by Src.user0, fading)
        vx, va, vsrc = 0x2000, 0x2100, 0x2200
        m.u32(tile + rs.TILE_VALUES, 0x2F00)
        m.u32(tile + rs.TILE_VALUES + 4, 2)
        m.u32(0x2F00, vx)
        m.u32(0x2F04, va)
        m.put(vx, struct.pack('<IIfII', 0x0FA0, tile, 15.0, 0, 0x3000))
        m.put(va, struct.pack('<IIfII', 0x0FAA, tile, 255.0, 0, 0))
        m.put(vsrc, struct.pack('<IIf', 0x0FA1, src_tile, 10.0))
        m.put(0x3000, struct.pack('<IIII', 0, 2000, 0x3100, vsrc))          # copy src
        m.put(0x3100, struct.pack('<IIIf', 0, 2001, 0, 5.0))                # add 5
        m.classes.update({0x3000: 'Tile::RefValueAction', 0x3100: 'Tile::FloatAction'})
        # reaction map: one bucket holding key va -> list {dependent value, next}
        m.u32(rs.REACTION_MAP + 4, 1)
        m.u32(rs.REACTION_MAP + 8, 0x4000)
        m.u32(0x4000, 0x4100)
        m.put(0x4100, struct.pack('<III', 0, va, 0x4200))
        m.put(0x4200, struct.pack('<II', 0x4300, 0))
        m.put(0x4300, struct.pack('<II', 0x07D0, src_tile))
        # one running fade on _alpha of the tile
        m.put(rs.FADE_LIST, struct.pack('<II', 0x5000, 0))
        m.put(0x5000, struct.pack('<ffIfIIi', 0.0, 255.0, 1234, 500.0, 0x0FAA, tile, 0))
        return t

    def test_reader_found_deep_in_a_long_bucket_chain(self):
        # live check 2026-11-30: 6,700 entries in 37 buckets; the old walk gave up after 64 items
        t = self.build()
        m = t.live.m
        va = 0x2100
        prev = 0x4000
        for k in range(200):                                     # 200 other keys before va in the one bucket
            item = 0x60000 + 16 * k
            m.u32(prev, item)
            m.put(item, struct.pack('<III', 0, 0x9000000 + k, 0))
            prev = item
        m.u32(prev, 0x4100)
        out = t.bindings('hud', 'Bar')
        rows = {r['trait']: r for r in out['bindings']}
        self.assertEqual(rows['_alpha']['readBy'], [{'tile': 'HUDMainMenu/Src', 'trait': 'user0'}])

    def test_group_operator_is_named(self):
        t = self.build()
        m = t.live.m
        m.put(0x3100, struct.pack('<IIIf', 0, 2024, 0, 2002.0))           # lparen whose result is subtracted
        out = t.bindings('hud', 'Bar')
        rows = {r['trait']: r for r in out['bindings']}
        self.assertEqual(rows['_x']['drivenBy'][1], {'op': 'lparen', 'groupOp': 'sub'})

    def test_actions_readers_and_fades(self):
        out = self.build().bindings('hud', 'Bar')
        self.assertEqual(out['tile']['path'], 'HUDMainMenu/Bar')
        rows = {r['trait']: r for r in out['bindings']}
        self.assertEqual(rows['_x']['drivenBy'], [
            {'op': 'copy', 'source': {'tile': 'HUDMainMenu/Src', 'trait': '_y', 'value': 10.0}},
            {'op': 'add', 'constant': 5.0}])
        self.assertEqual(rows['_alpha']['readBy'], [{'tile': 'HUDMainMenu/Src', 'trait': 'user0'}])
        self.assertEqual(rows['_alpha']['fades'][0]['to'], 255.0)
        self.assertIsNone(out['template'])
        self.assertTrue(out['templateReason'])

    def test_traits_filter(self):
        out = self.build().bindings('hud', 'Bar', ['_alpha'])
        self.assertEqual([r['trait'] for r in out['bindings']], ['_alpha'])

    def test_menu_not_open(self):
        t = self.build()
        t.live.m.u32(0x1C0000 + 4 * (1004 - 0x3E9), 0)
        out = t.bindings('hud', 'Bar')
        self.assertIsNone(out['tile'])
        self.assertEqual(out['bindings'], [])

    def test_path_is_required_and_must_match(self):
        t = self.build()
        with self.assertRaises(ConvError):
            t.bindings('hud', None)
        with self.assertRaises(ConvError) as e:
            t.bindings('hud', 'Nothing')
        self.assertEqual(e.exception.code, 'NOT_FOUND')



class LiveStatusTextTests(unittest.TestCase):
    """Final review M2: no reason says "live: pending" for the settled render facts; the keys it reads exist."""

    def test_reasons_read_the_facts(self):
        import re
        from fnv_mcp import fnv_render_state
        from fnv_mcp.fnv_facts import FACTS, live_status
        src = Path(fnv_render_state.__file__).read_text(encoding='utf-8')
        self.assertNotIn('live: pending', src)
        calls = re.findall(r'live_status\(([^)]*)\)', src)
        self.assertGreaterEqual(len(calls), 5)
        for call in calls:
            keys = re.findall(r"'([^']+)'", call)
            self.assertTrue(keys, call)
            for key in keys:
                self.assertIn(key, FACTS)
            self.assertNotIn('pending', live_status(*keys))


if __name__ == '__main__':
    unittest.main()
