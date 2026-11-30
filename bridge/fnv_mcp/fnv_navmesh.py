"""fnv_pathing navmesh, scan, door, virtual and obstacles (TOOL-BUILD-PLAN task 1: R6, R9, R26, R27, R33, R34), and
the pathing preset of fnv_warnings (R5).

Everything here reads the game: the navmeshes of the loaded cells are walked in memory (layouts from the decomp's
FNV_STATIC_ASSERTs, matching commonlibnv and xNVSE), and the one engine call, NavMesh::FindTriangleForLocation
(proven), is a read-only cross-check of the triangle this module finds itself. The facts it relies on, with their
proof and live status, are fnv_facts.PATHING_FACTS. `triangle_at(live, point)` is the plain lookup other code
(fnv_pathing route) may reuse.
"""
import math
import struct
import time

from .fnv_conv import ConvError, page, resolve_ref, verdict

# ------------------------------------------------------------------ layouts (fnv_facts.PATHING_FACTS)
G_TES = 0x011DEA10
TES_GRID, TES_INTERIOR, TES_INTERIOR_BUFFER, TES_EXTERIOR_BUFFER = 0x08, 0x34, 0x38, 0x3C
SETTING_INTERIOR_BUFFER, SETTING_EXTERIOR_BUFFER = 0x011C3E38, 0x011C3C90
REF_BASE, REF_POS, REF_CELL = 0x20, 0x30, 0x40
CELL_DATA, CELL_NAVMESHES, CELL_WORLD = 0x48, 0x64, 0xC0
CELL_SIZE = 4096.0
NM_CELL, NM_VERTS, NM_TRIS, NM_EDGE_INFO, NM_DOOR_PORTALS, NM_CLOSED_DOORS = 0x24, 0x28, 0x38, 0x48, 0x58, 0x68
NM_OBSTACLE_MAP, NM_AVOID_NODES, NM_INFO, NM_SIZE = 0xE0, 0xF4, 0x104, 0x108
# INFO_DOORS: buffer and count of the door list, a BSSimpleArray<TESObjectREFR*> at +0x44 (decomp; live 2026-11-30:
# 3 door refs at +0x48/+0x4C and the navmesh pointer at +0x54 on the saloon mesh 0010A1DA).
INFO_FLAGS, INFO_DOORS, INFO_SIZE = 0x08, 0x48, 0x5C
INFO_DISABLED = 0x10                  # NavMeshInfo::GetDisabled 0x0068F320 (proven)
TRI_SKIPPED, TRI_CLOSED_DOOR, TRI_RENDER_200 = 0x20, 0x1000, 0x200
# 0x400: a door-portal triangle (NavMesh::LoadForm clears it with the NVDP entry when the door is missing). Live
# check 2026-11-30: the saloon mesh 0010A1DA kept the flag on its three NVDP triangles (34, 46, 68) while its door
# portal array (+0x58) was empty; the doors are then only in the NavMeshInfo door list (+0x44 array, INFO_DOORS).
TRI_DOOR_PORTAL = 0x400
EDGE_TYPES = {0: 'portal', 1: 'ledge up', 2: 'ledge down', 3: 'enable/disable portal'}
AVOID_TYPES = {0: 'sphere', 1: 'cylinder', 2: 'actor sphere'}
FIND_TRIANGLE = 0x00696A50            # NavMesh::FindTriangleForLocation (proven), thiscall (const NiPoint3*, filter)
OBSTACLE_MANAGER = 0x006C0720         # NavMeshObstacleManager::GetInstance (commonlibnv; not in fnvsym)
MANAGER_FORM_MAP = 0x1C               # NiTMap<form id, NiPointer<ReferenceObstacleArray>> (commonlibnv)
OBSTACLE_PARENT, OBSTACLE_BOX, OBSTACLE_AABB, OBSTACLE_ACTIVE, OBSTACLE_NAVMESHES = 0x08, 0x40, 0x58, 0x74, 0x78
MOVER, MOVER_REQUEST, MOVER_SOLUTION, MOVER_HANDLER = 0x190, 0x1C, 0x20, 0x24
PROCESS, PROCESS_LEVEL = 0x68, 0x28
PROCESS_LEVELS = {0: 'high', 1: 'middle high', 2: 'middle low', 3: 'low'}
BASE_ACTOR_FLAGS, ESSENTIAL = 0x34, 0x02
DOOR_FLAGS, DOOR_MINIMAL_USE = 0x84, 0x08     # TESObjectDOOR cFlags; IsMinimalUse 0x00518000 (proven)
FORM_TYPE_DOOR = 0x1C
OPEN_STATES = {0: 'none', 1: 'open', 2: 'opening', 3: 'closed', 4: 'closing'}
SCRATCH = 0xC00                       # agent scratch offset, 12 bytes (others: 0x200..0x800, 0xC40 pathact, 0xE80 render, 0xF00)
READ_CHUNK = 0x8000
MAX_TRIANGLES = 20000
ZMAX = 512.0                          # nearest-triangle answers and the triangle_at zmax override
# FindTriangleForLocation 0x00696A50: a triangle is under the point when the point is at most 64 above it (the double
# at 0x010240C0, read live 2026-11-30: 64.0) and at most 180 below it; a triangle within 40 wins at once. Live
# 2026-11-30 in Goodsprings: with a plain 512 window this reading picked triangles 180 below and 350 above the
# point that the engine rejects (engineAgrees false at 9 of 38 points).
Z_ABOVE, Z_BELOW = 64.0, 180.0


def _f(raw, off):
    return struct.unpack_from('<f', raw, off)[0]


def _r(x, n=1):
    return None if x is None or not math.isfinite(x) else round(x, n)


def _hex(p):
    return '0x%08X' % p if p else None


def read_big(live, address, size):
    """Bytes at address, read in chunks the companion accepts (READ_MAX is 64 KB). None when any chunk fails."""
    if not address or size <= 0:
        return b''
    spans = [(address + o, min(READ_CHUNK, size - o)) for o in range(0, size, READ_CHUNK)]
    parts = live.reads(spans)
    if any(p is None for p in parts):
        return None
    return b''.join(parts)


def simple_array(raw, off):
    """BSSimpleArray {vtable, buffer, size, capacity} at off: (buffer, size)."""
    buf, size = struct.unpack_from('<II', raw, off + 4)
    return buf, size


# ------------------------------------------------------------------ cells
def cell_info(live, cell):
    """{'ptr', 'interior', 'grid': (x, y) or None} of a cell pointer (worldspace at +0xC0, exterior data at +0x48)."""
    raw = live.reads([(cell, 0xC4)])[0]
    if raw is None:
        return {'ptr': cell, 'interior': None, 'grid': None}
    world = struct.unpack_from('<I', raw, CELL_WORLD)[0]
    grid = None
    if world:
        data = struct.unpack_from('<I', raw, CELL_DATA)[0]
        xy = live.reads([(data, 8)])[0] if data else None
        grid = struct.unpack('<ii', xy) if xy else None
    return {'ptr': cell, 'interior': not world, 'grid': grid, 'world': world}


