"""Five bugs in older tools seen during the 2026-11-30 live checks of the 41 new actions. Fakes only; no game."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fnv_mcp import fnv_save_check  # noqa: E402
from fnv_mcp.fnv_agent import TEST_SAVE_PREFIX, AgentTools  # noqa: E402


class TestSaveDeleteTests(unittest.TestCase):
    """Bug 4: fnv_test_save delete left the save's baseline (state/fnv/save-baselines) and a .fos.bak behind."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.saves = root / 'Saves'
        self.state = root / 'state'
        self.saves.mkdir()
        game = SimpleNamespace(saves_dir=self.saves, guard_direct=lambda what: None)
        live = SimpleNamespace(game=game, project=SimpleNamespace(state_dir=self.state))
        self.agent = AgentTools(live, None, None, None)

    def tearDown(self):
        self.tmp.cleanup()

    def test_delete_removes_the_baseline_and_bak_files(self):
        full = TEST_SAVE_PREFIX + 'one'
        files = [self.saves / (full + ext) for ext in ('.fos', '.nvse', '.fos.bak', '.nvse.bak')]
        base = fnv_save_check.baseline_path(self.state, self.saves / (full + '.fos'))
        base.parent.mkdir(parents=True)
        for p in files + [base]:
            p.write_text('x')
        other = self.saves / (TEST_SAVE_PREFIX + 'two.fos')       # another test save stays
        other.write_text('x')
        out = self.agent.test_save('delete', 'one')
        self.assertTrue(out['changed'])
        self.assertEqual(sorted(out['removed']), sorted([p.name for p in files] + [base.name]))
        self.assertFalse([p for p in files + [base] if p.exists()])
        self.assertTrue(other.exists())

    def test_delete_of_a_missing_save_changes_nothing(self):
        self.assertEqual(self.agent.test_save('delete', 'none'), {'removed': [], 'changed': False})


if __name__ == '__main__':
    unittest.main()
