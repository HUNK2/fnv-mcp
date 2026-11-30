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


class ScriptsCompileLayoutTests(unittest.TestCase):
    """Bug 5: fnv_scripts_compile refused to cache a script whose variables were reordered ("Existing semantic
    variable indices changed") with no Next line, and the top-level next was null; the only way on was to move the
    cache file aside by hand."""

    def setUp(self):
        from unittest import mock
        from fnv_mcp.fnv_data import DataTools
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.source = root / 'TestScript.txt'
        spec = {'plugin': 'Test.esp', 'masters': ['FalloutNV.esm'], 'project_id': 'p1',
                'records': {'TestScript': {'type': 'SCPT', 'script_type': 'quest', 'source': 'TestScript.txt'}}}
        authoring = SimpleNamespace(spec_path=root / 'spec.json', load_spec=lambda: spec,
                                    receipt=lambda: {'formIds': {'TestScript': '01000800'}},
                                    compile_context=lambda s: 'ctx')
        patcher = mock.patch('fnv_mcp.authoring.Authoring', lambda project: authoring)
        patcher.start()
        self.addCleanup(patcher.stop)
        game = SimpleNamespace(loaded_plugins=lambda: [{'name': 'FalloutNV.esm', 'index': '00'},
                                                       {'name': 'Test.esp', 'index': '05'}])
        live = SimpleNamespace(in_game=lambda: None, game=game, link=SimpleNamespace(hello={'pid': 1}))
        self.data = DataTools(SimpleNamespace(state_dir=root / 'state'), live)
        self.data._compile_result_scripts = lambda *a, **k: {}

    def tearDown(self):
        self.tmp.cleanup()

    def compile(self, names, **kw):
        self.source.write_text('scn TestScript\n' + ''.join('float %s\n' % n for n in names) +
                               'begin GameMode\nend\n')
        variables = [{'index': i + 1, 'name': n, 'type': 'float'} for i, n in enumerate(names)]
        self.data.compile_ingame = lambda text, include_bytecode=True: {
            'compiled': True, 'bytecode': (b'\x1d\0\0\0\x1d\0\0\0' + b'\x11\0\0\0').hex(),
            'variables': variables, 'references': []}
        return self.data.compile_spec_scripts(**kw)

    def test_a_reordered_script_says_why_and_what_next(self):
        first = self.compile(['a', 'b'])
        self.assertTrue(first['scripts']['TestScript']['cached'])
        held = self.compile(['b', 'a'])
        row = held['scripts']['TestScript']
        self.assertFalse(row['cached'])
        self.assertEqual(row['layout'], {'cached': ['a', 'b'], 'now': ['b', 'a']})
        self.assertIn('accept_layout_change=true', row['next'])
        self.assertIn('TestScript', held['next'])
        from fnv_mcp.esp import scripts as esp_scripts
        cache = esp_scripts.load_cache(self.data.project.state_dir, 'p1')
        self.assertEqual(esp_scripts.LayoutChanged.order(None, esp_scripts.semantic_layout(
            cache['TestScript']['compiled'])), ['a', 'b'])        # the last good entry is kept

    def test_accept_layout_change_caches_the_new_order(self):
        self.compile(['a', 'b'])
        out = self.compile(['b', 'a'], accept_layout_change=True)
        self.assertTrue(out['scripts']['TestScript']['cached'])
        self.assertIn('fnv_spec build', out['next'])
        from fnv_mcp.esp import scripts as esp_scripts
        cache = esp_scripts.load_cache(self.data.project.state_dir, 'p1')
        self.assertEqual(esp_scripts.LayoutChanged.order(None, esp_scripts.semantic_layout(
            cache['TestScript']['compiled'])), ['b', 'a'])

    def test_another_verification_failure_is_still_refused(self):
        self.compile(['a', 'b'])
        self.source.write_text('scn TestScript\nfloat a\nbegin GameMode\nend\n')
        out = self.data.compile_spec_scripts(accept_layout_change=True)   # game says a, b; source declares a only
        self.assertFalse(out['scripts']['TestScript']['cached'])
        self.assertIn('builder verification failed', out['scripts']['TestScript']['reason'])


