"""Tool build task 6 (gameplay AI): the new actions of fnv_effects, fnv_systems, fnv_reaction, fnv_combat,
fnv_actor_ai and fnv_vats_odds (fnv_gameplay.GameplayTools), over a fake game memory.

The fake models only what these actions read: words in a byte map, BSSimpleList nodes, RTTI class names and form
heads by pointer, script expressions, engine calls and the companion's hooks and ring records."""
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fnv_mcp import fnv_gameplay as g  # noqa: E402
from fnv_mcp.fnv_conv import ConvError  # noqa: E402
from fnv_mcp.fnv_live import LiveError  # noqa: E402


class Mem:
    def __init__(self):
        self.bytes = {}
        self.classes = {}
        self.forms = {}
        self.values = {}
        self.strings = {}
        self.next = 0x20000000

    def put(self, address, data):
        for i, b in enumerate(data):
            self.bytes[address + i] = b

    def word(self, address, value):
        self.put(address, struct.pack('<I', value & 0xFFFFFFFF))

    def get(self, address, n):
        if any(address + i not in self.bytes for i in range(n)):
            return None
        return bytes(self.bytes[address + i] for i in range(n))

    def alloc(self, size=0x200):
        p = self.next
        self.next += (size + 0xFF) & ~0xFF
        self.put(p, b'\0' * size)
        return p

    def slist(self, address, items):
        """An inline BSSimpleList at address holding items."""
        node = address
        for k, item in enumerate(items):
            nxt = self.alloc(8) if k + 1 < len(items) else 0
            self.word(node, item)
            self.word(node + 4, nxt)
            node = nxt
        if not items:
            self.word(address, 0)
            self.word(address + 4, 0)

    def actor(self, form_id, cls='Character', name=None):
        p = self.alloc(0x1000)
        self.classes[p] = cls
        self.forms[p] = {'formId': '%08X' % form_id, 'editorId': name, 'name': name, 'class': cls}
        return p

    def form(self, form_id, cls='TESForm', name=None, size=0x200):
        p = self.alloc(size)
        self.classes[p] = cls
        self.forms[p] = {'formId': '%08X' % form_id, 'editorId': name, 'name': name, 'class': cls}
        return p


class FakeLive:
    def __init__(self, mem):
        self.m = mem
        self.refs = {}

    def in_game(self):
        return {'loaded': True}

    ready = in_game

    def reads(self, spans):
        return [self.m.get(a, n) for a, n in spans]

    def u32s(self, addresses):
        out = []
        for a in addresses:
            raw = self.m.get(a, 4)
            out.append(struct.unpack('<I', raw)[0] if raw else None)
        return out

    def walk_list(self, head, limit=500):
        out, node, seen = [], head, set()
        while node and node not in seen and len(out) < limit:
            seen.add(node)
            raw = self.m.get(node, 8)
            if not raw:
                break
            data, nxt = struct.unpack('<II', raw)
            if data:
                out.append(data)
            node = nxt
        return out

    def rtti(self, pointers):
        return {p: {'class': self.m.classes.get(p), 'subobjectOffset': 0} for p in pointers if p}

    def values(self, expressions, ref=0):
        return [self.m.values.get((e, ref)) for e in expressions]

    def resolve(self, spec):
        p = self.refs[spec]
        return {'ptr': p, 'formId': self.m.forms[p]['formId'], 'expr': spec}


class FakeLink:
    def __init__(self, mem):
        self.m = mem
        self.calls = []
        self.eax = {}
        self.writes = []
        self.hooks = []

    def batch(self, ops):
        return [self.one(*op) for op in ops]

    def one(self, name, *args):
        if name == 'rs':
            text = self.m.strings.get(int(args[0], 16))
            return {'ok': text is not None, 'text': text}
        if name == 'call':
            self.calls.append(args)
            key = (int(args[0], 16), int(args[2], 16), int(args[4], 16) if len(args) > 4 else None)
            return {'ok': True, 'eax': '0x%08X' % self.eax.get(key, 0)}
        if name == 'wr':
            self.writes.append(args)
            return {'ok': True}
        if name == 'hook':
            hook = {'id': len(self.hooks) + 1, 'target': args[0], 'label': bytes.fromhex(args[-1]).decode(),
                    'seqAddress': '0x00000010', 'records': '0x00000100', 'filter': (args[4], args[5]),
                    'snap': (args[10], args[11])}
            self.hooks.append(hook)
            return {'ok': True, 'hook': hook}
        raise AssertionError('unexpected op %s' % name)


