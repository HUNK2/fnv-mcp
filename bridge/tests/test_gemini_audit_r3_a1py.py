"""Round-3 audit, group a1py: fnv_code loader/placing and fnv_native module keys and log paging."""
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fnv_mcp import fnv_native  # noqa: E402
from fnv_mcp.fnv_code import REL32, CodeTools, _rel32  # noqa: E402
from fnv_mcp.fnv_conv import ConvError  # noqa: E402


class FakeLink:
    def __init__(self, patch_ok=True):
        self.calls, self.patch_ok = [], patch_ok

    def one(self, *args, **kw):
        self.calls.append(args)
        if args[:2] == ('code', 'alloc'):
            return {'ok': True, 'address': '0x20000000'}
        if args[:2] == ('code', 'patch'):
            return {'ok': self.patch_ok, 'old': '00', 'error': 'x'}
        return {'ok': True}


class Tests(unittest.TestCase):
    def test_loader_without_relocations_loops_zero_times(self):
        text = CodeTools._loader_source(0x00401000, b'\x55', {'code': '90c3', 'relocs': []})
        self.assertIn('#define NRELOCS 0', text)
        self.assertIn('i < NRELOCS', text)
        self.assertNotIn('sizeof(relocs) / sizeof(relocs[0])', text)
        text = CodeTools._loader_source(0x00401000, b'\x55', {'code': '90e8000000009090', 'relocs': [
            {'offset': 2, 'kind': REL32, 'absolute': 0x401100}]})
        self.assertIn('#define NRELOCS 1', text)

    def test_rel32_wraps(self):
        self.assertEqual(struct.unpack('<i', _rel32(0x90000000 - 0x401005))[0], 0x90000000 - 0x401005 - 2 ** 32)
        self.assertEqual(struct.unpack('<i', _rel32(-5))[0], -5)

    def _tools(self, link):
        t = CodeTools(SimpleNamespace(link=link))
        return t

    def test_large_blob_is_written_in_chunks_and_a_failure_frees_the_block(self):
        link = FakeLink()
        t = self._tools(link)
        size = 10000
        code = {'size': size, 'code': ('90' * size), 'relocs': []}
        self.assertEqual(t._place(0x401000, code), 0x20000000)
        patches = [c for c in link.calls if c[:2] == ('code', 'patch')]
        self.assertGreater(len(patches), 1)
        self.assertTrue(all(len(c[3]) // 2 <= 4096 for c in patches))
        bad = FakeLink(patch_ok=False)
        with self.assertRaises(ConvError):
            self._tools(bad)._place(0x401000, code)
        self.assertIn(('code', 'free', '20000000'), bad.calls)

    def test_new_game_process_clears_placed_blocks_and_trampolines(self):
        class T(CodeTools):
            work = Path('nonexistent-dir-r3')

            def _game_id(self):
                return 'new'
        t = T(SimpleNamespace())
        t.placed = {1: 2}
        t.__dict__['_trampolines'] = {1: 2}
        t._swaps_game = 'old'
        t.swaps
        self.assertEqual(t.placed, {})
        self.assertEqual(t._trampolines, {})

    def test_failed_swap_frees_the_placed_block(self):
        link = FakeLink()
        class T(CodeTools):
            work = Path('nonexistent-dir-r3')
        t = T(SimpleNamespace(link=link))
        t.live.ready = lambda: None
        t.live.changing = lambda *_: None
        t._target = lambda f: (0x401000, None, {'size': 40})
        t._linked = lambda a: {'size': 4, 'code': '90909090', 'relocs': []}
        t._meta = lambda a: {}
        t._swaps_game = False
        t._game_id = lambda: None
        calls = link.calls

        def one(*args, **kw):
            calls.append(args)
            if args[:2] == ('code', 'alloc'):
                return {'ok': True, 'address': '0x20000000'}
            return {'ok': args[:2] != ('code', 'patch') or args[2] != '401000'}
        link.one = one
        with self.assertRaises(ConvError):
            t.swap('f')
        self.assertIn(('code', 'free', '20000000'), calls)

    def test_module_key_without_dash(self):
        self.assertEqual(fnv_native._mod_key('foo.dll'), 'foo')
        self.assertEqual(fnv_native._mod_key('foo'), 'foo')
        self.assertEqual(fnv_native._mod_key('foo-abc123.dll'), 'foo')
        self.assertEqual(fnv_native._mod_key('foo-abc123'), 'foo')

    def test_log_page_size_is_sent_in_hex(self):
        calls = []

        class Link:
            def one(self, *a, **k):
                calls.append(a)
                return {'lines': [], 'last': 0}
        n = fnv_native.NativeTools(SimpleNamespace(link=Link())) if hasattr(fnv_native, 'NativeTools') else None
        if n is None:
            self.skipTest('no NativeTools class')
        n._log_since(0, 200)
        self.assertEqual(calls[0][-1], 'c8')


if __name__ == '__main__':
    unittest.main()
