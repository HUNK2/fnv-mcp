"""TOOL-BUILD-PLAN task 4: fnv_script_instances why, fnv_test_save gate, fnv_cell_grid reset and stream, fnv_form
pending, fnv_form_live_diff plugin= and fnv_save_inspect check. Fakes only (a memory map standing in for the
companion's reads); no game."""
import json
import struct
import sys
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fnv_mcp import fnv_save_check  # noqa: E402
from fnv_mcp.fnv_live import LiveError  # noqa: E402
from fnv_mcp.fnv_live import UNDO_OPS  # noqa: E402
from fnv_mcp.fnv_live_tools import gated_kind  # noqa: E402
from fnv_mcp.fnv_saves_cells import (PLUGIN_DIFF_MAX, SavesCellsTools, reset_rule, saving_allowed,  # noqa: E402
                                     zone_should_reset)

from test_fnv_save_and_engine_ai import make_save  # noqa: E402


class Mem:
    def __init__(self):
        self.blocks = {}

    def block(self, base, size=0x200):
        self.blocks.setdefault(base, bytearray(size))
        return self

    def put(self, address, data):
        for base, buf in self.blocks.items():
            if base <= address and address + len(data) <= base + len(buf):
                buf[address - base:address - base + len(data)] = data
                return
        raise AssertionError('no block for 0x%X' % address)

    def u32(self, address, value):
        self.put(address, struct.pack('<I', value))

    def read(self, address, n):
        for base, buf in self.blocks.items():
            if address and base <= address and address + n <= base + len(buf):
                return bytes(buf[address - base:address - base + n])
        return None


class Journal:
    def __init__(self):
        self.entries = []

    def add(self, entry):
        self.entries.append(dict(entry))
        return {'id': 'j%d' % len(self.entries), **entry}

    def _at(self, entry_id):
        return self.entries[int(entry_id[1:]) - 1]

    def confirm(self, entry_id, after=None):
        self._at(entry_id)['state'] = 'done'

    def mark_undone(self, ids, landed=()):
        for i in ids:
            self._at(i)['state'] = 'undone'


class FakeLink:
    def __init__(self, mem):
        self.mem, self.writes = mem, []

    def write(self, address, data):
        before = self.mem.read(address, len(data))
        self.mem.put(address, data)
        self.writes.append((address, bytes(data)))
        return before


class FakeLive:
    def __init__(self):
        self.mem = Mem()
        self.lists, self.forms, self.refs, self.vals = {}, {}, {}, {}
        self.console_lines, self.journal, self.changes = [], Journal(), []
        self.link = FakeLink(self.mem)

    def in_game(self):
        return {'loaded': True}

    def reads(self, spans):
        return [self.mem.read(a, n) for a, n in spans]

    def u32s(self, addresses):
        return [struct.unpack('<I', r)[0] if r else None for r in self.reads([(a, 4) for a in addresses])]

    def walk_list(self, head, limit=500):
        return list(self.lists.get(head, []))[:limit]

    def form_ids(self, pointers):
        out = []
        for p in pointers:
            f = self.forms.get(p)
            out.append({'formId': f[0], 'formType': f[1], 'ptr': '0x%08X' % p, 'flags': f[2] if len(f) > 2 else 0}
                       if f else None)
        return out

    def resolve(self, ref):
        if ref not in self.refs:
            raise LiveError('REF_NOT_FOUND', 'no %s' % ref)
        p = self.refs[ref]
        return {'ptr': p, 'formId': self.forms[p][0]}

    def values(self, expressions, ref=0):
        return [self.vals.get(e) for e in expressions]

    def console(self, line, ref=0):
        self.console_lines.append(line)
        return {'accepted': True, 'output': []}

    def changing(self, reason):
        self.changes.append(reason)


class FakeAgent:
    DATA_HANDLER = 0x011C3F2C
    TES = 0x011DEA10

    def __init__(self, live, cells=()):
        self.live = live
        self.cells = list(cells)

    def loaded_cells(self):
        return self.cells


def world():
    """Globals every case needs: process-scripts flag, data handler, TES, player."""
    live = FakeLive()
    m = live.mem
    m.block(0x0118C680, 0x10).put(0x0118C685, b'\x01')
    m.block(0x011C3F20, 0x20).u32(0x011C3F2C, 0x1000)
    m.block(0x011DEA00, 0x100).u32(0x011DEA10, 0xB000)
    m.u32(0x011DEA3C, 0xA000)
    m.block(0x1000, 0x200).block(0xA000, 0x800).block(0xB000, 0x100)
    return live


