"""Task 1 (nt-path-read): fnv_pathing navmesh, scan, door, virtual, obstacles; richer actor reasons; the pathing
warnings preset; the navmesh render toggles. The companion is faked by a memory map."""
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fnv_mcp import fnv_navmesh as nm  # noqa: E402
from fnv_mcp.fnv_conv import ConvError  # noqa: E402
from fnv_mcp.fnv_navmesh import NavmeshTools  # noqa: E402

CELL, ARR, BUF, MESH, INFO, TES = 0x10000, 0x11000, 0x12000, 0x20000, 0x21000, 0x30000
VERTS, TRIS, EDGES, PORTALS, CLOSED, AVOID, OMAP = 0x22000, 0x23000, 0x24000, 0x25000, 0x26000, 0x27000, 0x28000
DOOR, OBST, OARR = 0x40000, 0x41000, 0x42000
NPC, NPC_MOVER, NPC_REQUEST = 0x43000, 0x44000, 0x45000


class Memory:
    """reads, u32s, rtti and form_ids over a few byte regions; everything else reads as zeros."""

    def __init__(self):
        self.regions = {}
        self.classes = {}
        self.calls = []
        self.link = SimpleNamespace(batch=self._batch, one=self._one)

    def put(self, address, data):
        self.regions[address] = bytearray(data)

    def _get(self, address, n):
        for base, data in reversed(list(self.regions.items())):
            if base <= address < base + len(data):
                off = address - base
                chunk = bytes(data[off:off + n])
                return chunk + bytes(n - len(chunk))
        return bytes(n)

    def reads(self, spans):
        return [self._get(a, n) for a, n in spans]

    def u32s(self, addresses):
        return [struct.unpack('<I', self._get(a, 4))[0] for a in addresses]

    def rtti(self, pointers):
        return {p: {'class': self.classes.get(p)} for p in pointers}

    def form_ids(self, pointers):
        out = []
        for p in pointers:
            raw = self._get(p + 4, 12)
            out.append({'formId': '%08X' % struct.unpack_from('<I', raw, 8)[0], 'formType': raw[0],
                        'flags': struct.unpack_from('<I', raw, 4)[0]} if p else None)
        return out

    def in_game(self):
        pass

    def resolve(self, ref):
        return {'player': {'ptr': 0x50000, 'formId': '00000014'}, 'door': {'ptr': DOOR, 'formId': '0000D00D'},
                'cell': {'ptr': CELL, 'formId': '0000CE11'}, 'crate': {'ptr': 0x60000, 'formId': '0000C8A7'},
                'npc': {'ptr': NPC, 'formId': '0000A11C'}}[ref]

    def _batch(self, ops):
        self.calls.append(ops)
        return [{'ok': True, 'eax': '0'} if op[0] == 'call' else {'ok': True} for op in ops]

    def _one(self, *op):
        self.calls.append(op)
        return {'ok': True, 'eax': '%x' % 0x70000}