class FakeDeep:
    def __init__(self, link):
        self.link = link
        self.recs = {}

    def hooks(self):
        return list(self.link.hooks)

    def remove(self, hook_id):
        self.link.hooks = [h for h in self.link.hooks if h['id'] != hook_id]

    def records(self, h, since=0, limit=4096):
        recs = self.recs.get(h['label'], [])
        return len(recs), recs, 0


class FakeAgent:
    def __init__(self, mem):
        self.m = mem
        self.live = FakeLive(mem)
        self.link = FakeLink(mem)
        self.deep = FakeDeep(self.link)
        self.buffer = mem.alloc(0x1000)

    def _buffer(self):
        return self.buffer

    def describe_pointers(self, pointers):
        return {p: dict(self.m.forms[p]) for p in pointers if p in self.m.forms}


def record(seq, ecx, args, eax=0, snap=b'', frame=1, kind=2):
    r = [0] * 48
    r[0], r[1], r[3], r[8], r[22] = seq, kind, ecx, eax, frame
    for i, a in enumerate(args):
        r[12 + i] = a
    snap = snap.ljust(96, b'\0')
    r[24:48] = struct.unpack('<24I', snap)
    return r


class Base(unittest.TestCase):
    def setUp(self):
        self.m = Mem()
        # ProcessLists, VATS, misc stats tables and the data handler live at their real addresses in the fake
        self.m.put(g.PROCESS_LISTS, b'\0' * 0x160)
        self.m.put(g.VATS_SINGLETON, b'\0' * 0x48)
        self.agent = FakeAgent(self.m)
        self.t = g.GameplayTools(self.agent)


class CensusTests(Base):
    def test_actors_per_level_and_why_for_one_ref(self):
        a1, a2, low = self.m.actor(0x100, name='A'), self.m.actor(0x200, name='B'), self.m.actor(0x300, name='C')
        other = self.m.form(0x400, cls='Projectile')
        lonely = self.m.actor(0x500, name='Lonely')
        for p, level in ((a1, 0), (a2, 0), (low, 3)):
            proc = self.m.alloc(0x40)
            self.m.word(p + 0x68, proc)
            self.m.word(proc + 0x28, level)
        array = self.m.alloc(0x40)
        for i, p in enumerate((a1, a2, other, low)):
            self.m.word(array + 4 * i, p)
        self.m.word(g.PROCESS_LISTS + 8, array)
        heads, tails = (0, 3, 3, 3), (3, 3, 3, 4)
        for k in range(4):
            self.m.word(g.PROCESS_LISTS + 0x14 + 4 * k, heads[k])
            self.m.word(g.PROCESS_LISTS + 0x24 + 4 * k, tails[k])
        self.m.slist(g.PROCESS_LISTS + 0x80, [a1, low])
        self.agent.live.refs['lonely'] = lonely
        out = self.t.census('lonely')
        self.assertTrue(out['verdict'].startswith('3 actors'))
        self.assertEqual(out['counts'], {'high': 3, 'middle high': 0, 'middle low': 0, 'low': 1})
        self.assertEqual([r['list'] for r in out['rows']], ['high', 'high', 'low'])
        self.assertEqual(out['rows'][0]['processLevel'], 'high')
        self.assertEqual(out['rows'][1]['inAliveList'], False)
        self.assertIsNone(out['ref']['list'])
        self.assertIn('In no process list', out['ref']['why'])
        self.assertEqual(out['total'], 3)


    def _one_level(self, actors):
        array = self.m.alloc(0x40)
        for i, p in enumerate(actors):
            proc = self.m.alloc(0x40)
            self.m.word(p + 0x68, proc)
            self.m.word(proc + 0x28, 0)
            self.m.word(array + 4 * i, p)
        self.m.word(g.PROCESS_LISTS + 8, array)
        for k in range(4):
            self.m.word(g.PROCESS_LISTS + 0x14 + 4 * k, 0 if k == 0 else len(actors))
            self.m.word(g.PROCESS_LISTS + 0x24 + 4 * k, len(actors))

    def test_empty_alive_list_gives_null_not_false(self):
        # Live check 2026-11-30: after a coc start the alive list (+0x80) is empty; it is rebuilt only on a save load.
        a = self.m.actor(0x100, name='Doc')
        self._one_level([a])
        self.m.slist(g.PROCESS_LISTS + 0x80, [])
        out = self.t.census()
        self.assertIsNone(out['rows'][0]['inAliveList'])
        self.assertEqual(out['aliveListCount'], 0)

    def test_why_for_the_player_and_a_non_actor(self):
        a = self.m.actor(0x100, name='Doc')
        self._one_level([a])
        self.m.slist(g.PROCESS_LISTS + 0x80, [])
        self.agent.live.refs['player'] = self.m.actor(0x14, cls='PlayerCharacter', name='Player')
        self.agent.live.refs['floor'] = self.m.form(0x500, cls='TESObjectREFR', name='Floor')
        self.assertIn('player is updated on its own', self.t.census('player')['ref']['why'])
        self.assertIn('Not an actor', self.t.census('floor')['ref']['why'])

