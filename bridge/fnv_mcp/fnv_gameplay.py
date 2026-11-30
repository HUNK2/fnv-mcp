"""Gameplay AI actions (tool build task 6): why an effect did not apply, reputation and challenges, crimes, the
combat planner, follower barks, the combat threat map, the process-list census and the VATS command queue.

Each action is a new action on an existing tool:
  fnv_effects log               hooks MagicTarget::AddActiveEffect and StackActiveEffect (observe only)
  fnv_systems reputation        TESReputation fame/infamy and the rank rule of GetReputationLevel (re-done in Python)
  fnv_systems challenges|stats  TESChallenge progress and the 43 misc stats
  fnv_reaction crimes           the five crime lists of ProcessLists, witnesses, reported, guards responding
  fnv_combat plan               hooks CombatPlanner ExpandNode (observe only)
  fnv_combat threat             the combat manager's threat map, reserved cover and each group's strategy
  fnv_actor_ai barks            the follower bark queue and the player's teammates (no trigger: fix round 1)
  fnv_actor_ai census           which actor is in which process list (high, middle high, middle low, low)
  fnv_vats_odds queue           the VATS command queue and mode

Every address and layout is in fnv_facts.GAMEPLAY_FACTS with its proof status and live status (checked live
2026-11-30, bridge/docs/history/livecheck-nt-gameplay.md); each answer's `live` field is read from those facts
(LIVE_KEYS below). Functions with a decomp name
only (FindCrime 0x00972570, ExpandNode 0x009950C0, AddActiveEffect, StackActiveEffect) are never called: they are
hooked to observe or not used at all. No action calls an engine function on a pointer it walked.
"""
import math
import struct

from .fnv_conv import ConvError, page, resolve_ref, verdict
from .fnv_engine_ai import SEL_ARG, EngineAITools, GET_COMBAT_CONTROLLER, _f, _r
from .fnv_facts import ACTOR_VALUES, live_status
from .fnv_link import word
from .fnv_live import LiveError

# the GAMEPLAY_FACTS behind each action's answer: its `live` field is read from them (final review M2)
LIVE_KEYS = {
    'effects_log': ('MagicTarget::AddActiveEffect', 'MagicTarget::StackActiveEffect', 'ActiveEffect.layout',
                    'EffectSetting.flags'),
    'reputation': ('TESDataHandler.reputations', 'TESReputation.values', 'TESReputation::GetReputationLevel'),
    'challenges': ('TESChallenge.progress',),
    'stats': ('MiscStats.table',),
    'crimes': ('ProcessLists.crimeLists', 'Crime.layout', 'ExtraPlayerCrimeList.crimes'),
    'combat_plan': ('CombatPlanner::ExpandNode',),
    'combat_threat': ('CombatManager.pointer', 'CombatThreat.layout', 'CombatGroup.strategy'),
    'barks': ('FollowerBarks.queue', 'PlayerCharacter.teammates'),
    'census': ('ProcessLists.levels',),
    'vats_queue': ('VATS.singleton',),
}

SEL_ECX = 1

# ------------------------------------------------------------------------------------------- addresses
PROCESS_LISTS = 0x011E0E80          # g_kProcessLists (decomp processlists_ProcessLists.h; used by fnv_memory)
DATA_HANDLER_PTR = 0x011C3F2C        # TESDataHandler* (xNVSE g_dataHandler; fnv_agent DATA_HANDLER)
PLAYER_PTR = 0x011DEA3C              # PlayerCharacter*
VATS_SINGLETON = 0x011F2250          # VATS object (decomp vats.cpp DAT_011f2250; ClearCommandList runs on it)
COMBAT_MANAGER_PTR = 0x011F1958      # CombatManager* (decomp combatstate.cpp DAT_011f1958 -> +0x14 threat map)
BARK_LIST = 0x011E0098               # BSSimpleList<FollowerBarkEntry*> (decomp followerbarks.cpp UpdateBarks)
MISC_STAT_NAMES = 0x01189280         # const char*[43] (FindMiscStatIndex 0x004D5EB0)
MISC_STATS = 0x011C6D50              # MiscStat*[43] {display name setting*, int value} (AddMiscStat 0x004D5E10)
MISC_STAT_COUNT = 43

ADD_ACTIVE_EFFECT = 0x00823210       # MagicTarget::AddActiveEffect (decomp name), thiscall (caster, item, effect) -> bool
STACK_ACTIVE_EFFECT = 0x00824C00     # MagicTarget::StackActiveEffect (decomp name), thiscall (item, caster, effect) -> bool
EXPAND_NODE = 0x009950C0             # CombatPlanner ExpandNode (class proven, decomp name), thiscall (node, out) -> bool
# TESReputation::GetReputationLevel 0x00616950 (proven) compares fame (or infamy) / maximum with three game settings;
# fnv_systems reputation does the same comparison in Python on values it reads (fix round 1, I1: no engine call
# from a read action on pointers of an unverified list). Settings: the value is at +4 (FUN_00403e20, decomp).
REPUTATION_THRESHOLDS = (0x011CBA7C, 0x011CBC70, 0x011CBD68)

FX_LABELS = ('fnvmcp_fx_add', 'fnvmcp_fx_stack')
PLAN_LABEL = 'fnvmcp_cplan'

ACTOR_CLASSES = ('Actor', 'Character', 'Creature', 'PlayerCharacter')
LEVELS = ('high', 'middle high', 'middle low', 'low')
CRIME_TYPES = ('steal', 'pickpocket', 'trespass', 'attack', 'murder')
SPELL_TYPES = ('spell', 'disease', 'power', 'lesser power', 'ability', 'poison', 'enchantment', 'potion',
               'ingredient', 'leveled spell', 'addiction')
CHALLENGE_TYPES = ('kill from a list', 'kill a specific form', 'kill a category', 'hit', 'discover', 'use an item',
                   'acquire', 'skill', 'damage', 'use an item from a list', 'acquire from a list', 'misc stat',
                   'craft using an item', 'scripted')
REPUTATION_RANKS = ('none', 'low', 'medium', 'high')
STRATEGIES = ('fall back', 'advance', 'flank', 'ambush')
VATS_MODES = ('none', 'target select', 'menu', 'scan', 'playback')
VATS_ACTIONS = ('attack unarmed', 'attack one-hand melee', 'attack two-hand melee', 'attack pistol', 'attack rifle',
                'attack handle', 'attack launcher', 'attack grenade', 'attack mine', 'reload', 'crouch', 'stand',
                'switch weapon', 'toggle weapon drawn', 'heal', 'player VATS death', 'special weapon attack',
                'special unarmed attack', 'kill shot', 'attack thrown', 'special unarmed attack 2',
                'special unarmed attack 3')
