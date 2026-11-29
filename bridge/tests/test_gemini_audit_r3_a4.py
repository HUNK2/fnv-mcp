"""Round-3 audit, group a4 (BUG-172 to BUG-187): debugger, script debugger and log, code tools, engine calls."""
import struct
import sys
import threading
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fnv_mcp import fnv_code, fnv_control, fnv_debugger, fnv_pred, fnv_scriptdbg  # noqa: E402
from fnv_mcp.fnv_conv import ConvError  # noqa: E402
from fnv_mcp.fnv_link import LinkError  # noqa: E402


def bare_debugger():
    d = fnv_debugger.Debugger.__new__(fnv_debugger.Debugger)
    d._writes = []
    d._write = lambda slot, data: d._writes.append((slot, data))
    return d


class DebuggerValueTests(unittest.TestCase):
    def test_172_a_double_hook_parameter_reads_both_words(self):
        d = bare_debugger()
        lo, hi = struct.unpack('<II', struct.pack('<d', 2.5))
        frame = {'args': [7, lo, hi], 'ready': False}
        local = {'kind': 'bprel', 'param': True, 'offset': 12, 'type': 'double', 'size': 8, 'name': 'x'}
        self.assertEqual(d._local_v(local, frame)['value'], 2.5)

    def test_172_a_double_parameter_past_the_saved_args_is_not_read(self):
        d = bare_debugger()
        frame = {'args': [7], 'ready': False, 'paramBase': None, 'how': 'hook'}
        local = {'kind': 'bprel', 'param': True, 'offset': 8, 'type': 'double', 'size': 8, 'name': 'x'}
        with self.assertRaises(ConvError):
            d._local_v(local, frame)

    def test_172_an_8_byte_register_local_has_no_value_and_no_crash(self):
        d = bare_debugger()
        frame = {'regs': {'eax': 5}, 'slots': {'eax': 1}}
        local = {'kind': 'register', 'reg': 17, 'type': 'double', 'size': 8, 'name': 'x', 'param': False}
        with unittest.mock.patch.dict(fnv_debugger.REGISTERS, {17: 'eax'}):
            self.assertIsNone(d._local_v(local, frame)['value'])

    def test_175_a_float_register_local_is_written_as_float_bits(self):
        d = bare_debugger()
        d._current = lambda: {}
        d._frame_of = lambda stop, index: {}
        d._eval_tokens = lambda tokens, frame: {'slot': 0x1000, 'reg': 'eax', 'type': 'float', 'size': 4,
                                                'address': None}
        d.set_('x', '1.5', 0)
        self.assertEqual(d._writes, [(0x1000, struct.pack('<f', 1.5))])

    def test_175_an_int_register_is_still_written_as_an_int(self):
        d = bare_debugger()
        d._current = lambda: {}
        d._frame_of = lambda stop, index: {}
        d._eval_tokens = lambda tokens, frame: {'slot': 0x1000, 'reg': 'eax', 'type': 'int', 'size': 4,
                                                'address': None}
        d.set_('x', '5', 0)
        self.assertEqual(d._writes, [(0x1000, struct.pack('<I', 5))])

    def test_176_a_zero_length_array_is_refused_not_a_division_error(self):
        d = bare_debugger()
        value = {'type': 'Foo[0]', 'address': 0x1000, 'size': 0, 'value': None}
        with self.assertRaises(ConvError):
            d._index(value, 1)

    def test_176_a_const_pointer_keeps_its_element_type(self):
        d = bare_debugger()
        seen = []
        d._v_at = lambda address, text, size: seen.append((address, text, size)) or {}
        d._index({'type': 'int * const', 'address': None, 'size': 4, 'value': 0x2000}, 2)
        self.assertEqual(seen, [(0x2008, 'int', 4)])

    def test_177_malformed_and_float_numbers_are_expression_errors(self):
        d = bare_debugger()
        frame = {'regs': {}, 'slots': {}, 'index': 0}
        d._engine = lambda: SimpleNamespace(symdb=None)
        for text in ('[1.5]:u32', '[', '[0x10', 'x[1.5]'):
            with self.assertRaises(ConvError, msg=text):
                d._eval_tokens(fnv_debugger._tokens(text), frame)

    def test_178_a_stop_without_a_thread_does_not_break_threads(self):
        d = bare_debugger()
        d._stops = lambda: [{'seq': 1, 'thread': None}]
        d.pid = 0
        d.frozen = set()

        class Proc:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def threads(self):
                return [4]

            def main_thread(self, ids):
                return 4

            def thread_context(self, tid):
                return {}
        with unittest.mock.patch.object(fnv_debugger.fnv_procmem, 'GameProcess', lambda pid: Proc()):
            out = d.threads()
        self.assertIn('1 threads', str(out))


