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
from fnv_mcp.fnv_conv import ConvError  # noqa: E402
from fnv_mcp.server import make_server  # noqa: E402
from fnv_mcp.fnv_facts import PATH_ACT_FACTS  # noqa: E402
from fnv_mcp.fnv_live_tools import MUTATING_ACTIONS, FNV_LIVE_TOOLS, gated_kind  # noqa: E402

ACTOR, MOVER, CELL, WORLD, DOOR, BUF = 0x1000, 0x2000, 0x3000, 0x4000, 0x5000, 0x9000
STAT = 0x7000                                   # a base form (STAT, form type 32)
FORM_TYPES = {ACTOR + 4: 59, DOOR + 4: 58, STAT + 4: 32}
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
                 points=None, console_out=None, pathings=None, seqs=None):
        self.calls, self.hooked, self.unhooked = [], [], []
        self.records = records or {}
        self.seqs = seqs or {}
        self.installed = {}
        self.strings = {}
        self.pathings = list(pathings or [])
        self.flowing = False          # records reach the ring only after the window starts (tools().sleep)
        self.pos = list(pos)
        self.walk = walk or []
        self.points = points
        self.journal = Journal()
        mem = {ACTOR + 0x190: MOVER, ACTOR + 0x68: 0x6000, ACTOR + 0x40: CELL, CELL + 0xC0: WORLD, MOVER + 0x28: ACTOR}
        flags = cell_flags
        ai = self

        class Live:
            journal = self.journal

            def in_game(self):
                pass

            def resolve(self, spec):
                if spec == 'stat':
                    return {'ptr': STAT, 'formId': '0000057A'}
                return {'ptr': DOOR, 'formId': '0000D00R'} if spec == 'door' else {'ptr': ACTOR, 'formId': '0000AAAA'}

            def u32s(self, addrs):
                return [mem.get(a, 0) for a in addrs]

            def reads(self, spans):
                out = []
                for a, n in spans:
                    if a in ai.strings:
                        out.append((ai.strings[a] + bytes(n))[:n])
                    elif a == CELL + 0x24:
                        out.append(bytes([flags]))
                    elif a in FORM_TYPES:
                        out.append(bytes([FORM_TYPES[a]]))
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
                ai.flowing = True
                ai.records.setdefault(pa.ROUTE_PRINT_LABEL, []).extend(ai.print_records(console_out or []))
                return {'line': line, 'accepted': True, 'output': [], 'outputCaptured': True}

        class Link:
            def one(self, *op):
                ai.calls.append(op)
                if op[0] == 'call':
                    return {'ok': True, 'eax': eax}
                return {'ok': True}

        class Deep:
            def records(self, h, since=0, limit=4096):
                rs = [r for r in ai.records.get(h['label'], []) if r[0] > since and ai.flowing]
                return ai._seq(h), rs, 0

            def hooks(self):
                return list(ai.installed.values())

        self.live = Live()
        self.link = Link()
        self.agent = SimpleNamespace(deep=Deep(), _buffer=lambda: BUF, live=self.live, link=self.link)

    def _actor(self, spec):
        return {'ptr': ACTOR, 'formId': '0000AAAA', 'class': 'Character'}

    def print_records(self, prints):
        """(fmt, args[, caller]) -> PrintToConsole hook records: strings get fake addresses, floats two words,
        the 4th argument's string is the snapshot (r[24..])."""
        out, seq = [], len(self.records.get(pa.ROUTE_PRINT_LABEL, []))
        for item in prints:
            fmt, args = item[0], item[1]
            caller = item[2] if len(item) > 2 else 0x005C2800
            addr = 0x60000 + 0x400 * len(self.strings)
            self.strings[addr] = fmt.encode() + b'\0'
            words, snap = [], b''
            for a in args:
                if isinstance(a, float):
                    words.extend(struct.unpack('<II', struct.pack('<d', a)))
                elif isinstance(a, str):
                    if len(words) == 2:
                        snap = a.encode()[:23]
                        words.append(0x00DEAD00)        # a freed stack buffer: only the snapshot is right
                    else:
                        sa = 0x60000 + 0x400 * len(self.strings)
                        self.strings[sa] = a.encode() + b'\0'
                        words.append(sa)
                else:
                    words.append(a)
            seq += 1
            r = list(record(seq, seq * 10, args=[addr] + words, ret=0,
                            snap=struct.unpack('<6I', (snap + bytes(24))[:24])))
            r[5] = caller
            r[1] = 3                        # skipped by the hook
            out.append(tuple(r))
        return out

    def _hook(self, address, label, nargs, deref=(0, 0), snap=(0, 0), filt=(0, 0)):
        if label in self.installed:
            raise RuntimeError('BUSY')
        self.hooked.append((address, label, nargs, snap, filt))
        h = {'id': len(self.hooked), 'label': label, 'qpcFrequency': FREQ, 'seqAddress': '0x0'}
        self.installed[label] = h
        return h

    def _seq(self, h):
        if h['label'] in self.seqs:
            return self.seqs[h['label']]
        if not self.flowing:
            return 0
        return max([r[0] for r in self.records.get(h['label'], [])] or [0])

    def _unhook(self, h):
        self.unhooked.append(h['label'])
        self.installed.pop(h['label'], None)
        return True

    def _names(self, ptrs):
        return lambda p: {'formId': '%08X' % p} if p else None

    def pathing(self, actor):
        if self.pathings:
            return self.pathings.pop(0) if len(self.pathings) > 1 else self.pathings[0]
        out = {'mover': {'state': 'moving'}, 'request': {'destination': {'position': {'x': 1.0}}}}
        if self.points is not None:
            out['solution'] = {'points': self.points}
        return out