def quest(live, ptr=0x2000, enabled=True, script=0x3000, size=100, quest_flag=1, delay=0.0):
    live.mem.block(ptr, 0x100).block(script, 0x60)
    live.mem.put(ptr + 0x3C, bytes([1 if enabled else 0]))
    live.mem.u32(ptr + 0x1C, script)
    live.mem.u32(script + 0x20, size)
    live.mem.put(script + 0x28, bytes([quest_flag]))
    live.mem.put(script + 0x38, struct.pack('<f', delay))
    live.forms[ptr] = ('01000ABC', 0x47)
    live.forms[script] = ('01000ABD', 0x11)
    live.lists[0x1000 + 0x118] = [ptr]
    live.refs['MyQuest'] = ptr


def ref(live, ptr=0x4000, cell=0x6000, script=0x3000, flags=0, has3d=True, state=6):
    m = live.mem
    m.block(ptr, 0x100).block(0x5000, 0x40).block(cell, 0x100).block(0x7000, 0x40).block(0x9000, 0x20)
    m.block(script, 0x60)
    m.u32(script + 0x20, 50)
    m.u32(ptr + 0x08, flags)
    m.u32(ptr + 0x20, 0x5000)
    m.u32(ptr + 0x40, cell)
    m.u32(ptr + 0x64, 0x7000)
    m.u32(0x7014, 0x8000 if has3d else 0)
    m.u32(ptr + 0x44 + 4, 0x9000)
    m.put(0x9004, b'\x0D')
    m.u32(0x900C, script)
    m.put(cell + 0x26, bytes([state]))
    m.u32(cell + 0xC4, 0xC400)
    m.block(0xC400, 0x60)
    live.lists[0xC400 + 0x4C] = [ptr]
    live.forms[ptr] = ('01000DEF', 0x3A, flags)
    live.forms[0x5000] = ('00001234', 0x20)
    live.forms[cell] = ('0000AAAA', 0x39)
    live.forms[script] = ('01000ABD', 0x11)
    live.refs['MyRef'] = ptr


class ScriptWhyTests(unittest.TestCase):
    def test_scripts_off_is_the_first_gate(self):
        live = world()
        quest(live)
        live.mem.put(0x0118C685, b'\x00')
        out = SavesCellsTools(FakeAgent(live)).script_why('MyQuest')
        self.assertIn('scripts are on', out['firstFailing'])
        self.assertTrue(out['verdict'].startswith('01000ABC does not run'))

    def test_a_quest_that_is_not_running(self):
        live = world()
        quest(live, enabled=False)
        out = SavesCellsTools(FakeAgent(live)).script_why('MyQuest')
        self.assertIn('running', out['firstFailing'])
        self.assertEqual(out['target']['kind'], 'quest')

    def test_an_empty_quest_script(self):
        live = world()
        quest(live, size=4)
        out = SavesCellsTools(FakeAgent(live)).script_why('MyQuest')
        self.assertIn('compiled code', out['firstFailing'])

    def test_a_running_quest_with_a_delay_passes(self):
        live = world()
        quest(live, delay=2.5)
        out = SavesCellsTools(FakeAgent(live)).script_why('MyQuest')
        self.assertIsNone(out['firstFailing'])
        delay = next(g for g in out['gates'] if 'delay' in g['gate'])
        self.assertEqual(delay['value'], 2.5)
        self.assertIn('waits', delay['note'])

    def test_a_ref_in_a_cell_that_is_not_attached(self):
        live = world()
        ref(live)
        out = SavesCellsTools(FakeAgent(live, cells=[])).script_why('MyRef')
        self.assertIn('attached cell', out['firstFailing'])

    def test_a_deleted_ref(self):
        live = world()
        ref(live, flags=0x20)
        out = SavesCellsTools(FakeAgent(live, cells=[0x6000])).script_why('MyRef')
        self.assertIn('not deleted', out['firstFailing'])

    def test_a_ref_in_an_attached_cell_passes(self):
        live = world()
        ref(live)
        out = SavesCellsTools(FakeAgent(live, cells=[0x6000])).script_why('MyRef')
        self.assertIsNone(out['firstFailing'])
        self.assertEqual(out['target']['cell'], '0000AAAA')

    def test_a_ref_with_no_3d_that_is_not_disabled(self):
        live = world()
        ref(live, has3d=False)
        out = SavesCellsTools(FakeAgent(live, cells=[0x6000])).script_why('MyRef')
        self.assertIn('3D', out['firstFailing'])

    def test_a_script_nobody_carries(self):
        live = world()
        quest(live)
        live.mem.block(0x3100, 0x60)
        live.forms[0x3100] = ('01000AAA', 0x11)
        live.refs['Lonely'] = 0x3100
        out = SavesCellsTools(FakeAgent(live)).script_why('Lonely')
        self.assertIn('no quest and no reference', out['verdict'])
        self.assertEqual(out['target']['carriers'], 0)

    def test_a_script_is_traced_to_its_quest(self):
        live = world()
        quest(live, enabled=False)
        live.refs['TheScript'] = 0x3000
        out = SavesCellsTools(FakeAgent(live)).script_why('TheScript')
        self.assertEqual(out['target']['carriers'], 1)
        self.assertIn('running', out['firstFailing'])


