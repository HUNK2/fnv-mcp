"""RefreshShaders crashes retail FNV 1.4.0.525 (reproduced twice 2026-11-28): fnv_render action=shaders and
fnv_asset reload of a shader package refuse with UNSAFE_IN_RETAIL and send nothing to the game. Fakes only."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fnv_mcp.fnv_conv import ConvError, recovery_for  # noqa: E402
from fnv_mcp.fnv_create import AssetTools  # noqa: E402
from fnv_mcp.fnv_live import LiveError  # noqa: E402
from fnv_mcp.fnv_render import SHADERS_UNSAFE, RenderTools  # noqa: E402


class TouchNothing:
    """Any use of the live service is a failure: the refusal must come before the game is asked anything."""

    def __init__(self):
        self.calls = []
        self.project = SimpleNamespace(state_dir=tempfile.gettempdir(), game_root=tempfile.gettempdir())

    def __getattr__(self, name):
        def call(*a, **k):
            self.calls.append(name)
            if name == 'in_game':
                return None
            raise AssertionError('live.%s called' % name)
        return call


class RenderShadersRefused(unittest.TestCase):
    def test_shaders_refuses_without_sending_anything(self):
        live = TouchNothing()
        with self.assertRaises(ConvError) as cm:
            RenderTools(live).run('shaders')
        self.assertEqual(cm.exception.code, 'UNSAFE_IN_RETAIL')
        self.assertIn('RefreshShaders crashes retail', str(cm.exception))
        self.assertIn('restart', str(cm.exception))
        self.assertEqual(live.calls, [])

    def test_code_has_its_own_recovery_line(self):
        self.assertIn('Do not call this again', recovery_for('UNSAFE_IN_RETAIL'))


class AssetShaderReloadRefused(unittest.TestCase):
    def test_shader_package_reload_refuses_before_changing(self):
        for path in ('shaders/shaderpackage002.sdp', 'Data/Shaders/ShaderPackage019.sdp'):
            live = TouchNothing()
            with self.assertRaises(LiveError) as cm:
                AssetTools(live, sleep=lambda s: None).reload(path)
            self.assertEqual(cm.exception.code, 'UNSAFE_IN_RETAIL')
            self.assertEqual(str(cm.exception), SHADERS_UNSAFE)
            self.assertNotIn('changing', live.calls)
            self.assertNotIn('console', live.calls)


class DocsSayRefused(unittest.TestCase):
    def test_docs_and_examples_no_longer_promise_a_reload(self):
        from fnv_mcp.param_docs import PARAM_DOCS
        from fnv_mcp.tool_examples import ACTIONS
        self.assertIn('refused', PARAM_DOCS['fnv_render']['action'])
        self.assertIn('UNSAFE_IN_RETAIL', ACTIONS['fnv_render']['shaders'])


if __name__ == '__main__':
    unittest.main()