def tools(ai, clock_step=0.25):
    t = [0.0]

    def clock():
        return t[0]

    def sleep(s):
        ai.flowing = True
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

    # live 2026-11-30: a sandboxing package took the goal back within 0.4 s; goto must say so, not claim a walk
    @staticmethod
    def req(x, y, state='path received'):
        return {'mover': {'state': state}, 'request': {'destination': {'position': {'x': x, 'y': y, 'z': 0.0}}}}

    def test_goto_reports_the_package_taking_the_goal_back(self):
        gone = {'mover': {'state': 'idle'}}
        ai = FakeAI(pos=(900.0, 0.0, 0.0), pathings=[self.req(10, 20), gone, gone])
        ai.live.values = lambda exprs, ptr: ['0010663C']
        out = tools(ai).goto('npc', position=[10, 20, 0])
        self.assertTrue(out['accepted'])
        self.assertTrue(out['takenBack'])
        self.assertFalse(out['arrived'])
        self.assertEqual(out['package'], '0010663C')
        self.assertIn('took it back', out['verdict'])

    def test_goto_with_seconds_waits_for_the_arrival(self):
        walk = [(0, 0, 0), (100, 0, 0), (200, 0, 0), (290, 0, 0)]
        ai = FakeAI(walk=walk, pathings=[self.req(300, 0)])
        out = tools(ai).goto('npc', position=[300, 0, 0], seconds=10)
        self.assertTrue(out['arrived'])
        self.assertFalse(out['takenBack'])
        self.assertIn('arrived', out['verdict'])

    def test_goto_without_arrival_says_it_is_still_walking(self):
        ai = FakeAI(pathings=[self.req(1000, 0)])
        out = tools(ai).goto('npc', position=[1000, 0, 0])
        self.assertFalse(out['arrived'])
        self.assertIn('has not arrived', out['verdict'])
        self.assertLessEqual(out['watchedSeconds'], pa.GOTO_WATCH + 0.25)

    def test_a_goal_far_overhead_ends_under_it(self):
        # live: a goal 600 over the floor; the request ended with the actor under it
        gone = {'mover': {'state': 'idle'}}
        ai = FakeAI(pos=(10.0, 20.0, 0.0), pathings=[self.req(10, 20), gone, gone])
        out = tools(ai).goto('npc', position=[10, 20, 600], seconds=5)
        self.assertFalse(out['arrived'])
        self.assertFalse(out['takenBack'])
        self.assertIn('under the goal', out['verdict'])

    def test_an_npc_without_a_process_is_refused_before_the_call(self):
        ai = FakeAI()
        ai.live.u32s = lambda addrs: [MOVER if a == ACTOR + 0x190 else 0 for a in addrs]
        with self.assertRaises(Exception) as e:
            tools(ai).goto('npc', to='door')
        self.assertEqual(e.exception.code, 'NO_PROCESS')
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
        # the request is the goal's (one goal 1 ms before it); another actor's build after no goal is dropped
        ai = FakeAI(records={
            'fnvmcp_path_goal': [record(1, 1000, ecx=MOVER, args=(0, CELL, WORLD, 0), snap=(fw(9.0), 0, 0))],
            'fnvmcp_path_request': [record(1, 2000, args=(0x7000,), snap=[0] * 4 + [fw(1.0), fw(2.0), fw(3.0)]
                                           + [0] * 7 + [fw(9.0), 0, 0])],
            'fnvmcp_path_build': [record(1, 2100, ret=1, ms=1.0), record(2, 900000, ret=1, ms=1.0)]})
        out = tools(ai).record(seconds=1, actor='npc', allow_unproven=True)
        filters = {h[1]: h[4] for h in ai.hooked}
        self.assertEqual(filters['fnvmcp_path_goal'], (pa.SEL_ECX, MOVER))
        self.assertEqual(filters['fnvmcp_path_build'], (0, 0))   # no actor argument: filtered in the bridge
        self.assertEqual({h[1]: h[3] for h in ai.hooked}['fnvmcp_path_build'], (pa.SEL_ECX, 8))
        self.assertEqual(filters['fnvmcp_path_request'], (0, 0))
        self.assertEqual(len(ai.hooked), 4)                    # no HandlePathResult: code 0 on every call live
        self.assertEqual([r['kind'] for r in out['rows']], ['goal', 'request', 'build'])
        request = out['rows'][1]
        self.assertEqual((request['origin'], request['destination']), ([1.0, 2.0, 3.0], [9.0, 0.0, 0.0]))
        self.assertEqual(request['actor'], {'formId': '%08X' % ACTOR})
        self.assertEqual(out['rows'][2]['actor'], {'formId': '%08X' % ACTOR})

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

    def test_start_read_stop_does_not_block(self):
        # review I2: the hooks stay between calls; read advances; stop removes them and returns the unread rest
        ai = FakeAI(records=self.recs())
        t = tools(ai)
        out = t.record_start(actor='npc')
        self.assertEqual(out['hooks'], ['build', 'goal', 'goal_angle'])
        self.assertEqual(ai.unhooked, [])
        with self.assertRaises(Exception) as e:
            t.record_start()
        self.assertEqual(e.exception.code, 'BUSY')
        with self.assertRaises(Exception) as e:
            t.record(seconds=1)
        self.assertEqual(e.exception.code, 'BUSY')
        ai.flowing = True                               # the game builds paths while the agent does other calls
        first = t.record_read()
        self.assertEqual(first['total'], 3)
        self.assertEqual(first['actor'], '0000AAAA')
        self.assertEqual(t.record_read()['total'], 0)   # nothing new since the last read
        ai.records['fnvmcp_path_build'].append(record(3, 4000, args=(ACTOR, 2), ret=1, ms=1.0))
        q = t.queue()                                   # no seconds: the running recording, from its start
        self.assertEqual(q['builds'], 3)
        stopped = t.record_stop()
        self.assertEqual(stopped['total'], 1)           # the build after the last read
        self.assertEqual(stopped['stopped'], 3)
        self.assertEqual(sorted(ai.unhooked), ['fnvmcp_path_build', 'fnvmcp_path_goal', 'fnvmcp_path_goal_angle'])
        with self.assertRaises(Exception) as e:
            t.record_read()
        self.assertEqual(e.exception.code, 'NOT_RECORDING')

    def test_ring_overflow_is_counted(self):
        # review I3: 5000 records since the start, the ring keeps the last 4096 and this fake returns 3
        recs = {'fnvmcp_path_build': [record(4998, 10, args=(ACTOR, 0), ms=1.0),
                                      record(4999, 20, args=(ACTOR, 0), ms=1.0),
                                      record(5000, 30, args=(ACTOR, 0), ms=1.0)]}
        ai = FakeAI(records=recs)
        out = tools(ai).record(seconds=1)
        self.assertEqual(out['lost'], 4997)
        self.assertIn('lower bounds', out['reason'])
        q = tools(FakeAI(records=recs)).queue(seconds=1)
        self.assertEqual(q['lost'], 4997)
        self.assertIn('lower bounds', q['reason'])
        self.assertEqual(tools(FakeAI(records=self.recs())).record(seconds=1)['lost'], 0)   # 0 is known, not null

    def test_queue_histogram(self):
        out = tools(FakeAI(records=self.recs())).queue(seconds=2)
        self.assertEqual(out['builds'], 2)
        self.assertEqual(out['maxMs'], 40.0)
        self.assertEqual(sum(b['count'] for b in out['histogram']), 2)
        self.assertEqual(out['slowest'][0]['ms'], 40.0)
        self.assertIsNone(out['pathManager'])
        self.assertIn('costs a frame', out['reason'])
        self.assertEqual(out['buildsPerSecond'], 1.0)


