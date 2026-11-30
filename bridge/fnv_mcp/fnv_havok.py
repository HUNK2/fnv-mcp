"""fnv_physics collide, world, water and ragdoll (TOOL-BUILD-PLAN task 7: R8, R35, R40, R41).

collide  Would two references' Havok bodies collide, and which step of the world's pair rule decides it. The world's
         filter (hkpWorld +0x7C) is a bhkCollisionFilter (RTTI; vtable 0x010C3C18, JIP class_vtbls.h). Its
         collidable-pair slot 0x00C84880 forwards both filter infos to the cdecl rule 0x00C84740, re-implemented here
         from its disassembly: layer = info & 0x7F, part = (info >> 8) & 0x1F, group = info >> 16, flags 0x4000 and
         0x8000; the 64-bit layer masks at 0x01267F20 and the 32 part masks at 0x01268078. A plain hkpGroupFilter
         (hkpGroupFilter::ShouldCollide 0x00E48830: layer & 0x1F, sub-system bits 0x3E0, masks at filter +0x34) is
         re-implemented too and used when the world holds one. The engine cross-check (one guarded call of the rule)
         runs only with allow_unproven: neither rule has a proven name.
world    The Havok world of a cell: enabled, stepping (simulation time over a short wait), pending operations,
         islands, entities and the biggest island (hkpWorld fields from the Havok 7.1 reflection data).
water    The water surface at a point (TES::GetWaterHeight 0x0045CBC0, proven) and, for a reference, the cell's
         water, its relevant height, underwater counter and swimming flag.
ragdoll  An actor's bhkRagdollController (Actor +0xAC) and its hkaRagdollInstance (+0x48): each body (bone, layer,
         part, group, motion type) and each constraint with its limits when the constraint data is a ragdoll or a
         limited hinge constraint (atoms found by their type id, so a wrong offset gives null, not a wrong angle).
Every address and offset is in fnv_facts.FACTS ('physics.*') with its proof and live status.
"""
import math
import struct
import time

from .fnv_conv import ConvError, page, resolve_ref, verdict
from .fnv_inspect import COLLISION_LAYERS, HAVOK_TO_GAME

COLLIDE_RULE = 0x00C84740           # bhkCollisionFilter pair rule (cdecl, two filter infos, returns a byte)
GROUP_FILTER_RULE = 0x00E48830      # hkpGroupFilter::ShouldCollide (thiscall, hidden hkBool* first, ret 0xC)
LAYER_MASKS, PART_MASKS = 0x01267F20, 0x01268078
GET_BHK_WORLD = 0x004543C0          # TESObjectCELL::GetbhkWorld (proven)
G_TES, GET_WATER_HEIGHT = 0x011DEA10, 0x0045CBC0      # g_TES holds the TES*; TES::GetWaterHeight(NiPoint3*, cell) (proven)
PLAYER_UNDERWATER = 0x011C7A59      # byte TESWaterSystem::GetPlayerUnderwater 0x004E2180 returns (proven)
NO_WATER = -3.0e38                  # the engine's default height (0x01015F5C holds -FLT_MAX)
CONTROLLER_SWIMMING = 5            # bhkCharacterController state +0x3F0 (fnv_inspect.CONTROLLER_STATES)
NO_COLLISION_FLAG, LINKED_FLAG = 0x4000, 0x8000
BIPED, DEAD_BIPED, CUSTOM_PICK_2 = 8, 29, 40
MOTION_TYPES = {0: 'invalid', 1: 'dynamic', 2: 'sphere inertia', 3: 'box inertia', 4: 'keyframed', 5: 'fixed',
                6: 'thin box inertia', 7: 'character'}      # hkpMotion::MotionType (Havok 7.1 reflection)
DYNAMIC_MOTIONS = ('dynamic', 'sphere inertia', 'box inertia', 'thin box inertia')   # simulated, not keyframed
TWIST_LIMIT, CONE_LIMIT, ANG_LIMIT = 15, 16, 14     # hkpConstraintAtom::AtomType
HINGE_ANG_LIMIT = 0xC0              # hkpLimitedHingeConstraintData angle-limit atom (type 14; min +4, max +8)
RAGDOLL_ATOMS = 0x10               # hkpRagdollConstraintData m_atoms; twist +0xEC, cone +0x100, plane +0x114
CONE_NO_MIN = -99.0                 # radians: hkpConeLimitConstraintAtom min of a cone with no lower bound (-100)
BODY_LIMIT = 64


def layer_name(layer):
    return COLLISION_LAYERS[layer] if 0 <= layer < len(COLLISION_LAYERS) else None