class SaveGateTests(unittest.TestCase):
    def test_the_rule(self):
        ok = [0] * 10
        self.assertTrue(saving_allowed(0, b'\0\0\0\0', 0, 1, ok)[0])
        allowed, rows = saving_allowed(2, b'\0\0\0\0', 0, 1, ok)
        self.assertFalse(allowed)
        self.assertEqual(rows[0]['value']['name'], 'dead')
        self.assertFalse(saving_allowed(0, b'\0\1\0\0', 0, 1, ok)[0])
        dialog = [1009] + [0] * 9
        allowed, rows = saving_allowed(0, b'\0\0\0\0', 0, 1, dialog)
        self.assertFalse(allowed)
        self.assertEqual(rows[3]['value'], 1009)
        allowed, rows = saving_allowed(0, b'\0\0\0\0', 1, 1, [1013] + [0] * 9)  # the pause menu lets it through
        self.assertTrue(allowed)
        self.assertEqual(rows[3]['value'], 1013)                            # live 2026-11-30: StartMenu on top
        self.assertTrue(rows[3]['note'].startswith('skipped'))
        self.assertIsNone(saving_allowed(0, b'\0\0\0\0', 0, 1, ok)[1][3]['note'])
        self.assertTrue(saving_allowed(0, b'\0\0\0\0', 0, 0, dialog)[0])       # no interface key: menus read 0
        self.assertTrue(saving_allowed(0, b'\0\0\0\0', 0, 1, [3] + [0] * 9)[0])
        self.assertIsNone(saving_allowed(None, b'\0\0\0\0', 0, 1, ok)[0])

    def test_gate_reads_the_game(self):
        live = world()
        m = live.mem
        m.u32(0xA000 + 0x108, 0)
        m.block(0x011D8A80, 0x10).u32(0x011D8A80, 0xC000)
        m.block(0x011DAAC0, 0x10)
        m.block(0xC000, 0x200).put(0xC000, b'\x01')
        m.put(0xC000 + 0x114, struct.pack('<10I', 1009, *([0] * 9)))
        out = SavesCellsTools(FakeAgent(live)).save_gate()
        self.assertFalse(out['allowed'])
        self.assertIn('top menu', out['firstFailing'])
        self.assertTrue(out['verdict'].startswith('The game refuses'))


