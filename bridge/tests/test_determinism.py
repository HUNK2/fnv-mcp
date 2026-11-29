"""Task 3 of the 2026-11-30 tool build: fnv_wait_for settled, fnv_events timeline, fnv_rng draws and fnv_replay verify
(fnv_mcp/fnv_determinism.py, fnv_replay.py). The companion is faked: hook records are built word by word in the
layout fnv_deep reads (0 seq, 1 kind, 2 thread, 3 ecx, 5 caller, 6-7 time, 10-11 elapsed, 12.. args, 20 deref, 22
frame, 24.. stack words)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fnv_mcp import fnv_determinism as d  # noqa: E402
from fnv_mcp.fnv_conv import ConvError  # noqa: E402
from fnv_mcp.fnv_deep import HookError  # noqa: E402
from fnv_mcp.fnv_facts import DETERMINISM_FACTS  # noqa: E402
from fnv_mcp.fnv_pred import compile_predicate  # noqa: E402


def rec(seq, frame, ecx=0, caller=0, args=(), t=0, elapsed=None, thread=1, deref=0, stack=()):
    r = [0] * 48
    r[0], r[1], r[2], r[3], r[5] = seq, 2 if elapsed is not None else 1, thread, ecx, caller
    r[6], r[7] = t & 0xFFFFFFFF, t >> 32
    if elapsed is not None:
        r[10], r[11] = elapsed & 0xFFFFFFFF, elapsed >> 32
    for i, a in enumerate(args):
        r[12 + i] = a
    r[20], r[22] = deref, frame
    for i, w in enumerate(stack):
        r[24 + i] = w
    return tuple(r)


class FakeEngine:
    """Functions as {start: (size, name)}."""

    def __init__(self, functions):
        self.functions = {a: {'address': '0x%08X' % a, 'name': n, 'status': 'proven', 'size': s}
                          for a, (s, n) in functions.items()}

    def containing(self, address):
        for start, f in self.functions.items():
            if start <= address < start + f['size']:
                return start, address - start
        return None

    def summary(self, address):
        f = self.functions[address]
        return {'address': f['address'], 'name': f['name'], 'status': f['status']}

    def symbolize(self, address, return_address=False, source=True):
        hit = self.containing(address - 1 if return_address else address)
        return {'name': self.functions[hit[0]]['name']} if hit else {'address': '0x%08X' % address}


ENGINE = FakeEngine({0x00476BE0: (0x20, 'MersenneTwister::GetRandomUInt()'), 0x00944480: (0x20, 'BSRandom::Int'),
                     0x00600000: (0x100, 'LeveledList::Roll'), 0x00700000: (0x100, 'Combat::Decide'),
                     0x005C7140: (0x200, 'Cmd_SetStage_Execute'), 0x00500000: (0x100, 'Script::Run')})


# ===================================================================== facts
class FactsTests(unittest.TestCase):
    def test_every_hooked_function_is_a_fact_with_proof_and_live_status(self):
        by_address = {f.get('address'): f for f in DETERMINISM_FACTS.values() if f.get('address')}
        for kind, (address, name, proof, *_rest) in d.KINDS.items():
            with self.subTest(kind=kind):
                self.assertIn(address, by_address)
                self.assertEqual(by_address[address]['live'], 'pending')
                self.assertIn('proof', by_address[address])
        self.assertEqual(DETERMINISM_FACTS['TESQuest::SetStage']['proof'].split()[0], 'probable')
        self.assertIn(d.RNG_CORE, by_address)

    def test_setstage_is_only_observed_and_ref_cell_is_opt_in(self):
        self.assertNotIn('ref_cell', d.DEFAULT_KINDS)
        self.assertIn('stage', d.DEFAULT_KINDS)
        # every timeline hook only records: no behaviour action, no call
        for address, *_rest, flags, deref in d.KINDS.values():
            self.assertTrue(flags & d.HF_RECORD)


# ===================================================================== rng
class RngTests(unittest.TestCase):
    def test_a_draw_is_charged_past_the_helpers(self):
        # direct caller inside GetRandomUInt(), then BSRandom::Int, then the leveled list
        self.assertEqual(d.rng_caller(ENGINE, 0x00476BF0, [0x00944490, 0x00600050]), (0x00600000, 'stack'))
        self.assertEqual(d.rng_caller(ENGINE, 0x00700010, []), (0x00700000, 'direct'))
        self.assertEqual(d.rng_caller(ENGINE, 0x00476BF0, []), (None, 'only helpers on the stack'))

    def test_summary_counts_callers_instances_and_frames(self):
        live = SimpleNamespace(engine=lambda: ENGINE)
        rows = [(10, 0x00600000, 0xAA, 5), (10, 0x00600000, 0xAA, 5), (11, 0x00700000, 0xBB, 0), (12, None, 0xAA, 9)]
        table = [{'key': 0x00476BF0, 'count': 3}, {'key': 0x00123456, 'count': 1}]
        out = d.RngDraws(live)._summary(rows, 0, table, 4, 3, 0xAA, 0xBB, False)
        self.assertEqual(out['draws'], 4)
        self.assertEqual(out['perFrame'], 1.33)
        self.assertEqual(out['byCaller'][0]['function'], 'LeveledList::Roll')
        self.assertEqual(out['byCaller'][0]['draws'], 2)
        self.assertEqual({i['which'] for i in out['instances']},
                         {'BSRandom (QInstance, the one fnv_rng seeds)', 'second generator (0x011C57F8)'})
        self.assertEqual(out['boundZero'], 1)
        self.assertTrue(out['byDirectCaller'][0]['knownCaller'])
        self.assertEqual(len(out['unknownDirectCallers']), 1)
        self.assertIn('pending', out['coverage']['live'])
        self.assertIn('rand()', out['coverage']['notCovered'])
        self.assertTrue(out['verdict'].startswith('4 draws in 3 frames'))

    def test_draws_refuses_frames_and_seconds_together(self):
        live = SimpleNamespace(in_game=lambda: None)
        with self.assertRaises(ConvError):
            d.RngDraws(live).draws(frames=5, seconds=1)


# ===================================================================== hooks
class FakeDeep:
    def __init__(self, hooks=()):
        self._hooks = list(hooks)
        self.removed = []

    def hooks(self):
        return list(self._hooks)

    def _clean_bytes(self, address, length):
        return None

    def remove(self, hook_id):
        self.removed.append(hook_id)
        self._hooks = [h for h in self._hooks if h['id'] != hook_id]


class FakeLink:
    def __init__(self):
        self.ops = []

    def one(self, *op, timeout=None):
        self.ops.append(op)
        return {'ok': True, 'hook': {'id': 7, 'label': bytes.fromhex(op[-1]).decode(), 'target': '0x%s' % op[1],
                                     'seq': 0, 'calls': 0, 'seqAddress': '0x10', 'callsAddress': '0x14'}}


class InstallTests(unittest.TestCase):
    def live(self):
        return SimpleNamespace(link=FakeLink(), reads=lambda spans: [bytes.fromhex('558bec83ec10') + bytes(18)])

    def test_installs_a_record_hook_and_reuses_its_own(self):
        live, deep = self.live(), FakeDeep()
        h, fresh = d.install(live, deep, 0x00573170, 'tl.activate', d.HF_RECORD, 2)
        self.assertTrue(fresh)
        self.assertEqual(live.link.ops[0][0], 'hook')
        deep._hooks.append(dict(h, target='0x00573170'))
        again, fresh = d.install(live, deep, 0x00573170, 'tl.activate', d.HF_RECORD, 2)
        self.assertFalse(fresh)
        self.assertEqual(len(live.link.ops), 1)

    def test_never_replaces_another_tools_hook(self):
        deep = FakeDeep([{'id': 3, 'label': 'trace@1', 'target': '0x00573170'}])
        with self.assertRaises(HookError) as ctx:
            d.install(self.live(), deep, 0x00573170, 'tl.activate', d.HF_RECORD, 2)
        self.assertEqual(ctx.exception.code, 'ALREADY_HOOKED')
        self.assertEqual(deep.removed, [])


# ===================================================================== timeline
class TimelineDecodeTests(unittest.TestCase):
    def timeline(self):
        quest, script, ref, door, player = 0x20000000, 0x21000000, 0x22000000, 0x23000000, 0x24000000
        forms = {quest: {'formId': '0010A214', 'type': 71}, script: {'formId': '0010A215', 'type': 17},
                 ref: {'formId': '00001234', 'type': 59}, door: {'formId': '00005678', 'type': 59},
                 player: {'formId': '00000014', 'type': 59}}
        tl = d.Timeline(SimpleNamespace(engine=lambda: ENGINE))
        tl._forms = lambda pointers: {p: forms[p] for p in pointers if p in forms}
        tl._script = lambda cmd, f, cache: {'script': f.get(cmd[16]), 'offset': cmd[20]}
        tl._process_actors = lambda: {}
        tl._controller_actors = lambda controllers: {}
        return tl, quest, script, ref, door, player

    def test_a_stage_set_by_a_script_carries_the_script(self):
        tl, quest, script, ref, door, player = self.timeline()
        raw = {
            'stage_command': [rec(1, 100, args=(0, 0, ref, 0, script, 0, 0, 0), t=1000, elapsed=50, deref=0x42,
                                  caller=0x00500010)],
            'stage': [rec(1, 100, ecx=quest, args=(20,), t=1010, caller=0x005C7150)],
            'activate': [rec(1, 99, ecx=door, args=(player,), t=500, caller=0x00700010)],
        }
        rows = tl.decode(raw)
        self.assertEqual([r['kind'] for r in rows], ['activate', 'stage'])
        stage = rows[1]
        self.assertEqual(stage['subject']['formId'], '0010A214')
        self.assertEqual(stage['value'], 20)
        self.assertEqual(stage['issuedBy'], 'script command SetStage')
        self.assertEqual(stage['script']['script']['formId'], '0010A215')
        self.assertEqual(stage['script']['offset'], 0x42)
        self.assertEqual(rows[0]['subject']['formId'], '00000014')     # the activator
        self.assertEqual(rows[0]['object']['formId'], '00005678')      # the door
        self.assertEqual(rows[0]['caller'], 'Combat::Decide')

    def test_a_stage_outside_any_command_has_no_script(self):
        tl, quest, *_ = self.timeline()
        rows = tl.decode({'stage': [rec(1, 5, ecx=quest, args=(10,), t=10)],
                          'stage_command': [rec(1, 5, t=100, elapsed=5)]})
        self.assertNotIn('script', rows[0])
        self.assertEqual(rows[1]['kind'], 'stage_command')     # a command that changed no stage is still listed

    def test_quest_and_ref_filters_name_forms(self):
        self.assertTrue(d._names_form({'formId': '0010A214'}, '0x0010A214'))
        self.assertTrue(d._names_form({'formId': '0010A214', 'editorId': 'VMS01'}, 'vms01'))
        self.assertFalse(d._names_form(None, 'VMS01'))

    def test_unknown_kind_is_refused_with_the_list(self):
        with self.assertRaises(ConvError) as ctx:
            d.Timeline._kinds(['stages'])
        self.assertIn('stage_command', str(ctx.exception))

    def test_overhead_is_measured_and_bounded(self):
        hooks = {'activate': {'callsAddress': '0x10', 'calls': 0}, 'package': {'callsAddress': '0x14', 'calls': 0}}
        live = SimpleNamespace(link=SimpleNamespace(ping=lambda: {'frame': 1100}),
                               u32s=lambda addrs: [100, 60000],
                               timeline_state={'startFrame': 100, 'since': {'activate': 100, 'package': 100}})
        out = d.Timeline(live).overhead(hooks)
        self.assertEqual(out['callsPerFrame'], 60.1)
        self.assertEqual(out['boundMicrosecondsPerFrame'], 120.2)
        self.assertEqual(out['noisy'], ['package'])

    def test_read_without_hooks_says_how_to_turn_it_on(self):
        tl = d.Timeline(SimpleNamespace(in_game=lambda: None))
        tl._hooks = lambda: {}
        with self.assertRaises(ConvError) as ctx:
            tl.read()
        self.assertEqual(ctx.exception.code, 'TIMELINE_OFF')


# ===================================================================== settled
class SettledTests(unittest.TestCase):
    def snap(self, **kw):
        base = {'ioInFlight': 0, 'cellsNotAttached': [], 'cells': 9, 'refs3d': {1: True, 2: False}, 'queuedReferences': 3}
        base.update(kw)
        return base

    def test_quiet_window_settles(self):
        self.assertIsNone(d.Settled.unsettled(self.snap(), self.snap(), {'met': False, 'frames': 30}, 30))

    def test_each_condition_names_what_was_busy(self):
        busy = d.Settled.unsettled(self.snap(), self.snap(), {'met': True, 'frame': 9}, 30)
        self.assertIn('IO queue', busy['condition'])
        cells = d.Settled.unsettled(self.snap(), self.snap(cellsNotAttached=['0x1']), {'met': False, 'frames': 30}, 30)
        self.assertEqual(cells['cells'], ['0x1'])
        gained = d.Settled.unsettled(self.snap(), self.snap(refs3d={1: True, 2: True}), {'met': False, 'frames': 30}, 30)
        self.assertEqual(gained['references'], ['0x00000002'])
        short = d.Settled.unsettled(self.snap(), self.snap(), {'met': False, 'frames': 4}, 30)
        self.assertIn('ran out of time', short['condition'])

    def test_run_rounds_until_quiet(self):
        snaps = iter([self.snap(), self.snap(refs3d={1: True, 2: True}), self.snap(refs3d={1: True, 2: True}),
                      self.snap(refs3d={1: True, 2: True})])
        texts = []
        control = SimpleNamespace(clock=lambda: 0.0, snapshot=lambda: {'held': False})
        waiter = SimpleNamespace(control=control,
                                 until_long=lambda text, k, snap, t: texts.append(text) or {'met': False, 'frames': k,
                                                                                           'frame': 50})
        s = d.Settled(SimpleNamespace(), waiter)
        s.snapshot = lambda: next(snaps)
        out = s._run(30, 60)
        self.assertEqual(out['rounds'], 2)
        self.assertTrue(out['met'])
        self.assertTrue(texts[0].startswith('not ('))
        self.assertEqual(out['queuedReferences'], 3)

    def test_timeout_names_the_condition(self):
        times = iter([0.0, 0.0, 100.0, 100.0, 100.0])
        control = SimpleNamespace(clock=lambda: next(times, 100.0), snapshot=lambda: {'held': False})
        waiter = SimpleNamespace(control=control, until_long=lambda *a: {'met': True, 'frame': 3})
        s = d.Settled(SimpleNamespace(), waiter)
        s.snapshot = lambda: self.snap(ioInFlight=4)
        with self.assertRaises(ConvError) as ctx:
            s._run(30, 10)
        self.assertEqual(ctx.exception.code, 'WAIT_TIMEOUT')
        self.assertIn('IO queue', str(ctx.exception))

    def test_the_window_predicate_compiles(self):
        compiled = compile_predicate('not (%s)' % d.IO_IDLE_TEXT)
        self.assertLessEqual(compiled['ops'], 64)


# ===================================================================== fingerprint and compare
def run(globals_, actors=None, draws=None, lost=0):
    return {'names': list(d.GLOBAL_NAMES), 'globals': {str(k): v for k, v in globals_.items()},
            'actors': {str(k): v for k, v in (actors or {}).items()}, 'draws': draws or {}, 'drawsLost': lost}


def g(frame, draws, x=1.5):
    return [frame, draws, draws % 624, 3.0, 12.5, x, 2.0, 3.0, 4]


class CompareTests(unittest.TestCase):
    def test_the_program_fits_one_sampler(self):
        items = d.fingerprint_program(0x011C4180, 0x00ABC000)
        self.assertEqual(len(items), len(d.GLOBAL_NAMES))
        self.assertLessEqual(sum(compile_predicate(i)['ops'] for i in items), 64)

    def test_equal_runs(self):
        a = run({0: g(100, 5), 1: g(101, 9)}, {0: [{'formId': '1', 'position': [1, 2, 3], 'health': 50,
                                                   'package': 'P'}]})
        out = d.compare(a, json.loads(json.dumps(a)))
        self.assertTrue(out['same'])
        self.assertEqual(out['framesCompared'], 2)

    def test_first_frame_field_and_callers(self):
        a = run({0: g(100, 5), 1: g(101, 9), 2: g(102, 12)}, draws={'1': {'LeveledList::Roll': 4}})
        b = run({0: g(200, 5), 1: g(201, 10), 2: g(202, 14, x=9.0)},
                draws={'1': {'LeveledList::Roll': 4, 'Cmd_GetRandomPercent_Execute': 1}})
        out = d.compare(a, b)
        self.assertFalse(out['same'])
        self.assertEqual(out['firstFrame']['offset'], 1)           # the frame counter itself is not compared
        self.assertEqual([f['field'] for f in out['firstFrame']['fields']], ['rngDraws', 'rngIndex'])
        self.assertEqual(out['drawsAtFrame']['differ'], [{'caller': 'Cmd_GetRandomPercent_Execute', 'a': 0, 'b': 1}])
        self.assertTrue(out['drawsAtFrame']['complete'])

    def test_entity_divergence_between_snapshots(self):
        e = {'formId': '00001234', 'position': [1.0, 2.0, 3.0], 'health': 50, 'package': 'P'}
        moved = dict(e, position=[1.0, 2.5, 3.0])
        a = run({0: g(1, 1), 10: g(11, 2)}, {0: [e], 10: [e]})
        b = run({0: g(1, 1), 10: g(11, 2)}, {0: [e], 10: [moved]}, lost=2)
        out = d.compare(a, b)
        self.assertIsNone(out['firstFrame'])
        self.assertEqual(out['firstEntity']['offset'], 10)
        self.assertEqual(out['firstEntity']['after'], 0)
        self.assertEqual(out['firstEntity']['differences'][0]['field'], 'position')
        self.assertFalse(out['drawsAtFrame']['complete'])

    def test_an_actor_missing_on_one_side(self):
        e = {'formId': 'A', 'position': None, 'health': 1, 'package': None}
        out = d.compare(run({0: g(1, 1)}, {0: [e]}), run({0: g(1, 1)}, {0: []}))
        self.assertEqual(out['firstEntity']['differences'][0]['field'], 'present')


class ReplayVerifyTests(unittest.TestCase):
    def setUp(self):
        from fnv_mcp.fnv_replay import ReplayTools
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        live = SimpleNamespace(project=SimpleNamespace(state_dir=self.tmp.name))
        self.tools = ReplayTools(live)
        released = []
        import fnv_mcp.fnv_replay as replay_module
        original = replay_module.shared_time
        replay_module.shared_time = lambda live: (SimpleNamespace(release=lambda: released.append(1)), None)
        self.addCleanup(setattr, replay_module, 'shared_time', original)
        self.released = released

    def fake_plays(self, runs):
        runs = iter(runs)

        def play(name, load=True, fingerprint=False):
            self.assertTrue(fingerprint)
            data = next(runs)
            numbers = [int(p.stem[4:]) for p in self.tools._runs_folder(name).glob('play*.json')]
            run_id = 'play%d' % (max(numbers or [0]) + 1)
            self.tools._save_run(name, run_id, data)
            return {'fingerprintRun': run_id}
        self.tools.play = play

    def test_two_plays_that_match(self):
        same = run({0: g(1, 1), 1: g(2, 3)})
        self.fake_plays([same, same])
        out = self.tools.run('verify', name='door')
        self.assertTrue(out['verdict'].startswith('The runs match over 2 frames'))
        self.assertEqual(out['runs'], ['play1', 'play2'])
        self.assertEqual(self.released, [1])         # the gate is let go between the plays

    def test_against_the_record_run(self):
        self.tools._save_run('door', 'record', run({0: g(1, 1), 1: g(2, 4)}))
        self.fake_plays([run({0: g(5, 1), 1: g(6, 3)})])
        out = self.tools.run('verify', name='door', against='record')
        self.assertIn('first differ at frame 1', out['verdict'])
        self.assertEqual(out['runs'], ['record', 'play1'])

    def test_unknown_run_lists_the_known_ones(self):
        self.tools._save_run('door', 'record', run({}))
        with self.assertRaises(ConvError) as ctx:
            self.tools.run('verify', name='door', against='play9')
        self.assertEqual(ctx.exception.code, 'NO_RUN')
        self.assertIn('record', str(ctx.exception))

    def test_verify_needs_a_name(self):
        with self.assertRaises(ConvError):
            self.tools.run('verify')


class SessionSwitchTests(unittest.TestCase):
    def test_project_switch_turns_the_session_timeline_off(self):
        from fnv_mcp import fnv_session
        off = SimpleNamespace(project=SimpleNamespace(fnv=SimpleNamespace(timeline=False)))
        self.assertEqual(fnv_session._timeline_start(off), {'on': False, 'why': 'fnv.timeline is false in the project'})
        self.assertTrue(fnv_session._timeline_wanted(SimpleNamespace(project=SimpleNamespace(fnv=None))))

    def test_config_default_is_on(self):
        from fnv_mcp.config import FnvSettings
        self.assertTrue(FnvSettings().timeline)
        self.assertFalse(FnvSettings(timeline=False).timeline)


if __name__ == '__main__':
    unittest.main()