def square_world(mem, interior=True, obstacles=False):
    """One cell holding one navmesh: a 100 x 100 square at z 10 made of two triangles, a door portal on triangle 1,
    edge 0 of triangle 0 linked to another mesh and cover on edge 2 of triangle 1."""
    mem.put(nm.G_TES, struct.pack('<I', TES))
    tes = bytearray(0x40)
    struct.pack_into('<I', tes, nm.TES_INTERIOR, CELL if interior else 0)
    mem.put(TES, tes)
    cell = bytearray(0xC4)
    cell[4] = 0x39
    struct.pack_into('<I', cell, 0x0C, 0xCE11)
    struct.pack_into('<I', cell, nm.CELL_NAVMESHES, ARR)
    mem.put(CELL, cell)
    mem.put(ARR, struct.pack('<IIII', 0, BUF, 1, 1))
    mem.put(BUF, struct.pack('<I', MESH))
    mesh = bytearray(nm.NM_SIZE)
    struct.pack_into('<I', mesh, 0x0C, 0x0001ABCD)
    struct.pack_into('<I', mesh, nm.NM_CELL, CELL)
    for off, buf, n in ((nm.NM_VERTS, VERTS, 4), (nm.NM_TRIS, TRIS, 2), (nm.NM_EDGE_INFO, EDGES, 1),
                        (nm.NM_DOOR_PORTALS, PORTALS, 1), (nm.NM_CLOSED_DOORS, CLOSED, 1), (nm.NM_AVOID_NODES, AVOID, 1)):
        struct.pack_into('<III', mesh, off + 4, buf, n, n)
    struct.pack_into('<I', mesh, nm.NM_OBSTACLE_MAP, OMAP if obstacles else 0)
    struct.pack_into('<I', mesh, nm.NM_INFO, INFO)
    mem.put(MESH, mesh)
    mem.classes[MESH] = 'NavMesh'
    mem.put(INFO, bytes(nm.INFO_SIZE))
    mem.put(VERTS, struct.pack('<12f', 0, 0, 10, 100, 0, 10, 100, 100, 10, 0, 100, 10))
    t0 = struct.pack('<6HI', 0, 1, 2, 0, 1, 0xFFFF, 0x1)            # edge 0 -> edge info 0, edge 1 -> triangle 1
    t1 = struct.pack('<6HI', 0, 2, 3, 0, 0xFFFF, 0xFFFF, 3 << 28)   # edge 0 -> triangle 0; cover level 3 on edge 2
    mem.put(TRIS, t0 + t1)
    mem.put(EDGES, struct.pack('<iIH2x', 0, 0x99000, 7))
    mem.put(PORTALS, struct.pack('<IH2x', DOOR, 1))
    mem.put(CLOSED, struct.pack('<IH2x', 0xD00D, 1))
    mem.put(AVOID, struct.pack('<3f3fffiH2x', 50, 50, 10, 0, 0, 0, 30, 0, 0, 1))
    if obstacles:
        mem.put(OMAP, struct.pack('<IIII', 0, 1, OMAP + 0x100, 1))
        mem.put(OMAP + 0x100, struct.pack('<I', OMAP + 0x200))
        mem.put(OMAP + 0x200, struct.pack('<III', 0, 1, OBST))
        obst = bytearray(0x88)
        struct.pack_into('<I', obst, nm.OBSTACLE_PARENT, OARR)
        obst[nm.OBSTACLE_ACTIVE] = 1
        mem.put(OBST, obst)
        mem.put(OARR, struct.pack('<III', 0, 0, 0xC8A7))


def tools(mem):
    names = lambda ptrs: (lambda p: {'formId': '%08X' % p} if p else None)  # noqa: E731
    engine_ai = SimpleNamespace(_names=names)
    return NavmeshTools(SimpleNamespace(live=mem, _buffer=lambda: 0x80000), engine_ai)


class Geometry(unittest.TestCase):
    def setUp(self):
        self.mem = Memory()
        square_world(self.mem)
        self.mesh = nm.read_navmesh(self.mem, MESH)

    def test_reads_the_mesh_layout(self):
        self.assertEqual(self.mesh.form_id, '0001ABCD')
        self.assertEqual(len(self.mesh.verts), 4)
        self.assertEqual(len(self.mesh.tris), 2)
        self.assertEqual(self.mesh.door_portals, [(DOOR, 1)])
        self.assertFalse(self.mesh.disabled)

    def test_finds_the_triangle_and_its_height(self):
        self.assertEqual(nm.find_triangle(self.mesh, (80, 20, 50)), (0, 10.0))
        tri, z = nm.find_triangle(self.mesh, (20, 80, 12))
        self.assertEqual((tri, round(z, 3)), (1, 10.0))
        self.assertEqual(nm.find_triangle(self.mesh, (200, 20, 10)), (None, None))
        self.assertEqual(nm.find_triangle(self.mesh, (50, 20, 2000)), (None, None))      # too far above
        # the engine window (live check 2026-11-30): at most 64 above the triangle, at most 180 below it
        self.assertEqual(nm.find_triangle(self.mesh, (80, 20, 10 + 70)), (None, None))
        self.assertEqual(nm.find_triangle(self.mesh, (80, 20, 10 + 60))[0], 0)
        self.assertEqual(nm.find_triangle(self.mesh, (80, 20, 10 - 170))[0], 0)
        self.assertEqual(nm.find_triangle(self.mesh, (80, 20, 10 - 190)), (None, None))

    def test_edges_links_and_cover(self):
        e0 = nm.edge_rows(self.mesh, 0)
        self.assertEqual(e0[0]['link']['type'], 'portal')
        self.assertEqual(e0[1]['neighbour'], 1)
        self.assertFalse(e0[2]['connected'])
        self.assertEqual(nm.edge_rows(self.mesh, 1)[2]['cover'], {'level': 3, 'left': False, 'right': False})

    def test_triangle_at_is_a_plain_function(self):
        hit, searched = nm.triangle_at(self.mem, (20, 80, 10))
        self.assertEqual(hit['triangle'], 1)
        self.assertEqual(hit['mesh'].form_id, '0001ABCD')
        self.assertEqual(len(searched), 1)


