"""fnv_window border / borderless / hotkey (2026-11-28): the bundled window module gives the windowed game a title bar
and a key that frees or recaptures the mouse. No game, no pipe: the native tools are a mock."""
from pathlib import Path
from unittest import mock
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fnv_mcp.fnv_live import LiveError  # noqa: E402
from fnv_mcp.fnv_world import WorldTools  # noqa: E402

MODULE = Path(__file__).resolve().parents[1] / 'native' / 'modules' / 'fnvmcp_window.c'


class WindowBorderTests(unittest.TestCase):
    def world(self, loaded=False, fullscreen=None, state=0x00017A01):
        agent = mock.Mock()
        agent.game.process.return_value = (1, 'FalloutNV.exe')
        agent.menus.return_value = {'visible': []}
        agent.live.u32s.return_value = [0]
        world = WorldTools(agent)
        world.native = mock.Mock()
        world.native.is_loaded.return_value = loaded
        world.native.bundled.return_value = not loaded
        calls = world.calls = []

        def call(key, export, args):
            calls.append((key, export, args))
            return {'value': {'fnvmcp_window_state': state, 'fnvmcp_window_border': 0x14CA0000}.get(export, 0)}
        world.native.call.side_effect = call
        world._game_window = lambda: 0x1234
        world._read_background_mouse = lambda: None
        world._fullscreen = lambda: fullscreen
        return world

    def test_border_loads_the_module_and_turns_the_title_bar_on(self):
        world = self.world()
        world.native.is_loaded.return_value = True     # loaded by bundled; the state reads see it
        out = world.window('border')
        world.native.bundled.assert_called_once_with('fnvmcp_window')
        self.assertIn(('fnvmcp_window', 'fnvmcp_window_border', [1]), world.calls)
        self.assertEqual(out['style'], '0x14CA0000')
        self.assertEqual(out['window']['hotkey'], 'ctrl+f11')
        self.assertTrue(out['window']['titleBar'])

    def test_borderless_when_not_loaded_changes_nothing(self):
        world = self.world()
        out = world.window('borderless')
        world.native.bundled.assert_not_called()
        self.assertEqual(out['note'], 'The title bar was not on')

    def test_borderless_turns_it_off(self):
        world = self.world(loaded=True)
        world.window('borderless')
        self.assertIn(('fnvmcp_window', 'fnvmcp_window_border', [0]), world.calls)

    def test_border_is_refused_full_screen(self):
        with self.assertRaises(LiveError) as cm:
            self.world(fullscreen=True).window('border')
        self.assertEqual(cm.exception.code, 'FULLSCREEN')

    def test_hotkey_parsing(self):
        parse = WorldTools._parse_hotkey
        self.assertEqual(parse('ctrl+f11'), (0x7A, 1))
        self.assertEqual(parse('Shift + Pause'), (0x13, 2))
        self.assertEqual(parse('ctrl+alt+m'), (ord('M'), 5))
        self.assertEqual(parse('off'), (0, 0))
        for bad in ('hyper+f1', 'ctrl+banana', ''):
            with self.assertRaises(LiveError):
                parse(bad)
        self.assertEqual(WorldTools._hotkey_name(0x7A, 1), 'ctrl+f11')
        self.assertEqual(WorldTools._hotkey_name(0, 0), 'off')

    def test_hotkey_sets_the_key(self):
        world = self.world(loaded=True)
        world.window('hotkey', hotkey='shift+f10')
        self.assertIn(('fnvmcp_window', 'fnvmcp_window_hotkey', [0x79, 2]), world.calls)

    def test_hotkey_with_another_action_is_refused(self):
        with self.assertRaises(ValueError):
            self.world().window('unpause', hotkey='f10')

    def test_fullscreen_reads_the_prefs_next_to_fallout_ini(self):
        world = WorldTools(mock.Mock())
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'FalloutPrefs.ini').write_text('[Display]\nbFull Screen=1\n', encoding='utf-8')
            world._ini_path = lambda: Path(d) / 'Fallout.ini'
            self.assertTrue(world._fullscreen())
            (Path(d) / 'FalloutPrefs.ini').write_text('[Display]\nbFull Screen=0\n', encoding='utf-8')
            self.assertFalse(world._fullscreen())

    def test_the_module_keeps_the_title_bar_on_screen(self):
        text = MODULE.read_text(encoding='utf-8')
        self.assertIn('#define OS_GLOBALS 0x011DEA0Cu', text)
        self.assertIn('msg == WM_WINDOWPOSCHANGING', text)
        self.assertIn('pos->x == r.left && pos->y == r.top', text)
        self.assertIn('GWL_WNDPROC', text)           # subclassed, not hooked: nopause hooks the procedure's entry
        self.assertIn('fnvmcp_module_exit', text)


if __name__ == '__main__':
    unittest.main()