ROUTE_OK = ['Interior cell GSSaloon (0001a2b3)', 'Travel 812.500000 units', 'Activate Door  (0002c3d4) (-Locked)',
            'Worldspace WastelandNV (000da726)', 'Travel 1200.000000 units', '--Total distance: 2013 units.',
            '--Estimated Travel Time: 0.12 game hours.']
ROUTE_BROKEN = ['Interior cell GSSaloon (0001a2b3)',
                'Could not find navmesh path from the Start to Door  (0x0002c3d4)',
                'Make sure that the navmeshes on the way are finalized and connected', 'Travel 812.5 units',
                'Activate Door  (0002c3d4) ()']
# what the command passes to PrintToConsole (decomp Cmd_CalcLowPathToPoint_Execute)
PRINTS_OK = [('Interior cell %s (%08x)', ['GSSaloon', 0x0001A2B3]), ('Travel %f units', [812.5]),
             ('Activate Door %s (%08x) (%s)', ['', 0x0002C3D4, '-Locked']),
             ('Worldspace %s (%08x)', ['WastelandNV', 0x000DA726]), ('Travel %f units', [1200.0]),
             ('--Total distance: %.0f units.', [2013.0]), ('--Estimated Travel Time: %.2f game hours.', [0.12]),
             ('Some other print %s', ['from elsewhere'], 0x00401234)]