class CellResetTests(unittest.TestCase):
    def test_rule(self):
        self.assertFalse(reset_rule(0, 500, 72, None)['resets'])
        self.assertTrue(reset_rule(0xFFFFFFFF, 500, 72, None)['resets'])
        self.assertTrue(reset_rule(100, 240, 72, None)['resets'])
        self.assertFalse(reset_rule(200, 240, 72, None)['resets'])
        never = {'isDefault': False, 'level': 5, 'neverResets': True, 'detach': 10, 'resetStamp': 0}
        self.assertFalse(reset_rule(100, 400, 72, never)['resets'])
        zone = {'isDefault': False, 'level': 5, 'neverResets': False, 'detach': 100, 'resetStamp': 300}
        self.assertTrue(reset_rule(150, 400, 72, zone)['resets'])
        self.assertFalse(reset_rule(350, 400, 72, zone)['resets'])
        self.assertTrue(zone_should_reset({'isDefault': True}, 0, 72)['resets'])
        self.assertFalse(zone_should_reset({'level': 3, 'detach': 0}, 100, 72)['resets'])
        self.assertIsNone(reset_rule(None, 1, 1, None)['resets'])

    def cell(self):
        live = world()
        m = live.mem
        m.block(0x6000, 0x100).block(0x9100, 0x20).block(0x011CA160, 0x10)
        m.u32(0x6000 + 0x28 + 4, 0x9100)
        m.put(0x9104, b'\x0B')
        m.u32(0x910C, 100)
        m.u32(0x011CA164, 72)
        live.forms[0x6000] = ('0000AAAA', 0x39)
        live.refs['MyCell'] = live.refs['0000AAAA'] = 0x6000
        live.vals['GameDaysPassed'] = 10.0
        return live

    def test_read(self):
        live = self.cell()
        out = SavesCellsTools(FakeAgent(live)).cell_reset('MyCell')
        self.assertTrue(out['rule']['resets'])
        self.assertEqual(out['hoursSinceDetach'], 140)
        self.assertIsNone(out['encounterZone'])
        self.assertEqual(live.console_lines, [])

    def test_force_is_journaled_with_an_undo(self):
        self.forced()

    def forced(self):
        live = self.cell()

        def console(line, ref=0):
            live.console_lines.append(line)
            live.mem.u32(0x910C, 0xFFFFFFFF)
            return {'accepted': True, 'output': []}
        live.console = console
        out = SavesCellsTools(FakeAgent(live)).cell_reset('MyCell', force=True)
        self.assertEqual(live.console_lines, ['ResetInterior 0000AAAA'])
        self.assertEqual(out['detachTimeAfter'], 0xFFFFFFFF)
        entry = live.journal.entries[0]
        self.assertEqual(entry['state'], 'done')
        self.assertEqual(entry['undo'], {'op': 'cell_detach', 'cell': '0000AAAA', 'cellPtr': '0x00006000', 'old': 100})
        return live, entry

    def test_undo_writes_back_into_the_same_cell(self):
        live, entry = self.forced()
        out = UNDO_OPS['cell_detach'](live, entry, entry['undo'])
        self.assertEqual(out, {'changeSeen': True})
        self.assertEqual(live.mem.read(0x910C, 4), struct.pack('<I', 100))

    def test_undo_refuses_a_cell_that_already_reset(self):
        live, entry = self.forced()
        live.mem.u32(0x910C, 300)                      # detached again after the reset: a new time
        out = UNDO_OPS['cell_detach'](live, entry, entry['undo'])
        self.assertFalse(out['undone'])
        self.assertIn('already reset', out['reason'])
        self.assertEqual(live.link.writes, [])

    def test_undo_refuses_a_freed_or_moved_cell(self):
        live, entry = self.forced()
        live.mem.u32(0x6000 + 0x28 + 4, 0)             # the extra list no longer holds the node
        out = UNDO_OPS['cell_detach'](live, entry, entry['undo'])
        self.assertFalse(out['undone'])
        live.mem.block(0x6800, 0x100)
        live.forms[0x6800] = ('0000AAAA', 0x39)
        live.refs['0000AAAA'] = 0x6800                 # unloaded and loaded again at another address
        out = UNDO_OPS['cell_detach'](live, entry, entry['undo'])
        self.assertIn('another object', out['reason'])
        self.assertEqual(live.link.writes, [])

    def test_a_rejected_reset_leaves_no_open_entry(self):
        live = self.cell()
        live.console = lambda line, ref=0: {'accepted': False, 'output': ['bad']}
        with self.assertRaises(LiveError) as caught:
            SavesCellsTools(FakeAgent(live)).cell_reset('MyCell', force=True)
        self.assertIn('Next:', str(caught.exception))
        self.assertEqual(live.journal.entries[0]['state'], 'undone')

    def test_only_force_is_an_act(self):
        self.assertEqual(gated_kind('fnv_cell_grid', 'reset_force', 'read'), 'act')
        for action in ('reset', 'grid', 'stream'):
            self.assertEqual(gated_kind('fnv_cell_grid', action, 'read'), 'read')

    def test_not_a_cell(self):
        live = world()
        quest(live)
        from fnv_mcp.fnv_conv import ConvError
        with self.assertRaises(ConvError):
            SavesCellsTools(FakeAgent(live)).cell_reset('MyQuest')


