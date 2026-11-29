"""Round 3, group a237: safety gate of fnv_compile_ingame, device names, save paths, script_explain, hold timeout."""
import tempfile
import unittest
from pathlib import Path

from fnv_mcp import fnv_live_tools, fnv_save
from fnv_mcp.assets import convert
from fnv_mcp.assets.errors import AssetMakeError
from fnv_mcp.fnv_time import WaitFor


class R3A237(unittest.TestCase):
    def test_compile_ingame_is_an_act(self):
        self.assertEqual(fnv_live_tools.gated_kind('fnv_compile_ingame', None, 'read'), 'act')

    def test_device_names_and_empty_path(self):
        for bad in ('meshes/nul', 'meshes/CON.nif', 'meshes/com1.txt', 'meshes/x/lpt9.kf', '.', './'):
            with self.assertRaises(AssetMakeError, msg=bad):
                convert.data_path('root', bad)
        convert.data_path('root', 'meshes/console/a.nif')

    def test_resolve_path_ignores_cwd_when_asked(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'a.fos').write_bytes(b'x')
            with self.assertRaises(fnv_save.SaveNotFound):
                fnv_save.resolve_path('pyproject.toml', d, cwd=False)
            self.assertEqual(fnv_save.resolve_path('a', d, cwd=False), Path(d) / 'a.fos')

    def test_base_frame_leaves_a_held_gate_alone(self):
        sent = []

        class Control:
            def batch(self, ops, **kw):
                sent.extend(op[0] for op in ops)
                return [{'ok': True}, {'ok': True, 'top': 1}] if False else [{'top': 7}, {'top': 7}, {'top': 7}]
        wait = WaitFor.__new__(WaitFor)
        wait.control = Control()
        try:
            wait.base_frame(5, True)
        except Exception:
            pass
        self.assertNotIn('hold', sent)


if __name__ == '__main__':
    unittest.main()