# the last segment breaks: the engine's own format has %s and %08x with no arguments (review I1)
PRINTS_TO_GOAL = [('Interior cell %s (%08x)', ['GSSaloon', 0x0001A2B3]), ('Travel %f units', [812.5]),
                  ('Activate Door %s (%08x) (%s)', ['', 0x0002C3D4, '']),
                  ('Worldspace %s (%08x)', ['WastelandNV', 0x000DA726]),
                  ('Could not find navmesh path from Door %s (0x%08x) to Goal', []),
                  ('Make sure that the navmeshes on the way are finalized and connected', [])]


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
        p = pa.parse_route(['Worldspace  (000da726)', 'Could not find navmesh path from Door \x01 (0x) to Goal'])
        self.assertFalse(p['segments'][0]['found'])

    def test_route_runs_the_command_with_the_print_skipped(self):
        ai = FakeAI(console_out=PRINTS_OK)
        out = tools(ai).route('door')
        ops = [c[0] for c in ai.calls if isinstance(c, tuple)]
        # the skip action is on PrintToConsole before the command runs, and the hook is gone after it
        self.assertEqual(ai.hooked[0][:2], (pa.PRINT_TO_CONSOLE, pa.ROUTE_PRINT_LABEL))
        self.assertEqual(ai.hooked[0][3], (pa.SEL_ARG[3], 24))
        act = next(c for c in ai.calls if c[0] == 'hookact')
        self.assertEqual([int(w, 16) for w in act[2:6]], [1, 0, 0, 0])
        self.assertLess(ops.index('hookact'), ops.index('console'))
        self.assertIn(('console', 'CalcLowPathToPoint 0 0 0', DOOR), ai.calls)
        self.assertEqual(ai.unhooked, [pa.ROUTE_PRINT_LABEL])
        # formatted here (printf %08x is lower case); the print from another caller is dropped
        self.assertEqual(out['output'], ROUTE_OK)
        self.assertIn('reachable', out['verdict'])
        self.assertIn('locked', out['reason'])
        self.assertEqual(ai.journal.entries[0]['kind'], 'pathing_route')

    def test_the_argumentless_to_goal_line_is_formatted_safely(self):
        ai = FakeAI(console_out=PRINTS_TO_GOAL)
        out = tools(ai).route('door')
        self.assertIn('breaks', out['verdict'])
        self.assertFalse(out['segments'][-1]['found'])
        self.assertEqual(out['output'][4], 'Could not find navmesh path from Door ? (?) to Goal')
        self.assertFalse(out['found'])

    def test_no_print_hook_no_command(self):
        ai = FakeAI(console_out=PRINTS_OK)

        def hook(*a, **k):
            raise RuntimeError('ALREADY_HOOKED')
        ai._hook = hook
        with self.assertRaises(Exception) as e:
            tools(ai).route('door')
        self.assertEqual(e.exception.code, 'ROUTE_UNSAFE')
        self.assertFalse([c for c in ai.calls if c[0] == 'console'])

    def test_a_failed_unhook_is_retried(self):
        ai = FakeAI(console_out=PRINTS_OK)
        real, tries = ai._unhook, []

        def flaky(h):
            tries.append(h['label'])
            return real(h) if len(tries) > 1 else False
        ai._unhook = flaky
        tools(ai).route('door')
        self.assertEqual(tries, [pa.ROUTE_PRINT_LABEL] * 2)
        self.assertEqual(ai.installed, {})

    def test_an_unhook_that_fails_twice_says_console_is_silenced(self):
        # final review I4: the skip hook on PrintToConsole left behind silences every console line in the game
        ai = FakeAI(console_out=PRINTS_OK)
        real = ai._unhook
        ai._unhook = lambda h: False
        t = tools(ai)
        with self.assertRaises(ConvError) as e:
            t.route('door')
        self.assertEqual(e.exception.code, 'HOOK_LEFT')
        self.assertIn('silenced', str(e.exception))
        self.assertIn('Next: fnv_hooks action=remove hook_id=1', str(e.exception))
        self.assertEqual(e.exception.evidence['hooksLeft'], [pa.ROUTE_PRINT_LABEL])
        # the next route call does not install a second hook while the first stays
        with self.assertRaises(ConvError) as e:
            t.route('door')
        self.assertEqual(e.exception.code, 'HOOK_LEFT')
        self.assertIn('hook_id=1', str(e.exception))
        self.assertEqual(len(ai.hooked), 1)
        self.assertEqual(len([c for c in ai.calls if c[0] == 'console']), 1)
        # once removal works, the next call removes the leftover first and runs
        ai._unhook = real
        out = t.route('door')
        self.assertIn('reachable', out['verdict'])
        self.assertEqual(len(ai.hooked), 2)
        self.assertEqual(ai.installed, {})

    def test_a_route_hook_not_left_by_this_tool_is_not_doubled(self):
        ai = FakeAI(console_out=PRINTS_OK)
        ai.installed[pa.ROUTE_PRINT_LABEL] = {'id': 9, 'label': pa.ROUTE_PRINT_LABEL}
        with self.assertRaises(ConvError) as e:
            tools(ai).route('door')
        self.assertEqual(e.exception.code, 'HOOK_LEFT')
        self.assertIn('hook_id=9', str(e.exception))
        self.assertEqual(ai.hooked, [])
        self.assertEqual(ai.unhooked, [])        # another call's hook is not removed

    def test_route_and_goto_refuse_a_base_form(self):
        # final review I1: a base form passed as the goal reached SetPathfindingGoal and the console command
        for call in (lambda t: t.goto('npc', to='stat'), lambda t: t.route('stat'),
                     lambda t: t.compare('npc', to='stat', seconds=1)):
            ai = FakeAI(console_out=PRINTS_OK)
            with self.assertRaises(ConvError) as e:
                call(tools(ai))
            self.assertEqual(e.exception.code, 'NOT_A_REFERENCE')
            self.assertIn('Next:', str(e.exception))
            self.assertFalse([c for c in ai.calls if c[0] in ('call', 'console')])
            self.assertEqual(ai.hooked, [])

    def test_route_verdicts(self):
        self.assertIn('No door path', tools(FakeAI(console_out=[('No Path found.', [])])).route('door')['verdict'])
        with self.assertRaises(ValueError):
            tools(FakeAI()).route(None)