class StreamTests(unittest.TestCase):
    def test_tasks_are_labelled_like_get_description(self):
        live = world()
        m = live.mem
        m.block(0xD000, 0x40).block(0xD100, 0x20)
        m.u32(0xD00C, 1)
        m.u32(0xD01C, 0xD100)
        m.put(0xD100, struct.pack('<ii', -3, 5))
        finder = lambda cls: [0xD000] if cls == 'ExteriorCellLoaderTask' else ([0xE000] if 'Terrain' in cls else [])
        out = SavesCellsTools(FakeAgent(live), object_finder=finder).cell_stream()
        first = out['rows'][0]
        self.assertEqual(first['label'], 'ExteriorCellLoaderTask for cell ( -3, 5 )')
        self.assertTrue(first['pending'])
        self.assertEqual(out['countsByClass']['BGSTerrainChunkLoadTask'], 1)
        self.assertEqual(out['total'], 2)
        self.assertIn('pool blocks only', out['reason'])

    def test_unscannable_class_is_unknown_and_rows_page(self):
        from fnv_mcp.fnv_conv import ConvError
        live = world()

        def finder(cls):
            if cls == 'BGSTerrainChunkLoadTask':
                raise ConvError('NO_VTABLE', 'no class')
            return [0xE000 + i for i in range(300)] if 'Tree' in cls else []
        out = SavesCellsTools(FakeAgent(live), object_finder=finder).cell_stream(limit=10, offset=5)
        self.assertIsNone(out['countsByClass']['BGSTerrainChunkLoadTask'])
        self.assertEqual(out['truncatedClasses'], ['BGSDistantTreeBlockLoadTask'])
        self.assertEqual((out['total'], out['count'], out['offset'], out['more']), (300, 10, 5, True))


class PendingTests(unittest.TestCase):
    def test_flags_from_the_change_map(self):
        live = world()
        m = live.mem
        m.block(0x011DDF30, 0x10).u32(0x011DDF38, 0xF000)
        m.block(0xF000, 0x800)
        m.u32(0xF000, 0xF100)
        m.u32(0xF104, 7)
        m.u32(0xF108, 0xF200)
        m.u32(0xF200 + 4 * (0x0F % 7), 0xF300)
        m.put(0xF300, struct.pack('<III', 0, 0x0F, 0xF400))
        m.u32(0xF400, 0x6)
        live.forms[0xE000] = ('0000000F', 0x1F, 0)
        live.refs['Widget'] = 0xE000
        out = SavesCellsTools(FakeAgent(live)).form_pending('Widget')
        self.assertEqual(out['changed'], ['value', 'full name'])
        self.assertTrue(out['writtenAtNextSave'])

    def test_no_flags(self):
        live = world()
        m = live.mem
        m.block(0x011DDF30, 0x10).u32(0x011DDF38, 0xF000)
        m.block(0xF000, 0x400)
        m.u32(0xF000, 0xF100)
        m.u32(0xF104, 7)
        m.u32(0xF108, 0xF200)
        live.forms[0xE000] = ('0000000F', 0x1F, 0)
        live.refs['Widget'] = 0xE000
        out = SavesCellsTools(FakeAgent(live)).form_pending('Widget')
        self.assertFalse(out['writtenAtNextSave'])
        self.assertIn('no change flags', out['verdict'])