class CrimeTests(Base):
    def crime(self, kind, criminal, target, witnesses, reported, guards):
        c = self.m.alloc(0x40)
        self.m.word(c + 4, kind)
        self.m.word(c + 8, target)
        self.m.word(c + 0x0C, criminal)
        self.m.put(c + 0x10, bytes([reported]))
        self.m.slist(c + 0x1C, witnesses)
        self.m.put(c + 0x2C, bytes([guards]))
        self.m.put(c + 0x34, struct.pack('<f', 12.5))
        return c

    def test_lists_are_walked_and_filtered_by_actor(self):
        player = self.m.actor(0x14, cls='PlayerCharacter', name='Player')
        victim, w1, w2 = self.m.actor(0x100, name='Victim'), self.m.actor(0x200, name='W1'), self.m.actor(0x300, name='W2')
        c1 = self.crime(4, player, victim, [w1, w2], 1, 1)
        c2 = self.crime(0, victim, w1, [], 0, 0)
        murder, steal = self.m.alloc(8), self.m.alloc(8)
        self.m.slist(murder, [c1])
        self.m.slist(steal, [c2])
        self.m.word(g.PROCESS_LISTS + 0x44 + 4 * 4, murder)
        self.m.word(g.PROCESS_LISTS + 0x44, steal)
        out = self.t.crimes()
        self.assertEqual(out['total'], 2)
        murder_row = [r for r in out['rows'] if r['list'] == 'murder'][0]
        self.assertEqual(murder_row['witnessCount'], 2)
        self.assertTrue(murder_row['reported'] and murder_row['guardsResponding'])
        self.assertEqual(murder_row['criminal']['formId'], '00000014')
        self.assertEqual(murder_row['when'], 12.5)
        # filter: W2 only witnessed the murder; it holds no crime against the player (no extra list)
        self.agent.live.refs['w2'] = w2
        out = self.t.crimes('w2')
        self.assertEqual([r['type'] for r in out['rows']], ['murder'])
        self.assertEqual(out['actorCrimeList']['count'], 0)

    def test_actor_crime_list_from_extra_data(self):
        npc = self.m.actor(0x100, name='Angry')
        crime = self.crime(3, 0, npc, [], 1, 0)
        extra = self.m.alloc(0x10)
        self.m.put(extra + 4, bytes([0x35]))
        lst = self.m.alloc(8)
        self.m.slist(lst, [crime])
        self.m.word(extra + 0x0C, lst)
        self.m.word(npc + 0x48, extra)
        self.agent.live.refs['angry'] = npc
        out = self.t.crimes('angry')
        self.assertEqual(out['actorCrimeList']['types'], ['attack'])


class VatsTests(Base):
    def test_mode_and_commands(self):
        target = self.m.actor(0x100, name='Raider')
        cmd = self.m.alloc(0x28)
        self.m.word(cmd, 4)                    # attack rifle
        self.m.word(cmd + 0x0C, target)
        self.m.word(cmd + 0x10, 25)            # PerceptionCondition: the head
        self.m.put(cmd + 0x20, struct.pack('<f', 25.0))
        self.m.slist(g.VATS_SINGLETON, [cmd])
        self.m.word(g.VATS_SINGLETON + 8, 1)
        out = self.t.vats_queue()
        self.assertEqual(out['mode'], 'target select')
        self.assertEqual(out['rows'][0]['action'], 'attack rifle')
        self.assertEqual(out['rows'][0]['limb'], 'PerceptionCondition')
        self.assertEqual(out['rows'][0]['actionPoints'], 25.0)
        self.assertEqual(out['rows'][0]['target']['formId'], '00000100')