def decode(info):
    """A Bethesda filter info word: layer, part, group and the flags the pair rule tests."""
    layer = info & 0x7F
    return {'filterInfo': '0x%08X' % info, 'layer': layer, 'layerName': layer_name(layer), 'part': (info >> 8) & 0x1F,
            'group': info >> 16, 'noCollision': bool(info & NO_COLLISION_FLAG), 'linked': bool(info & LINKED_FLAG)}


def _layer_allows(layer_masks, a, b):
    row = layer_masks[a] if a < len(layer_masks) else 0
    return b < 64 and bool(row & (1 << b))


def _part_allows(part_masks, a, b):
    return bool(part_masks[(a >> 8) & 0x1F] & (1 << ((b >> 8) & 0x1F)))


def bhk_rule(a, b, layer_masks, part_masks):
    """The bhkCollisionFilter pair rule 0x00C84740, step by step: (collides, step, why)."""
    la, lb = a & 0x7F, b & 0x7F
    if la != CUSTOM_PICK_2 and (a & NO_COLLISION_FLAG or b & NO_COLLISION_FLAG):
        return False, 'no_collision_flag', 'one info has flag 0x4000 (no collision); only layer 40 as A ignores it'
    if not a & 0xFFFF0000 or not b & 0xFFFF0000:
        return True, 'group_zero', 'a group of 0 collides with everything (the layer table is not consulted)'
    other_group = (a ^ b) & 0xFFFF0000
    if la == BIPED and lb == BIPED:
        if other_group:
            return False, 'biped_other_group', 'two biped bodies of different groups never collide'
        return _part_allows(part_masks, a, b), 'biped_part_table', 'same group: the part table (0x01268078) decides'
    if other_group:
        return _layer_allows(layer_masks, la, lb), 'layer_table', 'different groups: the layer table (0x01267F20) decides'
    if a & b & LINKED_FLAG:
        if not _layer_allows(layer_masks, la, lb):
            return False, 'linked_layer_table', 'same group, both linked (0x8000): the layer table refuses'
        adjacent = abs(((a >> 8) & 0x1F) - ((b >> 8) & 0x1F)) == 1
        return not adjacent, 'linked_parts', 'same group, both linked: adjacent parts (numbers 1 apart) never collide'
    if la not in (BIPED, DEAD_BIPED) or lb not in (BIPED, DEAD_BIPED):
        return False, 'same_group', 'one group, not both biped or dead biped: they never collide'
    return _part_allows(part_masks, a, b), 'biped_part_table', 'same group of biped bodies: the part table decides'


def group_filter_rule(a, b, masks):
    """hkpGroupFilter::ShouldCollide 0x00E48830: (collides, step, why)."""
    if not (a ^ b) & 0xFFFF0000 and a & 0xFFFF0000:
        if not ((b >> 5) ^ a) & 0x3E0 or not ((a >> 5) ^ b) & 0x3E0:
            return False, 'subsystem_veto', 'same system group: a sub-system id matches the other\'s "ignore" id'
        return True, 'same_group', 'same system group, no sub-system veto'
    return bool(masks[a & 0x1F] & (1 << (b & 0x1F))), 'layer_table', 'the 32 layer masks at filter +0x34 decide'


def havok_class(cls):
    """A Havok class name without Bethesda's subclass prefix: the game derives ahkpWorld from hkpWorld,
    ahkpMalleableConstraintData from hkpMalleableConstraintData (seen live 2026-11-30), so both names are one class."""
    return cls[1:] if cls and cls.startswith('ahk') else cls


def _capped(rows, real):
    """page() of rows read up to BODY_LIMIT, with the real array size as total (review M4)."""
    out = page(rows, limit=BODY_LIMIT)
    if real > len(rows):
        out.update(total=real, more=True, truncated='only the first %d of %d were read' % (len(rows), real))
    return out


def _cstr(raw):
    if raw is None:
        return None
    text = raw.split(b'\0', 1)[0]
    return text.decode('cp1252', 'replace') if text else None