class NavmeshAction(unittest.TestCase):
    def test_a_point_on_the_mesh(self):
        mem = Memory()
        square_world(mem)
        out = tools(mem).navmesh(position=[20, 80, 15])
        self.assertTrue(out['verdict'].startswith('On navmesh 0001ABCD, triangle 1'))
        self.assertEqual(list(out)[:2], ['verdict', 'reason'])
        self.assertEqual(out['triangle']['doorPortal'], {'formId': '%08X' % DOOR})
        self.assertEqual(out['triangle']['closedDoor'], '0000D00D')
        self.assertEqual(out['cover']['total'], 1)
        self.assertEqual(out['avoidNodes'][0]['type'], 'sphere')
        self.assertIsNone(out['losMap'])
        self.assertEqual(out['engineTriangle'], 0)            # the fake engine answers triangle 0
        self.assertFalse(out['engineAgrees'])
        self.assertIn('engine', out['reason'])

    def test_the_engine_cross_check_is_guarded(self):
        mem = Memory()
        square_world(mem)
        tools(mem).navmesh(position=[20, 80, 15])
        call = [op for ops in mem.calls if isinstance(ops, list) for op in ops if op[0] == 'call'][0]
        self.assertEqual(call[1], '%x' % nm.FIND_TRIANGLE)
        self.assertEqual(call[2], 'ig')                         # guarded: a stale pointer faults, not crashes

    def test_a_faulted_cross_check_is_unknown_not_false(self):
        mem = Memory()
        square_world(mem)
        mem.link.batch = lambda ops: [{'ok': True}, {'ok': False, 'fault': 'access violation'}]
        out = tools(mem).navmesh(position=[20, 80, 15])
        self.assertIsNone(out['engineAgrees'])
        self.assertIsNone(out['engineTriangle'])
        self.assertIn('access violation', out['engineNote'])

    def test_a_stale_mesh_pointer_is_not_called(self):
        mem = Memory()
        square_world(mem)
        mem.classes[MESH] = None                                # the vtable is no longer a NavMesh
        out = tools(mem).navmesh(position=[20, 80, 15])
        self.assertIsNone(out['engineAgrees'])
        self.assertIn('vtable', out['engineNote'])
        self.assertFalse([op for ops in mem.calls if isinstance(ops, list) for op in ops if op[0] == 'call'])

    def test_an_npc_ref_with_a_pathing_request(self):
        mem = Memory()
        square_world(mem)
        ref = bytearray(0x44)
        struct.pack_into('<3f', ref, 0x30, 20, 80, 15)
        struct.pack_into('<I', ref, 0x40, CELL)
        mem.put(NPC, ref + bytes(0x190 - 0x44) + struct.pack('<I', NPC_MOVER))
        mem.classes[NPC] = 'Character'
        mem.put(NPC_MOVER, bytes(0x1C) + struct.pack('<I', NPC_REQUEST))
        req = bytearray(0x5C)
        struct.pack_into('<3f', req, 0x38, 300, 400, 12)        # the goal: 12 bytes at +0x38, past the old 0x40 read
        mem.put(NPC_REQUEST, req)
        mem.classes[NPC_REQUEST] = 'PathingRequestFlee'
        out = tools(mem).navmesh(ref='npc')
        self.assertTrue(out['verdict'].startswith('On navmesh 0001ABCD, triangle 1'))
        self.assertEqual(out['actorRequest']['class'], 'PathingRequestFlee')
        self.assertEqual(out['actorRequest']['goal'], [300, 400, 12])

    def test_no_navmesh_in_the_cell(self):
        mem = Memory()
        square_world(mem)
        mem.put(CELL + nm.CELL_NAVMESHES, struct.pack('<I', 0))
        out = tools(mem).navmesh(position=[20, 80, 15])
        self.assertIn('No navmesh', out['verdict'])
        self.assertIsNone(out['triangle'])

    def test_off_the_mesh_names_the_nearest_triangle(self):
        mem = Memory()
        square_world(mem)
        out = tools(mem).navmesh(position=[500, 500, 10])
        self.assertIn('No navmesh triangle', out['verdict'])
        self.assertEqual(out['nearest']['navmesh'], '0001ABCD')

    def test_a_cell_summary(self):
        mem = Memory()
        square_world(mem)
        out = tools(mem).navmesh(cell='cell')
        self.assertIn('1 navmesh', out['verdict'])
        row = out['rows'][0]
        self.assertEqual(row['triangles'], 2)
        self.assertEqual(row['openEdges'], 3)
        self.assertEqual(row['coverEdges'], 1)
        # the tool has one ref parameter: a cell given there gives the same summary
        via_ref = tools(mem).actions(ref='cell')['navmesh']()
        self.assertEqual(via_ref['verdict'], out['verdict'])

    def test_obstacles_walk_the_triangle_map(self):
        mem = Memory()
        square_world(mem, obstacles=True)
        out = tools(mem).obstacles()
        self.assertEqual(out['total'], 1)
        self.assertEqual(out['rows'][0]['ref'], '0000C8A7')
        self.assertTrue(out['rows'][0]['active'])
        self.assertEqual(out['rows'][0]['navmeshes'][0]['triangles'], [1])

    def test_obstacles_for_a_ref_that_cuts_nothing_asks_for_allow_unproven(self):
        mem = Memory()
        square_world(mem, obstacles=True)
        mem.put(0x60000, struct.pack('<16xI', 0) + bytes(0x40))      # the crate; parent cell 0 -> no cells
        out = tools(mem).obstacles(ref='door')
        self.assertIn('cuts no navmesh triangle', out['verdict'])
        self.assertIn('allow_unproven', out['reason'])
        self.assertIsNone(out['manager'])