class SystemsTests(Base):
    def test_stats_names_and_values(self):
        for i in range(g.MISC_STAT_COUNT):
            stat = self.m.alloc(8)
            self.m.word(stat + 4, i * 2)
            self.m.word(g.MISC_STATS + 4 * i, stat)
            name = self.m.alloc(16)
            self.m.word(g.MISC_STAT_NAMES + 4 * i, name)
            self.m.strings[name] = 'Stat%d' % i
        out = self.t.stats('stat4', limit=100)
        self.assertEqual([r['name'] for r in out['rows']], ['Stat4', 'Stat40', 'Stat41', 'Stat42'])
        self.assertEqual(out['rows'][0]['value'], 8)

    def handler(self):
        dh = self.m.alloc(0x200)
        self.m.word(g.DATA_HANDLER_PTR, dh)
        return dh

    def test_reputation_values_and_rank_rule_without_a_call(self):
        dh = self.handler()
        rep = self.m.form(0x1000, cls='TESReputation', name='RepNVNCR')
        self.m.put(rep + 0x40, struct.pack('<3f', 100.0, 30.0, 60.0))
        other = self.m.form(0x1001, cls='TESFaction', name='NotARep')
        self.m.slist(dh + 0x90, [rep, other])
        for setting, value in zip(g.REPUTATION_THRESHOLDS, (0.1, 0.25, 0.5)):
            self.m.put(setting + 4, struct.pack('<f', value))
        calls = len(self.agent.link.calls)
        out = self.t.reputation()
        row = out['rows'][0]
        self.assertEqual((row['fame'], row['infamy'], row['fameRank'], row['infamyRank']),
                         (30.0, 60.0, 'medium', 'high'))
        self.assertEqual(out['skipped'], 1)                      # the non-reputation pointer is not read
        self.assertEqual(len(self.agent.link.calls), calls)      # no engine call
        self.assertIn('1 with fame or infamy', out['verdict'])

    def test_reputation_rank_unknown_without_the_settings(self):
        dh = self.handler()
        rep = self.m.form(0x1000, cls='TESReputation', name='RepNVNCR')
        self.m.put(rep + 0x40, struct.pack('<3f', 100.0, 30.0, 0.0))
        self.m.slist(dh + 0x90, [rep])
        row = self.t.reputation()['rows'][0]
        self.assertEqual((row['fameRank'], row['infamyRank']), (None, None))

    def test_challenges_progress_and_completed_bit(self):
        dh = self.handler()
        c = self.m.form(0x2000, cls='TESChallenge', name='ChKill')
        self.m.put(c + 0x54, struct.pack('<iiHHi', 0, 10, 0, 0, 0))
        self.m.put(c + 0x6C, struct.pack('<ii', 10, 2))
        self.m.slist(dh + 0x98, [c])
        out = self.t.challenges()
        self.assertEqual(out['rows'][0]['type'], 'kill from a list')
        self.assertTrue(out['rows'][0]['completed'])
        self.assertEqual(out['verdict'], '1 challenges, 1 completed')


    def test_challenge_types_scripted_and_unknown(self):
        # Live check 2026-11-30: 50 DLC challenges have type 13 (scripted); they showed null before.
        dh = self.handler()
        cs = []
        for k, t in enumerate((13, 12, 40)):
            c = self.m.form(0x2000 + k, cls='TESChallenge', name='Ch%d' % k)
            self.m.put(c + 0x54, struct.pack('<iiHHi', t, 1, 0, 0, 1))
            self.m.put(c + 0x6C, struct.pack('<ii', 0, 0))
            cs.append(c)
        self.m.slist(dh + 0x98, cs)
        self.assertEqual([r['type'] for r in self.t.challenges()['rows']], ['scripted', 'craft using an item', 40])