def loaded_cells(live):
    """Cell pointers the game holds, with why: the loaded exterior grid, the current interior and both cell buffers
    (the same TES layout fnv_cell_grid reads). A cell in this list is "buffered" (TES::IsCellBuffered)."""
    tes = live.u32s([G_TES])[0]
    if not tes:
        return []
    t = live.reads([(tes, 0x40)])[0] or bytes(0x40)
    grid_arr, = struct.unpack_from('<I', t, TES_GRID)
    interior, ibuf, ebuf = struct.unpack_from('<III', t, TES_INTERIOR)
    out = []
    if grid_arr:
        g = live.reads([(grid_arr, 0x14)])[0]
        if g:
            dim, arr = struct.unpack_from('<II', g, 0x0C)
            if arr and 0 < dim <= 15:
                for c in live.u32s([arr + 4 * i for i in range(dim * dim)]):
                    if c:
                        out.append((c, 'loaded grid'))
    if interior:
        out.append((interior, 'current interior'))
    counts = live.u32s([SETTING_INTERIOR_BUFFER + 4, SETTING_EXTERIOR_BUFFER + 4])
    for base, n, why in ((ibuf, counts[0], 'interior buffer'), (ebuf, counts[1], 'exterior buffer')):
        if base and n and n < 512:
            for c in live.u32s([base + 4 * i for i in range(n)]):
                if c and all(c != o for o, _ in out):
                    out.append((c, why))
    return out


def cell_navmeshes(live, cell):
    """The NavMesh pointers of a loaded cell (TESObjectCELL +0x64: NavMeshArray*, a BSSimpleArray of NavMeshPtr)."""
    arr = live.u32s([cell + CELL_NAVMESHES])[0]
    if not arr:
        return []
    head = live.reads([(arr, 16)])[0]
    if not head:
        return []
    buf, size = simple_array(head, 0)
    if not buf or not 0 < size < 256:
        return []
    return [p for p in live.u32s([buf + 4 * i for i in range(size)]) if p]


# ------------------------------------------------------------------ navmesh
class Mesh:
    """One NavMesh read from memory: header fields and (with geometry) its vertices and triangles."""

    def __init__(self, ptr):
        self.ptr = ptr
        self.cell = self.info = self.obstacle_map = 0
        self.info_flags = None
        self.verts, self.tris, self.edge_info, self.door_portals, self.closed_doors, self.avoid = [], [], [], [], [], []
        self.info_doors = []
        self.counts = {}
        self.form_id = None

    @property
    def disabled(self):
        return None if self.info_flags is None else bool(self.info_flags & INFO_DISABLED)

    def vertex(self, i):
        return self.verts[i] if 0 <= i < len(self.verts) else None


def read_navmesh(live, ptr, geometry=True):
    """A NavMesh at ptr (decomp layout, FNV_STATIC_ASSERT sizeof 264). geometry=False reads only the header and the
    small arrays (door portals, closed doors, edge links)."""
    raw = live.reads([(ptr, NM_SIZE)])[0]
    if raw is None:
        return None
    m = Mesh(ptr)
    m.form_id = '%08X' % struct.unpack_from('<I', raw, 0x0C)[0]
    m.cell, = struct.unpack_from('<I', raw, NM_CELL)
    m.obstacle_map, = struct.unpack_from('<I', raw, NM_OBSTACLE_MAP)
    m.info, = struct.unpack_from('<I', raw, NM_INFO)
    arrays = {name: simple_array(raw, off) for name, off in (
        ('verts', NM_VERTS), ('tris', NM_TRIS), ('edge_info', NM_EDGE_INFO), ('door_portals', NM_DOOR_PORTALS),
        ('closed_doors', NM_CLOSED_DOORS), ('avoid', NM_AVOID_NODES))}
    m.counts = {k: v[1] for k, v in arrays.items()}
    if m.info:
        info = live.reads([(m.info, INFO_SIZE)])[0]
        m.info_flags = struct.unpack_from('<I', info, INFO_FLAGS)[0] if info else None
        if info:
            dbuf, dn = struct.unpack_from('<II', info, INFO_DOORS)
            if dbuf and 0 < dn <= 256:
                draw = live.reads([(dbuf, dn * 4)])[0]
                m.info_doors = [p for p in struct.unpack('<%dI' % dn, draw) if p] if draw else []
    stride = {'verts': 12, 'tris': 16, 'edge_info': 12, 'door_portals': 8, 'closed_doors': 8, 'avoid': 40}
    wanted = ['edge_info', 'door_portals', 'closed_doors'] + (['verts', 'tris', 'avoid'] if geometry else [])
    for name in wanted:
        buf, n = arrays[name]
        if not buf or not 0 < n <= MAX_TRIANGLES * 3:
            continue
        data = read_big(live, buf, n * stride[name])
        if not data:
            continue
        s = stride[name]
        rows = [data[k * s:(k + 1) * s] for k in range(n)]
        if name == 'verts':
            m.verts = [struct.unpack('<3f', r) for r in rows]
        elif name == 'tris':
            m.tris = [struct.unpack('<6HI', r) for r in rows]
        elif name == 'edge_info':
            m.edge_info = [struct.unpack('<iIH', r[:10]) for r in rows]
        elif name == 'door_portals':
            m.door_portals = [struct.unpack('<IH', r[:6]) for r in rows]
        elif name == 'closed_doors':
            m.closed_doors = [struct.unpack('<IH', r[:6]) for r in rows]
        else:
            m.avoid = [struct.unpack('<3f3fffiH', r[:38]) for r in rows]
    return m


def triangle_z(mesh, tri, x, y):
    """(inside, z) of the point (x, y) on triangle index tri: barycentric in XY, z on the triangle's plane."""
    a, b, c = (mesh.vertex(i) for i in mesh.tris[tri][:3])
    if None in (a, b, c):
        return False, None
    det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    if abs(det) < 1e-9:
        return False, None
    l1 = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / det
    l2 = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / det
    l3 = 1.0 - l1 - l2
    eps = -1e-4
    inside = l1 >= eps and l2 >= eps and l3 >= eps
    return inside, l1 * a[2] + l2 * b[2] + l3 * c[2]


def find_triangle(mesh, point, zmax=None):
    """The triangle under point as the engine picks it (FindTriangleForLocation 0x00696A50): skip flag 0x20, the
    containing triangle nearest in height with the point from Z_BELOW under it to Z_ABOVE over it (zmax: the same
    window both ways instead). Returns (index, z) or (None, None)."""
    x, y, z = point
    best, best_z, best_d = None, None, None
    for i, t in enumerate(mesh.tris):
        if t[6] & TRI_SKIPPED:
            continue
        inside, tz = triangle_z(mesh, i, x, y)
        if not inside:
            continue
        dz = z - tz
        ok = abs(dz) <= zmax if zmax is not None else -Z_BELOW <= dz <= Z_ABOVE
        d = abs(dz)
        if ok and (best_d is None or d < best_d):
            best, best_z, best_d = i, tz, d
    return best, best_z