BARK_TYPES = ('knocked out', 'knocked back', 'crippled', 'died', 'minor health warning', 'major health warning',
              'crippled reminder', 'out of ammo', 'weapon broke', 'weapon ineffective', 'used doctors bag', 'came to',
              'stealthing', 'regenerating')
MISC_STAT_FALLBACK = (
    'Quests Completed', 'Locations Discovered', 'People Killed', 'Creatures Killed', 'Locks Picked',
    'Computers Hacked', 'Stimpaks Taken', 'Rad-X Taken', 'RadAway Taken', 'Chems Taken', 'Times Addicted',
    'Mines Disarmed', 'Speech Successes', 'Pockets Picked', 'Pants Exploded', 'Books Read', 'Health from Stimpaks',
    'Weapons Created', 'Health from Food', 'Water Consumed', 'Sandman Kills', 'Paralyzing Punches',
    'Robots Disabled', 'Times Slept', 'Corpses Eaten', 'Mysterious Stranger Visits', 'Doctor Bags Used',
    'Challenges Completed', 'Miss Fortunate Occurrences', 'Disintegrations', 'Have Limbs Crippled',
    'Speech Failures', 'Items Crafted', 'Weapon Modifications', 'Items Repaired', 'Total Things Killed',
    'Dismembered Limbs', 'Caravan Games Won', 'Caravan Games Lost', 'Barter Amount Traded',
    'Roulette Games Played', 'Blackjack Games Played', 'Slots Games Played')


def _name(table, value):
    return table[value] if isinstance(value, int) and 0 <= value < len(table) else None


def _i32(v):
    return struct.unpack('<i', struct.pack('<I', v & 0xFFFFFFFF))[0]


def _fid_of(described):
    return (described or {}).get('formId') if isinstance(described, dict) else None