class EffectsLogTests(Base):
    def test_start_filters_on_the_target_and_stop_removes_both(self):
        npc = self.m.actor(0x100, name='Doc')
        self.agent.live.refs['doc'] = npc
        self.m.put(g.ADD_ACTIVE_EFFECT, bytes.fromhex('5589e583ec10') + b'\x90' * 18)
        self.m.put(g.STACK_ACTIVE_EFFECT, bytes.fromhex('5589e583ec10') + b'\x90' * 18)
        self.m.word(0x10, 0)
        out = self.t.effects_log('start', 'doc')
        self.assertTrue(out['started'])
        labels = [h['label'] for h in self.agent.link.hooks]
        self.assertEqual(labels, list(g.FX_LABELS))
        self.assertEqual(int(self.agent.link.hooks[0]['filter'][1], 16), npc + 0x94)
        self.assertEqual(self.t.effects_log('stop')['stopped'], 2)
        self.assertEqual(self.agent.link.hooks, [])

    def test_read_names_refused_resisted_and_stacked(self):
        npc = self.m.actor(0x100, name='Doc')
        poison = self.m.form(0x300, cls='AlchemyItem', name='Poison')
        mgef = self.m.form(0x400, cls='EffectSetting', name='DamageHealth')
        self.m.put(mgef + 0x58, struct.pack('<I', 1) + b'\0' * 12 + struct.pack('<i', 19))   # hostile, PoisonResist
        item = self.m.alloc(0x18)
        self.m.word(item + 0x14, mgef)
        self.m.values[('GetAV PoisonResist', npc)] = 100.0
        snap = bytearray(0x48)
        struct.pack_into('<I', snap, 0x0C, item)
        struct.pack_into('<f', snap, 0x1C, 5.0)
        struct.pack_into('<f', snap, 0x20, 10.0)
        struct.pack_into('<I', snap, 0x2C, 5)
        self.agent.link.hooks = [{'id': 1, 'label': g.FX_LABELS[0], 'seqAddress': '0x10', 'target': '0x0'},
                                 {'id': 2, 'label': g.FX_LABELS[1], 'seqAddress': '0x14', 'target': '0x0'}]
        self.m.word(0x10, 2)
        self.m.word(0x14, 1)
        self.agent.deep.recs = {g.FX_LABELS[0]: [record(1, npc + 0x94, [0, poison, 0x5000], 0, bytes(snap), frame=5),
                                                 record(2, npc + 0x94, [0, poison, 0x5000], 0, bytes(snap), frame=5, kind=1)],
                                g.FX_LABELS[1]: [record(1, npc + 0x94, [poison, 0, 0x5000], 1, bytes(snap), frame=6)]}
        out = self.t.effects_log('read')
        self.assertEqual(out['counts'], {'refused': 1, 'stacked': 1})
        refused = out['rows'][0]
        self.assertEqual(refused['target']['formId'], '00000100')
        self.assertEqual(refused['itemType'], 'poison')
        self.assertEqual(refused['resist'], {'actorValue': 'PoisonResist', 'valueNow': 100.0})
        self.assertIn('Fully resisted', refused['reason'])
        self.assertEqual(refused['requestedMagnitude'], 5.0)
        self.assertEqual(out['rows'][1]['outcome'], 'stacked')

    def test_poison_item_effects_all_use_poison_resist_and_item_is_the_form(self):
        # Live check 2026-11-30: PoisonResist 100 refused all three effects of BarkScorpionPoison, two of them with no
        # resist value; and the item argument is a MagicItem subobject (a stimpak named 01011900 without the offset).
        npc = self.m.actor(0x100, name='Doc')
        spell = self.m.form(0x300, cls='SpellItem', name='BarkScorpionPoison')
        sub = spell + 0x18
        mgef = self.m.form(0x400, cls='EffectSetting', name='ReducePerception')
        self.m.put(mgef + 0x58, struct.pack('<I', 0) + b'\0' * 12 + struct.pack('<i', -1))   # not hostile, no resist
        item = self.m.alloc(0x18)
        self.m.word(item + 0x14, mgef)
        self.m.values[('GetAV PoisonResist', npc)] = 100.0
        orig_rtti = self.agent.live.rtti
        self.agent.live.rtti = lambda ps: {**orig_rtti(ps), **({sub: {'class': 'SpellItem', 'subobjectOffset': 0x18}}
                                                                if sub in ps else {})}
        snap = bytearray(0x48)
        struct.pack_into('<I', snap, 0x0C, item)
        struct.pack_into('<I', snap, 0x2C, 5)
        self.agent.link.hooks = [{'id': 1, 'label': g.FX_LABELS[0], 'seqAddress': '0x10', 'target': '0x0'},
                                 {'id': 2, 'label': g.FX_LABELS[1], 'seqAddress': '0x14', 'target': '0x0'}]
        self.m.word(0x10, 2)
        self.m.word(0x14, 0)
        self.agent.deep.recs = {g.FX_LABELS[0]: [record(1, npc + 0x94, [0, sub, 0x5000], 0, bytes(snap), frame=5),
                                                 record(2, npc + 0x94, [0, sub, 0x5000], 0, bytes(snap), frame=5)],
                                g.FX_LABELS[1]: []}
        out = self.t.effects_log('read', limit=1)
        row = out['rows'][0]
        self.assertEqual(row['item']['formId'], '00000300')
        self.assertEqual(row['resist'], {'actorValue': 'PoisonResist', 'valueNow': 100.0})
        self.assertIn('Fully resisted', row['reason'])
        self.assertTrue(out['verdict'].startswith('2 effect attempts'))

    def test_read_without_start_says_what_to_do(self):
        with self.assertRaises(LiveError) as ctx:
            self.t.effects_log('read')
        self.assertIn('mode=start', str(ctx.exception))

    def test_refusal_branches(self):
        self.assertIn('Added', g.GameplayTools._refusal(True, None, None, None, 0, 1))
        self.assertIn('Fully resisted', g.GameplayTools._refusal(False, 'FireResist', 100, True, 0, 1))
        self.assertNotIn('Fully', g.GameplayTools._refusal(False, 'FireResist', 100, True, 4, 1))   # abilities skip it
        self.assertIn('hostile', g.GameplayTools._refusal(False, 'FireResist', 20, True, 0, 1))
        self.assertIn('cannot see', g.GameplayTools._refusal(False, None, None, False, 0, None))


