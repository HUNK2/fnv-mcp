"""Gemini audit round 3, group a5: regression tests (BUG-188 to BUG-202 that show offline)."""
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fnv_mcp import fnv_agent, fnv_eyes, fnv_hands, fnv_inspect, fnv_live, fnv_social  # noqa: E402


class Pointers(unittest.TestCase):
    def test_188_pointer_above_2gb_is_plausible(self):         # BUG-188
        self.assertTrue(fnv_agent._plausible_pointer(0x90001000))
        self.assertFalse(fnv_agent._plausible_pointer(0x1000))


class TabSubjects(unittest.TestCase):
    def test_189_tab_subjects_start_at_tab_one(self):          # BUG-189
        entry = 0x5000
        raw = bytearray(0x14)
        raw[8], raw[9], raw[0x0A] = 3, 1, 3
        struct.pack_into('<I', raw, 0x10, 0x7000)
        live = mock.Mock()
        live.walk_list.return_value = [entry]
        live.rtti.return_value = {entry: {'class': 'BGSEntryPointPerkEntry'}}
        live.reads.return_value = [bytes(raw)]
        live.resolve.side_effect = lambda who: {'ptr': {'A': 0xA0, 'B': 0xB0}[who]}
        agent = fnv_agent.AgentTools(live, mock.Mock())
        lists = agent._condition_lists(0x1000, 0x56, 0x11, 0, ['A', 'B'])
        tabs = [row[2] for row in lists if row[0].startswith('entry')]
        self.assertEqual(tabs, [0x11, 0xA0, 0xB0])


class Camera(unittest.TestCase):
    def test_190_refused_change_does_not_poison_saved(self):   # BUG-190
        live = mock.Mock()
        live.identity.return_value = {'pid': 1}
        live.changing.side_effect = RuntimeError('CONTROL_READ_ONLY')
        live.u32s.return_value = [0]          # no player: both FOVs read as None (fnv_eyes.fovs)
        eyes = fnv_eyes.EyesTools(live)
        eyes.fly_state = lambda: {'fly': False}
        eyes.camera = lambda: SimpleNamespace(fov=75.0)
        with self.assertRaises(RuntimeError):
            eyes._remember()
        self.assertIsNone(eyes.saved)
        live.journal.add.assert_not_called()

    def test_196_compare_hides_the_hud(self):                  # BUG-196
        eyes = fnv_eyes.EyesTools(mock.Mock())
        calls = []

        def hud_off(hide):
            calls.append(('off', hide))
            return lambda: calls.append('back')

        eyes._hud_off = hud_off
        eyes._shot = lambda name, size: calls.append('shot') or {'path': 'x.png'}
        with self.assertRaises(Exception):
            eyes._photo_compare(__file__, 960, None, True)     # the baseline is no image: stops after the shot
        self.assertEqual(calls[:3], [('off', True), 'shot', 'back'])

    def test_202_menu_array_unreadable(self):                  # BUG-202
        live = mock.Mock()
        live.reads.return_value = [None]
        hands = fnv_hands.HandsTools.__new__(fnv_hands.HandsTools)
        hands.live = live
        self.assertEqual(hands._menu_root(0x3E9), 0)


class Perk(unittest.TestCase):
    def test_191_entry_point_lists_are_not_perk_failures(self):    # BUG-191
        lists = [{'list': 'perk requirements', 'passes': True, 'conditions': []},
                 {'list': 'entry 0 (entry point 3) tab 1', 'passes': False,
                  'conditions': [{'passed': False, 'text': 'x'}]}]
        live = mock.Mock()
        live.resolve.return_value = {'ptr': 0x10, 'formId': '0x00000100'}
        live.reads.return_value = [struct.pack('<5B', 0, 1, 1, 1, 0)]
        live.values.side_effect = [[5], [0]]
        live.agent.condition_eval.return_value = {'lists': lists}
        out = fnv_inspect.SystemsTools(live).perk('p')
        self.assertEqual(out['failing'], [])


