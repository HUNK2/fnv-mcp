"""fnv_pathing act actions (task 2): goto, record, route, compare and queue, against a fake engine link."""
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcp import Client  # noqa: E402

import project_fixture  # noqa: E402
from fnv_mcp import fnv_pathact as pa  # noqa: E402
from fnv_mcp.server import make_server  # noqa: E402
from fnv_mcp.fnv_facts import PATH_ACT_FACTS  # noqa: E402
from fnv_mcp.fnv_live_tools import MUTATING_ACTIONS, FNV_LIVE_TOOLS, gated_kind  # noqa: E402

ACTOR, MOVER, CELL, WORLD, DOOR, BUF = 0x1000, 0x2000, 0x3000, 0x4000, 0x5000, 0x9000
FREQ = 1_000_000


def fw(v):
    return struct.unpack('<I', struct.pack('<f', v))[0]


def record(seq, t_us, ecx=0, args=(), ret=1, ms=0.0, snap=()):
    r = [0] * 48
    r[0], r[1], r[2], r[3] = seq, 2, 7, ecx
    r[6], r[7] = t_us & 0xFFFFFFFF, t_us >> 32
    r[8] = ret
    ticks = int(ms * FREQ / 1000)
    r[10], r[11] = ticks & 0xFFFFFFFF, ticks >> 32
    for i, a in enumerate(args):
        r[12 + i] = a
    for i, w in enumerate(snap):
        r[24 + i] = w
    return tuple(r)


class Journal:
    def __init__(self):
        self.entries, self.confirmed = [], []

    def add(self, entry):
        self.entries.append(entry)
        return {'id': 'j%d' % len(self.entries)}

    def confirm(self, entry_id, after=None):
        self.confirmed.append((entry_id, after))


class FakeAI:
    def __init__(self, records=None, pos=(0.0, 0.0, 0.0), cell_flags=0, eax='0x00000001', walk=None,
                 points=None, console_out=None):
        self.calls, self.hooked, self.unhooked = [], [], []
        self.records = records or {}
        self.pos = list(pos)
        self.walk = walk or []
        self.points = points
        self.journal = Journal()
        mem = {ACTOR + 0x190: MOVER, ACTOR + 0x40: CELL, CELL + 0xC0: WORLD, MOVER + 0x28: ACTOR}
        flags = cell_flags
        ai = self

        class Live:
            journal = self.journal

            def in_game(self):
                pass

            def resolve(self, spec):
                return {'ptr': DOOR, 'formId': '0000D00R'} if spec == 'door' else {'ptr': ACTOR, 'formId': '0000AAAA'}

            def u32s(self, addrs):
                return [mem.get(a, 0) for a in addrs]

            def reads(self, spans):
                out = []
                for a, n in spans:
                    if a == CELL + 0x24:
                        out.append(bytes([flags]))
                    elif a == ACTOR + 0x30:
                        if ai.walk:
                            ai.pos = list(ai.walk.pop(0))
                        out.append(struct.pack('<3f', *ai.pos))
                    elif a == DOOR + 0x30:
                        out.append(struct.pack('<3f', 500.0, 0.0, 0.0))
                    else:
                        out.append(bytes(n))
                return out

            def changing(self, reason):
                ai.calls.append(('changing', reason))

            def console(self, line, ref=0):
                ai.calls.append(('console', line, ref))
                return {'line': line, 'accepted': True, 'output': list(console_out or []), 'outputCaptured': True}

        class Link:
            def one(self, *op):
                ai.calls.append(op)
                if op[0] == 'call':
                    return {'ok': True, 'eax': eax}
                return {'ok': True}

        class Deep:
            def records(self, h, since=0, limit=4096):
                rs = ai.records.get(h['label'], [])
                return len(rs), list(rs), 0

        self.live = Live()
        self.link = Link()
        self.agent = SimpleNamespace(deep=Deep(), _buffer=lambda: BUF, live=self.live, link=self.link)

    def _actor(self, spec):
        return {'ptr': ACTOR, 'formId': '0000AAAA', 'class': 'Character'}

    def _hook(self, address, label, nargs, deref=(0, 0), snap=(0, 0), filt=(0, 0)):
        self.hooked.append((address, label, nargs, snap, filt))
        return {'id': len(self.hooked), 'label': label, 'qpcFrequency': FREQ, 'seqAddress': '0x0'}

    def _seq(self, h):
        return 0

    def _unhook(self, h):
        self.unhooked.append(h['label'])
        return True

    def _names(self, ptrs):
        return lambda p: {'formId': '%08X' % p} if p else None

    def pathing(self, actor):
        out = {'mover': {'state': 'moving'}, 'request': {'destination': {'position': {'x': 1.0}}}}
        if self.points is not None:
            out['solution'] = {'points': self.points}
        return out