class LockDecodeTests(unittest.TestCase):
    """Bug 3: fnv_extra_data read the lock level as u32 and gave 301773312 for the saloon door 0010901D, whose
    GetLockLevel is 0. LockExtraData's level is a byte at +0; bytes 1 to 3 are padding the engine never clears."""

    def test_the_level_is_the_first_byte(self):
        from fnv_mcp.fnv_live import decode_lock
        raw = bytes.fromhex('00b2fc11') + bytes.fromhex('00000000') + bytes([1, 0x55, 0x66, 0x77])
        self.assertEqual(decode_lock(raw), {'level': 0, 'keyPtr': 0, 'flags': 1, 'locked': True, 'leveled': False})

    def test_level_key_and_leveled_flag(self):
        from fnv_mcp.fnv_live import decode_lock
        raw = bytes([50, 0xAA, 0xBB, 0xCC]) + (0x12345678).to_bytes(4, 'little') + bytes([5, 0, 0, 0])
        self.assertEqual(decode_lock(raw), {'level': 50, 'keyPtr': 0x12345678, 'flags': 5, 'locked': True,
                                            'leveled': True})


class RunScriptOnceTests(unittest.TestCase):
    """Bug 1: fnv_run_script ran a script a second time (EditorIDs replaced by form ids) whenever the first run
    came back ok=false. The companion's eval says ok=false also when the script ran and then logged a script error
    (op_eval: called && no new script errors), so every effect happened twice (live 2026-11-30: two placed
    stimpaks). Only a compile failure, where nothing ran, is retried."""

    def run_with(self, first):
        from fakes import FakeLive
        with FakeLive() as fake:
            sent = []

            def send(text, ref=0, timeout=None):
                sent.append(text)
                return first if len(sent) == 1 else {'ok': True, 'called': True, 'result': {'type': 'none'}}
            fake.live.link.eval = fake.live.link.run = send
            fake.live.substitute_editor_ids = lambda text: (text.replace('Stimpak', '00015169'),
                                                            {'Stimpak': '00015169'})
            out = fake.live.run_script('player.PlaceAtMe Stimpak 1')
        return sent, out

    def test_a_script_that_ran_with_a_script_error_is_not_run_again(self):
        sent, out = self.run_with({'ok': False, 'called': True, 'scriptErrors': 1, 'result': {'type': 'none'}})
        self.assertEqual(sent, ['player.PlaceAtMe Stimpak 1'])
        self.assertFalse(out['ok'])
        self.assertIsNone(out['substitutedEditorIds'])

    def test_a_compile_failure_is_retried_with_form_ids(self):
        sent, out = self.run_with({'ok': False, 'error': 'compile_failed', 'output': ''})
        self.assertEqual(sent, ['player.PlaceAtMe Stimpak 1', 'player.PlaceAtMe 00015169 1'])
        self.assertTrue(out['ok'])
        self.assertEqual(out['substitutedEditorIds'], {'Stimpak': '00015169'})


class ActorAiLifeStateTests(unittest.TestCase):
    """Bug 2: fnv_actor_ai said dead for a living, resurrected Doc (live check 6). Not reproduced on 2026-11-30:
    dead (GetDead = Actor::IsDead(true) 0x008844F0, life state 1 or 2) followed kill and resurrect exactly, with
    Actor+0x108 at 0, 2 and 0. state now also gives the raw life state, so dying (1) is told apart from dead (2)."""

    def state(self, life, dead):
        from fnv_mcp.fnv_facts import FACTS
        from fnv_mcp.fnv_live import LiveService
        ptr = 0x4E035780
        values = [None] * 20
        values[7] = dead
        memory = {ptr + FACTS['MobileObject.baseProcess']['offset']: 0,
                  ptr + FACTS['Actor.lifeState']['offset']: life}
        fake = SimpleNamespace(in_game=lambda: None,
                               resolve=lambda ref: {'formId': '00104C0F', 'ptr': ptr, 'expr': '00104C0F'},
                               values=lambda exprs, ref=0: values,
                               u32s=lambda addresses: [memory.get(a) for a in addresses])
        return LiveService.actor_ai(fake, '00104C0F')['state']

    def test_life_state_names(self):
        self.assertEqual((self.state(0, 0)['dead'], self.state(0, 0)['lifeState']), (False, 'alive'))
        self.assertEqual((self.state(1, 1)['dead'], self.state(1, 1)['lifeState']), (True, 'dying'))
        self.assertEqual(self.state(2, 1)['lifeState'], 'dead')
        self.assertEqual(self.state(4, 0)['lifeState'], 'reanimate')
        self.assertEqual(self.state(99, 0)['lifeState'], 99)


if __name__ == '__main__':
    unittest.main()
