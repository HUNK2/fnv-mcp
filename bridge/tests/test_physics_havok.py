"""fnv_physics collide, world, water and ragdoll (TOOL-BUILD-PLAN task 7) against a fake game memory (no game
needed): the re-implemented filter rules step by step, and each action's reads, calls and refusals."""
import math
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp import Client  # noqa: E402

from fnv_mcp.server import make_server  # noqa: E402
from test_stab_gate import GateFixture  # noqa: E402

from fnv_mcp import fnv_havok
from fnv_mcp.fnv_conv import ConvError
from fnv_mcp.fnv_havok import HavokTools, bhk_rule, decode, group_filter_rule
from fnv_mcp.fnv_inspect import HAVOK_TO_GAME, PhysicsTools


class Memory:
    def __init__(self):
        self.data = {}

    def put(self, address, raw):
        for i, b in enumerate(raw):
            self.data[address + i] = b

    def get(self, address, size):
        return bytes(self.data.get(address + i, 0) for i in range(size))


class FakeLive:
    ACTOR_TYPES = (59, 60)

    def __init__(self, memory, refs, classes=None):
        self.memory, self.refs, self.classes = memory, refs, classes or {}
        for ptr in refs.values():           # placed references (REFR 58) unless the test says otherwise
            if memory.get(ptr + 4, 1) == b'\0':
                memory.put(ptr + 4, bytes([58]))
        self.calls = []
        self.guards = []
        self.next_scratch = 0x90000
        self.on_call = {}
        self.allocations = 0
        self.identity = {'pid': 1, 'started': '1'}
        self.link = self

    def write(self, address, data):          # live.link.write
        self.memory.put(address, data)

    def game_identity(self):
        return self.identity

    def ready(self):
        return True

    def resolve(self, ref):
        if ref not in self.refs:
            raise ConvError('REF_NOT_FOUND', 'no %s' % ref)
        return {'ptr': self.refs[ref], 'formId': '0x%08X' % (0x1000 + self.refs[ref] // 0x1000)}

    def u32s(self, addresses):
        return [struct.unpack('<I', self.memory.get(a, 4))[0] for a in addresses]

    def reads(self, spans):
        return [self.memory.get(a, n) for a, n in spans]

    def rtti(self, ptrs):
        return {p: {'class': self.classes.get(p)} for p in ptrs if p}

    def form_ids(self, ptrs):
        return [{'formId': '0x%08X' % p, 'ptr': '0x%08X' % p, 'formType': self.memory.get(p + 4, 1)[0]} if p else None
                for p in ptrs]

    def scratch(self, data):
        self.allocations += 1
        address, self.next_scratch = self.next_scratch, self.next_scratch + 0x20
        self.memory.put(address, data)
        return address

    def engine_call(self, address, this, args, ret, conv, allow, guard=False):
        a = int(address, 16)
        self.calls.append((a, this, [x['value'] for x in args], conv))
        self.guards.append(guard)
        return self.on_call[a](this, [x['value'] for x in args])


def u32(v):
    return struct.pack('<I', v)


def info(layer, part=0, group=0, flags=0):
    return layer | (part << 8) | flags | (group << 16)


# ------------------------------------------------------------------ the rules
class BhkRuleTests(unittest.TestCase):
    def setUp(self):
        self.layers = [0] * 128
        self.parts = [0] * 32
        self.layers[4] = 1 << 1                     # clutter collides with static
        self.parts[3] = 1 << 5

    def rule(self, a, b):
        return bhk_rule(a, b, self.layers, self.parts)[:2]

    def test_no_collision_flag_wins_except_for_layer_40(self):
        self.assertEqual(self.rule(info(4, group=1, flags=0x4000), info(1, group=2)), (False, 'no_collision_flag'))
        self.assertEqual(self.rule(info(4, group=1), info(1, group=2, flags=0x4000)), (False, 'no_collision_flag'))
        self.assertEqual(self.rule(info(40, flags=0x4000), info(1, group=2))[1], 'group_zero')

    def test_group_zero_collides_with_anything(self):
        self.assertEqual(self.rule(info(4), info(12, group=3)), (True, 'group_zero'))

    def test_layer_table_for_different_groups(self):
        self.assertEqual(self.rule(info(4, group=1), info(1, group=2)), (True, 'layer_table'))
        self.assertEqual(self.rule(info(1, group=1), info(4, group=2)), (False, 'layer_table'))   # row of A only

    def test_layer_b_of_64_or_more_never_passes(self):
        self.layers[4] = (1 << 64) - 1
        self.assertEqual(self.rule(info(4, group=1), info(70, group=2)), (False, 'layer_table'))

    def test_bipeds(self):
        self.assertEqual(self.rule(info(8, 3, 7), info(8, 5, 8)), (False, 'biped_other_group'))
        self.assertEqual(self.rule(info(8, 3, 7), info(8, 5, 7)), (True, 'biped_part_table'))
        self.assertEqual(self.rule(info(8, 3, 7), info(8, 4, 7)), (False, 'biped_part_table'))
        # same group, biped against dead biped: the part table
        self.assertEqual(self.rule(info(8, 3, 7), info(29, 5, 7)), (True, 'biped_part_table'))

    def test_same_group_not_biped_never_collides(self):
        self.assertEqual(self.rule(info(4, group=5), info(1, group=5)), (False, 'same_group'))

    def test_linked_parts(self):
        self.assertEqual(self.rule(info(4, 2, 5, 0x8000), info(1, 3, 5, 0x8000)), (False, 'linked_parts'))
        self.assertEqual(self.rule(info(4, 2, 5, 0x8000), info(1, 5, 5, 0x8000)), (True, 'linked_parts'))
        self.assertEqual(self.rule(info(1, 2, 5, 0x8000), info(4, 5, 5, 0x8000)), (False, 'linked_layer_table'))


class GroupFilterRuleTests(unittest.TestCase):
    def test_steps(self):
        masks = [0] * 32
        masks[4] = 1 << 1
        self.assertEqual(group_filter_rule(4, 1, masks)[:2], (True, 'layer_table'))
        self.assertEqual(group_filter_rule(1, 4, masks)[:2], (False, 'layer_table'))
        a = (9 << 16) | (2 << 5) | (3 << 10)
        b = (9 << 16) | (3 << 5)
        self.assertEqual(group_filter_rule(a, b, masks)[:2], (False, 'subsystem_veto'))
        self.assertEqual(group_filter_rule((9 << 16) | (2 << 5), (9 << 16) | (3 << 5), masks)[:2], (True, 'same_group'))

    def test_decode(self):
        d = decode(info(8, 4, 0x1234, 0x8000))
        self.assertEqual((d['layer'], d['layerName'], d['part'], d['group'], d['linked'], d['noCollision']),
                         (8, 'biped', 4, 0x1234, True, False))


# ------------------------------------------------------------------ collide
A, B, WORLD, FILTER = 0x10000, 0x20000, 0x30000, 0x31000


def body_memory(m, ref, base, filter_info, world=WORLD):
    loaded, root, col, bhk, hkp = base + 0x100, base + 0x200, base + 0x300, base + 0x400, base + 0x500
    for at, v in ((ref + 0x64, loaded), (loaded + 0x14, root), (root + 0x1C, col), (col + 0x10, bhk),
                  (bhk + 0x08, hkp), (hkp + 0x08, world), (hkp + 0x2C, filter_info)):
        m.put(at, u32(v))
    return hkp


class CollideTests(unittest.TestCase):
    def make(self, cls='bhkCollisionFilter'):
        m = Memory()
        body_memory(m, A, 0x40000, info(4, group=1))
        body_memory(m, B, 0x50000, info(1, group=2))
        m.put(WORLD + 0x7C, u32(FILTER))
        m.put(fnv_havok.LAYER_MASKS + 4 * 8, struct.pack('<Q', 1 << 1))     # clutter <-> static, both rows
        m.put(fnv_havok.LAYER_MASKS + 1 * 8, struct.pack('<Q', 1 << 4))
        m.put(FILTER + 0x34 + 4 * 4, u32(1 << 1))
        live = FakeLive(m, {'a': A, 'b': B}, {FILTER: cls})
        live.on_call[fnv_havok.COLLIDE_RULE] = lambda this, args: {'eax': '00000001'}

        def group(this, args):
            m.put(args[0], b'\x01')
            return {'eax': '%08X' % args[0]}
        live.on_call[fnv_havok.GROUP_FILTER_RULE] = group
        return live

    def test_bhk_filter_without_allow_unproven_makes_no_call(self):
        live = self.make()
        out = HavokTools(live).collide('a', 'b')
        self.assertEqual(list(out)[:2], ['verdict', 'reason'])
        self.assertIs(out['collide'], True)
        self.assertEqual(out['rule'], 'layer_table')
        self.assertEqual(out['filterClass'], 'bhkCollisionFilter')
        self.assertEqual([o['engine'] for o in out['orders']], [None, None])
        self.assertIn('allow_unproven', out['engineCheck'])
        self.assertEqual(live.calls, [])
        self.assertTrue(out['sameWorld'])

    def test_cross_check_calls_the_cdecl_rule_in_both_orders(self):
        live = self.make()
        out = HavokTools(live).collide('a', 'b', allow_unproven=True)
        self.assertEqual(live.calls, [(fnv_havok.COLLIDE_RULE, None, [info(4, group=1), info(1, group=2)], 'cdecl'),
                                      (fnv_havok.COLLIDE_RULE, None, [info(1, group=2), info(4, group=1)], 'cdecl')])
        self.assertEqual(out['engineCheck'], 'agrees')
        self.assertIs(out['collide'], True)
        self.assertFalse(out['orderDependent'])

    def test_an_asymmetric_table_gives_null_and_both_orders(self):
        live = self.make()
        live.memory.put(fnv_havok.LAYER_MASKS + 1 * 8, bytes(8))     # row 4 has bit 1, row 1 lacks bit 4 (review I2)
        out = HavokTools(live).collide('a', 'b')
        self.assertIsNone(out['collide'])
        self.assertTrue(out['orderDependent'])
        self.assertEqual(out['rule'], 'order_dependent')
        self.assertEqual([(o['order'], o['collide'], o['rule']) for o in out['orders']],
                         [('ab', True, 'layer_table'), ('ba', False, 'layer_table')])
        self.assertIn('depends on the order', out['verdict'])

    def test_layer_40_exception_holds_for_a_only(self):
        live = self.make()
        live.memory.put(0x40500 + 0x2C, u32(info(40, flags=0x4000)))
        out = HavokTools(live).collide('a', 'b')
        self.assertEqual([o['rule'] for o in out['orders']], ['group_zero', 'no_collision_flag'])
        self.assertTrue(out['orderDependent'])

    def test_a_disagreeing_engine_is_reported(self):
        live = self.make()
        live.on_call[fnv_havok.COLLIDE_RULE] = lambda this, args: {'eax': '00000100'}    # al = 0
        out = HavokTools(live).collide('a', 'b', allow_unproven=True)
        self.assertEqual([o['engine'] for o in out['orders']], [False, False])
        self.assertTrue(out['engineCheck'].startswith('DIFFERS'))

    def test_group_filter_world_uses_the_havok_rule_and_its_thiscall(self):
        live = self.make('hkpGroupFilter')
        live.memory.put(FILTER + 0x34 + 1 * 4, u32(1 << 4))
        out = HavokTools(live).collide('a', 'b', allow_unproven=True)
        self.assertIs(out['collide'], True)
        self.assertEqual(len(live.calls), 2)
        call = live.calls[0]
        self.assertEqual((call[0], call[1], call[3]), (fnv_havok.GROUP_FILTER_RULE, '0x%08X' % FILTER, 'thiscall'))
        self.assertEqual(call[2][1:], [info(4, group=1), info(1, group=2)])
        self.assertEqual(out['engineCheck'], 'agrees')

    def test_unknown_filter_gives_null(self):
        live = self.make('hkpNullCollisionFilter')
        out = HavokTools(live).collide('a', 'b', allow_unproven=True)
        self.assertIsNone(out['collide'])
        self.assertEqual(live.calls, [])

    def test_different_worlds_are_said(self):
        live = self.make()
        live.memory.put(0x50500 + 0x08, u32(0x77000))
        out = HavokTools(live).collide('a', 'b')
        self.assertFalse(out['sameWorld'])
        self.assertIn('different Havok worlds', out['verdict'])

    def test_an_actor_without_a_body_points_to_ragdoll(self):
        live = self.make()
        live.refs['npc'] = 0x60000
        live.memory.put(0x60000 + 4, bytes([59]))
        with self.assertRaises(ConvError) as e:
            HavokTools(live).collide('npc', 'b')
        self.assertEqual(e.exception.code, 'NO_BODY')
        self.assertIn('ragdoll', str(e.exception))

    def test_both_refs_are_needed(self):
        with self.assertRaises(ConvError) as e:
            HavokTools(self.make()).collide('a', None)
        self.assertEqual(e.exception.code, 'BAD_ARGUMENTS')
        self.assertIn('Next:', str(e.exception))


# ------------------------------------------------------------------ world
PLAYER, CELL, BHKW, HKPW, SIM, ISL1, ISL2 = 0x14000, 0x15000, 0x16000, 0x17000, 0x18000, 0x19000, 0x1A000


class SteppingLive(FakeLive):
    """Simulation time moves on every read of it."""
    def reads(self, spans):
        out = super().reads(spans)
        for a, n in spans:
            if a == SIM + 0x14:
                t = struct.unpack('<f', self.memory.get(SIM + 0x14, 4))[0]
                self.memory.put(SIM + 0x14, struct.pack('<f', t + 0.016))
        return out


class WorldTests(unittest.TestCase):
    def make(self, cls=SteppingLive):
        m = Memory()
        m.put(PLAYER + 0x40, u32(CELL))
        m.put(CELL + 4, bytes([0x39]))                   # a TESObjectCELL
        m.put(BHKW + 0x08, u32(HKPW))
        m.put(BHKW + 0x15, b'\x01')
        m.put(HKPW + 0x08, u32(SIM))
        m.put(HKPW + 0x10, struct.pack('<3f', 0, 0, -9.8))
        m.put(HKPW + 0x28, u32(0x1B000) + struct.pack('<i', 2))      # two active islands
        m.put(0x1B000, u32(ISL1) + u32(ISL2))
        m.put(ISL1 + 0x48, u32(0x1C000) + struct.pack('<i', 7))
        m.put(ISL2 + 0x48, u32(0x1D000) + struct.pack('<i', 3))
        m.put(HKPW + 0x8C, struct.pack('<i', 4))
        m.put(HKPW + 0x7C, u32(FILTER))
        live = cls(m, {'player': PLAYER}, {FILTER: 'bhkCollisionFilter', HKPW: 'ahkpWorld'})
        live.on_call[fnv_havok.GET_BHK_WORLD] = lambda this, args: {'eax': '%08X' % BHKW}
        return live

    def test_reads_the_world(self):
        live = self.make()
        out = HavokTools(live).world(wait=0)
        self.assertEqual(live.calls[0][:2], (fnv_havok.GET_BHK_WORLD, '0x%08X' % CELL))
        self.assertIs(out['stepping'], True)
        self.assertEqual(out['islands']['active'], {'count': 2, 'entities': 10, 'biggest': 7})
        self.assertEqual(out['islands']['inactive'], {'count': 0, 'entities': 0, 'biggest': None})
        self.assertEqual(out['pendingOperations'], 4)
        self.assertIs(out['collisionEnabled'], True)
        self.assertEqual(out['filterClass'], 'bhkCollisionFilter')
        self.assertIsNone(out['memory'])
        self.assertAlmostEqual(out['gravity'][2], round(-9.8 * HAVOK_TO_GAME, 2))

    def test_a_still_world_does_not_step(self):
        out = HavokTools(self.make(FakeLive)).world(wait=0)
        self.assertIs(out['stepping'], False)

    def test_no_world(self):
        live = self.make()
        live.on_call[fnv_havok.GET_BHK_WORLD] = lambda this, args: {'eax': '00000000'}
        out = HavokTools(live).world(wait=0)
        self.assertIsNone(out['world'])

    def test_the_proven_call_runs_guarded(self):
        live = self.make()
        HavokTools(live).world(wait=0)
        self.assertEqual(live.guards, [True])           # final review I2

    def test_a_base_form_or_a_cell_is_refused_before_the_call(self):
        # final review I2: world ref=<a cell> read +0x40 of the cell and called GetbhkWorld on it
        live = self.make()
        live.refs['cell'] = CELL
        live.refs['stat'] = 0x26000
        live.memory.put(0x26000 + 4, bytes([32]))       # a STAT base form
        for spec in ('cell', 'stat'):
            with self.assertRaises(ConvError) as e:
                HavokTools(live).world(spec, wait=0)
            self.assertEqual(e.exception.code, 'NOT_A_REFERENCE')
            self.assertIn('Next:', str(e.exception))
        self.assertEqual(live.calls, [])

    def test_a_parent_cell_that_is_not_a_cell_is_refused(self):
        live = self.make()
        live.memory.put(CELL + 4, bytes([0x2A]))
        with self.assertRaises(ConvError) as e:
            HavokTools(live).world(wait=0)
        self.assertEqual(e.exception.code, 'NO_CELL')
        self.assertIn('Next:', str(e.exception))
        self.assertEqual(live.calls, [])


# ------------------------------------------------------------------ water
TES, ROCK = 0x23000, 0x24000

class WaterTests(unittest.TestCase):
    def make(self, height):
        m = Memory()
        m.put(PLAYER + 4, bytes([60]))
        m.put(PLAYER + 0x30, struct.pack('<3f', 10, 20, 30))
        m.put(PLAYER + 0x40, u32(CELL))
        m.put(CELL + 4, bytes([0x39]))
        m.put(PLAYER + 0x64, u32(0x1E000))
        m.put(0x1E000 + 4, struct.pack('<if', 1, 50.0))
        m.put(PLAYER + 0x14D, b'\x00')                   # IsSwimming's byte reads 0 for the player (live)
        m.put(PLAYER + 0x68, u32(0x1D000))                # process -> +0x138 character controller
        m.put(0x1D000 + 0x138, u32(0x1C000))
        m.put(0x1C000 + 0x3F0, u32(5))                    # controller state 5: swimming
        m.put(CELL + 0x24, b'\x02')
        m.put(CELL + 0x2C, u32(0x1F000))                  # extra list head: type 3 water
        m.put(0x1F000 + 4, bytes([3]) + bytes(3) + u32(0) + u32(0x22000))
        m.put(fnv_havok.G_TES, u32(TES))                 # g_TES holds the TES*
        live = FakeLive(m, {'player': PLAYER, 'rock': ROCK})
        live.on_call[fnv_havok.GET_WATER_HEIGHT] = lambda this, args: {'result': height, 'eax': '0'}
        return live

    def test_a_reference_under_water(self):
        live = self.make(50.0)
        out = HavokTools(live).water('player')
        call = live.calls[0]
        # this is the TES object g_TES points to, not the address of g_TES (review C1)
        self.assertEqual((call[0], call[1], call[3]), (fnv_havok.GET_WATER_HEIGHT, '0x%08X' % TES, 'thiscall'))
        self.assertEqual(call[2], [PLAYER + 0x30, CELL])          # the ref's own position, no heap block
        self.assertEqual(out['surface'], 50.0)
        self.assertEqual(out['depth'], 20.0)
        self.assertIs(out['underwater'], True)
        self.assertIs(out['swimming'], True)             # from the controller state, as IsPlayerSwimming
        self.assertIs(out['isSwimmingFlag'], False)
        self.assertEqual(out['underwaterCount'], 1)
        self.assertIs(out['cellHasWater'], True)
        self.assertEqual(out['cellWater'], '0x00022000')

    def test_the_player_gets_camera_underwater(self):
        # live 2026-11-30: resolve gives formId '00000014' (no 0x), and cameraUnderwater was missing
        live = self.make(50.0)
        resolve = live.resolve
        live.resolve = lambda ref: {**resolve(ref), 'formId': '00000014'}
        live.memory.put(fnv_havok.PLAYER_UNDERWATER, b'\x01')
        out = HavokTools(live).water('player')
        self.assertIs(out['cameraUnderwater'], True)

    def test_no_water_at_a_point(self):
        live = self.make(-3.4028234663852886e+38)
        out = HavokTools(live).water(position=[1, 2, 3])
        self.assertEqual(live.calls[0][2][1], 0)                 # no cell: the engine finds it
        self.assertIsNone(out['surface'])
        self.assertIsNone(out['depth'])
        self.assertIsNone(out['underwater'])

    def test_no_tes_object_is_refused_before_any_call(self):
        live = self.make(0.0)
        live.memory.put(fnv_havok.G_TES, u32(0))
        with self.assertRaises(ConvError) as e:
            HavokTools(live).water(position=[1, 2, 3])
        self.assertEqual(e.exception.code, 'NOT_READY')
        self.assertIn('Next:', str(e.exception))
        self.assertEqual(live.calls, [])
        self.assertEqual(live.allocations, 0)        # the refusal allocates nothing (review M1)

    def test_position_calls_reuse_one_block_per_game(self):
        live = self.make(50.0)
        tools = HavokTools(live)
        tools.water(position=[1, 2, 3])
        tools.water(position=[4, 5, 6])
        self.assertEqual(live.allocations, 1)        # review M1: no leak per call
        first, second = live.calls[0][2][0], live.calls[1][2][0]
        self.assertEqual(first, second)
        self.assertEqual(struct.unpack('<3f', live.memory.get(second, 12)), (4.0, 5.0, 6.0))
        live.identity = {'pid': 2, 'started': '2'}   # a new game process gets a new block
        tools.water(position=[7, 8, 9])
        self.assertEqual(live.allocations, 2)

    def test_physics_tools_keeps_one_havok_tools(self):
        live = self.make(50.0)
        tools = PhysicsTools(live)
        tools.run('water', position=[1, 2, 3])
        tools.run('water', position=[1, 2, 4])
        self.assertEqual(live.allocations, 1)

    def test_a_ref_with_no_cell_and_no_3d_gives_nulls(self):
        live = self.make(-3.4028234663852886e+38)
        out = HavokTools(live).water('rock', position=[5, 6, 7])
        self.assertEqual(live.calls[0][2][1], 0)
        self.assertEqual(out['position'], [5.0, 6.0, 7.0])           # the position wins over the ref's own
        for key in ('cell', 'cellHasWater', 'cellWater', 'underwaterCount', 'refWaterHeight', 'swimming',
                    'isSwimmingFlag'):
            self.assertIn(key, out)
            self.assertIsNone(out[key])

    def test_water_is_guarded_and_refuses_a_base_form(self):
        live = self.make(50.0)
        HavokTools(live).water('player')
        self.assertEqual(live.guards, [True])           # final review I2
        live.refs['stat'] = 0x26000
        live.memory.put(0x26000 + 4, bytes([32]))
        with self.assertRaises(ConvError) as e:
            HavokTools(live).water('stat')
        self.assertEqual(e.exception.code, 'NOT_A_REFERENCE')
        self.assertEqual(len(live.calls), 1)

    def test_water_passes_no_cell_that_fails_the_check(self):
        live = self.make(50.0)
        live.memory.put(CELL + 4, bytes([0x2A]))
        out = HavokTools(live).water('player')
        self.assertEqual(live.calls[0][2], [PLAYER + 0x30, 0])       # the engine finds the cell itself
        self.assertIsNone(out['cell'])

    def test_needs_a_point(self):
        with self.assertRaises(ConvError):
            HavokTools(self.make(0)).water()
        with self.assertRaises(ConvError):
            HavokTools(self.make(0)).water(position=[1, 2])


# ------------------------------------------------------------------ ragdoll
NPC, CTRL, INST, SKEL = 0x100000, 0x110000, 0x120000, 0x130000
BODIES, CONS, BONEMAP, BONES = 0x140000, 0x150000, 0x160000, 0x170000
B0, B1, C0, RD = 0x180000, 0x181000, 0x190000, 0x1A0000


class RagdollTests(unittest.TestCase):
    def make(self, inst_class='hkaRagdollInstance', atoms_ok=True):
        m = Memory()
        m.put(NPC + 4, bytes([59]))
        m.put(NPC + 0xAC, u32(CTRL))
        m.put(CTRL + 0x41, b'\x01')
        m.put(CTRL + 0x48, u32(INST))
        m.put(CTRL + 0x220, b'\x01')
        m.put(INST + 0x08, u32(BODIES) + struct.pack('<i', 2))
        m.put(INST + 0x14, u32(CONS) + struct.pack('<i', 1))
        m.put(INST + 0x20, u32(BONEMAP) + struct.pack('<i', 3))
        m.put(INST + 0x2C, u32(SKEL))
        m.put(SKEL + 0x18, u32(BONES) + struct.pack('<i', 3))
        names = (0x171000, 0x171100, 0x171200)
        for i, (p, text) in enumerate(zip(names, (b'Bip01 Root', b'Bip01 Pelvis', b'Bip01 Spine'))):
            m.put(BONES + 8 * i, u32(p))
            m.put(p, text + b'\0')
        m.put(BONEMAP, struct.pack('<3i', -1, 0, 1))
        m.put(BODIES, u32(B0) + u32(B1))
        for b, layer, part in ((B0, 8, 1), (B1, 8, 2)):
            m.put(b + 0x2C, u32(info(layer, part, 9)))
            m.put(b + 0xE8, bytes([1]))
        m.put(B0 + 0x1B0, struct.pack('<3f', 1, 0, 0))
        m.put(CONS, u32(C0))
        m.put(C0 + 0x0C, u32(RD))
        m.put(C0 + 0x14, u32(B0) + u32(B1))
        base = RD + fnv_havok.RAGDOLL_ATOMS
        if atoms_ok:
            m.put(base + 0xEC, struct.pack('<HBB', 15, 1, 0) + bytes(4) + struct.pack('<2f', -0.5, 0.5))
            m.put(base + 0x100, struct.pack('<HBB', 16, 1, 0) + bytes(4) + struct.pack('<2f', 0.0, 1.0))
        m.put(base + 0x114, struct.pack('<HBB', 16, 1, 0) + bytes(4) + struct.pack('<2f', -0.2, 0.3))
        return FakeLive(m, {'npc': NPC}, {CTRL: 'bhkRagdollController', INST: inst_class,
                                         RD: 'hkpRagdollConstraintData'})

    def test_bodies_and_limits(self):
        out = HavokTools(self.make()).ragdoll('npc')
        self.assertEqual(list(out)[:2], ['verdict', 'reason'])
        self.assertIs(out['controller']['ragdollAnim'], True)
        self.assertIs(out['controller']['footIK'], True)
        bodies = out['bodies']
        self.assertEqual((bodies['total'], bodies['count']), (2, 2))
        self.assertEqual([b['bone'] for b in bodies['rows']], ['Bip01 Pelvis', 'Bip01 Spine'])
        self.assertEqual([b['part'] for b in bodies['rows']], [1, 2])
        self.assertEqual(bodies['rows'][0]['motion'], 'dynamic')
        self.assertEqual(out['dynamicBodies'], 2)
        self.assertNotIn('fullyDynamic', out['controller'])
        self.assertAlmostEqual(bodies['rows'][0]['speed'], round(HAVOK_TO_GAME, 1))
        con = out['constraints']['rows'][0]
        self.assertEqual(con['bodies'], [0, 1])
        self.assertEqual(con['type'], 'hkpRagdollConstraintData')
        self.assertEqual(con['twist'], {'enabled': True, 'min': round(math.degrees(-0.5), 1),
                                        'max': round(math.degrees(0.5), 1)})
        self.assertEqual(con['cone']['max'], round(math.degrees(1.0), 1))
        self.assertEqual(con['plane']['min'], round(math.degrees(-0.2), 1))

    def test_more_bodies_than_read_says_so(self):
        live = self.make()
        live.memory.put(INST + 0x08, u32(BODIES) + struct.pack('<i', 70))     # 70 bodies, 2 readable rows
        bodies = HavokTools(live).ragdoll('npc')['bodies']
        self.assertEqual((bodies['total'], bodies['more']), (70, True))       # review M4
        self.assertIn('truncated', bodies)

    def test_a_wrong_atom_offset_gives_null_not_a_wrong_angle(self):
        con = HavokTools(self.make(atoms_ok=False)).ragdoll('npc')['constraints']['rows'][0]
        self.assertIsNone(con['twist'])
        self.assertIsNone(con['cone'])
        self.assertIsNotNone(con['plane'])

    def test_an_unchecked_instance_is_not_read(self):
        out = HavokTools(self.make(inst_class='SomethingElse')).ragdoll('npc')
        self.assertIsNone(out['instance'])
        self.assertEqual(out['bodies']['total'], 0)

    def test_no_controller(self):
        live = self.make()
        live.memory.put(NPC + 0xAC, u32(0))
        out = HavokTools(live).ragdoll('npc')
        self.assertIsNone(out['controller'])

    def test_not_an_actor(self):
        live = self.make()
        live.memory.put(NPC + 4, bytes([58]))           # a placed REFR, not an actor
        with self.assertRaises(ConvError) as e:
            HavokTools(live).ragdoll('npc')
        self.assertEqual(e.exception.code, 'NOT_AN_ACTOR')
        live.memory.put(NPC + 4, bytes([31]))           # a base form: refused as one (final review I2)
        with self.assertRaises(ConvError) as e:
            HavokTools(live).ragdoll('npc')
        self.assertEqual(e.exception.code, 'NOT_A_REFERENCE')

    def test_collide_refuses_a_base_form(self):
        live = CollideTests().make()
        live.memory.put(B + 4, bytes([32]))
        with self.assertRaises(ConvError) as e:
            HavokTools(live).collide('a', 'b', allow_unproven=True)
        self.assertEqual(e.exception.code, 'NOT_A_REFERENCE')
        self.assertEqual(live.calls, [])

    def test_bethesda_subclass_names_and_cone_without_minimum(self):
        # live 2026-11-30: RTTI names the game's subclasses ahkpMalleableConstraintData, and a cone atom's min is
        # Havok's -100 rad "no lower bound"
        live = self.make()
        wrap = 0x1C0000
        live.memory.put(C0 + 0x0C, u32(wrap))
        live.memory.put(wrap + 0x0C, u32(RD))
        live.classes[wrap] = 'ahkpMalleableConstraintData'
        live.memory.put(RD + fnv_havok.RAGDOLL_ATOMS + 0x100, struct.pack('<HBB', 16, 1, 0) + bytes(4)
                        + struct.pack('<2f', -100.0, 0.5))
        con = HavokTools(live).ragdoll('npc')['constraints']['rows'][0]
        self.assertEqual((con['wrapper'], con['type']), ('hkpMalleableConstraintData', 'hkpRagdollConstraintData'))
        self.assertEqual(con['cone'], {'enabled': True, 'min': None, 'max': round(math.degrees(0.5), 1)})
        self.assertIsNotNone(con['twist'])

    def test_hinge_limit_at_its_live_offset(self):
        live = self.make()
        hinge = 0x1B0000
        live.memory.put(C0 + 0x0C, u32(hinge))
        live.classes[hinge] = 'hkpLimitedHingeConstraintData'
        # a decoy atom-like word earlier in the data: the live offset +0xC0 wins
        live.memory.put(hinge + 0x40, struct.pack('<HBB', 14, 1, 0) + struct.pack('<2f', -0.1, 0.1))
        live.memory.put(hinge + fnv_havok.HINGE_ANG_LIMIT, struct.pack('<HBB', 14, 1, 0)
                        + struct.pack('<2f', -0.8727, 1.5236))
        con = HavokTools(live).ragdoll('npc')['constraints']['rows'][0]
        self.assertEqual(con['hinge'], {'enabled': True, 'min': -50.0, 'max': 87.3})

    def test_hinge_limit_found_by_atom_type(self):
        live = self.make()
        hinge = 0x1B0000
        live.memory.put(C0 + 0x0C, u32(hinge))
        live.classes[hinge] = 'hkpLimitedHingeConstraintData'
        live.memory.put(hinge + 0x10 + 0x9C, struct.pack('<HBB', 14, 1, 0) + struct.pack('<2f', -1.0, 0.25))
        con = HavokTools(live).ragdoll('npc')['constraints']['rows'][0]
        self.assertEqual(con['hinge'], {'enabled': True, 'min': round(math.degrees(-1.0), 1),
                                        'max': round(math.degrees(0.25), 1)})


class DispatchTests(unittest.TestCase):
    def test_physics_tools_routes_the_new_actions(self):
        live = RagdollTests().make()
        out = PhysicsTools(live).run('ragdoll', ref='npc')
        self.assertEqual(out['bodies']['total'], 2)

    def test_unknown_action_lists_the_new_ones(self):
        with self.assertRaises(ConvError) as e:
            PhysicsTools(FakeLive(Memory(), {})).run('nope', ref='x')
        self.assertIn('ragdoll', str(e.exception))



class EngineCallGuardTests(unittest.TestCase):
    """Final review I2: LiveService.engine_call(guard=True) runs a proven function under the companion's guard."""

    def test_guard_wire(self):
        from fakes import FakeLive as SharedFakeLive
        with SharedFakeLive(engine_control='full') as fake:
            fake.live.ready = lambda: None
            fake.live._signature = lambda f: (0x004543C0, {'status': 'proven', 'name': 'TESObjectCELL::GetbhkWorld'},
                                              'int __thiscall f()', None)
            fake.live.engine_call('0x004543C0', '0x00001000', [], 'int', 'thiscall', True)
            fake.live.engine_call('0x004543C0', '0x00001000', [], 'int', 'thiscall', True, guard=True)
            self.assertEqual([c[1] for c in fake.link.calls[-2:]], ['i', 'ig'])


class CollideGateTests(GateFixture, unittest.IsolatedAsyncioTestCase):
    """Review I1: collide's call of the unproven rule is an act call, refused under engine_control read."""

    async def test_allow_unproven_needs_full_control(self):
        async with Client(make_server(self.project)) as client:
            code, _ = await self.call(client, 'fnv_physics', {'action': 'collide', 'ref': 'player',
                                                              'target': 'crosshair', 'allow_unproven': True})
            self.assertEqual(code, 'CONTROL_DISABLED')
            self.assertEqual(self.pipe_ops, [])
            code, _ = await self.call(client, 'fnv_physics', {'action': 'collide', 'ref': 'player',
                                                              'target': 'crosshair'})
            self.assertNotEqual(code, 'CONTROL_DISABLED')


if __name__ == '__main__':
    unittest.main()
