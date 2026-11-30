"""fnv_refs_near past the companion's 200 array items, and base filters by FormID or EditorID (showcase room,
2026-11-27: a room of 340 references gave 0 rows for the pool water with arrayTruncated true, and
base=VULBathhouseWater never matched)."""
import math
import re
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcp import Client  # noqa: E402

from fnv_mcp import fnv_live  # noqa: E402
from fnv_mcp.fnv_live import LiveError  # noqa: E402
from fnv_mcp.server import make_server  # noqa: E402
import project_fixture  # noqa: E402

CAP = 200                      # ARRAY_ITEMS in bridge/native/engine/fnvmcp_engine.c
PLAYER_PTR = 0x10000
WATER_BASE, WATER_BASE_PTR = 0x001199AD, 0x20000
STATIC_BASE, STATIC_BASE_PTR = 0x00012345, 0x20100
TYPE_REFR, TYPE_PWAT, TYPE_STAT = 58, 35, 32


class FakeLink:
    """The companion as refs_near sees it: eval (GetRefs capped at 200 items, xNVSE slices [a:b] with b included),
    memory reads, and per-reference expressions."""

    def __init__(self, refs, water_index):
        self.mem = {}
        self.refs = []                 # (ptr, form id)
        self.ops = []
        self.put_form(PLAYER_PTR, 0x14, 59)
        self.put_pos(PLAYER_PTR, 0.0, 0.0, 0.0)
        self.put_form(WATER_BASE_PTR, WATER_BASE, TYPE_PWAT)
        self.put_form(STATIC_BASE_PTR, STATIC_BASE, TYPE_STAT)
        for k in range(refs):
            ptr = 0x100000 + k * 0x100
            fid = 0x15000800 + k
            self.put_form(ptr, fid, TYPE_REFR)
            water = k == water_index
            self.put32(ptr + 0x20, WATER_BASE_PTR if water else STATIC_BASE_PTR)
            self.put_pos(ptr, 10.0 * (k + 1), 0.0, 0.0)     # ref k is 10 * (k + 1) units from the player
            self.refs.append((ptr, fid))

    def put(self, addr, data):
        for k, b in enumerate(data):
            self.mem[addr + k] = b

    def put32(self, addr, value):
        self.put(addr, struct.pack('<I', value))

    def put_form(self, ptr, fid, form_type):
        self.mem[ptr + 4] = form_type
        self.put32(ptr + 0x0C, fid)

    def put_pos(self, ptr, x, y, z):
        self.put(ptr + 0x30, struct.pack('<3f', x, y, z))

    def ping(self):
        return {'deferredInit': True, 'loaded': True, 'frame': 1}

    def eval(self, expression, ref=0, timeout=None):
        return self.one('eval', expression.encode('cp1252').hex(), '%x' % ref)

    def one(self, *op, timeout=None):
        return self.batch([op])[0]

    def batch(self, ops, timeout=None):
        out = []
        for op in ops:
            self.ops.append(op)
            if op[0] == 'rd':
                addr, n = int(op[1], 16), int(op[2], 16)
                out.append({'ok': True, 'hex': bytes(self.mem.get(addr + k, 0) for k in range(n)).hex()})
            elif op[0] == 'eval':
                out.append(self.evaluate(bytes.fromhex(op[1]).decode('cp1252'), int(op[2], 16)))
            else:
                out.append({'ok': True})
        return out

    @staticmethod
    def form(ptr, fid):
        return {'type': 'form', 'ptr': '%x' % ptr, 'formId': '%08X' % fid}

    def array(self, refs):
        return {'ok': True, 'result': {'type': 'array', 'size': len(refs),
                                       'items': [self.form(p, f) for p, f in refs[:CAP]]}}

    def evaluate(self, expr, ref):
        if expr == 'player':
            return {'ok': True, 'result': self.form(PLAYER_PTR, 0x14)}
        if expr.startswith('GetModIndex'):
            return {'ok': True, 'result': {'type': 'number', 'value': 0}}
        m = re.fullmatch(r'\(BuildRef (\d+) (\d+)\)', expr)
        if m:
            fid = (int(m.group(1)) << 24) | int(m.group(2))
            ptrs = {WATER_BASE: WATER_BASE_PTR, STATIC_BASE: STATIC_BASE_PTR}
            ptrs.update({f: p for p, f in self.refs})
            if fid not in ptrs:
                return {'ok': True, 'result': {'type': 'number', 'value': 0}}
            return {'ok': True, 'result': self.form(ptrs[fid], fid)}
        m = re.fullmatch(r'\(GetRefs \d+ 1 0 [\d.]+\)\[(\d+):(\d+)\]', expr)
        if m:
            return self.array(self.refs[int(m.group(1)):int(m.group(2)) + 1])
        if re.fullmatch(r'GetRefs \d+ 1 0 [\d.]+', expr):
            return self.array(self.refs)
        if expr == 'GetName':
            return {'ok': True, 'result': {'type': 'string', 'value': 'name of %x' % ref}}
        if expr in ('GetDisabled', 'GetDead'):
            return {'ok': True, 'result': {'type': 'number', 'value': 0}}
        if expr == 'GetBaseObject':
            base = struct.unpack('<I', bytes(self.mem.get(ref + 0x20 + k, 0) for k in range(4)))[0]
            fid = struct.unpack('<I', bytes(self.mem.get(base + 0x0C + k, 0) for k in range(4)))[0]
            return {'ok': True, 'result': self.form(base, fid)}
        if expr == 'GetDistance player':
            x = struct.unpack('<f', bytes(self.mem.get(ref + 0x30 + k, 0) for k in range(4)))[0]
            return {'ok': True, 'result': {'type': 'number', 'value': x}}
        m = re.fullmatch(r'GetPos ([XYZ])', expr)
        if m:
            off = 0x30 + 4 * 'XYZ'.index(m.group(1))
            v = struct.unpack('<f', bytes(self.mem.get(ref + off + k, 0) for k in range(4)))[0]
            return {'ok': True, 'result': {'type': 'number', 'value': v}}
        return {'ok': False, 'error': 'unknown expression %s' % expr}

    def per_ref_evals(self):
        return [op for op in self.ops if op[0] == 'eval' and int(op[2], 16) not in (0, PLAYER_PTR)]