def tools(ai, clock_step=0.25):
    t = [0.0]

    def clock():
        return t[0]

    def sleep(s):
        t[0] += s
    return pa.PathActTools(ai, sleep=sleep, clock=clock)


class GotoTests(unittest.TestCase):
    def test_position_goal_calls_set_pathfinding_goal_with_cell_and_world(self):
        ai = FakeAI()
        out = tools(ai).goto('npc', position=[10, 20, 30], radius=50)
        call = next(c for c in ai.calls if c[0] == 'call')
        self.assertEqual(int(call[1], 16), pa.SET_PATHFINDING_GOAL)
        self.assertEqual(call[2], 'ig')
        self.assertEqual(int(call[3], 16), ACTOR)
        self.assertEqual([int(w, 16) for w in call[5:]], [BUF + pa.GOAL_BUFFER, CELL, WORLD, fw(50.0), 0])
        wr = next(c for c in ai.calls if c[0] == 'wr')
        self.assertEqual(bytes.fromhex(wr[2]), struct.pack('<3f', 10, 20, 30))
        self.assertTrue(out['accepted'])
        self.assertEqual(list(out)[:2], ['verdict', 'reason'])
        entry = ai.journal.entries[0]
        self.assertEqual(entry['undo'], {'op': 'console_ref', 'ref': '0000AAAA', 'lines': ['EvaluatePackage']})
        self.assertEqual(ai.journal.confirmed, [('j1', {'accepted': True})])

    def test_interior_cell_passes_no_world(self):
        ai = FakeAI(cell_flags=1)
        tools(ai).goto('npc', position=[1, 2, 3])
        call = next(c for c in ai.calls if c[0] == 'call')
        self.assertEqual(int(call[7], 16), 0)

    def test_ref_goal_uses_the_ref_overload(self):
        ai = FakeAI()
        out = tools(ai).goto('npc', to='door')
        call = next(c for c in ai.calls if c[0] == 'call')
        self.assertEqual(int(call[1], 16), pa.SET_PATHFINDING_GOAL_REF)
        self.assertEqual([int(w, 16) for w in call[5:]], [DOOR, 0, 0])
        self.assertEqual(out['goal']['position'], [500.0, 0.0, 0.0])

    def test_refused_goal(self):
        out = tools(FakeAI(eax='0x00000000')).goto('npc', position=[1, 2, 3])
        self.assertFalse(out['accepted'])
        self.assertIn('did not accept', out['verdict'])

    def test_needs_one_goal_and_a_mover(self):
        with self.assertRaises(ValueError):
            tools(FakeAI()).goto('npc')
        with self.assertRaises(ValueError):
            tools(FakeAI()).goto('npc', to='door', position=[1, 2, 3])
        ai = FakeAI()
        ai._actor = lambda s: {'ptr': 0x7777, 'formId': 'B', 'class': 'Character'}
        with self.assertRaises(Exception) as e:
            tools(ai).goto('npc', position=[1, 2, 3])
        self.assertEqual(e.exception.code, 'NO_MOVER')
        self.assertFalse([c for c in ai.calls if c[0] == 'call'])

    def test_player_is_refused(self):
        ai = FakeAI()
        ai._actor = lambda s: {'ptr': ACTOR, 'formId': '14', 'class': 'PlayerCharacter'}
        with self.assertRaises(Exception) as e:
            tools(ai).goto('player', position=[1, 2, 3])
        self.assertEqual(e.exception.code, 'NOT_AN_NPC')