class ScriptLogTests(unittest.TestCase):
    def make(self, recs):
        log = fnv_scriptdbg.ScriptLog.__new__(fnv_scriptdbg.ScriptLog)
        log._ring = lambda since, limit: (len(recs), recs, 0)
        log._command_names = lambda: {0x1C: 'moveto', 0x2C: 'getpos'}
        log.live = SimpleNamespace(resolve=lambda ref: {'ptr': 0x500})
        return log

    @staticmethod
    def rec(seq, opcode, ref=0x500, script=0x900):
        r = [0] * 24
        r[0], r[12], r[13], r[14], r[22] = seq, script, opcode, ref, seq
        return r

    def test_173_the_opcode_is_masked_to_16_bits(self):
        rows = self.make([])._rows([self.rec(1, 0xABCD001C)], None, None, {0x1C: 'moveto'})
        self.assertEqual(rows[0]['opcode'], 0x1C)
        self.assertEqual(rows[0]['command'], 'moveto')

    def test_174_since_words_are_not_arithmetic(self):
        self.assertEqual(fnv_scriptdbg._ring_since('start'), 0)
        self.assertEqual(fnv_scriptdbg._ring_since('last'), 0)
        self.assertEqual(fnv_scriptdbg._ring_since(7), 7)
        self.assertEqual(fnv_scriptdbg._ring_since(None), 0)

    def test_174_errors_since_zero_means_start(self):
        asked = []
        log = fnv_scriptdbg.ScriptLog.__new__(fnv_scriptdbg.ScriptLog)
        log.live = SimpleNamespace(script_errors=lambda since: asked.append(since) or {})
        log.errors(0)
        log.errors('last')
        self.assertEqual(asked, ['start', 'last'])

    def test_179_history_filters_before_it_cuts_to_limit(self):
        recs = [self.rec(1, 0x1C)] + [self.rec(i, 0x2C) for i in range(2, 30)]
        out = self.make(recs).history('r', 0, 5)
        self.assertEqual([r['seq'] for r in out['rows']], [1])

    def test_179_commands_filter_by_opcode_before_limit(self):
        recs = [self.rec(1, 0x1C)] + [self.rec(i, 0x2C) for i in range(2, 30)]
        out = self.make(recs).commands('read', None, None, 0x1C, 0, 5)
        self.assertEqual([r['seq'] for r in out['rows']], [1])


class ScriptDebuggerTests(unittest.TestCase):
    def test_180_a_break_that_fails_to_arm_is_not_left_behind(self):
        dbg = fnv_scriptdbg.ScriptDebugger.__new__(fnv_scriptdbg.ScriptDebugger)
        dbg.lock = threading.RLock()
        dbg.breaks, dbg.next_number = {}, 1
        dbg._script = lambda s: (0x10, 'S')
        dbg._statement_of = lambda fid, line: (line, None)
        calls = []

        def arm():
            calls.append(1)
            if len(calls) == 1:
                raise LinkError('GONE', 'companion gone')
            raise ConvError('X', 'second failure')
        dbg._arm = arm
        with self.assertRaises(LinkError):
            dbg.break_('set', 'S', 3, None, None, None)
        self.assertEqual(dbg.breaks, {})

    def test_181_variable_types_are_kept_per_script(self):
        dbg = fnv_scriptdbg.ScriptDebugger.__new__(fnv_scriptdbg.ScriptDebugger)
        dbg._types = {}
        info = bytearray(0x40)
        node = struct.pack('<II', 0x2000, 0)
        memory = {0x1000 + fnv_scriptdbg.SCRIPT_VARS: node, 0x2000: bytes(info)}
        dbg.live = SimpleNamespace(reads=lambda items: [memory.get(at) for at, n in items])
        dbg._names(0x1000)
        self.assertTrue(dbg._types and all(isinstance(k, tuple) and k[0] == 0x1000 for k in dbg._types))

    def test_182_and_or_short_circuit(self):
        tree = fnv_scriptdbg.compile_var_when('x == 0 or y / x > 1')
        self.assertTrue(fnv_scriptdbg.eval_var_when(tree, {'x': 0, 'y': 5}))
        tree = fnv_scriptdbg.compile_var_when('x != 0 and y / x > 1')
        self.assertFalse(fnv_scriptdbg.eval_var_when(tree, {'x': 0, 'y': 5}))