class PluginDiffTests(unittest.TestCase):
    def test_worst_first(self):
        live = world()
        live.mem.block(0x4000, 0x40)
        live.forms[0x4000] = ('01000003', 0x3A, 0)
        live.refs['01000003'] = 0x4000
        live.vals.update({'GetPos X': 10.0, 'GetPos Y': 0.0, 'GetPos Z': 0.0})

        class Data:
            def record_find(self, plugin=None, limit=25, offset=0):
                return {'results': [
                    {'formId': '01000001', 'type': 'MISC', 'editorId': 'A', 'winner': 'My.esp'},
                    {'formId': '01000002', 'type': 'WEAP', 'editorId': 'B', 'winner': 'My.esp'},
                    {'formId': '01000003', 'type': 'REFR', 'editorId': None, 'winner': 'My.esp'},
                    {'formId': '01000004', 'type': 'MISC', 'editorId': 'D', 'winner': 'Later.esp'}]}

            def record_show(self, form, all_versions=False, max_bytes=32):
                return {'fields': [{'tag': 'DATA', 'hex': struct.pack('<6f', 0, 0, 0, 0, 0, 0).hex(' ')}]}

        class Social:
            def form_live_diff(self, form):
                if form == '01000002':
                    raise LiveError('REF_NOT_FOUND', 'not loaded')
                if form == '01000001':
                    return {'changed': [{'field': 'value', 'plugin': 5, 'live': 9}], 'same': []}
                return {'changed': [], 'same': ['name']}
        out = SavesCellsTools(FakeAgent(live), data=Data(), social=Social()).plugin_live_diff('My.esp')
        self.assertEqual([r['status'] for r in out['rows']], ['missing', 'changed', 'changed', 'overridden'])
        moved = next(r for r in out['rows'] if r['type'] == 'REFR')
        self.assertEqual(moved['changed'][0]['field'], 'position')
        self.assertIn('3 of 4', out['verdict'])
        self.assertFalse(out['truncated'])

    class RefData:
        """A plugin of placed refs; flags as the record index holds them (0x400 = persistent)."""

        def __init__(self, refs, extra=0):
            self.refs, self.extra = refs, extra

        def record_find(self, plugin=None, limit=25, offset=0):
            rows = [{'formId': f, 'type': t, 'editorId': None, 'winner': 'My.esp'} for f, t, _ in self.refs]
            rows += [{'formId': '02%06X' % i, 'type': 'MISC', 'editorId': None, 'winner': 'Later.esp'}
                     for i in range(self.extra)]
            return {'results': rows[offset:offset + limit]}

        def record_show(self, form, all_versions=False, max_bytes=32):
            return {'fields': [{'tag': 'DATA', 'hex': struct.pack('<6f', 0, 0, 0, 0, 0, 0).hex(' ')}]}

        def _active(self):
            return [], True

        def _resolve(self, entries, form):
            return 'my.esp', int(form, 16) & 0xFFFFFF

        def _winner_row(self, entries, columns, owner, local):
            flags = next(fl for f, _, fl in self.refs if int(f, 16) & 0xFFFFFF == local)
            return (flags,)

    def test_unloaded_refs_are_not_loaded_and_actors_walk(self):
        live = world()
        live.mem.block(0x4100, 0x48).block(0x6000, 0x40)
        live.mem.u32(0x4100 + 0x40, 0x6000)                 # parent cell, attached (state 6)
        live.mem.put(0x6000 + 0x26, b'\x06')
        live.forms[0x4100] = ('01000013', 0x3B, 0)
        live.refs['01000013'] = 0x4100
        live.vals.update({'GetPos X': 500.0, 'GetPos Y': 0.0, 'GetPos Z': 0.0})
        data = self.RefData([('01000011', 'REFR', 0), ('01000012', 'REFR', 0x400), ('01000013', 'ACHR', 0)])
        out = SavesCellsTools(FakeAgent(live, cells=[0x6000]), data=data, social=object()).plugin_live_diff('My.esp')
        status = {r['formId']: r['status'] for r in out['rows']}
        self.assertEqual(status, {'01000011': 'not loaded', '01000012': 'missing', '01000013': 'same'})
        actor = next(r for r in out['rows'] if r['formId'] == '01000013')
        self.assertIsNone(actor['changed'])
        self.assertTrue(actor['cellLoaded'])
        self.assertEqual(actor['walked']['moved'], 500.0)
        self.assertIn('1 of 3', out['verdict'])

    def test_a_ref_in_memory_in_a_cell_that_is_not_attached(self):
        # live 2026-11-30: a plugin's refs in unloaded cells resolve, with no 3D; they read "not loaded", not "same"
        live = world()
        live.mem.block(0x4200, 0x48).block(0x6100, 0x40)
        live.mem.u32(0x4200 + 0x40, 0x6100)                 # parent cell not in the loaded grid
        live.forms[0x4200] = ('01000021', 0x3A, 0)
        live.refs['01000021'] = 0x4200
        live.vals.update({'GetPos X': 0.0, 'GetPos Y': 0.0, 'GetPos Z': 0.0})
        data = self.RefData([('01000021', 'REFR', 0)])
        out = SavesCellsTools(FakeAgent(live, cells=[0x6000]), data=data, social=object()).plugin_live_diff('My.esp')
        row = out['rows'][0]
        self.assertEqual((row['status'], row['cellLoaded']), ('not loaded', False))
        self.assertIn('in memory', row['why'])

    def test_initially_disabled_refs_and_unloaded_cells(self):
        # live 2026-11-30 (plugin=FalloutNV.esm): initially disabled refs read disabled in memory, and exterior
        # cells of an unloaded worldspace area have no form; neither is a change or missing
        live = world()
        live.mem.block(0x4300, 0x48).block(0x6000, 0x40)
        live.mem.u32(0x4300 + 0x40, 0x6000)
        live.mem.put(0x6000 + 0x26, b'\x06')
        live.forms[0x4300] = ('01000031', 0x3A, 0x800)
        live.refs['01000031'] = 0x4300
        live.vals.update({'GetPos X': 0.0, 'GetPos Y': 0.0, 'GetPos Z': 0.0})
        data = self.RefData([('01000031', 'REFR', 0x800)])
        rows = data.record_find()['results'] + [{'formId': '01000032', 'type': 'CELL', 'editorId': 'Far',
                                                  'winner': 'My.esp'},
                                                 {'formId': '01000033', 'type': 'GMST', 'editorId': 'sX',
                                                  'winner': 'My.esp'}]
        data.record_find = lambda plugin=None, limit=25, offset=0: {'results': rows[offset:offset + limit]}

        class Social:
            def form_live_diff(self, form):
                raise LiveError('FORM_NOT_FOUND', 'No form for %r in the running game' % form)
        out = SavesCellsTools(FakeAgent(live, cells=[0x6000]), data=data, social=Social()).plugin_live_diff('My.esp')
        status = {r['formId']: r['status'] for r in out['rows']}
        self.assertEqual(status, {'01000031': 'same', '01000032': 'not loaded', '01000033': 'not compared'})
        data.refs = [('01000031', 'REFR', 0)]                # the file has it enabled: disabled is a change
        out = SavesCellsTools(FakeAgent(live, cells=[0x6000]), data=data, social=Social()).plugin_live_diff('My.esp')
        ref_row = next(r for r in out['rows'] if r['formId'] == '01000031')
        self.assertEqual(ref_row['changed'], [{'field': 'disabled', 'plugin': False, 'live': True}])

    def test_work_is_capped_and_rows_page(self):
        live = world()

        class Social:
            def form_live_diff(self, form):
                return {'changed': [], 'same': ['name']}
        data = self.RefData([], extra=PLUGIN_DIFF_MAX + 500)
        out = SavesCellsTools(FakeAgent(live), data=data, social=Social()).plugin_live_diff('My.esp', 25, 50)
        self.assertTrue(out['truncated'])
        self.assertEqual(out['recordsCompared'], PLUGIN_DIFF_MAX)
        self.assertEqual((out['total'], out['count'], out['offset']), (PLUGIN_DIFF_MAX, 25, 50))
        self.assertIn('Next:', out['reason'])