class HavokTools:
    def __init__(self, live):
        self.live = live
        self._block = None          # (game identity, address): one scratch block per game process (review M1)

    # ---------------------------------------------------------------- small readers
    def _u32(self, address):
        return self.live.u32s([address])[0] if address else 0

    def _strings(self, pointers):
        """hkStringPtr / char* texts (the low bit of a hkStringPtr is an ownership flag)."""
        ptrs = [p & ~1 for p in pointers]
        live = [p for p in ptrs if p]
        raw = dict(zip(live, self.live.reads([(p, 64) for p in live]))) if live else {}
        return [_cstr(raw.get(p)) if p else None for p in ptrs]

    def _array(self, address, limit):
        """An hkArray (data, size, capacity) at an address: (pointers, size)."""
        data, size = struct.unpack('<Ii', self.live.reads([(address, 8)])[0] or bytes(8))
        if not data or size <= 0:
            return [], max(size, 0)
        n = min(size, limit)
        raw = self.live.reads([(data, 4 * n)])[0] or b''
        return list(struct.unpack('<%dI' % (len(raw) // 4), raw[:len(raw) // 4 * 4])), size

    def _scratch(self, data):
        """Copy data (at most 32 bytes) into this tool's one game heap block and return its address. The block is
        allocated once per game process and reused, so a read action does not leak a block per call (review M1)."""
        identity = getattr(self.live, 'game_identity', lambda: None)()
        key = (identity or {}).get('pid'), (identity or {}).get('started')
        if self._block is None or self._block[0] != key:
            self._block = (key, self.live.scratch(bytes(32)))
        self.live.link.write(self._block[1], bytes(data))
        return self._block[1]

    def _class(self, ptr):
        return havok_class((self.live.rtti([ptr]).get(ptr) or {}).get('class')) if ptr else None

    def _body(self, r):
        """(hkpRigidBody, chain note) of a reference: 3D root +0x1C collision object, +0x10 bhk object, +0x08 hkp."""
        loaded = self._u32(r['ptr'] + 0x64)
        root = self._u32(loaded + 0x14) if loaded else 0
        col = self._u32(root + 0x1C) if root else 0
        bhk = self._u32(col + 0x10) if col else 0
        hkp = self._u32(bhk + 0x08) if bhk else 0
        return hkp, (None if hkp else ('no 3D' if not root else 'no collision object on its 3D root'
                                       if not col else 'a collision object with no Havok body'))

    # ---------------------------------------------------------------- collide (R8)
    def collide(self, ref, target, allow_unproven=False):
        self.live.ready()
        if not ref or not target:
            raise ConvError('BAD_ARGUMENTS', 'collide needs ref and target (two references with Havok bodies). '
                                             'Next: pass both, for example ref="crosshair" target="player".')
        sides = []
        for spec in (ref, target):
            r = resolve_ref(self.live, spec, reference=True)
            hkp, why = self._body(r)
            if not hkp:
                kind = self.live.reads([(r['ptr'] + 4, 1)])[0]
                actor = bool(kind) and kind[0] in getattr(self.live, 'ACTOR_TYPES', (59, 60))
                raise ConvError('NO_BODY', '%s has no Havok body (%s).%s' % (
                    r['formId'], why, ' An actor moves by its character controller, which has no body here. Next: '
                    'fnv_physics ragdoll ref=%s lists its ragdoll bodies with their filter infos.' % r['formId']
                    if actor else ' Next: call fnv_physics body on it to see where the chain stops.'),
                    {'ref': r['formId'], 'stop': why})
            raw = self.live.reads([(hkp + 0x08, 4), (hkp + 0x2C, 4)])
            world, info = struct.unpack('<I', raw[0])[0], struct.unpack('<I', raw[1])[0]
            sides.append({'ref': r['formId'], 'body': '0x%08X' % hkp, '_world': world, **decode(info)})
        a, b = sides
        info_a, info_b = int(a['filterInfo'], 16), int(b['filterInfo'], 16)
        world = a['_world']
        same_world = bool(world) and world == b['_world']
        flt = self._u32(world + 0x7C) if world else 0
        cls = self._class(flt)
        masks = {}
        if cls == 'bhkCollisionFilter':
            raw = self.live.reads([(LAYER_MASKS, 128 * 8), (PART_MASKS, 32 * 4)])
            layer_masks = list(struct.unpack('<128Q', raw[0])) if raw[0] else [0] * 128
            part_masks = list(struct.unpack('<32I', raw[1])) if raw[1] else [0] * 32
            rule_of = lambda x, y: bhk_rule(x, y, layer_masks, part_masks)       # noqa: E731
            masks = {'layerRowA': '0x%016X' % layer_masks[a['layer']], 'partRowA': '0x%08X' % part_masks[a['part']],
                     'layerRowB': '0x%016X' % layer_masks[b['layer']], 'partRowB': '0x%08X' % part_masks[b['part']]}
            engine_fn, engine_name = COLLIDE_RULE, 'bhkCollisionFilter pair rule 0x00C84740'
        elif cls == 'hkpGroupFilter':
            raw = self.live.reads([(flt + 0x34, 32 * 4)])[0]
            group_masks = list(struct.unpack('<32I', raw)) if raw else [0] * 32
            rule_of = lambda x, y: group_filter_rule(x, y, group_masks)            # noqa: E731
            engine_fn, engine_name = GROUP_FILTER_RULE, 'hkpGroupFilter::ShouldCollide 0x00E48830'
        else:
            rule_of = engine_fn = engine_name = None
        # The rule is not symmetric (layer 40 as A only; the tables read row A, bit B) and Havok picks the order by
        # its broad phase pair, not by the caller: both orders are evaluated (review I2).
        orders = []
        for name, (x, y) in (('ab', (info_a, info_b)), ('ba', (info_b, info_a))):
            if rule_of is None:
                orders.append({'order': name, 'collide': None, 'rule': None, 'why': None, 'engine': None})
                continue
            res, step, because = rule_of(x, y)
            orders.append({'order': name, 'collide': res, 'rule': step, 'why': because, 'engine': None})
        if rule_of is None:
            result = rule = None
            why = ('the world\'s filter is %s, not a filter whose rule is known (bhkCollisionFilter or '
                   'hkpGroupFilter)' % (cls or 'missing'))
        elif orders[0]['collide'] == orders[1]['collide']:
            result, rule = orders[0]['collide'], orders[0]['rule']
            why = orders[0]['why'] + ('' if orders[1]['rule'] == rule else
                                      '; the other order decides it at step %s' % orders[1]['rule'])
        else:
            result, rule = None, 'order_dependent'
            why = ('the two orders differ (A, B: %s at %s; B, A: %s at %s), and Havok chooses the order by its broad '
                   'phase pair' % (orders[0]['collide'], orders[0]['rule'], orders[1]['collide'], orders[1]['rule']))
        check = 'not run: pass allow_unproven=true (needs engine_control full) for a guarded call of the rule in ' \
                'both orders (it has no proven name)'
        if engine_fn and allow_unproven:
            for o, (x, y) in zip(orders, ((info_a, info_b), (info_b, info_a))):
                o['engine'] = self._engine_rule(engine_fn, flt, x, y)
            check = 'agrees' if all(o['engine'] == o['collide'] for o in orders) else \
                'DIFFERS: the re-implemented rule is wrong for these infos'
        elif engine_fn is None:
            check = 'not run: no known rule'
        for side in sides:
            side.pop('_world')
        if result is not None:
            text = '%s and %s %s' % (a['ref'], b['ref'], 'collide' if result else 'do not collide')
        elif rule == 'order_dependent':
            text = 'Whether %s and %s collide depends on the order Havok pairs them' % (a['ref'], b['ref'])
        else:
            text = 'Unknown whether %s and %s collide' % (a['ref'], b['ref'])
        if result is not None and not same_world:
            text += ' by the filter, but they are in different Havok worlds, so they never touch'
        return verdict('%s (%s)' % (text, rule) if rule else text,
                       'The %s rule on both bodies\' root filter infos (hkpRigidBody +0x2C), in both orders: %s. '
                       'A compound shape\'s children may carry their own infos, which this does not read.' % (
                           engine_name or 'filter', why),
                       collide=result, rule=rule, orderDependent=rule == 'order_dependent', orders=orders, a=a, b=b,
                       sameWorld=same_world, filter='0x%08X' % flt if flt else None, filterClass=cls,
                       engineCheck=check, **masks)

    def _engine_rule(self, function, flt, info_a, info_b):
        args = [{'type': 'uint', 'value': info_a}, {'type': 'uint', 'value': info_b}]
        if function == COLLIDE_RULE:
            out = self.live.engine_call('0x%08X' % function, None, args, 'int', 'cdecl', True)
            return bool(int(out.get('eax') or '0', 16) & 0xFF)
        slot = self._scratch(bytes(4))
        self.live.engine_call('0x%08X' % function, '0x%08X' % flt, [{'type': 'int', 'value': slot}] + args, 'int',
                              'thiscall', True)
        raw = self.live.reads([(slot, 1)])[0]
        return bool(raw and raw[0])

    # ---------------------------------------------------------------- world (R35)
    def _cell_world(self, ref):
        # only a placed reference has a parent cell at +0x40: +0x40 of a cell or a base form is other data, and
        # GetbhkWorld on it is an access violation (final review I2)
        r = resolve_ref(self.live, ref or 'player', reference=True)
        cell = self._u32(r['ptr'] + 0x40)
        if not cell:
            raise ConvError('NO_CELL', '%s is in no cell. Next: call it on a loaded reference, or on the player.'
                            % r['formId'])
        if not self._is_cell(cell):
            raise ConvError('NO_CELL', '%s: its parent cell pointer 0x%08X is not a TESObjectCELL (form type 0x39), '
                            'so GetbhkWorld was not called. Next: call it on a loaded reference, or on the player.'
                            % (r['formId'], cell))
        out = self.live.engine_call('0x%08X' % GET_BHK_WORLD, '0x%08X' % cell, [], 'int', 'thiscall', True,
                                    guard=True)
        bhk = int(out.get('eax') or '0', 16)
        return r, cell, bhk

    def _is_cell(self, ptr):
        """True when ptr is a TESObjectCELL (form type 0x39), as fnv_navmesh._cell checks."""
        return bool(ptr) and (self.live.form_ids([ptr])[0] or {}).get('formType') == 0x39

    def world(self, ref=None, wait=0.3):
        self.live.ready()
        r, cell, bhk = self._cell_world(ref)
        if not bhk:
            return verdict('The cell of %s has no Havok world' % r['formId'],
                           'TESObjectCELL::GetbhkWorld 0x004543C0 returned null (interior with no world yet).',
                           ref=r['formId'], cell=self.live.form_ids([cell])[0], world=None)
        hkp = self._u32(bhk + 0x08)
        raw = self.live.reads([(bhk + 0x14, 4), (hkp, 0x350)]) if hkp else [None, None]
        if not raw[1]:
            raise ConvError('NO_WORLD', 'The bhkWorld 0x%08X has no hkpWorld (+0x08). Next: call fnv_status; the '
                                        'cell may be unloading.' % bhk)
        w = raw[1]
        u32 = lambda off: struct.unpack_from('<I', w, off)[0]          # noqa: E731
        i32 = lambda off: struct.unpack_from('<i', w, off)[0]          # noqa: E731
        classes = self.live.rtti([bhk, hkp, u32(0x7C)])
        sim = u32(0x08)
        islands = {}
        for name, off in (('active', 0x28), ('inactive', 0x34)):
            ptrs, size = self._array(hkp + off, 512)
            counts = []
            if ptrs:
                heads = self.live.reads([(p + 0x48, 8) for p in ptrs])
                counts = [max(struct.unpack('<Ii', h)[1], 0) if h else 0 for h in heads]
            islands[name] = {'count': size, 'entities': sum(counts), 'biggest': max(counts) if counts else None}
        fixed = u32(0x20)
        fixed_entities = None
        if fixed:
            head = self.live.reads([(fixed + 0x48, 8)])[0]
            fixed_entities = max(struct.unpack('<Ii', head)[1], 0) if head else None
        t0 = self.live.reads([(sim + 0x14, 8)])[0] if sim else None
        if t0 and wait:
            time.sleep(wait)
        t1 = self.live.reads([(sim + 0x14, 8)])[0] if sim else None
        stepping = (t0 != t1) if t0 and t1 else None
        times = struct.unpack('<2f', t1) if t1 else (None, None)
        enabled = bool(raw[0][1]) if raw[0] else None
        pending = i32(0x8C)
        entities = islands['active']['entities'] + islands['inactive']['entities'] + (fixed_entities or 0)
        state = 'stepping' if stepping else ('not stepping' if stepping is False else 'stepping unknown')
        return verdict('Havok world of %s: %s, %d entities in %d active and %d inactive islands, %d pending operations'
                       % (r['formId'], state, entities, islands['active']['count'], islands['inactive']['count'],
                          pending),
                       'TESObjectCELL::GetbhkWorld 0x004543C0 -> bhkWorld (+0x15 collision enabled) +0x08 hkpWorld: '
                       'islands +0x28/+0x34 (entities hkArray at island +0x48), pending +0x8C, simulation +0x08 '
                       'time +0x14 read twice %.1f s apart (a paused or held game does not step). Memory use is not '
                       'read: hkpWorld::calcContentStatistics has no proven entry point.' % wait,
                       ref=r['formId'], cell=self.live.form_ids([cell])[0], bhkWorld='0x%08X' % bhk,
                       hkpWorld='0x%08X' % hkp, worldClass=(classes.get(hkp) or {}).get('class'),
                       collisionEnabled=enabled, stepping=stepping,
                       simulationTime=round(times[0], 4) if times[0] is not None else None,
                       gravity=[round(v * HAVOK_TO_GAME, 2) for v in struct.unpack_from('<3f', w, 0x10)],
                       pendingOperations=pending, queuedOperations=i32(0x90), criticalLocks=i32(0x94),
                       locked=i32(0xBC), wantDeactivation=bool(w[0xD5]), islands=islands,
                       fixedIslandEntities=fixed_entities, entities=entities, phantoms=i32(0x114),
                       filter='0x%08X' % u32(0x7C) if u32(0x7C) else None,
                       filterClass=(classes.get(u32(0x7C)) or {}).get('class'), memory=None)

    # ---------------------------------------------------------------- water (R40)
    def water(self, ref=None, position=None):
        self.live.ready()
        if ref is None and position is None:
            raise ConvError('BAD_ARGUMENTS', 'water needs position [x, y, z] or ref. Next: pass ref="player" or '
                                             'a position.')
        out = {}
        if ref is not None:         # missing values are null, not absent (review M2)
            out.update(underwaterCount=None, refWaterHeight=None, swimming=None, isSwimmingFlag=None)
        out.update(cell=None, cellHasWater=None, cellWater=None)
        cell = 0
        if position is not None:
            if len(position) != 3 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in position):
                raise ConvError('BAD_ARGUMENTS', 'position is [x, y, z] (numbers). Next: pass three numbers.')
            point = [float(v) for v in position]
        if ref is not None:
            r = resolve_ref(self.live, ref, reference=True)        # +0x30 and +0x40 hold only on a reference
            raw = self.live.reads([(r['ptr'] + 0x30, 12), (r['ptr'] + 0x40, 4), (r['ptr'] + 0x64, 4),
                                   (r['ptr'] + 4, 1)])
            if position is None:
                point = list(struct.unpack('<3f', raw[0]))
            cell = struct.unpack('<I', raw[1])[0]
            if cell and not self._is_cell(cell):
                cell = 0            # not a TESObjectCELL: the engine finds the cell from the point (review I2)
            loaded = struct.unpack('<I', raw[2])[0]
            out['ref'] = r['formId']
            if loaded:
                lr = self.live.reads([(loaded + 4, 8)])[0]
                count, height = struct.unpack('<if', lr)
                out['underwaterCount'], out['refWaterHeight'] = count, (None if height < NO_WATER else round(height, 2))
            actor = raw[3] and raw[3][0] in getattr(self.live, 'ACTOR_TYPES', (59, 60))
            if actor:
                # swimming: the character controller's state (process +0x138, state +0x3F0; 5 = swimming), which
                # agrees with IsPlayerSwimming. The condition function's byte (IsSwimming 0x005A2030, +0x14D) read 0
                # for the swimming player (live 2026-11-30), so it is reported apart as isSwimmingFlag
                out['isSwimmingFlag'] = bool((self.live.reads([(r['ptr'] + 0x14D, 1)])[0] or b'\0')[0])
                process = self._u32(r['ptr'] + 0x68)
                ctrl = self._u32(process + 0x138) if process else 0
                if ctrl:
                    out['swimming'] = self._u32(ctrl + 0x3F0) == CONTROLLER_SWIMMING
            if int(str(r.get('formId') or '0'), 16) == 0x14:      # the player; formId is '00000014' live
                out['cameraUnderwater'] = bool((self.live.reads([(PLAYER_UNDERWATER, 1)])[0] or b'\0')[0])
        tes = self._u32(G_TES)          # g_TES is a pointer to the TES object (review C1)
        if not tes:                     # checked before the scratch block is touched (review M1)
            raise ConvError('NOT_READY', 'The TES object (*0x011DEA10) does not exist yet. Next: load a save or a '
                                         'cell, call fnv_status, then call again.')
        # the reference's own position (+0x30) when no point is given; else the tool's one reused scratch block
        pos_ptr = (r['ptr'] + 0x30) if position is None else self._scratch(struct.pack('<3f', *point))
        call = self.live.engine_call('0x%08X' % GET_WATER_HEIGHT, '0x%08X' % tes,
                                     [{'type': 'int', 'value': pos_ptr}, {'type': 'int', 'value': cell}], 'float',
                                     'thiscall', True, guard=True)
        height = call.get('result')
        has_surface = height is not None and height > NO_WATER
        if cell:
            craw = self.live.reads([(cell + 0x24, 1), (cell + 0x2C, 4)])
            out['cell'] = (self.live.form_ids([cell])[0] or {}).get('formId')
            out['cellHasWater'] = bool(craw[0][0] & 2) if craw[0] else None
            out['cellWater'] = self._cell_water(struct.unpack('<I', craw[1])[0] if craw[1] else 0)
        depth = round(height - point[2], 2) if has_surface else None
        text = ('No water at (%.0f, %.0f)' % (point[0], point[1]) if not has_surface else
                'Water surface at z %.1f: the point is %.1f units %s it' % (height, abs(depth),
                                                                          'under' if depth > 0 else 'above'))
        return verdict(text, 'TES::GetWaterHeight 0x0045CBC0 (the cell\'s or a water reference\'s plane, else the '
                             'neighbouring cells; -FLT_MAX means none)%s.' % (
                           '; ref: loaded data +0x64 (underwater count +4, water height +8); actor swimming from its '
                           'character controller state (process +0x138, +0x3F0), isSwimmingFlag the IsSwimming '
                           'condition byte +0x14D (0 for the player)'
                           if ref is not None else ''),
                       position=[round(v, 2) for v in point], surface=round(height, 2) if has_surface else None,
                       depth=depth, underwater=(depth > 0) if depth is not None else None, **out)

    def _cell_water(self, head):
        """The cell's water form: ExtraCellWaterType (extra type 3, form at +0x0C) on the cell's extra list."""
        node, guard = head, 0
        while node and guard < 256:
            raw = self.live.reads([(node + 4, 12)])[0]
            if not raw:
                return None
            kind, nxt, form = raw[0], struct.unpack_from('<I', raw, 4)[0], struct.unpack_from('<I', raw, 8)[0]
            if kind == 3:
                return (self.live.form_ids([form])[0] or {}).get('formId') if form else None
            node, guard = nxt, guard + 1
        return None

    # ---------------------------------------------------------------- ragdoll (R41)
    def ragdoll(self, ref):
        self.live.ready()
        if not ref:
            raise ConvError('BAD_ARGUMENTS', 'ragdoll needs ref (an actor). Next: pass ref="player" or an NPC.')
        r = resolve_ref(self.live, ref, reference=True)
        kind = self.live.reads([(r['ptr'] + 4, 1)])[0]
        if not kind or kind[0] not in getattr(self.live, 'ACTOR_TYPES', (59, 60)):
            raise ConvError('NOT_AN_ACTOR', '%s is not an actor: only actors have a ragdoll. Next: call fnv_physics '
                                            'body on it.' % r['formId'])
        ctrl = self._u32(r['ptr'] + 0xAC)
        if not ctrl:
            return verdict('%s has no ragdoll controller' % r['formId'],
                           'Actor +0xAC is null: no 3D, or the actor is not in high process.', ref=r['formId'],
                           controller=None, bodies=page([]), constraints=page([]))
        c = self.live.reads([(ctrl, 0x224)])[0] or bytes(0x224)
        inst = struct.unpack_from('<I', c, 0x48)[0]
        classes = self.live.rtti([ctrl, inst])
        inst_class = (classes.get(inst) or {}).get('class') if inst else None
        controller = {'ptr': '0x%08X' % ctrl, 'class': (classes.get(ctrl) or {}).get('class'),
                      'updateType': struct.unpack_from('<I', c, 0x0C)[0],
                      'ragdollAnim': bool(c[0x41]), 'easeOut': bool(c[0x43]), 'group': struct.unpack_from('<I', c, 0x5C)[0],
                      'lookIK': bool(c[0xB1]), 'grabIK': bool(c[0x21D]), 'footIK': bool(c[0x220])}
        if inst_class != 'hkaRagdollInstance':
            return verdict('%s: the ragdoll instance was not found' % r['formId'],
                           'bhkRagdollController +0x48 holds %s, not an hkaRagdollInstance (RTTI): the offset does '
                           'not hold here, so nothing below it is read.' % (inst_class or 'nothing'),
                           ref=r['formId'], controller=controller, instance=None, bodies=page([]),
                           constraints=page([]))
        bodies, nbodies = self._array(inst + 0x08, BODY_LIMIT)
        constraints, ncons = self._array(inst + 0x14, BODY_LIMIT)
        bone_map, _ = self._array(inst + 0x20, 256)
        skeleton = self._u32(inst + 0x2C)
        bone_names = []
        if skeleton:
            data, size = struct.unpack('<Ii', self.live.reads([(skeleton + 0x18, 8)])[0] or bytes(8))
            if data and size > 0:
                raw = self.live.reads([(data, 8 * min(size, 256))])[0] or b''
                bone_names = self._strings([struct.unpack_from('<I', raw, 8 * i)[0] for i in range(len(raw) // 8)])
        body_bone = {}
        for bone, index in enumerate(bone_map):
            index = struct.unpack('<i', struct.pack('<I', index))[0]
            if index >= 0 and index not in body_bone:
                body_bone[index] = bone
        rows = []
        raws = self.live.reads([(b, 0x1C0) for b in bodies]) if bodies else []
        names = self._strings([struct.unpack_from('<I', x, 0x74)[0] if x else 0 for x in raws])
        for i, (b, x) in enumerate(zip(bodies, raws)):
            if not x:
                rows.append({'index': i, 'body': '0x%08X' % b})
                continue
            info = struct.unpack_from('<I', x, 0x2C)[0]
            bone = body_bone.get(i)
            rows.append({'index': i, 'bone': bone_names[bone] if bone is not None and bone < len(bone_names) else None,
                         'name': names[i], 'body': '0x%08X' % b, **decode(info),
                         'motion': MOTION_TYPES.get(x[0xE8], x[0xE8]),
                         'speed': round(math.sqrt(sum(v * v for v in struct.unpack_from('<3f', x, 0x1B0)))
                                        * HAVOK_TO_GAME, 1)})
        index_of = {b: i for i, b in enumerate(bodies)}
        cons_rows = []
        craws = self.live.reads([(p, 0x38) for p in constraints]) if constraints else []
        cnames = self._strings([struct.unpack_from('<I', x, 0x28)[0] if x else 0 for x in craws])
        for i, (p, x) in enumerate(zip(constraints, craws)):
            if not x:
                cons_rows.append({'index': i, 'constraint': '0x%08X' % p})
                continue
            data = struct.unpack_from('<I', x, 0x0C)[0]
            ea, eb = struct.unpack_from('<II', x, 0x14)
            cons_rows.append({'index': i, 'name': cnames[i], 'constraint': '0x%08X' % p,
                              'bodies': [index_of.get(ea), index_of.get(eb)], **self._limits(data)})
        # +0x40 (CommonLibNV "fully dynamic") stayed 0 on a falling corpse whose bodies were all dynamic (live
        # 2026-11-30), so the bodies' own motion types say how dynamic the ragdoll is
        dynamic = sum(1 for row in rows if row.get('motion') in DYNAMIC_MOTIONS)
        return verdict('%s: %d ragdoll bodies (%d dynamic), %d constraints%s' % (
                           r['formId'], nbodies, dynamic, ncons,
                           ', ragdoll animation on' if controller['ragdollAnim'] else ''),
                       'Actor +0xAC bhkRagdollController (+0x41 ragdoll anim, IK flags +0xB1, '
                       '+0x21D, +0x220) +0x48 hkaRagdollInstance: bodies +0x08, constraints +0x14, bone map +0x20, '
                       'skeleton +0x2C (bone names +0x18). Body: filter info +0x2C, name +0x74, motion +0xE8. '
                       'Limits come from the constraint atoms, checked by their type id; null when not found.',
                       ref=r['formId'], controller=controller, instance='0x%08X' % inst, dynamicBodies=dynamic,
                       skeleton='0x%08X' % skeleton if skeleton else None,
                       bodies=_capped(rows, nbodies), constraints=_capped(cons_rows, ncons))

    def _limits(self, data):
        """Constraint limits in degrees from the data's atoms; a malleable wrapper is opened first."""
        cls, wrapped = self._class(data), None
        if cls == 'hkpMalleableConstraintData':
            wrapped = cls
            data = self._u32(data + 0x0C)
            cls = self._class(data)
        out = {'type': cls, 'twist': None, 'cone': None, 'plane': None, 'hinge': None}
        if wrapped:
            out['wrapper'] = wrapped
        if not data:
            return out
        deg = lambda v: round(math.degrees(v), 1)          # noqa: E731
        if cls == 'hkpRagdollConstraintData':
            raw = self.live.reads([(data, 0x140)])[0] or b''
            if len(raw) < 0x138:
                return out
            for key, off, atom in (('twist', 0xEC, TWIST_LIMIT), ('cone', 0x100, CONE_LIMIT),
                                   ('plane', 0x114, CONE_LIMIT)):
                at = RAGDOLL_ATOMS + off
                if struct.unpack_from('<H', raw, at)[0] == atom:
                    lo, hi = struct.unpack_from('<2f', raw, at + 8)
                    # Havok's setConeAngularLimit stores min -100 rad (no lower bound): a cone has a half angle only
                    out[key] = {'enabled': bool(raw[at + 2]), 'min': None if lo <= CONE_NO_MIN else deg(lo),
                                'max': deg(hi)}
        elif cls == 'hkpLimitedHingeConstraintData':
            raw = self.live.reads([(data, 0xE0)])[0] or b''
            # the angle-limit atom sits at +0xC0 on every hinge of a live ragdoll (2026-11-30, 8 of 8 constraints of
            # Doc Mitchell); that offset is tried first, then the atom-type scan as a fallback
            for at in [HINGE_ANG_LIMIT] + list(range(0x10, len(raw) - 0x10, 2)):
                if at + 0x0C > len(raw):
                    continue
                if struct.unpack_from('<H', raw, at)[0] != ANG_LIMIT or raw[at + 2] > 1 or raw[at + 3] > 2:
                    continue
                lo, hi = struct.unpack_from('<2f', raw, at + 4)
                if -7.0 <= lo <= hi <= 7.0:
                    out['hinge'] = {'enabled': bool(raw[at + 2]), 'min': deg(lo), 'max': deg(hi)}
                    break
        return out

    def run(self, action, **a):
        if action == 'collide':
            return self.collide(a.get('ref'), a.get('target'), bool(a.get('allow_unproven')))
        if action == 'world':
            return self.world(a.get('ref'))
        if action == 'water':
            return self.water(a.get('ref'), a.get('position'))
        if action == 'ragdoll':
            return self.ragdoll(a.get('ref'))
        raise ConvError('UNKNOWN_ACTION', 'Unknown action %r. Valid: collide, world, water, ragdoll.' % action)