class RecordTests(unittest.TestCase):
    def recs(self):
        return {
            'fnvmcp_path_goal': [record(1, 1000, ecx=MOVER, args=(0, CELL, WORLD, fw(64.0)), ret=1, ms=0.02,
                                        snap=(fw(1.0), fw(2.0), fw(3.0)))],
            'fnvmcp_path_build': [record(1, 2000, args=(ACTOR, 0), ret=1, ms=3.5),
                                  record(2, 3000, args=(ACTOR, 1), ret=0, ms=40.0)],
        }

    def test_proven_hooks_only_and_all_removed(self):
        ai = FakeAI(records=self.recs())
        out = tools(ai).record(seconds=2)
        self.assertEqual([h[0] for h in ai.hooked], [pa.MOVER_SET_GOAL, pa.MOVER_SET_GOAL_ANGLE, pa.BUILD_DETAILED_PATH])
        self.assertEqual(sorted(ai.unhooked), sorted(h[1] for h in ai.hooked))
        self.assertEqual(out['total'], 3)
        goal = out['rows'][0]
        self.assertEqual(goal['kind'], 'goal')
        self.assertEqual(goal['goal'], [1.0, 2.0, 3.0])
        self.assertEqual(goal['radius'], 64.0)
        self.assertEqual(goal['actor'], {'formId': '%08X' % ACTOR})
        self.assertEqual(out['rows'][2]['ms'], 40.0)
        self.assertFalse(out['rows'][2]['ok'])
        self.assertIn('1 failed', out['reason'])
        s = out['summary'][0]
        self.assertEqual((s['goals'], s['builds'], s['failedBuilds'], s['buildMsMax']), (1, 2, 1, 40.0))

    def test_actor_filter_and_unproven_hooks(self):
        ai = FakeAI(records={'fnvmcp_path_result': [record(1, 10, ecx=MOVER, args=(3,), ret=0)]})
        out = tools(ai).record(seconds=1, actor='npc', allow_unproven=True)
        filters = {h[1]: h[4] for h in ai.hooked}
        self.assertEqual(filters['fnvmcp_path_goal'], (pa.SEL_ECX, MOVER))
        self.assertEqual(filters['fnvmcp_path_build'], (pa.SEL_ARG[0], ACTOR))
        self.assertEqual(filters['fnvmcp_path_request'], (0, 0))
        self.assertEqual(len(ai.hooked), 5)
        self.assertEqual(out['rows'][0]['meaning'], 'cannot use door')

    def test_a_failed_hook_removes_the_ones_placed(self):
        ai = FakeAI()
        real = ai._hook

        def hook(address, label, *a, **k):
            if address == pa.BUILD_DETAILED_PATH:
                raise RuntimeError('BUSY')
            return real(address, label, *a, **k)
        ai._hook = hook
        with self.assertRaises(RuntimeError):
            tools(ai).record(seconds=1)
        self.assertEqual(sorted(ai.unhooked), ['fnvmcp_path_goal', 'fnvmcp_path_goal_angle'])

    def test_seconds_bounds(self):
        with self.assertRaises(ValueError):
            tools(FakeAI()).record(seconds=61)

    def test_queue_histogram(self):
        out = tools(FakeAI(records=self.recs())).queue(seconds=2)
        self.assertEqual(out['builds'], 2)
        self.assertEqual(out['maxMs'], 40.0)
        self.assertEqual(sum(b['count'] for b in out['histogram']), 2)
        self.assertEqual(out['slowest'][0]['ms'], 40.0)
        self.assertIsNone(out['pathManager'])
        self.assertIn('costs a frame', out['reason'])
        self.assertEqual(out['buildsPerSecond'], 1.0)