class ActorActions(unittest.TestCase):
    def test_scan_flags_and_pairs(self):
        failed = {'mover': {'state': 'path failed', 'pathingFailed': True},
                  'handler': {'state': 'moving', 'avoidance': 'failed'}}
        self.assertIn('path failed', NavmeshTools._problems(failed, None))
        moving = {'mover': {'state': 'moving'}, 'handler': {'state': 'moving', 'avoidance': 'ok'}}
        self.assertEqual(len(NavmeshTools._problems(moving, 2.0)), 1)
        self.assertEqual(NavmeshTools._problems(moving, 50.0), [])
        idle = {'mover': {'state': 'idle'}, 'handler': {'state': 'goal reached', 'avoidance': 'ok', 'blocked': True}}
        self.assertEqual(NavmeshTools._problems(idle, 0.0), [])     # a stale static-avoidance byte (live)
        rows = [{'actor': 'A', 'stuck': True, 'avoidance': 'waiting', 'position': {'x': 0, 'y': 0}, 'goal': None},
                {'actor': 'B', 'stuck': True, 'avoidance': 'failed', 'position': {'x': 50, 'y': 0}, 'goal': None}]
        self.assertEqual(NavmeshTools._pairs(rows)[0]['actors'], ['A', 'B'])

    def test_scan_end_to_end(self):
        mem = Memory()
        mem.refs_near = lambda radius, form_type, limit: {'refs': [
            {'formId': '0000AAAA', 'name': 'A', 'distance': 10, 'position': {'x': 0, 'y': 0, 'z': 0}}]
            if form_type == 42 else []}
        mem.values = lambda exprs, ptr: [0.0, 0.0, 0.0]
        mem.resolve = lambda ref: {'ptr': 1, 'formId': ref}
        t = tools(mem)
        t.engine_ai.pathing = lambda a: {'mover': {'state': 'moving'}, 'handler': {'state': 'moving',
                                                                                    'avoidance': 'ok'}}
        out = t.scan(wait=0.01)
        self.assertEqual(out['verdict'], '1 of 1 actors within 2000 units have a pathing problem')
        self.assertTrue(out['rows'][0]['stuck'])

    def test_scan_flags_a_path_that_stays_building(self):
        # live check 2026-11-30: an NPC sent behind a locked door stayed "building path" and never moved
        mem = Memory()
        mem.refs_near = lambda radius, form_type, limit: {'refs': [
            {'formId': '0000AAAA', 'name': 'A', 'distance': 10, 'position': {'x': 0, 'y': 0, 'z': 0}}]
            if form_type == 42 else []}
        mem.values = lambda exprs, ptr: [0.0, 0.0, 0.0]
        mem.resolve = lambda ref: {'ptr': 1, 'formId': ref}
        t = tools(mem)
        t.engine_ai.pathing = lambda a: {'mover': {'state': 'building path'}, 'handler': {'state': 'invalid (no '
                                                                                           'path yet)'}}
        row = t.scan(wait=0.01)['rows'][0]
        self.assertTrue(row['stuck'])
        self.assertIn('still building', row['problems'][0])

    def _actor_world(self, level, essential, buffered):
        mem = Memory()
        square_world(mem)
        actor, proc, mover, req, handler, base = 0x90000, 0x91000, 0x92000, 0x93000, 0x94000, 0x95000
        raw = bytearray(0x194)
        struct.pack_into('<I', raw, nm.REF_BASE, base)
        struct.pack_into('<I', raw, nm.REF_CELL, CELL if buffered else 0x77000)
        struct.pack_into('<I', raw, nm.PROCESS, proc)
        struct.pack_into('<I', raw, nm.MOVER, mover)
        mem.put(actor, raw)
        mem.put(proc, struct.pack('<40xI', level))
        mem.put(base, struct.pack('<52xI', 2 if essential else 0))
        m = bytearray(0x28)
        struct.pack_into('<III', m, nm.MOVER_REQUEST, req, 0, handler)
        mem.put(mover, m)
        rq = bytearray(0x5C)
        struct.pack_into('<I', rq, 0x34 + 0x18, 0x78000)
        mem.put(req, rq)
        mem.put(handler, struct.pack('<20xIff', 3, 1.5, 9.0))
        mem.classes[handler] = 'VirtualActorPathHandler'
        t = tools(mem)
        t.engine_ai._actor = lambda a: {'ptr': actor, 'formId': '0000AAAA'}
        return t

    def test_virtual_teleports_when_no_cell_is_buffered(self):
        out = self._actor_world(level=3, essential=False, buffered=False).virtual('x')
        self.assertEqual(out['verdict'], 'Teleports')
        self.assertEqual(out['handler']['pathPointIndex'], 3)
        self.assertEqual(out['processLevel'], 'low')

    def test_virtual_walks_for_essential_and_high_process(self):
        self.assertEqual(self._actor_world(3, True, False).virtual('x')['verdict'], 'Walks (essential)')
        self.assertTrue(self._actor_world(0, False, False).virtual('x')['verdict'].startswith('Walks'))
        self.assertEqual(self._actor_world(3, False, True).virtual('x')['verdict'], 'Walks (virtually)')

    def test_virtual_without_a_request_has_no_path(self):
        # live check 2026-11-30: Cass and Boone (no request, cell not buffered) read "Walks (virtually)"
        t = self._actor_world(3, False, False)
        t.live.put(0x92000, bytes(0x28))       # the mover holds no request
        self.assertEqual(t.virtual('x')['verdict'], 'No path: no pathing request')

    def test_door(self):
        mem = Memory()
        square_world(mem)
        base = 0x45000
        door = bytearray(0x60)
        struct.pack_into('<I', door, 0x0C, 0xD00D)
        struct.pack_into('<I', door, nm.REF_BASE, base)
        struct.pack_into('<I', door, nm.REF_CELL, CELL)
        mem.put(DOOR, door)
        b = bytearray(0x88)
        b[4] = nm.FORM_TYPE_DOOR
        b[nm.DOOR_FLAGS] = nm.DOOR_MINIMAL_USE
        mem.put(base, b)
        mem.values = lambda exprs, ptr: [1, 50, 0, 3]
        mem.extra_data = lambda ref, _resolved=None: {'entries': []}
        out = tools(mem).door('door')
        self.assertIn('problem', out['verdict'])
        self.assertTrue(out['locked'])
        self.assertTrue(out['minimalUse'])
        self.assertEqual(out['openState'], 'closed')
        self.assertEqual(out['navmeshes'][0]['doorPortalTriangles'], [1])
        self.assertEqual(out['navmeshes'][0]['closedDoorTriangles'], [1])
        self.assertIn('Locked', out['reason'])
        self.assertNotIn('No loaded navmesh', out['reason'])

    def test_door_portal_from_the_navmesh_info_when_the_array_is_empty(self):
        # live check 2026-11-30 (saloon mesh 0010A1DA): the portal array (+0x58) was empty, the NavMeshInfo listed
        # the doors (+0x40 array) and the portal triangles kept flag 0x400
        mem = Memory()
        square_world(mem)
        mesh = bytearray(mem.reads([(MESH, nm.NM_SIZE)])[0])
        struct.pack_into('<III', mesh, nm.NM_DOOR_PORTALS + 4, 0, 0, 0)
        mem.put(MESH, mesh)
        info = bytearray(nm.INFO_SIZE)
        struct.pack_into('<II', info, nm.INFO_DOORS, INFO + 0x100, 1)
        mem.put(INFO, info)
        mem.put(INFO + 0x100, struct.pack('<I', DOOR))
        t1 = struct.pack('<6HI', 0, 2, 3, 0, 0xFFFF, 0xFFFF, nm.TRI_DOOR_PORTAL)
        mem.put(TRIS, mem.reads([(TRIS, 16)])[0] + t1)
        base = 0x45000
        door = bytearray(0x60)
        struct.pack_into('<I', door, 0x0C, 0xD00D)
        struct.pack_into('<I', door, nm.REF_BASE, base)
        struct.pack_into('<I', door, nm.REF_CELL, CELL)
        struct.pack_into('<3f', door, nm.REF_POS, 10, 90, 10)
        mem.put(DOOR, door)
        b = bytearray(0x88)
        b[4] = nm.FORM_TYPE_DOOR
        mem.put(base, b)
        mem.values = lambda exprs, ptr: [0, 0, 0, 3]
        mem.extra_data = lambda ref, _resolved=None: {'entries': [{'type': 0x2B, 'teleportData': None}]}
        out = tools(mem).door('door')
        row = out['navmeshes'][0]
        self.assertTrue(row['listedByNavMeshInfo'])
        self.assertEqual(row['doorPortalTriangles'], [1])
        self.assertIn('0x400', row['portalTrianglesFrom'])
        self.assertNotIn('No loaded navmesh', out['reason'])
        tri = tools(mem).navmesh(position=[20, 80, 15])['triangle']
        self.assertEqual(tri['doorPortal'], {'formId': '%08X' % DOOR})
        self.assertIn('NavMeshInfo', tri['doorPortalFrom'])