class CompareTests(unittest.TestCase):
    @staticmethod
    def solution(state, points, dest):
        return {'mover': {'state': state}, 'solution': {'points': points},
                'request': {'destination': {'position': {'x': dest[0], 'y': dest[1], 'z': 0.0}}}}

    def test_follows_the_engine_path_and_arrives(self):
        walk = [(0, 0, 0), (100, 5, 0), (200, 0, 0), (300, 0, 0), (300, 0, 0)]
        ai = FakeAI(walk=walk, pathings=[self.solution('moving', [[0, 0, 0], [300, 0, 0]], (300, 0))])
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

    def test_an_old_solution_is_not_the_expected_path(self):
        # review I4: the first reads still show the package path (another destination, then still building)
        old = self.solution('moving', [[0, 0, 0], [0, 900, 0]], (0, 900))
        building = self.solution('building path', [[0, 0, 0], [0, 900, 0]], (300, 0))
        new = self.solution('moving', [[0, 0, 0], [300, 0, 0]], (300, 0))
        walk = [(0, 0, 0), (100, 0, 0), (200, 0, 0), (300, 0, 0), (300, 0, 0)]
        out = tools(FakeAI(walk=walk, pathings=[{}, old, building, new])).compare('npc', position=[300, 0, 0],
                                                                                   radius=50, seconds=5)
        self.assertEqual(out['expected'], [[0, 0, 0], [300, 0, 0]])
        self.assertIn('followed', out['verdict'])
        walk = [(0, 0, 0), (100, 0, 0), (200, 0, 0), (300, 0, 0), (300, 0, 0)]
        out = tools(FakeAI(walk=walk, pathings=[{}, old])).compare('npc', position=[300, 0, 0], radius=50,
                                                                   seconds=5)
        self.assertIsNone(out['expectedSource'])
        self.assertIn('No expected path', out['verdict'])

    def test_the_package_taking_the_goal_back_ends_compare(self):
        moving = self.solution('moving', [[0, 0, 0], [1000, 0, 0]], (1000, 0))
        gone = {'mover': {'state': 'idle'}}
        ai = FakeAI(walk=[(0, 0, 0)] * 100, pathings=[{}, moving, gone, gone, gone])
        out = tools(ai).compare('npc', position=[1000, 0, 0], seconds=10)
        self.assertIsNotNone(out['takenBackAfter'])
        self.assertLess(out['samples'], 10)
        self.assertIn('took the goal back', out['verdict'])

    def test_a_refused_goal_ends_at_once(self):
        ai = FakeAI(eax='0x00000000', walk=[(0, 0, 0)] * 100)
        out = tools(ai).compare('npc', position=[1000, 0, 0], seconds=10)
        self.assertEqual(out['samples'], 1)
        self.assertIn('did not accept', out['verdict'])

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
                  pa.BUILD_DETAILED_PATH, pa.PATHING_BUILD_PATH, pa.CALC_LOW_PATH):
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