ROUTE_OK = ['Interior cell GSSaloon (0001A2B3)', 'Travel 812.500000 units', 'Activate Door  (0002C3D4) (-Locked)',
            'Worldspace WastelandNV (000DA726)', 'Travel 1200.000000 units', '--Total distance: 2013 units.',
            '--Estimated Travel Time: 0.12 game hours.']
ROUTE_BROKEN = ['Interior cell GSSaloon (0001A2B3)',
                'Could not find navmesh path from the Start to Door  (0x0002C3D4)',
                'Make sure that the navmeshes on the way are finalized and connected', 'Travel 812.5 units',
                'Activate Door  (0002C3D4) ()']


class RouteTests(unittest.TestCase):
    def test_parse_found_route(self):
        p = pa.parse_route(ROUTE_OK)
        self.assertTrue(p['found'])
        self.assertEqual(len(p['segments']), 2)
        self.assertEqual(p['segments'][0]['space'], {'kind': 'interior', 'editorId': 'GSSaloon', 'formId': '0001A2B3'})
        self.assertEqual(p['segments'][0]['door'], {'editorId': None, 'formId': '0002C3D4', 'locked': True,
                                                    'disabled': False, 'minUse': False})
        self.assertEqual((p['totalDistance'], p['travelHours']), (2013.0, 0.12))
        self.assertEqual(p['unparsed'], [])

    def test_parse_break_and_no_path(self):
        p = pa.parse_route(ROUTE_BROKEN)
        self.assertFalse(p['segments'][0]['found'])
        self.assertIn('the Start to Door', p['segments'][0]['break'])
        self.assertEqual(pa.parse_route(['No Path found.'])['found'], False)
        self.assertIsNone(pa.parse_route([])['found'])
        # the engine's own "to Goal" line has a %s with no argument: it still parses as a break
        p = pa.parse_route(['Worldspace  (000DA726)', 'Could not find navmesh path from Door \x01 (0x) to Goal'])
        self.assertFalse(p['segments'][0]['found'])

    def test_route_runs_the_command_on_the_goal(self):
        ai = FakeAI(console_out=ROUTE_OK)
        out = tools(ai).route('door')
        self.assertIn(('console', 'CalcLowPathToPoint 0 0 0', DOOR), ai.calls)
        self.assertIn('reachable', out['verdict'])
        self.assertIn('locked', out['reason'])
        self.assertEqual(ai.journal.entries[0]['kind'], 'pathing_route')

    def test_route_verdicts(self):
        self.assertIn('breaks', tools(FakeAI(console_out=ROUTE_BROKEN)).route('door')['verdict'])
        self.assertIn('No door path', tools(FakeAI(console_out=['No Path found.'])).route('door')['verdict'])
        with self.assertRaises(ValueError):
            tools(FakeAI()).route(None)


class CompareTests(unittest.TestCase):
    def test_follows_the_engine_path_and_arrives(self):
        walk = [(0, 0, 0), (100, 5, 0), (200, 0, 0), (300, 0, 0), (300, 0, 0)]
        ai = FakeAI(walk=walk, points=[[0, 0, 0], [300, 0, 0]])
        out = tools(ai).compare('npc', position=[300, 0, 0], radius=50, seconds=5)
        self.assertTrue(out['arrived'])
        self.assertEqual(out['expectedSource'], 'engine solution')
        self.assertLessEqual(out['maxDeviation'], 5.0)
        self.assertIn('followed', out['verdict'])
        self.assertEqual(sorted(ai.unhooked), sorted(h[1] for h in ai.hooked))

    def test_leaves_the_expected_path(self):
        walk = [(0, 0, 0), (150, 400, 0), (300, 0, 0), (300, 0, 0)]
        ai = FakeAI(walk=walk)
        out = tools(ai).compare('npc', position=[300, 0, 0], radius=50, seconds=5,
                                expected=[[0, 0, 0], [300, 0, 0]], tolerance=100)
        self.assertEqual(out['expectedSource'], 'expected')
        self.assertIn('left the expected path', out['verdict'])

    def test_does_not_arrive(self):
        ai = FakeAI(walk=[(0, 0, 0)] * 100)
        out = tools(ai).compare('npc', position=[1000, 0, 0], seconds=2)
        self.assertFalse(out['arrived'])
        self.assertIn('did not arrive', out['verdict'])
        self.assertIsNone(out['expected'])