class CombatPlanTests(Base):
    def test_read_groups_expansions_by_planner_without_owner(self):
        # Live check 2026-11-30: the planner is a temporary object; its +0x2058 owner is stale by read time, so rows
        # carry no actor (and nothing reads +0x2058).
        npc = self.m.actor(0x100, name='Raider')
        ctrl = self.m.alloc(0x200)
        self.m.classes[ctrl] = 'CombatController'
        self.m.word(ctrl + 0xBC, npc)
        planner = self.m.alloc(0x2100)
        self.m.word(planner + 0x2058, ctrl)
        self.agent.link.hooks = [{'id': 1, 'label': g.PLAN_LABEL, 'seqAddress': '0x10', 'target': '0x0'}]
        self.m.word(0x10, 3)
        cost = struct.pack('<f', 2.5)
        self.agent.deep.recs = {g.PLAN_LABEL: [record(1, planner, [0x7000, 0x7100], 1, cost),
                                               record(2, planner, [0x7000, 0x7100], 0, struct.pack('<f', 9.0)),
                                               record(3, planner, [0x7000, 0x7100], 1, cost, kind=1)]}
        out = self.t.combat_plan('read')
        row = out['rows'][0]
        self.assertIsNone(row['actor'])
        self.assertIn('planning call', out['actorReason'])
        self.assertEqual((row['nodesExpanded'], row['deadEnds'], row['cheapestCost'], row['highestCost']), (2, 1, 2.5, 9.0))
        self.assertEqual(out['verdict'], '1 planners searched, 2 nodes expanded, 1 dead ends')

    def test_start_hooks_expand_node_with_the_node_cost(self):
        self.m.put(g.EXPAND_NODE, bytes.fromhex('5589e583ec10') + b'\x90' * 18)
        self.m.word(0x10, 0)
        self.t.combat_plan('start')
        h = self.agent.link.hooks[0]
        self.assertEqual((h['label'], int(h['target'], 16)), (g.PLAN_LABEL, g.EXPAND_NODE))
        self.assertEqual(int(h['snap'][1], 16), 12)