class Sweep(unittest.TestCase):
    def test_197_extra_args_are_a_clean_error(self):           # BUG-197
        name = next(iter(fnv_inspect.FORMULAS))
        n = len(fnv_inspect.FORMULAS[name]['args'])
        tools = fnv_inspect.SystemsTools(mock.Mock())
        with self.assertRaises(Exception) as cm:
            tools.sweep(name, [1] * (n + 2), n + 1, 0, 1)
        self.assertNotIsInstance(cm.exception, IndexError)


class Live(unittest.TestCase):
    def test_192_char_pointer_reads_the_text(self):            # BUG-192
        svc = fnv_live.LiveService.__new__(fnv_live.LiveService)
        svc.ready = lambda: None
        svc.locate = lambda t, p, c: (0x1000, 'char*', [])
        svc.u32s = lambda addrs: [0x2000]
        svc.rtti = mock.Mock(side_effect=AssertionError('a string is not an object'))
        link = mock.Mock()
        link.one.return_value = {'text': 'hello'}
        with mock.patch.object(fnv_live.LiveService, 'link', link):
            out = svc.mem_read('x')
        self.assertEqual(out['value'], 'hello')

    def test_193_objective_needs_index(self):                  # BUG-193
        svc = fnv_live.LiveService.__new__(fnv_live.LiveService)
        svc.in_game = lambda: None
        svc.resolve = lambda t: {'expr': 'q', 'formId': '0x1'}
        with self.assertRaises(ValueError):
            svc.script_set('q', 'objective_completed', True)

    def test_194_editor_id_target_becomes_form_id(self):       # BUG-194
        svc = fnv_live.LiveService.__new__(fnv_live.LiveService)
        svc.in_game = lambda: None
        svc.resolve = lambda t: {'ptr': 0x10, 'formId': '0x00000014'}
        svc.editor_id = lambda e: {'formId': '0x0000000F', 'type': 'MISC'}
        svc.values = lambda exprs, ref=0: [0]
        svc.changing = lambda r: None
        svc.console = mock.Mock(return_value={'accepted': True, 'output': []})
        svc.journal = mock.Mock()
        svc.journal.add.return_value = {'id': 1}
        svc.actor_control('player', 'add_item', 'Caps001', 5)
        self.assertEqual(svc.console.call_args[0][0], 'AddItem 0x0000000F 5')


class Menus(unittest.TestCase):
    def test_195_close_accepts_short_menu_name(self):          # BUG-195
        agent = fnv_agent.AgentTools.__new__(fnv_agent.AgentTools)
        agent.live = mock.Mock()
        agent.menus = lambda: {'activeMenu': {'id': 1002}, 'menuStack': [], 'visible': []}
        agent.live.link = mock.Mock()
        with mock.patch.object(fnv_hands, 'menu_id_of', return_value=1002) as m:
            out = agent.menu_control('close', menu='inventory')
        m.assert_called_once()
        self.assertEqual(out['closed']['id'], 1002)


class Numbers(unittest.TestCase):
    def test_201_nan_and_inf_format(self):                     # BUG-201
        self.assertEqual(fnv_social._fmt(float('nan')), 'nan')
        self.assertEqual(fnv_social._fmt(float('inf')), 'inf')
        self.assertEqual(fnv_social._fmt(3.0), '3')


class Raycast(unittest.TestCase):
    def test_200_partial_point_is_a_clean_error(self):         # BUG-200
        from fnv_mcp import fnv_engine_ai
        ai = fnv_engine_ai.EngineAITools.__new__(fnv_engine_ai.EngineAITools)
        ai.agent = SimpleNamespace(live=mock.Mock())
        with self.assertRaises(ValueError):
            ai.raycast({'x': 1.0}, {'x': 1.0, 'y': 2.0, 'z': 3.0})


if __name__ == '__main__':
    unittest.main()