class HelperAndRegistrationTests(unittest.TestCase):
    def test_polyline_distance(self):
        self.assertEqual(pa.polyline_distance((5, 3, 0), [(0, 0, 0), (10, 0, 0)]), 3.0)
        self.assertEqual(pa.polyline_distance((13, 4, 0), [(0, 0, 0), (10, 0, 0)]), 5.0)
        self.assertIsNone(pa.polyline_distance((0, 0, 0), []))

    def test_histogram_edges(self):
        rows = pa.histogram([0.05, 0.1, 99.9, 100, 500])
        self.assertEqual([r['count'] for r in rows], [1, 1, 0, 0, 0, 0, 0, 0, 1, 2])
        self.assertIsNone(rows[-1]['toMs'])

    def test_act_actions_are_gated(self):
        self.assertEqual(FNV_LIVE_TOOLS['fnv_pathing'][0], 'act')
        for action in ('goto', 'record', 'route', 'compare', 'queue'):
            self.assertEqual(gated_kind('fnv_pathing', action, 'read'), 'act', action)
        self.assertEqual(gated_kind('fnv_pathing', 'actor', 'read'), 'read')
        self.assertIn('goto', MUTATING_ACTIONS['fnv_pathing'])

    def test_every_address_is_a_recorded_fact(self):
        addresses = {f.get('address') for f in PATH_ACT_FACTS.values()}
        for a in (pa.SET_PATHFINDING_GOAL, pa.SET_PATHFINDING_GOAL_REF, pa.MOVER_SET_GOAL, pa.MOVER_SET_GOAL_ANGLE,
                  pa.BUILD_DETAILED_PATH, pa.PATHING_BUILD_PATH, pa.HANDLE_PATH_RESULT, pa.CALC_LOW_PATH):
            self.assertIn(a, addresses, hex(a))
        for name, f in PATH_ACT_FACTS.items():
            self.assertIn('live', f, name)
            self.assertIn('proof', f, name)
        for kind, address, _, _, _, proven in pa.HOOKS:
            fact = next(f for f in PATH_ACT_FACTS.values() if f.get('address') == address)
            self.assertEqual(fact['proof'] == 'proven', proven, kind)


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = project_fixture.ProjectFixture()
        self.fixture.setUp()

    async def asyncTearDown(self):
        self.fixture.tearDown()

    async def test_act_actions_need_full_and_params_are_checked(self):
        async with Client(make_server(self.fixture.p)) as client:
            answer = (await client.call_tool('fnv_pathing', {'action': 'goto', 'actor': 'x', 'to': 'player'})
                      ).structured_content
            self.assertEqual(answer['error']['code'], 'CONTROL_DISABLED')
            answer = (await client.call_tool('fnv_pathing', {'action': 'route', 'to': 'x', 'seconds': 3})
                      ).structured_content
            self.assertEqual(answer['error']['code'], 'INVALID_ARGUMENT')
            answer = (await client.call_tool('fnv_pathing', {'action': 'actor'})).structured_content
            self.assertEqual(answer['error']['code'], 'INVALID_ARGUMENT')


if __name__ == '__main__':
    unittest.main()