def service(link):
    live = fnv_live.LiveService.__new__(fnv_live.LiveService)
    live._game = SimpleNamespace(link=link, phase=lambda ping: ('in_game', None), session=lambda: {})
    live._indexes = {'FalloutNV.esm': {'VULBathhouseWater': ['PWAT', '%08X' % WATER_BASE, None, None]}}
    live.__dict__['_plugin_edids'] = {'nosuchbaseform': None}     # not in any plugin either
    return live


class RefsNearPagingTests(unittest.TestCase):
    def test_a_base_past_the_first_200_references_is_found(self):
        link = FakeLink(340, water_index=338)
        out = service(link).refs_near(radius=100000, base='0x001199AD')
        self.assertEqual([r['formId'] for r in out['refs']], ['%08X' % (0x15000800 + 338)])
        self.assertEqual(out['count'], 1)
        self.assertFalse(out['arrayTruncated'])
        self.assertEqual(out['refs'][0]['base'], '001199AD')

    def test_base_by_editor_id(self):
        link = FakeLink(340, water_index=338)
        out = service(link).refs_near(radius=100000, base='VULBathhouseWater')
        self.assertEqual([r['formId'] for r in out['refs']], ['%08X' % (0x15000800 + 338)])

    def test_an_unknown_base_fails_clearly(self):
        link = FakeLink(10, water_index=3)
        with self.assertRaises(LiveError) as cm:
            service(link).refs_near(radius=100000, base='NoSuchBaseForm')
        self.assertEqual(cm.exception.code, 'REF_NOT_FOUND')
        with self.assertRaises(LiveError):
            service(link).refs_near(radius=100000, base='0x00ABCDEF')

    def test_a_placed_reference_as_base_is_refused(self):
        link = FakeLink(10, water_index=3)
        with self.assertRaises(LiveError) as cm:
            service(link).refs_near(radius=100000, base='%08X' % 0x15000801)
        self.assertEqual(cm.exception.code, 'BASE_IS_A_REFERENCE')

    def test_every_reference_counts_and_the_nearest_come_first(self):
        link = FakeLink(450, water_index=5)
        out = service(link).refs_near(radius=100000, limit=3)
        self.assertEqual(out['count'], 450)
        self.assertTrue(out['truncated'])
        self.assertEqual([r['formId'] for r in out['refs']], ['%08X' % (0x15000800 + k) for k in range(3)])
        self.assertTrue(math.isclose(out['refs'][1]['distance'], 20.0, abs_tol=0.01))
        self.assertEqual(out['refs'][2]['position'], {'x': 30.0, 'y': 0.0, 'z': 0.0})
        self.assertEqual(out['refs'][0]['name'], 'name of 100000')
        self.assertFalse(out['refs'][0]['disabled'])
        self.assertFalse(out['refs'][0]['dead'])

    def test_per_reference_expressions_run_only_for_the_rows_returned(self):
        link = FakeLink(340, water_index=338)
        service(link).refs_near(radius=100000, limit=5)
        self.assertLessEqual(len(link.per_ref_evals()), 5 * 3)

    def test_pages_are_de_duplicated_by_pointer(self):
        link = FakeLink(260, water_index=1)
        link.refs.insert(230, link.refs[10])       # a slice that hands back one reference twice
        out = service(link).refs_near(radius=100000, limit=300)
        ids = [r['formId'] for r in out['refs']]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 260)
        self.assertFalse(out['arrayTruncated'], 'every item came back; one was a repeat')


class RefsNearToolSchemaTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = project_fixture.ProjectFixture()
        self.fixture.setUp()

    async def asyncTearDown(self):
        self.fixture.tearDown()

    async def test_base_takes_an_editor_id(self):
        async with Client(make_server(self.fixture.p)) as client:
            listing = await client.list_tools()
            tools = listing.tools if hasattr(listing, 'tools') else listing
            tool = {t.name: t for t in tools}['fnv_refs_near']
            schema = tool.input_schema if hasattr(tool, 'input_schema') else tool.inputSchema
            base = schema['properties']['base']
            lengths = [base.get('maxLength')] + [a.get('maxLength') for a in base.get('anyOf', [])]
            self.assertGreaterEqual(max(v for v in lengths if v), 100)
            self.assertIn('EditorID', base.get('description', ''))


if __name__ == '__main__':
    unittest.main()