class RicherReasons(unittest.TestCase):
    def test_door_state_request_type_and_z(self):
        from fnv_mcp.fnv_engine_ai import EngineAITools
        mem = Memory()
        actor, mover, req, handler = 0x100, 0x7000, 0x8000, 0x9000
        mem.put(actor + 0x30, struct.pack('<3f', 0, 0, 0))
        mem.put(actor + 0x190, struct.pack('<I', mover))
        m = bytearray(0x88)
        struct.pack_into('<III', m, 0x1C, req, 0, handler)
        struct.pack_into('<i', m, 0x6C, 7)
        struct.pack_into('<I', m, 0x2C, 0xD00D)
        mem.put(mover, m)
        r = bytearray(0xB0)
        struct.pack_into('<3f', r, 0x34 + 4, 10, 10, 900)
        struct.pack_into('<f', r, 0x70, 64.0)
        mem.put(req, r)
        h = bytearray(0xE4)
        struct.pack_into('<i', h, 0xC8, 2)
        struct.pack_into('<i', h, 0xD0, 2)
        struct.pack_into('<i', h, 0xD4, 2)
        struct.pack_into('<f', h, 0x78, 0.5)
        mem.put(handler, h)
        mem.classes.update({req: 'PathingRequestFlee', handler: 'DetailedActorPathHandler'})
        t = object.__new__(EngineAITools)
        t.agent = SimpleNamespace(live=mem)
        t._actor = lambda a: {'ptr': actor, 'formId': '0000AAAA'}
        t._names = lambda ptrs: (lambda x: None)
        t._describe = lambda ptrs: {}
        out = t.pathing('x')
        self.assertEqual(list(out)[:2], ['verdict', 'reason'])
        self.assertEqual(out['request']['type'], {'number': 3, 'name': 'flee'})
        self.assertEqual(out['request']['goalZTolerance'], 64.0)
        self.assertEqual(out['handler']['door']['state'], 'refused')
        self.assertEqual(out['handler']['door']['wantedDoor'], '0000D00D')
        self.assertEqual(out['handler']['avoidDetect'], 0.5)
        why = ' '.join(out['why'])
        self.assertIn('Activate refused', why)
        self.assertIn('Z tolerance', why)
        self.assertIn('waiting for another actor', why)
        self.assertIsNone(out['failureCode'])