Sub = namedtuple('Sub', 'tag data')


class SaveCheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.save = make_save(self.tmp / 'fnvmcp_test_a.fos')     # quest Test.esp:000ABC, variable 3 = 2.0

    def tearDown(self):
        self._tmp.cleanup()

    class Tables:
        def __init__(self, now, active=('falloutnv.esm', 'test.esp'), newer=()):
            self.now, self.active_names, self.newer = now, active, list(newer)

        def newer_than(self, mtime):
            return self.newer

        def active(self, plugin):
            return (plugin or '').lower() in self.active_names

        def record_exists(self, plugin, local):
            return True

        def quest_script(self, plugin, local):
            return 'Test.esp:000100', self.now

    def test_script_table(self):
        record = SimpleRecord([Sub('SLSD', struct.pack('<I', 1) + b'\0' * 12 + b'\0' + b'\0' * 7), Sub('SCVR', b'a\0'),
                               Sub('SLSD', struct.pack('<I', 2) + b'\0' * 12 + b'\1' + b'\0' * 7), Sub('SCVR', b'b\0'),
                               Sub('SCRV', struct.pack('<I', 1))])
        self.assertEqual(fnv_save_check.script_table(record),
                         {1: {'name': 'a', 'type': 'ref'}, 2: {'name': 'b', 'type': 'int'}})

    def test_check_never_records_and_says_so(self):
        tables = self.Tables({3: {'name': 'a', 'type': 'float'}})
        first = fnv_save_check.check(self.save, None, self.tmp, tables=tables)
        self.assertEqual(first['errors'], 0)
        self.assertIsNone(first['baselineOrigin'])
        self.assertTrue(first['baseline'].startswith('none'))
        self.assertIn('Next:', first['baseline'])
        self.assertFalse(fnv_save_check.baseline_path(self.tmp, self.save).exists())

    def test_baseline_refused_when_a_plugin_is_newer(self):
        tables = self.Tables({3: {'name': 'a', 'type': 'float'}}, newer=['Test.esp'])
        with self.assertRaises(fnv_save_check.BaselineRefused) as caught:
            fnv_save_check.record_baseline(self.save, None, self.tmp, tables=tables, origin='baseline action')
        self.assertEqual(caught.exception.newer, ['Test.esp'])
        self.assertFalse(fnv_save_check.baseline_path(self.tmp, self.save).exists())

    def test_shifted_variables_need_the_baseline(self):
        tables = self.Tables({3: {'name': 'a', 'type': 'float'}})
        fnv_save_check.record_baseline(self.save, None, self.tmp, tables=tables)
        stored = json.loads(fnv_save_check.baseline_path(self.tmp, self.save).read_text())
        self.assertEqual(stored['quests']['Test.esp:000ABC']['variables']['3']['name'], 'a')
        self.assertEqual(stored['origin'], 'at save')
        tables.now = {3: {'name': 'inserted', 'type': 'float'}, 4: {'name': 'a', 'type': 'float'}}
        second = fnv_save_check.check(self.save, None, self.tmp, tables=tables)
        shifted = [p for p in second['problems'] if p.get('problem') == 'shifted']
        self.assertEqual(len(shifted), 1)
        self.assertEqual((shifted[0]['savedAs'], shifted[0]['loadsInto'], shifted[0]['nowAtIndex']),
                         ('a', 'inserted', 4))
        self.assertTrue(second['baseline'].startswith('used (at save'))
        self.assertEqual(second['baselineOrigin'], 'at save')

    def test_quest_flags_drop_the_runtime_starts_enabled_bit(self):
        from fnv_mcp.fnv_social import quest_file_flags
        self.assertEqual(quest_file_flags(17), 1)      # running, start game enabled: as the file's 1
        self.assertEqual(quest_file_flags(16), 0)      # stopped: differs from the file's 1
        self.assertEqual(quest_file_flags(0x0D), 0x0D)

    def test_engine_forms_are_not_missing_records(self):
        # live 2026-11-30: the player (00000014) is changed in every save and has no record in FalloutNV.esm
        raw = Path(self.save).read_bytes()
        Path(self.save).write_bytes(raw.replace(struct.pack('<I', 0x01000DEF), struct.pack('<I', 0x14)))
        tables = self.Tables({3: {'name': 'a', 'type': 'float'}})
        tables.record_exists = lambda plugin, local: local >= fnv_save_check.HARDCODED_END
        out = fnv_save_check.check(self.save, None, self.tmp, tables=tables)
        self.assertEqual(out['perPlugin'][0]['forms'] if out['perPlugin'][0]['plugin'] == 'FalloutNV.esm' else
                         out['perPlugin'][1]['forms'], 1)          # the player ref was read, then skipped
        self.assertFalse([p for p in out['problems'] if p['problem'] == 'record missing'])

    def test_save_result_summary_keeps_plugin_quests_only(self):
        baseline = {'origin': 'at save', 'quests': {
            'FalloutNV.esm:000ABC': {'script': 'x', 'variables': {'1': {'name': 'big', 'type': 'float'}}},
            'Test.esp:000801': {'script': 'y', 'variables': {'1': {'name': 'a', 'type': 'float'},
                                                             '2': {'name': 'b', 'type': 'float'}}}}}
        out = fnv_save_check.baseline_summary(baseline, Path('x.json'))
        self.assertEqual(out['quests'], {'Test.esp:000801': {'1': 'a', '2': 'b'}})
        self.assertEqual((out['questCount'], out['questsNotShown'], out['origin']), (2, 1, 'at save'))

    def test_dropped_and_retyped_without_a_baseline(self):
        dropped = fnv_save_check.check(self.save, None, self.tmp,
                                       tables=self.Tables({1: {'name': 'x', 'type': 'float'}}))
        self.assertEqual([p['problem'] for p in dropped['problems']], ['dropped'])
        retyped = fnv_save_check.check(self.save, None, self.tmp,
                                       tables=self.Tables({3: {'name': 'r', 'type': 'ref'}}))
        self.assertEqual([p['problem'] for p in retyped['problems']], ['type changed'])

    def test_a_plugin_that_left_the_load_order(self):
        out = fnv_save_check.check(self.save, None, self.tmp,
                                   tables=self.Tables({}, active=('falloutnv.esm',)))
        self.assertEqual({p['problem'] for p in out['problems']}, {'plugin missing'})
        self.assertEqual(out['errors'], 0)
        self.assertEqual(out['perPlugin'][0]['plugin'], 'Test.esp')
        self.assertEqual(out['perPlugin'][0]['forms'], 2)

    def test_plugin_filter(self):
        out = fnv_save_check.check(self.save, None, self.tmp, plugin='FalloutNV.esm',
                                   tables=self.Tables({}))
        self.assertEqual(out['perPlugin'], [])


class SimpleRecord:
    def __init__(self, subs):
        self.subrecords = subs


if __name__ == '__main__':
    unittest.main()