class ThreatTests(Base):
    def test_threats_groups_and_cover(self):
        npc = self.m.actor(0x100, name='Raider')
        self.m.put(npc + 0x30, struct.pack('<3f', 0.0, 0.0, 0.0))
        grenade = self.m.form(0x900, cls='GrenadeProjectile', name='Frag')
        self.m.put(grenade + 0x30, struct.pack('<3f', 100.0, 0.0, 0.0))
        threat = self.m.alloc(0x40)
        self.m.put(threat, struct.pack('<Iffff', grenade, 256.0, 1.0, 3.0, 50.0))
        tmap, table, item = self.m.alloc(0x20), self.m.alloc(0x10), self.m.alloc(0x10)
        self.m.put(tmap + 4, struct.pack('<III', 1, table, 1))
        self.m.word(table, item)
        self.m.put(item, struct.pack('<III', 0, 7, threat))
        group, strat = self.m.alloc(0x160), self.m.alloc(0x10)
        self.m.classes[strat] = 'CombatGroupStrategyAmbush'
        self.m.word(strat + 4, 3)
        self.m.word(group + 0x28, strat)
        self.m.word(group + 0x20, 2)
        arr = self.m.alloc(8)
        self.m.word(arr, group)
        mgr = self.m.alloc(0x40)
        self.m.word(mgr + 4, arr)
        self.m.put(mgr + 0x0A, struct.pack('<H', 1))
        self.m.word(mgr + 0x14, tmap)
        self.m.word(g.COMBAT_MANAGER_PTR, mgr)
        self.agent.live.refs['raider'] = npc
        self.m.classes[npc] = 'Creature'
        # the actor has no combat controller: every group is shown
        out = self.t.combat_threat('raider')
        self.assertEqual(out['rows'][0]['threat']['formId'], '00000900')
        self.assertEqual(out['rows'][0]['distance'], 100.0)
        self.assertTrue(out['rows'][0]['actorInside'])
        self.assertEqual(out['groups'][0]['strategy'], 'ambush')
        self.assertEqual(out['groups'][0]['members'], 2)
        self.assertEqual(out['cover']['reserved'], 0)

    def test_no_manager_yet(self):
        self.m.word(g.COMBAT_MANAGER_PTR, 0)
        out = self.t.combat_threat()
        self.assertEqual((out['verdict'], out['total']), ('No combat manager', 0))


class BarkTests(Base):
    def setUp(self):
        super().setUp()
        self.player = self.m.actor(0x14, cls='PlayerCharacter', name='Player')
        self.m.word(g.PLAYER_PTR, self.player)
        self.ed = self.m.actor(0x100, cls='Creature', name='ED-E')
        self.m.slist(self.player + 0x5FC, [self.ed])
        self.m.word(self.player + 0xD68, 1)
        entry = self.m.alloc(0x10)
        self.m.put(entry, struct.pack('<IiII', self.ed, 7, 5000, 1800))
        self.m.slist(g.BARK_LIST, [entry])
        self.agent.live.refs['ede'] = self.ed

    def test_queue_and_teammates(self):
        out = self.t.barks()
        self.assertEqual(out['queue'][0]['bark'], 'out of ammo')
        self.assertEqual(out['teammates'][0]['formId'], '00000100')
        self.assertEqual(out['teammateCount'], 1)
        self.assertIsNone(out['trigger'])                       # fix round 1 (I2): no test trigger
        self.assertIn('probable', out['triggerReason'])
        self.assertEqual(self.agent.link.calls, [])



class LiveStatusTests(Base):
    """Final review M2: answers read their live status from the facts, so settled facts no longer say pending."""

    def test_every_live_key_is_a_gameplay_fact(self):
        from fnv_mcp.fnv_facts import FACTS, GAMEPLAY_FACTS
        for action, keys in g.LIVE_KEYS.items():
            for key in keys:
                self.assertIn(key, GAMEPLAY_FACTS, action)
                self.assertIn(key, FACTS, action)

    def test_an_answer_no_longer_says_pending(self):
        out = self.t.vats_queue()
        self.assertNotIn('pending', out['live'])
        self.assertTrue(out['live'].startswith('checked live'), out['live'])
        self.assertIn('VATS.singleton', out['live'])

    def test_live_status_follows_the_facts(self):
        from fnv_mcp import fnv_facts
        from unittest import mock
        facts = {'A': {'live': 'checked 2026-11-30: ok'}, 'B': {'live': 'partly 2026-11-30: half'},
                 'C': {'live': 'pending'}}
        with mock.patch.dict(fnv_facts.FACTS, facts):
            self.assertEqual(fnv_facts.live_status('A'), 'checked live (fnv_facts: A)')
            self.assertEqual(fnv_facts.live_status('A', 'B'), 'checked live; partly for B (fnv_facts: A, B)')
            self.assertEqual(fnv_facts.live_status('A', 'C'), 'pending for C; the rest checked live (fnv_facts: A, C)')
            self.assertTrue(fnv_facts.live_status('not a fact').startswith('pending for not a fact'))


if __name__ == '__main__':
    unittest.main()