class GameplayTools(EngineAITools):
    """The task-6 actions. Uses EngineAITools' helpers (hooks, calls, names) over the same agent."""

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def need(value, message):
        """value, or BAD_ARGUMENTS: the older actions of a tool that gained actions still need their reference."""
        if not value:
            raise ConvError('BAD_ARGUMENTS', message + '.')
        return value

    def _is_actor(self, p):
        return bool(p) and (self.live.rtti([p]).get(p) or {}).get('class') in ACTOR_CLASSES

    def _ref(self, spec):
        r = resolve_ref(self.live, spec)
        cls = (self.live.rtti([r['ptr']]).get(r['ptr']) or {}).get('class')
        r['class'] = cls
        return r

    def _owner(self, sub, offset):
        """The actor that holds a MagicTarget (+0x94) or MagicCaster (+0x88) at sub, else None."""
        if not sub:
            return None
        p = sub - offset
        return p if self._is_actor(p) else None

    def _list(self, head_address, limit=500):
        return self.live.walk_list(head_address, limit) if head_address else []

    def _ptr(self, address):
        return (self.live.u32s([address]) or [None])[0]

    def _strings(self, pointers, size=80):
        live = [p for p in pointers if p]
        texts = self.link.batch([('rs', word(p), word(size)) for p in live]) if live else []
        got = {p: (t.get('text') if t.get('ok') else None) for p, t in zip(live, texts)}
        return [got.get(p) if p else None for p in pointers]

    # ================================================================== fnv_effects log
    def effects_log(self, mode='read', ref=None, limit=50):
        self.live.in_game()
        if mode == 'stop':
            removed = failed = 0
            for h in self.agent.deep.hooks():
                if h['label'] in FX_LABELS:
                    if self._unhook(h):
                        removed += 1
                    else:
                        failed += 1
            return verdict('Effect log stopped: %d hooks removed' % removed,
                           'Both hooks are gone; nothing else changed.', stopped=removed, failed=failed)
        if mode == 'start':
            filt = (0, 0)
            target = None
            if ref:
                target = self._ref(ref)
                if target['class'] not in ACTOR_CLASSES:
                    raise LiveError('NOT_AN_ACTOR', '%s is a %s; the log filters on an actor target' % (ref, target['class']))
                filt = (SEL_ECX, target['ptr'] + 0x94)
            h1 = self._hook(ADD_ACTIVE_EFFECT, FX_LABELS[0], 3, snap=(SEL_ARG[2], 0x48), filt=filt)
            try:
                h2 = self._hook(STACK_ACTIVE_EFFECT, FX_LABELS[1], 3, snap=(SEL_ARG[2], 0x48), filt=filt)
            except Exception:
                self._unhook(h1)
                raise
            self._fx_since = (self._seq(h1), self._seq(h2))
            return verdict('Effect log started%s' % (' for %s' % target['formId'] if target else ''),
                           'Observe-only hooks on MagicTarget::AddActiveEffect and StackActiveEffect record every '
                           'attempt to put an effect on %s. Apply the spell, chem or poison, then call mode=read; '
                           'mode=stop removes the hooks (or fnv_hooks remove).' % ('this actor' if target else 'any target'),
                           started=True, target=target and target['formId'])
        if mode != 'read':
            raise ConvError('BAD_ARGUMENTS', 'mode is start, read or stop.')
        hooks = {h['label']: h for h in self.agent.deep.hooks() if h['label'] in FX_LABELS}
        if len(hooks) < 2:
            raise LiveError('NOT_RECORDING', 'The effect log is not running. Next: fnv_effects action=log mode=start')
        since = getattr(self, '_fx_since', (0, 0))
        _, adds, lost_a = self.agent.deep.records(hooks[FX_LABELS[0]], since[0], limit=4096)
        _, stacks, lost_s = self.agent.deep.records(hooks[FX_LABELS[1]], since[1], limit=4096)
        self._fx_since = (self._seq(hooks[FX_LABELS[0]]), self._seq(hooks[FX_LABELS[1]]))
        rows = self._effect_rows(adds, stacks)
        counts = {}
        for r in rows:
            counts[r['outcome']] = counts.get(r['outcome'], 0) + 1
        attempts = len(rows)
        rows = rows[-int(limit):]
        refused = counts.get('refused', 0)
        summary = ', '.join('%d %s' % (v, k) for k, v in sorted(counts.items())) or 'none'
        return verdict('%d effect attempts: %s' % (attempts, summary),
                       ('%d refused: each row names the likely branch of AddActiveEffect.' % refused) if refused else
                       'Every attempt was added or stacked.' if rows else 'No effect reached a target since the last read.',
                       lost=lost_a + lost_s, counts=counts, **page(rows, limit=limit),
                       uses=['MagicTarget::AddActiveEffect 0x00823210 (decomp name; hooked, never called)',
                             'MagicTarget::StackActiveEffect 0x00824C00 (decomp name; hooked, never called)',
                             'ActiveEffect layout (CommonLibNV ActiveEffect.h: spell +0x08, effect item +0x0C, '
                             'magnitude +0x1C, duration +0x20, caster +0x28, spell type +0x2C, source +0x3C)',
                             'EffectSetting flags +0x58 (bit 0 hostile), resist actor value +0x68 (CommonLibNV)'],
                       live=live_status(*LIVE_KEYS['effects_log']))

    def _effect_rows(self, adds, stacks):
        entries = []
        for kind, recs in (('add', adds), ('stack', stacks)):
            for r in recs:
                if r[1] != 2:          # entry only: the call has not returned (or the exit was not captured)
                    continue
                snap = struct.pack('<18I', *r[24:42])
                if kind == 'add':
                    caster, item, effect = r[12], r[13], r[14]
                else:
                    item, caster, effect = r[12], r[13], r[14]
                entries.append({'kind': kind, 'frame': r[22], 'seq': r[0], 'target': r[3], 'caster': caster,
                                'item': item, 'effect': effect, 'returned': bool(r[8] & 0xFF), 'snap': snap})
        entries.sort(key=lambda e: (e['frame'], e['seq']))
        items = {struct.unpack_from('<I', e['snap'], 0x0C)[0] for e in entries}
        items.discard(0)
        item_raw = dict(zip(sorted(items), self.live.reads([(p, 0x18) for p in sorted(items)]))) if items else {}
        mgefs = {struct.unpack_from('<I', raw, 0x14)[0] for raw in item_raw.values() if raw}
        mgefs.discard(0)
        mgef_raw = dict(zip(sorted(mgefs), self.live.reads([(p + 0x58, 0x14) for p in sorted(mgefs)]))) if mgefs else {}
        targets = {e['target']: self._owner(e['target'], 0x94) for e in entries}
        casters = {e['caster']: self._owner(e['caster'], 0x88) for e in entries}
        source = {struct.unpack_from('<I', e['snap'], 0x3C)[0] for e in entries}
        # The item argument is a MagicItem subobject of its form (AlchemyItem, SpellItem...): RTTI gives the offset
        # back to the TESForm, as fnv_effects list does (live check 2026-11-30: without it a stimpak named 01011900).
        item_ptrs = sorted({e['item'] for e in entries} - {0})
        item_info = self.live.rtti(item_ptrs) if item_ptrs else {}
        item_form = {p: p - ((item_info.get(p) or {}).get('subobjectOffset') or 0) for p in item_ptrs}
        names = self._names(list((set(targets.values()) | set(casters.values()) | mgefs | source |
                                  set(item_form.values())) - {None, 0}))
        resist_cache = {}
        rows = []
        for e in entries:
            s = e['snap']
            eitem = struct.unpack_from('<I', s, 0x0C)[0]
            raw = item_raw.get(eitem)
            mgef = struct.unpack_from('<I', raw, 0x14)[0] if raw else 0
            mraw = mgef_raw.get(mgef)
            hostile = bool(struct.unpack_from('<I', mraw, 0)[0] & 1) if mraw else None
            resist_av = struct.unpack_from('<i', mraw, 0x10)[0] if mraw else None
            resist_name = ACTOR_VALUES[resist_av] if isinstance(resist_av, int) and 0 <= resist_av < len(ACTOR_VALUES) else None
            actor = targets.get(e['target'])
            spell_type = struct.unpack_from('<I', s, 0x2C)[0]

            def av_now(av_name):
                key = (actor, av_name)
                if key not in resist_cache:
                    resist_cache[key] = (self.live.values(['GetAV %s' % av_name], actor) or [None])[0]
                return resist_cache[key]
            resist = None
            if actor and spell_type == 5:
                # The actor's GetEffectiveness (0x008C40E0, decomp) resists every effect of a poison item with
                # PoisonResist (actor value 19); the effect's own resist value counts only while that is 0. Live check
                # 2026-11-30: PoisonResist 100 refused all three effects of BarkScorpionPoison, two of them with no
                # resist value of their own.
                poison = av_now('PoisonResist')
                if poison or not resist_name:
                    resist_name, resist = 'PoisonResist', poison
            if actor and resist_name and resist is None:
                resist = av_now(resist_name)
            row = {'frame': e['frame'], 'call': 'AddActiveEffect' if e['kind'] == 'add' else 'StackActiveEffect',
                   'target': names(actor) if actor else None, 'caster': names(casters.get(e['caster'])),
                   'item': names(item_form.get(e['item'])), 'itemType': _name(SPELL_TYPES, spell_type),
                   'effect': names(mgef) if mgef else None,
                   'requestedMagnitude': _r(_f(struct.unpack_from('<I', s, 0x1C)[0]), 3),
                   'requestedDuration': _r(_f(struct.unpack_from('<I', s, 0x20)[0]), 3),
                   'source': names(struct.unpack_from('<I', s, 0x3C)[0]),
                   'hostile': hostile, 'resist': {'actorValue': resist_name, 'valueNow': resist} if resist_name else None}
            if e['kind'] == 'stack':
                row['outcome'] = 'stacked' if e['returned'] else 'not stacked'
                row['reason'] = ('Its duration was added to the same item already on the target (StackActiveEffect).'
                                 if e['returned'] else 'No matching effect of the same item and caster to stack onto.')
            else:
                row['outcome'] = 'added' if e['returned'] else 'refused'
                row['reason'] = self._refusal(e['returned'], resist_name, resist, hostile, spell_type, actor)
            rows.append(row)
        return rows

    @staticmethod
    def _refusal(added, resist_name, resist, hostile, spell_type, actor):
        """The branch of AddActiveEffect (0x00823210) that most likely decided, from what the log can see."""
        if added:
            return 'Added (or merged into the running script effect of the same item).'
        if spell_type != 4 and resist_name and isinstance(resist, (int, float)) and resist >= 100:
            return ('Fully resisted: %s is %s now, so the effectiveness was 0 or less (the "FULLY RESISTED" branch).'
                    % (resist_name, resist))
        if hostile and actor:
            return ('Refused as hostile, or the target is not valid for it: the effect is hostile and AddActiveEffect '
                    'refuses hostile effects on targets that block them; otherwise IsEffectValid failed.')
        return ('Refused: effectiveness 0 or less, a hostile-effect refusal or an invalid target (IsEffectValid). The '
                'log cannot see the effectiveness value itself.')

    # ================================================================== fnv_systems reputation / challenges / stats
    def reputation(self, name=None, limit=100, offset=0):
        self.live.in_game()
        dh = self._ptr(DATA_HANDLER_PTR)
        if not dh:
            raise LiveError('UNREADABLE', 'The data handler pointer 0x%08X is empty.' % DATA_HANDLER_PTR)
        listed = self._list(dh + 0x90, 400)
        classes = self.live.rtti(listed) if listed else {}
        reps = [p for p in listed if (classes.get(p) or {}).get('class') == 'TESReputation']
        raws = self.live.reads([(p + 0x40, 0x0C) for p in reps]) if reps else []
        thresholds = [None if v is None else _f(v) for v in self.live.u32s([a + 4 for a in REPUTATION_THRESHOLDS])]
        names = self._names(reps)
        rows = []
        for p, raw in zip(reps, raws):
            if not raw:
                continue
            mx, fame, infamy = struct.unpack('<3f', raw)
            info = names(p) or {}
            rows.append({'reputation': info.get('formId'), 'editorId': info.get('editorId'), 'name': info.get('name'),
                         'fame': _r(fame, 2), 'infamy': _r(infamy, 2), 'maximum': _r(mx, 2),
                         'fameRank': self._rank(fame, mx, thresholds), 'infamyRank': self._rank(infamy, mx, thresholds)})
        if name:
            key = name.lower()
            rows = [r for r in rows if key in str(r.get('editorId') or '').lower() or key in str(r.get('name') or '').lower()]
        known = [r for r in rows if (r['fame'] or 0) > 0 or (r['infamy'] or 0) > 0]
        return verdict('%d reputations, %d with fame or infamy' % (len(rows), len(known)),
                       "fame/infamy are the faction's TESReputation values (+0x44, +0x48, of the maximum +0x40); each "
                       'rank compares value / maximum with the three settings GetReputationLevel uses. Change one with '
                       'fnv_run_script AddReputation.',
                       skipped=len(listed) - len(reps),
                       **page(rows, limit=limit, offset=offset),
                       uses=['TESDataHandler 0x011C3F2C reputation list +0x90 (CommonLibNV TESDataHandler.h)',
                             'TESReputation +0x40 maximum, +0x44 fame, +0x48 infamy (CommonLibNV; GetPositiveRatio '
                             '0x00616A20 and GetNegativeRatio 0x00616A40, proven, read them)',
                             'rank rule of TESReputation::GetReputationLevel 0x00616950 (proven; not called) with '
                             'its settings 0x011CBA7C, 0x011CBC70, 0x011CBD68 (value +4)'],
                       live=live_status(*LIVE_KEYS['reputation']))

    @staticmethod
    def _rank(value, maximum, thresholds):
        """GetReputationLevel's rule: ratio in [t1, t2) 1, [t2, t3) 2, >= t3 3, else 0."""
        if None in thresholds or not maximum or not math.isfinite(value) or not math.isfinite(maximum):
            return None
        ratio = value / maximum
        t1, t2, t3 = thresholds
        rank = 3 if ratio >= t3 else 2 if ratio >= t2 else 1 if ratio >= t1 else 0
        return REPUTATION_RANKS[rank]

    def challenges(self, name=None, limit=100, offset=0):
        self.live.in_game()
        dh = self._ptr(DATA_HANDLER_PTR)
        if not dh:
            raise LiveError('UNREADABLE', 'The data handler pointer 0x%08X is empty.' % DATA_HANDLER_PTR)
        chals = self._list(dh + 0x98, 1000)
        raws = self.live.reads([(p + 0x54, 0x28) for p in chals]) if chals else []
        names = self._names(chals)
        rows = []
        for p, raw in zip(chals, raws):
            if not raw:
                continue
            ctype, threshold, flags, _, interval = struct.unpack_from('<iiHHi', raw, 0)
            progress, pflags, one, two = struct.unpack_from('<iiII', raw, 0x18)
            info = names(p) or {}
            rows.append({'challenge': info.get('formId'), 'editorId': info.get('editorId'), 'name': info.get('name'),
                         'type': _name(CHALLENGE_TYPES, ctype) or ctype, 'progress': progress, 'threshold': threshold,
                         'completed': bool(pflags & 2), 'interval': interval, 'flags': '0x%04X' % flags,
                         '_one': one, '_two': two})
        if name:
            key = name.lower()
            rows = [r for r in rows if key in str(r.get('editorId') or '').lower() or key in str(r.get('name') or '').lower()]
        done = sum(1 for r in rows if r['completed'])
        for r in rows:
            r.pop('_one', None)
            r.pop('_two', None)
        return verdict('%d challenges, %d completed' % (len(rows), done),
                       'progress +0x6C and the completed flag (bit 2 of +0x70, the field TESChallenge::GetCompleted '
                       'reads) of each challenge; threshold and type from its data +0x54.',
                       **page(rows, limit=limit, offset=offset),
                       uses=['TESDataHandler 0x011C3F2C challenge list +0x98 (CommonLibNV TESDataHandler.h)',
                             'TESChallenge data +0x54 (type, threshold, flags, interval), progress +0x6C, flags +0x70 '
                             '(CommonLibNV TESChallenge.h; TESChallenge::GetCompleted 0x005A6150 proven)'],
                       live=live_status(*LIVE_KEYS['challenges']))

    def stats(self, name=None, limit=100, offset=0):
        self.live.in_game()
        name_ptrs = self.live.u32s([MISC_STAT_NAMES + 4 * i for i in range(MISC_STAT_COUNT)])
        stat_ptrs = self.live.u32s([MISC_STATS + 4 * i for i in range(MISC_STAT_COUNT)])
        script_names = self._strings(name_ptrs, 64)
        values = self.live.u32s([p + 4 if p else 0 for p in stat_ptrs])
        rows = []
        for i in range(MISC_STAT_COUNT):
            value = values[i] if stat_ptrs[i] else None
            rows.append({'index': i, 'name': script_names[i] or MISC_STAT_FALLBACK[i],
                         'value': _i32(value) if value is not None else None})
        if name:
            key = name.lower()
            rows = [r for r in rows if key in r['name'].lower()]
        return verdict('%d misc stats' % len(rows),
                       'The values the Stats menu and GetPCMiscStat show: MiscStat entries (pointer table 0x011C6D50, '
                       'value at +4), names from the table FindMiscStatIndex searches (0x01189280).',
                       **page(rows, limit=limit, offset=offset),
                       uses=['MiscStatManager table 0x011C6D50 (decomp miscstats.cpp AddMiscStat 0x004D5E10)',
                             'misc stat names 0x01189280 (FindMiscStatIndex 0x004D5EB0, probable)'],
                       live=live_status(*LIVE_KEYS['stats']))

    # ================================================================== fnv_reaction crimes
    def crimes(self, actor=None, limit=50, offset=0):
        self.live.in_game()
        focus = self._ref(actor) if actor else None
        heads = self.live.u32s([PROCESS_LISTS + 0x44 + 4 * i for i in range(5)])
        crimes = []
        for kind, head in enumerate(heads):
            for c in self._list(head, 500):
                crimes.append((kind, c))
        raws = self.live.reads([(c, 0x3C) for _, c in crimes]) if crimes else []
        witness_lists = [self._list(c + 0x1C, 200) for _, c in crimes]
        decoded, pointers = [], set()
        for (kind, c), raw, witnesses in zip(crimes, raws, witness_lists):
            if not raw:
                continue
            (_, ctype, target, criminal, reported, stolen, count, _, _, owner, number, guards, stamp, when,
             factions) = struct.unpack('<iiIIB3xIiIIIiB3xifI', raw)
            enemy = self._list(factions, 50) if factions else []
            decoded.append({'_c': c, 'list': CRIME_TYPES[kind], 'type': _name(CRIME_TYPES, ctype) or ctype,
                            '_target': target, '_criminal': criminal, 'reported': bool(reported),
                            '_stolen': stolen, 'stolenCount': count if stolen else None, '_owner': owner,
                            'crimeNumber': number, 'guardsResponding': bool(guards), 'timeStamp': stamp,
                            'when': _r(when, 2),
                            '_witnesses': witnesses, '_factions': enemy})
            pointers |= {target, criminal, stolen, owner, *witnesses, *enemy}
        pointers.discard(0)
        names = self._names(sorted(pointers))
        rows = []
        for d in decoded:
            row = {'list': d['list'], 'type': d['type'], 'criminal': names(d.pop('_criminal')),
                   'target': names(d.pop('_target')), 'witnesses': [names(w) for w in d['_witnesses']],
                   'witnessCount': len(d['_witnesses']), 'reported': d['reported'],
                   'guardsResponding': d['guardsResponding'], 'stolen': names(d.pop('_stolen')),
                   'stolenCount': d['stolenCount'], 'owner': names(d.pop('_owner')),
                   'enemyFactions': [names(f) for f in d.pop('_factions')], 'crimeNumber': d['crimeNumber'],
                   'timeStamp': d['timeStamp'], 'when': d['when']}
            rows.append(row)
        angry = None
        if focus:
            fid = focus['formId']
            rows = [r for r in rows if fid in (_fid_of(r['criminal']), _fid_of(r['target'])) or
                    any(_fid_of(w) == fid for w in r['witnesses'])]
            angry = self._player_crime_list(focus)
        reported = sum(1 for r in rows if r['reported'])
        guards = sum(1 for r in rows if r['guardsResponding'])
        out = verdict('%d crimes on record%s: %d reported, %d with guards responding' % (
            len(rows), ' involving %s' % focus['formId'] if focus else '', reported, guards),
            'The five crime lists of ProcessLists (steal, pickpocket, trespass, attack, murder) as the engine keeps '
            'them; a crime leaves the list when no witness is left to remember it.',
            **page(rows, limit=limit, offset=offset),
            uses=['ProcessLists 0x011E0E80 crime lists +0x44 (5 pointers; GetCrimeIndex 0x00972740 and '
                  'GetCrimeByIndex 0x009727C0 proven walk them)',
                  'Crime layout (CommonLibNV Crime.h, 0x3C bytes: type +4, target +8, criminal +0x0C, reported '
                  '+0x10, stolen +0x14, count +0x18, witnesses +0x1C, owner +0x24, number +0x28, guards responding '
                  '+0x2C, enemy factions +0x38); decomp Crime::IsActorInList 0x009EB9A0 uses the list at +0x1C',
                  'FindCrime 0x00972570 (decomp name only) is not called'],
            live=live_status(*LIVE_KEYS['crimes']))
        if focus:
            out['actorCrimeList'] = angry
        return out

    def _player_crime_list(self, ref):
        """The crimes in the actor's ExtraPlayerCrimeList (type 0x35, list pointer +0x0C): the crimes it holds
        against the player, which make IsAngryWithPlayer true."""
        node = self._ptr(ref['ptr'] + 0x44 + 0x04)
        seen = set()
        while node and node not in seen and len(seen) < 300:
            seen.add(node)
            raw = self.live.reads([(node, 0x10)])[0]
            if not raw:
                return None
            kind, nxt, data = raw[4], struct.unpack_from('<I', raw, 8)[0], struct.unpack_from('<I', raw, 0x0C)[0]
            if kind == 0x35:
                crimes = self._list(data, 100) if data else []
                raws = self.live.reads([(c, 0x10) for c in crimes]) if crimes else []
                return {'count': len(crimes), 'types': [_name(CRIME_TYPES, struct.unpack_from('<i', r, 4)[0])
                                                        for r in raws if r],
                        'note': 'ExtraPlayerCrimeList (ExtraDataList::GetPlayerCrimeList 0x0041CF00, proven): crimes '
                                'this actor holds against the player.'}
            node = nxt
        return {'count': 0, 'types': [], 'note': 'No ExtraPlayerCrimeList: the actor holds no crime against the player.'}

    # ================================================================== fnv_combat plan
    def combat_plan(self, mode='read', actor=None, limit=50):
        self.live.in_game()
        if mode == 'stop':
            removed = failed = 0
            for h in self.agent.deep.hooks():
                if h['label'] == PLAN_LABEL:
                    if self._unhook(h):
                        removed += 1
                    else:
                        failed += 1
            return verdict('Combat planner log stopped', 'The hook on ExpandNode is removed.' if not failed else
                           'Next: fnv_hooks action=remove for the %s hook left behind.' % PLAN_LABEL,
                           stopped=removed, failed=failed)
        if mode == 'start':
            h = self._hook(EXPAND_NODE, PLAN_LABEL, 2, deref=(SEL_ARG[0], 0), snap=(SEL_ARG[0], 12))
            self._plan_since = self._seq(h)
            return verdict('Combat planner log started',
                           'An observe-only hook on the combat planner ExpandNode (0x009950C0) records each node the '
                           'A* search expands. Start a fight, then call mode=read; mode=stop removes the hook.',
                           started=True)
        if mode != 'read':
            raise ConvError('BAD_ARGUMENTS', 'mode is start, read or stop.')
        hook = next((h for h in self.agent.deep.hooks() if h['label'] == PLAN_LABEL), None)
        if not hook:
            raise LiveError('NOT_RECORDING', 'The planner log is not running. Next: fnv_combat action=plan mode=start')
        _, recs, lost = self.agent.deep.records(hook, getattr(self, '_plan_since', 0), limit=4096)
        self._plan_since = self._seq(hook)
        planners = {}
        for r in recs:
            if r[1] != 2:
                continue
            p = planners.setdefault(r[3], {'expanded': 0, 'deadEnds': 0, 'costs': [], 'frames': set()})
            p['expanded'] += 1
            if not r[8] & 0xFF:
                p['deadEnds'] += 1
            cost = _f(r[24])
            if math.isfinite(cost):
                p['costs'].append(cost)
            p['frames'].add(r[22])
        # The planner is a short-lived object of the controller's planning call (decomp combatcontroller.cpp
        # FUN_0097fb80 builds it on the stack and FUN_00994bd0 sets its owner +0x2058 for that call): by read time its
        # memory holds other data (live check 2026-11-30: +0x2058 read 0x3F34D5F9, no class). The hook records words
        # at its argument pointers only, so it cannot keep the owner; rows are not attributed to an actor.
        focus = self._ref(actor) if actor else None
        rows = []
        for pl, p in planners.items():
            costs = p['costs']
            rows.append({'planner': '0x%08X' % pl, 'actor': None,
                         'nodesExpanded': p['expanded'], 'deadEnds': p['deadEnds'],
                         'frames': len(p['frames']), 'cheapestCost': _r(min(costs), 3) if costs else None,
                         'highestCost': _r(max(costs), 3) if costs else None})
        rows.sort(key=lambda x: -x['nodesExpanded'])
        state = None
        if focus and focus['class'] in ACTOR_CLASSES[:3]:
            ctrl = (self.combat(actor).get('controller') or {})
            state = {k: ctrl.get(k) for k in ('goal', 'action', 'procedure', 'target')} if ctrl else None
        out = verdict('%d planners searched, %d nodes expanded, %d dead ends' % (
            len(rows), sum(r['nodesExpanded'] for r in rows), sum(r['deadEnds'] for r in rows)),
            'Each ExpandNode call is one plan node the planner expanded (its cost so far is the node cost); a dead '
            'end means one of the node\'s goal conditions had no valid action. The candidate actions and their '
            'costs are built in scratch memory during the call and are not recorded by this version. Rows are not '
            'attributed to an actor: the planner is a temporary object of one planning call, gone by read time, so '
            'its owner cannot be read; with actor, currentPlan is the plan of that actor now and the rows are all '
            'searches.',
            lost=lost, actorReason='Not recorded: the planner owner (+0x2058) lives only during the planning call.',
            **page(rows, limit=limit),
            uses=['CombatPlanner ExpandNode 0x009950C0 (class proven, decomp name; hooked, never called)',
                  'plan node: cost +0x00, user data +0x08 (decomp combatplanner.cpp)'],
            live=live_status(*LIVE_KEYS['combat_plan']))
        if focus:
            out['currentPlan'] = state
        return out

    # ================================================================== fnv_combat threat
    def combat_threat(self, actor=None, limit=50, offset=0):
        self.live.in_game()
        mgr = self._ptr(COMBAT_MANAGER_PTR)
        if not mgr:
            return verdict('No combat manager', 'The CombatManager pointer 0x%08X is empty: no combat has started '
                           'since the game loaded.' % COMBAT_MANAGER_PTR, groups=None, cover=None, **page([]))
        raw = self.live.reads([(mgr, 0x20)])[0]
        if not raw:
            raise LiveError('UNREADABLE', 'Cannot read the combat manager at 0x%08X' % mgr)
        base, = struct.unpack_from('<I', raw, 4)
        used, = struct.unpack_from('<H', raw, 0x0A)
        threat_map, cover_map = struct.unpack_from('<II', raw, 0x14)
        focus = self._ref(actor) if actor else None
        pos = None
        if focus:
            p = self.live.reads([(focus['ptr'] + 0x30, 12)])[0]
            pos = struct.unpack('<3f', p) if p else None
        threats = self._map_items(threat_map, 200)
        traw = self.live.reads([(v, 0x14) for _, v in threats]) if threats else []
        threat_rows, ptrs = [], set()
        refs = []
        for (key, v), t in zip(threats, traw):
            if not t:
                continue
            ref, radius, start, end, damage = struct.unpack('<Iffff', t)
            refs.append(ref)
            threat_rows.append({'_ref': ref, 'radius': _r(radius, 1), 'start': _r(start, 2), 'end': _r(end, 2),
                                'damage': _r(damage, 2)})
            ptrs.add(ref)
        rpos = dict(zip(refs, self.live.reads([(r + 0x30, 12) for r in refs]))) if refs else {}
        for row in threat_rows:
            rp = rpos.get(row['_ref'])
            if rp and pos:
                x, y, z = struct.unpack('<3f', rp)
                d = math.sqrt((x - pos[0]) ** 2 + (y - pos[1]) ** 2 + (z - pos[2]) ** 2)
                row['distance'] = _r(d, 1)
                row['actorInside'] = d <= (row['radius'] or 0)
        groups = []
        group_ptrs = []
        if base and 0 < used < 512:
            group_ptrs = [g for g in self.live.u32s([base + 4 * i for i in range(used)]) if g]
        if focus and focus['class'] in ACTOR_CLASSES[:3]:
            ctrl = self._eax(GET_COMBAT_CONTROLLER, focus['ptr'])
            mine = self._ptr(ctrl + 0x80) if ctrl else None
            if mine:            # the actor's own group; with no controller every group is shown
                group_ptrs = [g for g in group_ptrs if g == mine] or [mine]
        graws = self.live.reads([(g, 0x154) for g in group_ptrs]) if group_ptrs else []
        strategies = [struct.unpack_from('<I', gr, 0x28)[0] if gr else 0 for gr in graws]
        sclasses = self.live.rtti([s for s in strategies if s]) if any(strategies) else {}
        stypes = dict(zip([s for s in strategies if s], self.live.u32s([s + 4 for s in strategies if s]))) if any(strategies) else {}
        for g, gr, s in zip(group_ptrs, graws, strategies):
            if not gr:
                continue
            members = struct.unpack_from('<I', gr, 0x20)[0]
            targets = struct.unpack_from('<I', gr, 0x10)[0]
            st = stypes.get(s)
            groups.append({'group': '0x%08X' % g, 'strategy': (_name(STRATEGIES, _i32(st)) if st is not None else None) if s else 'none',
                           'strategyClass': (sclasses.get(s) or {}).get('class') if s else None,
                           'strategyForced': bool(gr[0x2C]), 'members': members if members < 1000 else None,
                           'targets': targets if targets < 1000 else None,
                           'memberStrength': _r(_f(struct.unpack_from('<I', gr, 0xC0)[0]), 2),
                           'targetStrength': _r(_f(struct.unpack_from('<I', gr, 0xC8)[0]), 2),
                           'fleeing': struct.unpack_from('<I', gr, 0x14C)[0],
                           'notFleeing': struct.unpack_from('<I', gr, 0x150)[0]})
        cover = self._map_items(cover_map, 500)
        names = self._names(sorted(ptrs - {0}))
        for row in threat_rows:
            row['threat'] = names(row.pop('_ref'))
        near = [r for r in threat_rows if r.get('actorInside')]
        return verdict('%d threats, %d reserved cover spots, %d combat groups%s' % (
            len(threat_rows), len(cover), len(groups),
            (' ; %s is inside %d threat radius' % (focus['formId'], len(near))) if focus and pos else ''),
            "The combat manager's threat map (live grenades, explosions, hazards the AI avoids), its reserved-cover "
            'map and each combat group\'s strategy. Whether the actor is inside a threat is a distance check here; '
            "the engine's EvaluateThreats (0x009A5670, decomp name) is not called.",
            groups=groups,
            cover={'reserved': len(cover), 'keys': ['0x%08X' % k for k, _ in cover[:50]]},
            **page(threat_rows, limit=limit, offset=offset),
            uses=['CombatManager* 0x011F1958 (decomp combatstate.cpp reads its +0x14 threat map)',
                  'CombatManager groups +0x00 (NiTArray), threat map +0x14, cover map +0x18 (decomp '
                  'combatmanager_types_CombatManager.h)', 'CombatThreat: ref +0, radius +4, start +8, end +0x0C, '
                  'damage +0x10 (CommonLibNV CombatThreat.h)', 'CombatGroup strategy +0x28 (type +4), forced +0x2C, '
                  'strength +0xC0/+0xC8, fleeing +0x14C (CommonLibNV CombatGroup.h)',
                  'NiTMap: hash size +4, table +8, count +0x0C; items {next, key, value}'],
            live=live_status(*LIVE_KEYS['combat_threat']))

    def _map_items(self, m, limit):
        """(key, value) pairs of a NiTMap at m."""
        if not m:
            return []
        raw = self.live.reads([(m, 0x10)])[0]
        if not raw:
            return []
        size, table, count = struct.unpack_from('<III', raw, 4)
        if not table or not 0 < size <= 0x10000:
            return []
        buckets = [b for b in self.live.u32s([table + 4 * i for i in range(min(size, 4096))]) if b]
        out, seen = [], set()
        for b in buckets:
            node = b
            while node and node not in seen and len(out) < limit:
                seen.add(node)
                item = self.live.reads([(node, 12)])[0]
                if not item:
                    break
                nxt, key, value = struct.unpack('<III', item)
                out.append((key, value))
                node = nxt
            if len(out) >= limit:
                break
        return out

    # ================================================================== fnv_actor_ai barks
    def barks(self):
        self.live.in_game()
        player = self._ptr(PLAYER_PTR)
        entries = self._list(BARK_LIST, 100)
        raws = self.live.reads([(e, 0x10) for e in entries]) if entries else []
        mates = self._list(player + 0x5FC, 100) if player else []
        count = self.live.u32s([player + 0xD68])[0] if player else None
        decoded = []
        for e, raw in zip(entries, raws):
            if not raw:
                continue
            speaker, kind, no_repeat, no_other = struct.unpack('<IiII', raw)
            decoded.append((speaker, kind, no_repeat, no_other))
        names = self._names(list({d[0] for d in decoded if d[0]} | set(mates)))
        queue = [{'speaker': names(s), 'bark': _name(BARK_TYPES, k) or k, 'noRepeatUntilTick': a,
                  'noOtherBarksUntilTick': b} for s, k, a, b in decoded]
        out = verdict('%d barks queued, %d teammates' % (len(queue), len(mates)),
                      'The follower bark queue (UpdateBarks plays an entry once its time has come, while the speaker '
                      'is a teammate and its health condition holds) and the player\'s teammate list. Times are '
                      'GetTickCount milliseconds.',
                      queue=queue, teammates=[names(m) for m in mates], teammateCount=count,
                      uses=['bark queue 0x011E0098 (decomp followerbarks.cpp BarkPlaybackEntry::UpdateBarks 0x008D5BC0)',
                            'bark entry {speaker, type, two tick deadlines} (CommonLibNV FollowerBarkEntry.h)',
                            'PlayerCharacter teammates +0x5FC, count +0xD68 (CommonLibNV PlayerCharacter.h)'],
                      live=live_status(*LIVE_KEYS['barks']))
        out['trigger'] = None
        out['triggerReason'] = ('No test trigger: FollowerBarkEntry::Trigger 0x008D6050 is only probable and its '
                                'callers queue and later delete the entry it runs on, so a bridge-made entry is not '
                                'safe. Make the situation instead (damage the teammate, empty its ammo).')
        return out

    # ================================================================== fnv_actor_ai census
    def census(self, ref=None, limit=100, offset=0):
        self.live.in_game()
        raw = self.live.reads([(PROCESS_LISTS, 0x34)])[0]
        if not raw:
            raise LiveError('UNREADABLE', 'Cannot read ProcessLists at 0x%08X' % PROCESS_LISTS)
        base = struct.unpack_from('<I', raw, 8)[0]
        heads = struct.unpack_from('<4I', raw, 0x14)
        tails = struct.unpack_from('<4I', raw, 0x24)
        members = []
        for level, (h, t) in enumerate(zip(heads, tails)):
            if t < h or t - h > 20000 or not base:
                continue
            for i, p in enumerate(self.live.u32s([base + 4 * k for k in range(h, t)])):
                if p:
                    members.append((level, p))
        alive = set(self._list(PROCESS_LISTS + 0x80, 3000))
        procs = self.live.u32s([p + 0x68 for _, p in members]) if members else []
        ptypes = self.live.u32s([q + 0x28 if q else 0 for q in procs]) if members else []
        classes = self.live.rtti([p for _, p in members]) if members else {}
        names = self._names([p for _, p in members if (classes.get(p) or {}).get('class') in ACTOR_CLASSES])
        rows = []
        counts = {name: 0 for name in LEVELS}
        for (level, p), q, pt in zip(members, procs, ptypes):
            cls = (classes.get(p) or {}).get('class')
            counts[LEVELS[level]] += 1
            if cls not in ACTOR_CLASSES:
                continue
            rows.append({'actor': names(p), 'list': LEVELS[level],
                         'processLevel': _name(LEVELS, pt) if q and pt is not None else None,
                         'inAliveList': (p in alive) if alive else None, '_p': p})
        out_ref = None
        if ref:
            r = self._ref(ref)
            mine = [row for row in rows if row['_p'] == r['ptr']]
            out_ref = {'actor': r['formId'], 'list': mine[0]['list'] if mine else None,
                       'inAliveList': (r['ptr'] in alive) if alive else None,
                       'why': ('In the %s process list: it is updated at that level.' % mine[0]['list']) if mine else
                              ('Not an actor (%s): only actors have a process.' % r['class'])
                              if r['class'] not in ACTOR_CLASSES else
                              'The player is updated on its own, outside the process lists (live check 2026-11-30).'
                              if r['class'] == 'PlayerCharacter' else
                              'In no process list: the engine does not update it (unloaded cell, disabled, or not yet '
                              'given a process).'}
        for row in rows:
            row.pop('_p')
        out = verdict('%d actors in the process lists: %s' % (
            len(rows), ', '.join('%d %s' % (counts[n], n) for n in LEVELS)),
            'ProcessLists keeps one array of mobile objects with a [head, tail) range per level; high actors are '
            'updated every frame, lower levels less often. inAliveList is null while the alive actor list is '
            'empty: it is rebuilt only when a save loads (CalculateAliveActorList from InitLoadGame), so after a coc '
            'start it stays empty.',
            counts=counts, aliveListCount=len(alive), **page(rows, limit=limit, offset=offset),
            uses=['ProcessLists 0x011E0E80: object array base +0x08, head indices +0x14, tail indices +0x24 '
                  '(decomp processlists_ProcessArray.h; fnv_memory reads the same ranges)',
                  'alive actor list +0x80 (decomp ProcessLists::GetAliveActorList 0x0096E290)',
                  'MobileObject process +0x68, BaseProcess level +0x28 (fnv_facts, checked)'],
            live=live_status(*LIVE_KEYS['census']))
        if ref:
            out['ref'] = out_ref
        return out

    # ================================================================== fnv_vats_odds queue
    def vats_queue(self, limit=50):
        self.live.in_game()
        raw = self.live.reads([(VATS_SINGLETON, 0x48)])[0]
        if not raw:
            raise LiveError('UNREADABLE', 'Cannot read the VATS object at 0x%08X' % VATS_SINGLETON)
        mode = _i32(struct.unpack_from('<I', raw, 8)[0])
        camera, = struct.unpack_from('<I', raw, 0x10)
        commands = self._list(VATS_SINGLETON, 200)
        craws = self.live.reads([(c, 0x28) for c in commands]) if commands else []
        rows, ptrs = [], set()
        for c, cr in zip(commands, craws):
            if not cr:
                continue
            action, success, iron, stranger, palm, shots, fake = struct.unpack_from('<iBBBBBB', cr, 0)
            target, limb = struct.unpack_from('<Ii', cr, 0x0C)
            total, cumulative, ap = struct.unpack_from('<3f', cr, 0x18)
            rows.append({'action': _name(VATS_ACTIONS, action) or action, '_target': target,
                         'limb': ACTOR_VALUES[limb] if 0 <= limb < len(ACTOR_VALUES) else (None if limb < 0 else limb),
                         'success': bool(success), 'ironSights': bool(iron), 'shots': shots,
                         'actionPoints': _r(ap, 2), 'totalDamage': _r(total, 2),
                         'cumulativeDamage': _r(cumulative, 2), 'missFortune': bool(cr[0x24])})
            ptrs.add(target)
        names = self._names(sorted(ptrs - {0}))
        for row in rows:
            row['target'] = names(row.pop('_target'))
        weapon, = struct.unpack_from('<I', raw, 0x40)
        wnames = self._names([weapon]) if weapon else (lambda p: None)
        return verdict('VATS mode %s, %d commands queued' % (_name(VATS_MODES, mode) or mode, len(rows)),
                       'The VATS object\'s command list (one entry per queued shot or action, in order) and its '
                       'mode. A queue fills in target select and empties as playback runs the commands.',
                       mode=_name(VATS_MODES, mode) or mode, modeValue=mode, cameraShot=bool(camera),
                       killCount=_i32(struct.unpack_from('<I', raw, 0x3C)[0]),
                       unequipWeapon=wnames(weapon) if weapon else None,
                       **page(rows, limit=limit),
                       uses=['VATS 0x011F2250 (decomp vats.cpp; VATS::ClearCommandList 0x009CA410, proven, runs on '
                             'it): command list +0x00, mode +0x08, camera shot +0x10, kill count +0x3C, unequip '
                             'weapon +0x40 (CommonLibNV VATS.h)',
                             'VATS_COMMAND 0x28 bytes: action +0, success +4, target +0x0C, limb actor value +0x10, '
                             'damage +0x18/+0x1C, action points +0x20 (CommonLibNV VATS_COMMAND.h; decomp size 40)'],
                       live=live_status(*LIVE_KEYS['vats_queue']))