def edge_rows(mesh, tri):
    """The three edges of a triangle: neighbour or link (edge flag bit i: the neighbour field indexes the edge extra
    info), and its cover data (GetEdgeCoverData 0x00691040: 6 bits per edge from bit 16)."""
    t = mesh.tris[tri]
    flags = t[6]
    rows = []
    for e in range(3):
        a, b = mesh.vertex(t[e]), mesh.vertex(t[(e + 1) % 3])
        bits = (flags >> (16 + 6 * e)) & 0x3F
        row = {'edge': e, 'from': [_r(v) for v in a] if a else None, 'to': [_r(v) for v in b] if b else None,
               'cover': {'level': bits & 15, 'left': bool(bits & 16), 'right': bool(bits & 32)} if bits else None}
        n = t[3 + e]
        if flags & (1 << e):
            info = mesh.edge_info[n] if n != 0xFFFF and n < len(mesh.edge_info) else None
            row.update(connected=info is not None, neighbour=None,
                       link={'type': EDGE_TYPES.get(info[0], info[0]), 'navmeshInfo': _hex(info[1]),
                             'triangle': info[2]} if info else None)
        else:
            row.update(connected=n != 0xFFFF, neighbour=None if n == 0xFFFF else n, link=None)
        rows.append(row)
    return rows


def triangle_flags(flags):
    names = []
    if flags & TRI_SKIPPED:
        names.append('0x20 (skipped by the triangle lookup)')
    if flags & TRI_RENDER_200:
        names.append('0x200 (own colour in the navmesh draw; meaning not named)')
    if flags & TRI_DOOR_PORTAL:
        names.append('0x400 door portal')
    if flags & TRI_CLOSED_DOOR:
        names.append('0x1000 closed door')
    return names


def triangle_at(live, point, cells=None, zmax=None):
    """The navmesh triangle under point (x, y, z) in the loaded world: searches the given cell pointers, else the
    current interior, else the exterior cell holding the point and its neighbours. Returns
    {'mesh': Mesh, 'triangle': index, 'height': z, 'dz': point z - height, 'cell': ptr} or None, and the meshes
    searched: (hit or None, [Mesh...])."""
    if cells is None:
        cells = candidate_cells(live, point)
    searched = []
    for cell in cells:
        for ptr in cell_navmeshes(live, cell):
            mesh = read_navmesh(live, ptr)
            if mesh is None:
                continue
            searched.append(mesh)
            tri, z = find_triangle(mesh, point, zmax)
            if tri is not None:
                return {'mesh': mesh, 'triangle': tri, 'height': z, 'dz': point[2] - z, 'cell': cell}, searched
    return None, searched


def candidate_cells(live, point):
    """Cells to search for a point: the current interior, else the loaded exterior cell holding it, then its loaded
    neighbours."""
    loaded = [c for c, _ in loaded_cells(live)]
    tes = live.u32s([G_TES])[0]
    interior = live.u32s([tes + TES_INTERIOR])[0] if tes else 0
    if interior:
        return [interior]
    gx, gy = math.floor(point[0] / CELL_SIZE), math.floor(point[1] / CELL_SIZE)
    scored = []
    for c in loaded:
        info = cell_info(live, c)
        if info['interior'] or not info['grid']:
            continue
        d = max(abs(info['grid'][0] - gx), abs(info['grid'][1] - gy))
        if d <= 1:
            scored.append((d, c))
    return [c for _, c in sorted(scored)]


def centroid(mesh, i):
    vs = [mesh.vertex(k) for k in mesh.tris[i][:3]]
    if None in vs:
        return None
    return tuple(sum(v[a] for v in vs) / 3 for a in range(3))


def portal_owner(mesh, door_places):
    """{triangle: door pointer} for the door-portal triangles (flag 0x400): from the door portal array (+0x58)
    when it has them, else each flagged triangle given to the nearest door of door_places {door ptr: (x, y, z)}
    (the NavMeshInfo doors; live check 2026-11-30, see TRI_DOOR_PORTAL)."""
    owners = {t: d for d, t in mesh.door_portals}
    if not door_places:
        return owners
    for i, t in enumerate(mesh.tris):
        if i in owners or not t[6] & TRI_DOOR_PORTAL:
            continue
        c = centroid(mesh, i)
        if c is not None:
            owners[i] = min(door_places, key=lambda d: math.dist(c[:2], door_places[d][:2]))
    return owners


def nearest_triangle(mesh, point):
    """(index, xy distance) of the triangle centre nearest the point, for "no navmesh here" answers."""
    best = (None, None)
    for i, t in enumerate(mesh.tris):
        vs = [mesh.vertex(k) for k in t[:3]]
        if None in vs:
            continue
        cx, cy = sum(v[0] for v in vs) / 3, sum(v[1] for v in vs) / 3
        d = math.hypot(point[0] - cx, point[1] - cy)
        if best[1] is None or d < best[1]:
            best = (i, d)
    return best


def walk_nimap(live, map_ptr, limit=4096):
    """NiTMap {vtable, hashSize +4, buckets +8, count +0xC}; items {next, key, value}: [(key, value)]."""
    head = live.reads([(map_ptr, 16)])[0] if map_ptr else None
    if not head:
        return []
    size, buckets, count = struct.unpack_from('<III', head, 4)
    if not buckets or not 0 < size <= 0x10000 or count > 0x100000:
        return []
    out, seen = [], set()
    pending = [p for p in (live.u32s([buckets + 4 * i for i in range(size)]) if count else []) if p]
    while pending and len(out) < limit:
        raws = live.reads([(p, 12) for p in pending])
        nxt = []
        for p, raw in zip(pending, raws):
            if raw is None or p in seen:
                continue
            seen.add(p)
            n, key, value = struct.unpack('<III', raw)
            out.append((key, value))
            if n:
                nxt.append(n)
        pending = nxt
    return out[:limit]


# ------------------------------------------------------------------ warnings preset (R5)
PATHING_WARNINGS = [
    ('is using a stale path', 'The navmesh changed under a saved path, so the engine failed it on load '
                              '(ActorMover::LoadGame 0x009DF3D0): fnv_pathing action=actor shows the new path.'),
    ('failed pathing due to goal Z difference', 'The goal is too far above or below the navmesh (failure code 2): '
                                                'fnv_pathing action=actor shows the Z reason, action=navmesh at the goal '
                                                'shows the mesh height.'),
    ('check teleport marker', 'A teleport door left the actor away from the next path node: check the door\'s '
                              'teleport marker with fnv_pathing action=door.'),
    ('Unknown pathing request type', 'A pathing request of an unknown type was built (PathingRequest::'
                                     'CreateRequestForType 0x006E2F80): a mod or script set a bad type.'),
    ('Could not find Door', 'A navmesh names a door that does not exist: fnv_pathing action=door on the door, '
                            'action=navmesh ref=<cell> for the mesh.'),
    ('bad navmesh grid', 'The navmesh grid is broken: touch and resave the navmesh in the GECK; fnv_pathing '
                         'action=navmesh ref=<cell> shows its triangles.'),
    ('Did not find matching NavMeshInfo', 'A navmesh has no NavMeshInfo (a plugin is missing its navmesh info '
                                          'map entry): finalize the navmesh in the GECK.'),
    ('Could not find parent cell', 'A navmesh names a cell that does not exist (a deleted or missing cell).'),
    ('DisableNavMesh Script Function', 'A script called DisableNavMesh on a navmesh that was not found.'),
    ('reconnect portals', 'The obstacle manager hit a bad triangle while cutting the navmesh: fnv_pathing '
                          'action=obstacles shows what cuts it.'),
    ('PATHFINDING', 'An engine pathfinding warning: fnv_pathing action=scan finds stuck actors nearby.'),
    ('navmesh', 'An engine navmesh warning: fnv_pathing action=navmesh shows the mesh.'),
]


