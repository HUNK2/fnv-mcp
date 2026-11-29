"""Round 3 audit, group a6 (BUG-203 to BUG-213)."""
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fnv_mcp import action_params, fnv_game  # noqa: E402
from fnv_mcp.config import Project  # noqa: E402


class FileLogCallerNames(unittest.TestCase):
    def test_a_return_address_inside_a_function_is_named(self):      # BUG-203
        from test_fnv_create import FakeLive
        from fnv_mcp.fnv_create import AssetTools
        with tempfile.TemporaryDirectory() as d:
            live = FakeLive(d)
            live.hooks = [{'label': 'file_log', 'stolen': 6, 'id': 1}]
            name = b'meshes\\missing.nif\0'.ljust(96, b'\0')
            lookup = [1, 2, 9, 0, 0, 0x401010, 5, 0, 0] + [0] * 15 + list(struct.unpack('<24I', name))
            live.deep = SimpleNamespace(records=lambda h, since=0: (1, [lookup], 0))

            class Engine:
                functions = {0x401000: {'name': 'Loader::Open'}}

                def containing(self, a):
                    return (0x401000, a - 0x401000) if 0x401000 <= a < 0x401100 else None

                def summary(self, a, with_location=True):
                    return {'name': self.functions[a]['name']}      # KeyError for a non-start, as the real one
            live.engine = lambda: Engine()
            out = AssetTools(live).file_log('read')
        self.assertEqual(out['entries'][0]['callerName'], 'Loader::Open')


class ConfigAndWarmUp(unittest.TestCase):
    def test_null_crash_dirs_loads(self):                            # BUG-210
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'project.json'
            p.write_text(json.dumps({'project_id': 'x', 'game_root': d, 'state_dir': d,
                                     'fnv': {'crash_dirs': None}}), encoding='utf-8')
            self.assertEqual(Project.load(p).fnv.crash_dirs, [])

    def test_core_toolset_warms_the_engine_map(self):                # BUG-211
        from fnv_mcp import fnv_tools
        project = SimpleNamespace(active_toolsets=lambda: {'core'}, fnv=None)
        with mock.patch.object(fnv_tools.fnv_engine, 'default_paths',
                               return_value=(Path(__file__), None)) as paths:
            thread = fnv_tools.warm_up(project, delay=30)
        self.assertIsNotNone(thread)
        thread.cancel()
        paths.assert_called_once()


class ParamsAndLiveService(unittest.TestCase):
    def test_refcount_does_not_accept_top(self):                     # BUG-205
        self.assertNotIn('top', action_params.ACTION_PARAMS['fnv_memory']['actions']['refcount'])

    def test_name_export_runs_as_control(self):                      # BUG-206
        src = (Path(fnv_game.__file__).parent / 'fnv_live_tools.py').read_text(encoding='utf-8')
        self.assertIn("naming.export(path), 'control')", src)

    def test_formid_live_without_an_index(self):                     # BUG-212
        from fakes import FakeLive
        with FakeLive(engine_control='read') as fake:
            fake.live.values = lambda exprs, *a: [1, None]
            self.assertIsNone(fake.live.formid_live('a.esp')['formIdPrefix'])

    def test_engine_call_argument_without_a_value(self):             # BUG-207
        from fakes import FakeLive
        with FakeLive(engine_control='full') as fake:
            fake.live.ready = lambda: None
            with self.assertRaises(ValueError):
                fake.live.engine_call('0x00401000', args=[{'type': 'int'}], allow_unproven=True)


class GameBehaviour(unittest.TestCase):
    def project(self, d):
        root = Path(d)
        (root / 'game').mkdir(exist_ok=True)
        return Project.model_validate({'project_id': 'r3', 'game_root': str(root / 'game'),
                                       'state_dir': str(root / 'state'), 'fnv': {}})

    def test_logs_write_back_only_the_cursors_it_read(self):         # BUG-208
        with tempfile.TemporaryDirectory() as d:
            game = fnv_game.Game(self.project(d))
            log = Path(d) / 'game' / 'nvse.log'
            log.write_text('one\n', encoding='utf-8')
            real = fnv_game.read_json

            def racing(path, default):
                out = real(path, default)
                if Path(path).name == 'log-cursors.json':       # another call updates a cursor after our snapshot
                    fnv_game.update_json(path, lambda s: s.update({'other-source': {'size': 9, 'mtime': 1}}), {}, indent=2)
                return out
            with mock.patch.object(fnv_game, 'read_json', racing):
                game.logs(['nvse'], since='last')
            after = json.loads((game.state / 'log-cursors.json').read_text(encoding='utf-8'))
        self.assertIn('other-source', after)

    def test_quit_without_qqq_does_not_wait_or_say_console(self):    # BUG-213
        with tempfile.TemporaryDirectory() as d:
            game = fnv_game.Game(self.project(d))
            waits = []
            game.process = lambda: (7, 'x')
            game.owns = lambda proc: True
            game.log_quit = lambda *a: None
            game.ping = lambda: {'error': 'down'}
            game._exited = lambda pid, s: waits.append(s) or True
            game._quit_result = lambda pid, steps, how: how
            with mock.patch.object(fnv_game, 'post_close', return_value=1):
                how = game.quit(timeout=20)
        self.assertEqual(how, 'window_close')
        self.assertEqual(waits, [10.0])


if __name__ == '__main__':
    unittest.main()