class WarningsAndRender(unittest.TestCase):
    def test_pathing_warning_sentences(self):
        self.assertIn('failure code 2', nm.pathing_warning(
            'PATHFINDING: Actor Bob failed pathing due to goal Z difference 600.0, being too large'))
        self.assertIn('door', nm.pathing_warning('NavMeshInfo 0001, Could not find Door 0002 referenced by NavMeshInfo'))
        self.assertIsNone(nm.pathing_warning('MODELS: missing file foo.nif'))

    def test_the_preset_filters_rows(self):
        from fnv_mcp.fnv_warnings import _preset
        rows = [{'text': 'PATHFINDING: Actor X is using a stale path (the navmesh changed), forcing a failure'},
                {'text': 'SCRIPTS: something else'}]
        out = _preset(rows, 'pathing')
        self.assertEqual(len(out), 1)
        self.assertIn('LoadGame', out[0]['answer'])
        self.assertEqual(_preset(rows, None), rows)
        with self.assertRaises(ValueError):
            _preset(rows, 'other')

    def test_render_has_the_pathing_toggles(self):
        from fnv_mcp import fnv_render
        self.assertEqual(fnv_render.TOGGLES['navmesh'][:2], ('ToggleNavMesh', 0x011D6EC4))
        self.assertEqual(fnv_render.TOGGLES['pathing_info'][0], 'TogglePathingInfoFunction')
        self.assertIn('obstacles', fnv_render.ENGINE_TOGGLES)

    def test_navmesh_toggle_is_refused_while_the_nav_root_is_null(self):
        # live check 2026-11-30: the shipped game leaves xspNavRoot 0x011D6E5C null and ToggleNavMesh then crashes
        from fnv_mcp.fnv_render import RenderTools, NAV_ROOT
        mem = Memory()
        mem.journal = SimpleNamespace(add=lambda e: e)
        mem.changing = lambda reason: None
        mem.console = lambda line: self.fail('the console must not run: %s' % line)
        mem.in_game = lambda: None
        mem.u32s = lambda addrs: [0 for _ in addrs]
        with self.assertRaises(ConvError) as ctx:
            RenderTools(mem).toggle('navmesh')
        self.assertEqual(ctx.exception.code, 'NOT_AVAILABLE')
        self.assertEqual(NAV_ROOT, 0x011D6E5C)

    def test_obstacles_toggle_needs_allow_unproven_and_flips_the_flag(self):
        from fnv_mcp.fnv_render import RenderTools
        mem = Memory()
        mem.journal = SimpleNamespace(add=lambda e: e)
        mem.changing = lambda reason: None
        with self.assertRaises(ConvError) as ctx:
            RenderTools(mem).toggle('obstacles')
        self.assertEqual(ctx.exception.code, 'UNPROVEN_FUNCTION')
        out = RenderTools(mem).toggle('obstacles', 'on', allow_unproven=True)
        self.assertTrue(out['verdict'].startswith('DrawObstacles(1)'))
        call = [c for c in mem.calls if c[0] == 'call' and c[1] == '6c5460'][0]
        self.assertEqual(call[2:], ('vg', '70000', '0', '1'))



class ObstaclesGate(unittest.TestCase):
    def test_obstacles_with_allow_unproven_is_act(self):
        # final review I3: the unproven GetInstance call needs engine_control full; plain obstacles reads
        from fnv_mcp.fnv_live_tools import MUTATING_ACTIONS, gated_kind
        self.assertIn('obstacles_engine', MUTATING_ACTIONS['fnv_pathing'])
        self.assertNotIn('obstacles', MUTATING_ACTIONS['fnv_pathing'])
        self.assertEqual(gated_kind('fnv_pathing', 'obstacles_engine', 'read'), 'act')
        self.assertEqual(gated_kind('fnv_pathing', 'obstacles', 'read'), 'read')


if __name__ == '__main__':
    unittest.main()