def pathing_warning(text):
    """The sentence for a warning line that is about pathing or navmeshes, else None (first match wins)."""
    low = text.lower()
    for needle, sentence in PATHING_WARNINGS:
        if needle.lower() in low:
            return sentence
    return None


# ------------------------------------------------------------------ the actions
class NavmeshTools:
    def __init__(self, agent, engine_ai):
        self.agent = agent
        self.engine_ai = engine_ai

    @property
    def live(self):
        return self.agent.live

    def _names(self, pointers):
        return self.engine_ai._names(pointers)

    def _ref_place(self, r):
        raw = self.live.reads([(r['ptr'], 0x44)])[0]
        if raw is None:
            raise ConvError('UNREADABLE', 'Cannot read the reference %s' % r.get('formId'))
        return struct.unpack_from('<3f', raw, REF_POS), struct.unpack_from('<I', raw, REF_CELL)[0], \
            struct.unpack_from('<I', raw, REF_BASE)[0]

    def _door_places(self, mesh):
        places = {}
        for d in mesh.info_doors[:64]:
            try:
                places[d] = self._ref_place({'ptr': d})[0]
            except ConvError:
                continue
        return places

    def _portals(self, mesh):
        """{triangle: door ptr}, and whether it came from the NavMeshInfo doors (the array was empty)."""
        if mesh.door_portals or not mesh.info_doors:
            return {t: d for d, t in mesh.door_portals}, False
        return portal_owner(mesh, self._door_places(mesh)), True

    def _is_cell(self, spec):
        self.live.in_game()
        c = resolve_ref(self.live, spec)
        return (self.live.form_ids([c['ptr']])[0] or {}).get('formType') == 0x39

    def _cell(self, spec):
        c = resolve_ref(self.live, spec)
        if (self.live.form_ids([c['ptr']])[0] or {}).get('formType') != 0x39:
            raise ConvError('INVALID_ARGUMENT', '%s is not a cell (form type 0x39).' % spec)
        return c

    def _engine_triangle(self, mesh, point):
        """The engine's own answer for the triangle under point: FindTriangleForLocation (proven, read-only).
        Returns the triangle, None (the engine found none) or ('unavailable', why): the check did not run, so it says
        nothing about the layout. The mesh pointer was read earlier in this call, so it is checked again just before
        the call (its cell still lists it, its vtable is still a NavMesh), and the call runs guarded: a stale pointer
        returns a fault instead of crashing the game."""
        try:
            if mesh.cell and mesh.ptr not in cell_navmeshes(self.live, mesh.cell):
                return 'unavailable', 'its cell no longer lists the navmesh (the cell unloaded or changed)'
            cls = (self.live.rtti([mesh.ptr]).get(mesh.ptr) or {}).get('class')
            if cls != 'NavMesh':
                return 'unavailable', 'the navmesh pointer no longer has a NavMesh vtable (%s)' % cls
            buf = self.agent._buffer() + SCRATCH
            ops = [('wr', '%x' % buf, struct.pack('<3f', *point).hex()),
                   ('call', '%x' % FIND_TRIANGLE, 'ig', '%x' % mesh.ptr, '0', '%x' % buf, '0')]
            reply = self.live.link.batch(ops)[1]
            if not reply.get('ok') or reply.get('fault'):
                return 'unavailable', 'the guarded call failed: %s' % (reply.get('fault') or reply.get('error'))
            tri = int(reply['eax'], 16) & 0xFFFF
            return None if tri == 0xFFFF else tri
        except Exception as e:  # noqa: BLE001 - a cross-check only
            return 'unavailable', 'the call could not be made: %s' % e

    # ============================================================== navmesh (R6 + R34)
    def navmesh(self, position=None, ref=None, cell=None, radius=None, limit=50, offset=0):
        self.live.in_game()
        radius = 512.0 if radius is None else float(radius)
        if cell and position is None and ref is None:
            return self._cell_summary(self._cell(cell), limit, offset)
        actor_request = None
        if position is not None:
            point = tuple(float(v) for v in (position.values() if isinstance(position, dict) else position))
            cells = [self._cell(cell)['ptr']] if cell else None
            where = 'the point'
        else:
            r = resolve_ref(self.live, ref or 'player')
            point, parent, _ = self._ref_place(r)
            cells = [self._cell(cell)['ptr']] if cell else ([parent] if parent else None)
            where = r.get('formId') or ref
            actor_request = self._actor_request(r['ptr'])
        hit, searched = triangle_at(self.live, point, cells)
        if cells is not None and hit is None and not cell:
            # the reference's own cell may not hold the mesh under it (a point near a cell border): try the neighbours
            hit2, more = triangle_at(self.live, point)
            hit, searched = hit2 or hit, searched + [m for m in more if all(m.ptr != s.ptr for s in searched)]
        uses = ['NavMesh layout (decomp FNV_STATIC_ASSERT sizeof 264; commonlibnv agrees)',
                'TESObjectCELL +0x64 NavMeshArray (xNVSE STATIC_ASSERT, commonlibnv)',
                'NavMeshTriangle edge and cover bits (IsEdgeFlagSet 0x0068F1D0, GetEdgeCoverData 0x00691040, proven)',
                'NavMesh::FindTriangleForLocation 0x00696A50 (proven) as a cross-check']
        pt = [_r(v) for v in point]
        if hit is None:
            return self._no_mesh(pt, where, searched, uses)
        mesh, tri = hit['mesh'], hit['triangle']
        t = mesh.tris[tri]
        owners, by_info = {k: d for d, k in mesh.door_portals}, False
        if tri not in owners and t[6] & TRI_DOOR_PORTAL:
            owners, by_info = self._portals(mesh)
        door = owners.get(tri)
        names = self._names([mesh.cell] + ([door] if door else []))
        closed = next((f for f, k in mesh.closed_doors if k == tri), None)
        engine_tri = self._engine_triangle(mesh, point)
        engine_why = engine_tri[1] if isinstance(engine_tri, tuple) else None
        if engine_why:
            engine_tri = None
        tri_out = {'index': tri, 'height': _r(hit['height'], 2), 'pointAbove': _r(hit['dz'], 2),
                   'vertices': [[_r(v) for v in mesh.vertex(k)] for k in t[:3] if mesh.vertex(k)],
                   'flags': '0x%08X' % t[6], 'flagNames': triangle_flags(t[6]), 'edges': edge_rows(mesh, tri),
                   'doorPortal': names(door) if door else None,
                   'doorPortalFrom': ('the nearest NavMeshInfo door (the door portal array is empty)' if by_info
                                      else 'the door portal array') if door else None,
                   'closedDoor': ('%08X' % closed) if closed is not None else None}
        open_edges = [e['edge'] for e in tri_out['edges'] if not e['connected']]
        reasons = []
        if mesh.disabled:
            reasons.append('The navmesh is disabled (NavMeshInfo flag 0x10, DisableNavMesh): no path uses it.')
        if open_edges:
            reasons.append('Edges %s of this triangle connect to nothing: the mesh ends there.'
                           % ', '.join(map(str, open_edges)))
        if t[6] & TRI_CLOSED_DOOR:
            reasons.append('A closed-door triangle: actors that cannot open doors stop here.')
        if isinstance(engine_tri, int) and engine_tri != tri:
            reasons.append('The engine\'s own lookup picks triangle %d (this reading picked %d).' % (engine_tri, tri))
        cover = self._cover_near(mesh, point, radius)
        avoid = self._avoid_near(mesh, point, radius)
        out = verdict('On navmesh %s, triangle %d: height %.1f (%s is %.1f above it)'
                      % (mesh.form_id, tri, hit['height'], where, hit['dz']),
                      ' '.join(reasons) or 'The triangle is on an enabled navmesh.',
                      point=pt, navmesh=self._mesh_row(mesh, names), triangle=tri_out,
                      engineTriangle=engine_tri, engineAgrees=None if engine_why else engine_tri == tri,
                      engineNote=('The engine cross-check did not run: %s.' % engine_why) if engine_why else None,
                      cover={'radius': radius, **page(cover, limit, offset)},
                      avoidNodes=avoid,
                      losMap=None,
                      losMapNote='The line-of-sight map (PathingLOSMap::Setup 0x006E1500) is built per request on a '
                                 'pathing task and not kept: not readable without a hook.',
                      actorRequest=actor_request, uses=uses)
        return out

    def _mesh_row(self, mesh, names):
        return {'formId': mesh.form_id, 'ptr': _hex(mesh.ptr), 'cell': names(mesh.cell),
                'triangles': mesh.counts.get('tris'), 'vertices': mesh.counts.get('verts'), 'disabled': mesh.disabled,
                'doorPortals': mesh.counts.get('door_portals'), 'infoDoors': len(mesh.info_doors),
                'portalTriangles': sum(1 for t in mesh.tris if t[6] & TRI_DOOR_PORTAL) if mesh.tris else None,
                'closedDoorTriangles': mesh.counts.get('closed_doors'),
                'edgeLinks': mesh.counts.get('edge_info'), 'staticAvoidNodes': mesh.counts.get('avoid')}

    def _no_mesh(self, pt, where, searched, uses):
        if not searched:
            text, reason = 'No navmesh under %s' % where, ('No loaded cell near it has a navmesh (TESObjectCELL '
                                                          '+0x64 empty): NPCs cannot path here. Build and finalize a '
                                                          'navmesh in the GECK.')
            nearest = None
        else:
            best = min(((m,) + nearest_triangle(m, pt) for m in searched), key=lambda b: (b[2] is None, b[2] or 0))
            nearest = {'navmesh': best[0].form_id, 'triangle': best[1], 'distance': _r(best[2])} if best[1] is not None \
                else None
            text = 'No navmesh triangle under %s' % where
            reason = ('%d navmesh(es) nearby, none has a triangle at most %d units under the point or %d over it (the '
                      'engine window)%s.' % (len(searched), Z_ABOVE, Z_BELOW,
                                            '; the nearest triangle centre is %.0f units away' % best[2]
                                            if best[1] is not None else ''))
        return verdict(text, reason, point=pt, navmesh=None, triangle=None, nearest=nearest,
                       searched=[m.form_id for m in searched], uses=uses)

    def _cell_summary(self, c, limit, offset):
        meshes = [m for m in (read_navmesh(self.live, p) for p in cell_navmeshes(self.live, c['ptr'])) if m]
        names = self._names([c['ptr']] + [d for m in meshes for d in m.info_doors or [x for x, _ in m.door_portals]])
        rows = []
        for m in meshes:
            open_edges = sum(1 for i, t in enumerate(m.tris) for e in range(3)
                             if not t[6] & (1 << e) and t[3 + e] == 0xFFFF)
            rows.append({**self._mesh_row(m, names), 'openEdges': open_edges,
                         'doors': [names(d) for d in m.info_doors or [x for x, _ in m.door_portals]][:20],
                         'coverEdges': sum(1 for t in m.tris for e in range(3) if (t[6] >> (16 + 6 * e)) & 15)})
        if not meshes:
            return verdict('Cell %s has no navmesh' % c.get('formId'), 'Its navmesh array (+0x64) is empty or the cell '
                           'is not loaded: NPCs cannot path in it.', cell=names(c['ptr']), **page([], limit, offset))
        disabled = [r['formId'] for r in rows if r['disabled']]
        return verdict('Cell %s has %d navmesh(es), %d triangles' % (c.get('formId'), len(rows),
                                                                     sum(r['triangles'] or 0 for r in rows)),
                       ('Disabled: %s.' % ', '.join(disabled)) if disabled else 'All its navmeshes are enabled.',
                       cell=names(c['ptr']), **page(rows, limit, offset))

    def _cover_near(self, mesh, point, radius):
        rows = []
        for i, t in enumerate(mesh.tris):
            for e in range(3):
                bits = (t[6] >> (16 + 6 * e)) & 0x3F
                if not bits & 15:
                    continue
                a, b = mesh.vertex(t[e]), mesh.vertex(t[(e + 1) % 3])
                if not a or not b:
                    continue
                mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2)
                d = math.dist(mid, point)
                if d <= radius:
                    rows.append({'triangle': i, 'edge': e, 'level': bits & 15, 'left': bool(bits & 16),
                                 'right': bool(bits & 32), 'middle': [_r(v) for v in mid], 'distance': _r(d)})
        rows.sort(key=lambda r: r['distance'])
        return rows

    def _avoid_near(self, mesh, point, radius):
        rows = []
        for n in mesh.avoid:
            pos, rad, kind, tri = n[0:3], n[6], n[8], n[9]
            d = math.dist(pos, point)
            if d <= radius + (rad if math.isfinite(rad) else 0):
                rows.append({'position': [_r(v) for v in pos], 'radius': _r(rad), 'type': AVOID_TYPES.get(kind, kind),
                             'triangle': tri, 'distance': _r(d)})
        rows.sort(key=lambda r: r['distance'])
        return rows[:50]

    def _actor_request(self, ptr):
        """For an actor: the class and goal of its current pathing request (flee, hide, cover and LOS goals)."""
        cls = (self.live.rtti([ptr]).get(ptr) or {}).get('class')
        if cls not in ('Actor', 'Character', 'Creature', 'PlayerCharacter'):
            return None
        mover = self.live.u32s([ptr + MOVER])[0]
        req = self.live.u32s([mover + MOVER_REQUEST])[0] if mover else 0
        if not req:
            return {'class': None, 'goal': None, 'note': 'no pathing request'}
        raw = self.live.reads([(req, 0x5C)])[0] or bytes(0x5C)       # the goal is 12 bytes at +0x38
        goal = struct.unpack_from('<3f', raw, 0x34 + 4)
        none = all(not math.isfinite(v) or abs(v) >= 1e30 for v in goal)
        return {'class': (self.live.rtti([req]).get(req) or {}).get('class'),
                'goal': None if none else [_r(v) for v in goal]}

    # ============================================================== scan (R9)
    def scan(self, radius=None, wait=1.0, limit=50, offset=0):
        self.live.in_game()
        radius = 2000.0 if radius is None else float(radius)
        found = []
        for form_type in (42, 43):
            found += self.live.refs_near(radius, form_type, 60)['refs']
        found = [r for r in found if not r.get('dead') and not r.get('disabled')]
        found.sort(key=lambda r: r['distance'] if r.get('distance') is not None else 1e12)
        found = found[:60]
        states = []
        for r in found:
            try:
                states.append(self.engine_ai.pathing(r['formId']))
            except Exception as e:  # noqa: BLE001 - one bad actor does not end the scan
                states.append({'error': str(e)})
        moved = {}
        if wait and found:
            time.sleep(min(float(wait), 5.0))
            values = []
            for r in found:
                try:
                    values.append(self.live.values(['GetPos X', 'GetPos Y', 'GetPos Z'],
                                                   self.live.resolve(r['formId'])['ptr']))
                except Exception:  # noqa: BLE001
                    values.append(None)
            for r, v in zip(found, values):
                p = r.get('position') or {}
                if v and None not in v and None not in (p.get('x'), p.get('y'), p.get('z')):
                    moved[r['formId']] = math.dist(v, (p['x'], p['y'], p['z']))
            # live check 2026-11-30: an NPC sent behind a locked door stayed "building path" for over a minute and
            # never moved; read those again after the wait
            for i, (r, s) in enumerate(zip(found, states)):
                if (s.get('mover') or {}).get('state') == 'building path':
                    try:
                        again = self.engine_ai.pathing(r['formId'])
                    except Exception:  # noqa: BLE001
                        continue
                    if (again.get('mover') or {}).get('state') == 'building path':
                        states[i] = dict(again, stillBuilding=float(wait))
        rows = []
        for r, s in zip(found, states):
            problems = self._problems(s, moved.get(r['formId']))
            goal = ((s.get('request') or {}).get('destination') or {}).get('position')
            rows.append({'actor': r['formId'], 'name': r.get('name'), 'distance': _r(r.get('distance')),
                         'position': r.get('position'), 'stuck': bool(problems), 'problems': problems,
                         'mover': (s.get('mover') or {}).get('state'),
                         'handler': (s.get('handler') or {}).get('state'),
                         'avoidance': (s.get('handler') or {}).get('avoidance'),
                         'goal': goal, 'moved': _r(moved.get(r['formId'])),
                         **({'error': s['error']} if 'error' in s else {})})
        pairs = self._pairs(rows)
        rows.sort(key=lambda x: (not x['stuck'], x['distance'] if x['distance'] is not None else 1e12))
        stuck = sum(1 for x in rows if x['stuck'])
        return verdict('%d of %d actors within %.0f units have a pathing problem' % (stuck, len(rows), radius),
                       ('%d pair(s) block each other.' % len(pairs)) if pairs else
                       ('No two of them block each other.' if stuck else 'Nothing stuck nearby.'),
                       radius=radius, waited=float(wait or 0), pairs=pairs,
                       **page(rows, limit, offset, brief_fields=['actor', 'name', 'stuck', 'problems']),
                       uses=['xNVSE GetRefs (fnv_refs_near)', 'fnv_pathing action=actor per actor (mover, request, '
                             'handler layouts)', 'positions sampled twice, wait seconds apart'])

    @staticmethod
    def _problems(s, moved):
        if 'error' in s:
            return []
        out = []
        mover, handler = s.get('mover') or {}, s.get('handler') or {}
        if mover.get('state') == 'path failed' or mover.get('pathingFailed'):
            out.append('path failed')
        if handler.get('state') == 'waiting for updated path':
            out.append('waiting for an updated path')
        if handler.get('avoidance') in ('waiting', 'repathing (building)', 'failed'):
            out.append('avoidance %s' % handler['avoidance'])
        # live check 2026-11-30: the static-avoidance byte stays set after the goal is reached (an idle settler
        # read "blocked"): only a handler that is still moving is blocked
        if handler.get('blocked') and handler.get('state') in ('moving', 'moving while waiting',
                                                                 'waiting for updated path'):
            out.append('blocked (static avoidance)')
        if (handler.get('door') or {}).get('state') == 'refused':
            out.append('door refused')
        if s.get('stillBuilding') and (moved is None or moved < 8.0):
            out.append('path still building after %.0f s, not moving (the goal may be unreachable: a locked door, '
                       'no navmesh link; fnv_pathing action=actor on it)' % s['stillBuilding'])
        if moved is not None and moved < 8.0 and mover.get('state') in ('moving', 'path received') \
                and handler.get('state') in ('moving', 'moving while waiting'):
            out.append('not moving (%.0f units) while its path says moving' % moved)
        return out

    @staticmethod
    def _pairs(rows):
        """Two stuck actors near each other whose avoidance is not ok, or whose goal is where the other stands."""
        out = []
        for i, a in enumerate(rows):
            for b in rows[i + 1:]:
                if not (a['stuck'] or b['stuck']):
                    continue
                pa, pb = a.get('position') or {}, b.get('position') or {}
                if None in (pa.get('x'), pa.get('y'), pb.get('x'), pb.get('y')):
                    continue
                d = math.hypot(pa['x'] - pb['x'], pa['y'] - pb['y'])
                avoid = all(x.get('avoidance') not in (None, 'ok') for x in (a, b))
                goal_on = any(g and math.hypot(g['x'] - p['x'], g['y'] - p['y']) < 100
                              for g, p in ((a.get('goal'), pb), (b.get('goal'), pa)))
                if d < 200 and (avoid or goal_on):
                    out.append({'actors': [a['actor'], b['actor']], 'distance': _r(d),
                                'why': 'the goal of one is where the other stands' if goal_on else
                                'both are avoiding (avoidance not ok)'})
        return out

    # ============================================================== door (R26)
    def door(self, ref):
        self.live.in_game()
        if not ref:
            raise ConvError('INVALID_ARGUMENT', 'door needs ref: the door reference.')
        r = resolve_ref(self.live, ref)
        _, parent, base = self._ref_place(r)
        head = self.live.form_ids([base])[0] or {}
        if head.get('formType') != FORM_TYPE_DOOR:
            raise ConvError('INVALID_ARGUMENT', '%s is not a door reference (its base has form type %s).'
                            % (ref, head.get('formType')))
        locked, level, disabled, open_state = self.live.values(['GetLocked', 'GetLockLevel', 'GetDisabled',
                                                                'GetOpenState'], r['ptr'])
        flags = (self.live.reads([(base + DOOR_FLAGS, 1)])[0] or b'\0')[0]
        extra = self.live.extra_data(None, _resolved=r)['entries']
        teleport = next((e for e in extra if e['type'] == 0x2B), None)
        linked = None
        if teleport and teleport.get('teleportData') not in (None, '0x00000000'):
            linked = self.live.u32s([int(teleport['teleportData'], 16)])[0] or None
        linked_disabled = None
        if linked:
            linked_disabled = bool((self.live.form_ids([linked])[0] or {}).get('flags', 0) & 0x800)
        portal = any(e['type'] == 0x5A for e in extra)
        names = self._names([r['ptr'], parent, linked or 0, base])
        door_fid = int(r['formId'], 16) if r.get('formId') else None
        meshes, portal_tris, closed_tris = [], [], []
        for cell, _ in loaded_cells(self.live):
            for p in cell_navmeshes(self.live, cell):
                m = read_navmesh(self.live, p, geometry=False)
                if not m:
                    continue
                mine = (r['ptr'], linked)
                listed = any(d in mine for d in m.info_doors)
                tp = [t for d, t in m.door_portals if d in mine]
                by_info = False
                if listed and not tp and not m.door_portals:
                    # live check 2026-11-30: the portal array can be empty while the NavMeshInfo lists the door and
                    # the triangles keep flag 0x400 (TRI_DOOR_PORTAL): give each flagged triangle its nearest door
                    m = read_navmesh(self.live, p) or m
                    owners, by_info = self._portals(m)
                    tp = sorted(t for t, d in owners.items() if d in mine)
                tc = [t for f, t in m.closed_doors if door_fid is not None and f == door_fid]
                if tp or tc or listed:
                    meshes.append({'navmesh': m.form_id, 'cell': self._names([m.cell])(m.cell), 'disabled': m.disabled,
                                   'listedByNavMeshInfo': listed, 'doorPortalTriangles': tp[:50],
                                   'portalTrianglesFrom': 'flag 0x400, nearest NavMeshInfo door' if by_info else
                                   'door portal array', 'closedDoorTriangles': tc[:50]})
                    portal_tris += tp
                    closed_tris += tc
        problems = []
        if locked:
            problems.append('Locked (lock level %s): actors refuse it unless their request ignores locks or they '
                            'carry the key (the engine\'s route check prints "-Locked").' % level)
        if disabled:
            problems.append('The door is disabled ("-Disabled").')
        if linked_disabled:
            problems.append('Its linked teleport door is disabled ("-Disabled").')
        if flags & DOOR_MINIMAL_USE:
            problems.append('The base door has the minimal-use flag (0x08, IsMinimalUse; the route check prints '
                            '"-MinUse").')
        listed_any = any(x['listedByNavMeshInfo'] for x in meshes)
        if not teleport and closed_tris:
            pass    # a door inside one cell is on the navmesh through its closed-door triangles, not a portal
        elif not portal_tris and not listed_any:
            problems.append('No loaded navmesh lists this door as a door portal: NPCs cannot path through it. Put '
                            'the door on the navmesh and finalize it in the GECK.' if not teleport else
                            'No loaded navmesh lists this teleport door as a door portal: finalize the navmesh in '
                            'the GECK so the door triangle links to it.')
        if any(x['disabled'] for x in meshes):
            problems.append('A navmesh holding the door is disabled (DisableNavMesh).')
        if closed_tris and open_state in (3, 4):
            problems.append('%d closed-door triangle(s): actors that cannot open doors (request cantOpenDoors) treat '
                            'the door as a wall.' % len(closed_tris))
        return verdict('Door %s: %s' % (r.get('formId'), '%d problem(s)' % len(problems) if problems else
                                        'nothing stops actors using it'),
                       ' '.join(problems) or 'Unlocked, enabled, on a loaded navmesh as a door portal.',
                       door=names(r['ptr']), base=names(base), cell=names(parent),
                       locked=bool(locked) if locked is not None else None, lockLevel=level,
                       disabled=bool(disabled) if disabled is not None else None,
                       openState=OPEN_STATES.get(open_state, open_state), minimalUse=bool(flags & DOOR_MINIMAL_USE),
                       teleport={'linkedDoor': names(linked) if linked else None, 'linkedDisabled': linked_disabled}
                       if teleport else None,
                       navMeshPortalExtra=portal, navmeshes=meshes,
                       linkedNote='The linked door\'s own navmesh is checked only when its cell is loaded.'
                       if teleport else None,
                       uses=['xNVSE GetLocked, GetLockLevel, GetDisabled, GetOpenState',
                             'ExtraTeleport (0x2B) linked door', 'TESObjectDOOR flags +0x84 (minimal use 0x08)',
                             'NavMesh door portals +0x58 and closed-door info +0x68 (decomp layout)',
                             'Cmd_CalcLowPathToPoint_Execute 0x005C25F0 (proven): the same per-door checks'])

    # ============================================================== virtual (R27)
    def virtual(self, actor):
        self.live.in_game()
        if not actor:
            raise ConvError('INVALID_ARGUMENT', 'virtual needs actor.')
        a = self.engine_ai._actor(actor)
        p = a['ptr']
        raw = self.live.reads([(p, 0x194)])[0]
        if raw is None:
            raise ConvError('UNREADABLE', 'Cannot read the actor %s' % actor)
        cell, base = struct.unpack_from('<I', raw, REF_CELL)[0], struct.unpack_from('<I', raw, REF_BASE)[0]
        process, mover = struct.unpack_from('<I', raw, PROCESS)[0], struct.unpack_from('<I', raw, MOVER)[0]
        level = self.live.u32s([process + PROCESS_LEVEL])[0] if process else None
        flags = self.live.u32s([base + BASE_ACTOR_FLAGS])[0] if base else None
        essential = None if flags is None else bool(flags & ESSENTIAL)
        handler_out, target_cell, path = None, None, None
        if mover:
            m = self.live.reads([(mover, 0x28)])[0] or bytes(0x28)
            req, sol, handler = struct.unpack_from('<III', m, MOVER_REQUEST)
            if req:
                rq = self.live.reads([(req, 0x5C)])[0]
                target_cell = struct.unpack_from('<I', rq, 0x34 + 0x18)[0] if rq else None
            hcls = (self.live.rtti([handler]).get(handler) or {}).get('class') if handler else None
            if hcls and 'Virtual' in hcls:
                h = self.live.reads([(handler, 0x20)])[0] or bytes(0x20)
                index, along, length = struct.unpack_from('<Iff', h, 0x14)
                handler_out = {'class': hcls, 'pathPointIndex': index, 'value18': _r(along, 2),
                               'value1C': _r(length, 2)}
                if sol:
                    s = self.live.reads([(sol, 0x18)])[0]
                    if s:
                        path = {'virtualNodes': struct.unpack_from('<I', s, 0x10)[0]}
            else:
                handler_out = {'class': hcls}
        buffered = {c for c, _ in loaded_cells(self.live)}
        own_buf = cell in buffered if cell else None
        tgt_buf = target_cell in buffered if target_cell else None
        names = self._names([cell, target_cell or 0])
        lvl = PROCESS_LEVELS.get(level, level)
        if level in (0, 1):
            text, why = 'Walks: high-process actor', ('It is in high or middle-high process: the detailed path handler '
                                                      'moves it through the loaded world (fnv_pathing action=actor).')
        elif cell and not target_cell:
            # live check 2026-11-30 (Cass, Boone): no request fell through to "Walks (virtually)" (review M3)
            text, why = 'No path: no pathing request', ('It has no pathing request, so it neither walks nor '
                                                         'teleports; its AI package gives it one when it has '
                                                         'somewhere to go (fnv_ai_packages).')
        elif essential:
            text, why = 'Walks (essential)', 'Essential actors are never teleported by the low-process rule.'
        elif own_buf is False and tgt_buf is False:
            text, why = 'Teleports', ('Neither its cell nor its target\'s cell is buffered, so the low-process update '
                                      'moves it there (MoveActorAndFollowers) and charges distance / speed as time.')
        elif own_buf is None or (target_cell and tgt_buf is None):
            text, why = 'Unknown', 'Its cell or its target cell is not known (no request or no parent cell).'
        else:
            text, why = 'Walks (virtually)', ('Its own or its target\'s cell is buffered, so it advances along its '
                                              'virtual path by speed times game time.')
        return verdict(text, why + ' The player sleeping or waiting also makes a low-process actor teleport (not read).',
                       actor=a['formId'], processLevel=lvl, essential=essential, cell=names(cell),
                       cellBuffered=own_buf, targetCell=names(target_cell) if target_cell else None,
                       targetCellBuffered=tgt_buf, handler=handler_out, solution=path,
                       returnCodes='fnv_trace function=0x009EA8A0 (UpdatePathMovement) returns 0 continue, 3 door '
                                   'transition failed, 5 arrived; 0x009EAD90 (DoorPathHandler::UpdateDoorPath, needs '
                                   'allow_unproven) returns -1 door refused, -2 teleport marker off the path.',
                       uses=['BaseProcess.processType +0x28', 'VirtualActorPathHandler layout (+0x14 index, +0x18, '
                             '+0x1C; decomp FNV_STATIC_ASSERT)', 'TES cell buffers (fnv_cell_grid layout)',
                             'TESActorBaseData flags (base +0x34, essential 0x02; xNVSE)',
                             'LowProcess::RunProcessUpdate 0x009125B0 teleport rule (decomp, not proven)'])

    # ============================================================== obstacles (R33)
    def obstacles(self, ref=None, cell=None, allow_unproven=False, limit=50, offset=0):
        self.live.in_game()
        target = resolve_ref(self.live, ref) if ref else None
        target_fid = int(target['formId'], 16) if target and target.get('formId') else None
        if cell:
            cells = [self._cell(cell)['ptr']]
        elif target:
            parent = self._ref_place(target)[1]
            cells = [parent] if parent else []
        else:
            cells = [c for c, _ in loaded_cells(self.live)]
        found = {}          # obstacle ptr -> {navmesh form id: [triangles]}
        for c in cells:
            for p in cell_navmeshes(self.live, c):
                m = read_navmesh(self.live, p, geometry=False)
                if not m or not m.obstacle_map:
                    continue
                for tri, obstacle in walk_nimap(self.live, m.obstacle_map):
                    if obstacle:
                        found.setdefault(obstacle, {}).setdefault(m.form_id, []).append(tri & 0xFFFF)
        rows = [self._obstacle_row(o, meshes) for o, meshes in found.items()]
        if target_fid is not None:
            rows = [x for x in rows if x['refId'] == target_fid]
        manager = None
        if target_fid is not None and allow_unproven:
            manager = self._manager_entry(target_fid)
        for x in rows:
            x['ref'] = '%08X' % x['refId'] if x['refId'] is not None else None
        rows.sort(key=lambda x: -sum(len(v) for v in x['navmeshes'].values()))
        if target:
            if rows:
                text, why = '%s cuts %d navmesh triangle(s)' % (target['formId'], sum(len(v) for x in rows for v in
                                                                                     x['navmeshes'].values())), \
                    'The obstacle manager has cut the navmesh under it (cuts appear a frame or more after a move).'
            else:
                text = '%s cuts no navmesh triangle' % target['formId']
                why = ('The navmeshes of its cell map no triangle to it. ' +
                       ('The obstacle manager entry below says whether it has inactive obstacles (too small).'
                        if manager else 'Pass allow_unproven=true to read the obstacle manager (GetInstance '
                        '0x006C0720 is not a proven name): it shows inactive obstacles, which cut nothing.'))
        else:
            text, why = '%d obstacle(s) cut the loaded navmeshes' % len(rows), \
                'Each is a placed or moving object whose box cuts navmesh triangles.'
        for x in rows:
            x['navmeshes'] = [{'navmesh': k, 'triangles': sorted(v)[:50], 'count': len(v)}
                              for k, v in x['navmeshes'].items()]
        return verdict(text, why, manager=manager, **page(rows, limit, offset),
                       uses=['NavMesh +0xE0 triangle-to-obstacle map (decomp layout)',
                             'ObstacleData (+0x08 parent array, +0x58 aabb, +0x74 active; commonlibnv, decomp '
                             'UpdateObstacleActiveStatus 0x006C3440 proven)',
                             'ReferenceObstacleArray +0x08 form id (commonlibnv)'] +
                       (['NavMeshObstacleManager::GetInstance 0x006C0720 (allow_unproven)'] if manager else []))

    def _obstacle_row(self, obstacle, meshes):
        raw = self.live.reads([(obstacle, 0x88)])[0]
        if raw is None:
            return {'obstacle': _hex(obstacle), 'refId': None, 'active': None, 'navmeshes': meshes}
        parent = struct.unpack_from('<I', raw, OBSTACLE_PARENT)[0]
        ref_id = self.live.u32s([parent + 8])[0] if parent else None
        return {'obstacle': _hex(obstacle), 'refId': ref_id, 'active': bool(raw[OBSTACLE_ACTIVE]),
                'aabbMin': [_r(v) for v in struct.unpack_from('<3f', raw, OBSTACLE_AABB)],
                'aabbMax': [_r(v) for v in struct.unpack_from('<3f', raw, OBSTACLE_AABB + 12)],
                'navmeshes': meshes}

    def _manager_entry(self, form_id):
        """The obstacle manager's own record of a reference (FormIDMap +0x1C): every obstacle, active or not."""
        reply = self.live.link.one('call', '%x' % OBSTACLE_MANAGER, 'ig', '0', '0')
        if not reply.get('ok') or reply.get('fault'):
            return {'error': reply.get('error') or reply.get('fault')}
        mgr = int(reply['eax'], 16)
        drawn = (self.live.reads([(mgr + 0x198, 1)])[0] or b'\0')[0]
        entry = next((v for k, v in walk_nimap(self.live, mgr + MANAGER_FORM_MAP) if k == form_id), None)
        if not entry:
            return {'manager': _hex(mgr), 'registered': False, 'drawObstacles': bool(drawn),
                    'note': 'The manager has no obstacle for this reference: it is not registered (too small, no '
                            'collision, or an actor).'}
        arr = self.live.reads([(entry, 0x1C)])[0] or bytes(0x1C)
        buf, n = simple_array(arr, 0x0C)
        obstacles = [o for o in (self.live.u32s([buf + 4 * i for i in range(min(n, 64))]) if buf and n else []) if o]
        rows = []
        for o in obstacles:
            raw = self.live.reads([(o, 0x88)])[0]
            if raw:
                rows.append({'obstacle': _hex(o), 'active': bool(raw[OBSTACLE_ACTIVE]),
                             'navmeshInfos': simple_array(raw, OBSTACLE_NAVMESHES)[1]})
        return {'manager': _hex(mgr), 'registered': True, 'drawObstacles': bool(drawn), 'obstacles': rows,
                'note': 'An inactive obstacle (UpdateObstacleActiveStatus: its extent is too small) cuts nothing.'}

    # ============================================================== dispatch (task 1 block)
    def actions(self, position=None, ref=None, cell=None, actor=None, radius=None, wait=1.0, allow_unproven=False,
                limit=50, offset=0):
        def split():
            # the tool has one ref parameter: a cell there means cell=
            if ref and not cell and self._is_cell(ref):
                return None, ref
            return ref, cell
        return {
            'navmesh': lambda: self.navmesh(position, *split(), radius, limit, offset),
            'scan': lambda: self.scan(radius, wait, limit, offset),
            'door': lambda: self.door(ref),
            'virtual': lambda: self.virtual(actor),
            'obstacles': lambda: self.obstacles(*split(), allow_unproven, limit, offset),
        }