class SwapsTools(fnv_code.CodeTools):
    swaps = None          # a plain attribute instead of the pid-checked property


class CodeToolsTests(unittest.TestCase):
    def make(self, result, eax, old):
        tools = SwapsTools.__new__(SwapsTools)
        tools.swaps = {}
        tools.placed = {0x401000: 0x5000}
        rec = [0] * 24
        rec[1], rec[3], rec[8] = 2, 0, old

        class Deep:
            def hooks(self):
                return [{'label': 'code.shadow', 'id': 1}]

            def records(self, h, since, limit=0):
                return 1, [rec], 0

        class Link:
            def one(self, *a, **k):
                return {'ok': True}
        tools.live = SimpleNamespace(
            deep=Deep(), link=Link(), _signature=lambda a: (a, {'name': 'f'}, '', None),
            engine_call=lambda *a, **k: {'result': result, 'eax': eax})
        return tools

    def shadow(self, tools, returns):
        with unittest.mock.patch.object(fnv_code, 'time', SimpleNamespace(sleep=lambda s: None)), \
                unittest.mock.patch('fnv_mcp.fnv_flow.hook_at', lambda *a, **k: {'id': 1}):
            return tools._shadow('f', 0x401000, {}, returns, 0, nargs=0)

    def test_183_a_pointer_result_is_compared_without_int_of_hex_text(self):
        out = self.shadow(self.make('0x00001234', '1234', 0x1234), 'ptr')
        self.assertEqual(out['data']['agree'] if 'data' in out else out['agree'], 1)

    def test_183_a_bool_result_compares_one_byte(self):
        out = self.shadow(self.make(True, '101', 0x1), 'bool')
        self.assertEqual(out['data']['agree'] if 'data' in out else out['agree'], 1)

    def test_184_a_partly_unswapped_entry_has_no_old_bytes(self):
        tools = SwapsTools.__new__(SwapsTools)
        tools.swaps = {0x401000: {'old': None, 'blob': 1, 'size': 3, 'function': 'f'}}
        tools.live = SimpleNamespace(reads=lambda items: [bytes(24)], link=SimpleNamespace(
            one=lambda *a, **k: {'ok': False, 'error': 'stop here'}))
        with self.assertRaises(ConvError) as ctx:
            tools._trampoline(0x401000)
        self.assertEqual(ctx.exception.code, 'ALLOC_FAILED')


class PredicateLimitTests(unittest.TestCase):
    def test_187_too_many_offsets_is_a_conv_error(self):
        text = '[0x1000' + ''.join('->0x4' for _ in range(300)) + ']:u32'
        try:
            fnv_pred.compile_predicate(text)
        except ConvError:
            pass
        except Exception as e:  # noqa: BLE001
            self.fail('expected a ConvError, got %r' % e)

    def test_187_a_program_over_1024_bytes_is_refused(self):
        term = '[0x1000->0x4->0x8->0x10->0x14->0x18->0x1C->0x20->0x24->0x28->0x2C->0x30->0x34->0x38->0x3C]:u32 == 1'
        text = ' or '.join([term] * 12)
        try:
            out = fnv_pred.compile_predicate(text)
        except ConvError as e:
            self.assertIn(e.code, ('PREDICATE_TOO_LONG', 'BAD_PREDICATE'))
        else:
            self.assertLessEqual(out['bytes'], fnv_pred.MAX_BYTES)


class EngineCallTests(unittest.TestCase):
    def test_185_fastcall_floats_stay_on_the_stack(self):
        sent = []

        class Link:
            def one(self, *op, **k):
                sent.append(op)
                return {'ok': True, 'eax': '0', 'st0': 0.0}
        tools = fnv_control.ControlTools.__new__(fnv_control.ControlTools)
        tools.live = SimpleNamespace(link=Link(), resolve=lambda r: {'ptr': 0x77})
        tools._call(0x401000, {'name': 'f'}, {'convention': 'fastcall'}, None,
                    [{'type': 'float', 'value': 1.0}, {'type': 'int', 'value': 5}, {'type': 'int', 'value': 6},
                     {'type': 'int', 'value': 7}], 'int')
        op = sent[-1]
        self.assertEqual(op[3:5], ('5', '6'))      # ecx, edx
        self.assertEqual(len(op), 5 + 2)                         # the float and the last int on the stack


if __name__ == '__main__':
    unittest.main()
